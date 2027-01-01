"""ベクトルの保存先。VECTOR_STORE で選ぶ（chroma か documentdb。既定は chroma）。

どちらも同じ 3 つの操作を持つ。
  upsert: 保存する（同じ ID は置き換える）
  search: 近い順に (ID, 距離) を返す。距離は 1 - コサイン類似度で、小さいほど近い
  fetch:  条件に合うものをすべて返す（グループ分け用）
"""

import os

import numpy as np

CHROMA_DB_PATH = "/data/chroma"
COLLECTION = "problems_solutions"


def make_where(filter):
    """検索の条件を {項目: 値} にする。questionId は指定があるときだけ使う。"""
    where = {"topicId": filter.topicId, "itemType": filter.itemType}
    if filter.questionId:
        where["questionId"] = filter.questionId
    return where


def nearest(query, ids, vectors, k):
    """総当たりで、近い順に k 件の (ID, 距離) を返す。"""
    if len(ids) == 0:
        return []
    matrix = np.asarray(vectors, dtype=float)
    q = np.asarray(query, dtype=float)
    norms = np.linalg.norm(matrix, axis=1) * np.linalg.norm(q)
    distances = 1 - (matrix @ q) / np.where(norms == 0, 1, norms)
    return [(ids[i], float(distances[i])) for i in np.argsort(distances, kind="stable")[: max(k, 0)]]


class ChromaStore:
    def __init__(self, path=CHROMA_DB_PATH):
        import chromadb

        self.collection = chromadb.PersistentClient(path=path).get_or_create_collection(
            name=COLLECTION, metadata={"hnsw:space": "cosine"}
        )

    @staticmethod
    def _where(where):
        return {"$and": [{key: value} for key, value in where.items()]}

    def upsert(self, ids, embeddings, metadatas):
        self.collection.upsert(ids=ids, embeddings=embeddings, metadatas=metadatas)

    def search(self, query, where, k):
        found = self.collection.query(
            query_embeddings=[query], n_results=k, where=self._where(where), include=["distances"]
        )
        return list(zip(found["ids"][0], map(float, found["distances"][0])))

    def fetch(self, where):
        found = self.collection.get(where=self._where(where), include=["embeddings"])
        return found["ids"], found["embeddings"]


class DocumentDbStore:
    """DocumentDB（5.0 以降）に保存する。

    DocumentDB のベクトル検索は、全体から近い順に取り出したあとでしか条件を絞れない。
    ほかのテーマの意見が上位を占めると件数が足りなくなるので、そのときは条件に合うものだけを
    読み出して総当たりで計算する（結果は正確。テーマの意見が多いほど時間がかかる）。
    use_index=False なら、いつも総当たりにする。ベクトル検索の無い普通の MongoDB でも動く。
    """

    # 全体から取り出す件数。efSearch の上限は 1000
    CANDIDATES = 200

    def __init__(self, uri, collection="idea_vectors", use_index=True):
        from pymongo import MongoClient

        self.client = MongoClient(uri)
        self.db = self.client.get_default_database()
        self.collection = self.db[collection]
        self.use_index = use_index
        self.index_ready = False
        # 件数が足りず総当たりに切り替えた回数（比較の表示に使う）
        self.fallbacks = 0
        self.collection.create_index([("topicId", 1), ("itemType", 1), ("questionId", 1)])

    def _ensure_vector_index(self, dimensions):
        if self.index_ready or not self.use_index:
            return
        self.db.command(
            {
                "createIndexes": self.collection.name,
                "indexes": [
                    {
                        "key": {"embedding": "vector"},
                        "name": "embedding_hnsw",
                        "vectorOptions": {
                            "type": "hnsw",
                            "dimensions": dimensions,
                            "similarity": "cosine",
                            "m": 16,
                            "efConstruction": 64,
                        },
                    }
                ],
            }
        )
        self.index_ready = True

    def upsert(self, ids, embeddings, metadatas):
        from pymongo import ReplaceOne

        if not ids:
            return
        self._ensure_vector_index(len(embeddings[0]))
        self.collection.bulk_write(
            [
                ReplaceOne({"_id": id}, {**metadata, "embedding": [float(x) for x in embedding]}, upsert=True)
                for id, embedding, metadata in zip(ids, embeddings, metadatas)
            ],
            ordered=False,
        )

    def search(self, query, where, k):
        if self.use_index:
            count = min(1000, max(self.CANDIDATES, k))
            rows = list(
                self.collection.aggregate(
                    [
                        {
                            "$search": {
                                "vectorSearch": {
                                    "vector": query,
                                    "path": "embedding",
                                    "similarity": "cosine",
                                    "k": count,
                                    "efSearch": count,
                                }
                            }
                        },
                        {"$match": where},
                        {"$project": {"embedding": 1}},
                    ]
                )
            )
            if len(rows) >= k:
                return nearest(query, [r["_id"] for r in rows], [r["embedding"] for r in rows], k)
            self.fallbacks += 1
        ids, vectors = self.fetch(where)
        return nearest(query, ids, vectors, k)

    def fetch(self, where):
        rows = list(self.collection.find(where, {"embedding": 1}).sort("_id", 1))
        return [r["_id"] for r in rows], [r["embedding"] for r in rows]


def create_store():
    kind = os.getenv("VECTOR_STORE", "chroma")
    if kind == "chroma":
        return ChromaStore()
    if kind == "documentdb":
        uri = os.getenv("VECTOR_DB_URI")
        if not uri:
            raise RuntimeError("VECTOR_STORE=documentdb のときは VECTOR_DB_URI（データベース名まで含む接続文字列）が要ります")
        return DocumentDbStore(uri, use_index=os.getenv("VECTOR_INDEX", "on") != "off")
    raise RuntimeError(f"VECTOR_STORE は chroma か documentdb にしてください: {kind}")
