"""MongoDB のデータベースを、DocumentDB など別のデータベースへ写し、同じ中身になったかを確かめる。

使い方: 書き込むアプリを止めてから、python -m app.migrate_database
  SOURCE_DB_URI、TARGET_DB_URI  データベース名まで含む接続文字列
  COPY_VECTORS=on               Chroma のベクトルも写す（写し先は VECTOR_STORE=documentdb が読む場所）

写し元は読むだけで変えない。写し先は空でなければ始めない。途中で失敗したら、写しかけの分を消す。
索引は写さない。アプリが起動するときに作る。
"""

import hashlib
import os
import sys

import numpy as np
from bson.raw_bson import RawBSONDocument
from pymongo import MongoClient

from app.vector_store import CHROMA_DB_PATH, ChromaStore, DocumentDbStore

# 1 回にまとめて書く量。ベクトルや文章が長い行があるので、件数とバイト数の両方で区切る
BATCH_ROWS = 500
BATCH_BYTES = 8 * 1024 * 1024


def batches(rows):
    batch, size = [], 0
    for row in rows:
        if batch and (len(batch) >= BATCH_ROWS or size + len(row.raw) > BATCH_BYTES):
            yield batch
            batch, size = [], 0
        batch.append(row)
        size += len(row.raw)
    if batch:
        yield batch


def digest(collection):
    """件数と、中身の要約。並び順が違っても同じ値になる。"""
    count, total = 0, 0
    for row in collection.find({}):
        count += 1
        total = (total + int.from_bytes(hashlib.sha256(row.raw).digest(), "big")) % (1 << 256)
    return count, total


def collection_names(db):
    return sorted(
        info["name"]
        for info in db.list_collections()
        if info.get("type", "collection") == "collection" and not info["name"].startswith("system.")
    )


def copy_database(source, target):
    for name in collection_names(source):
        for batch in batches(source[name].find({})):
            target[name].insert_many(batch, ordered=False)
        # 写し終えてから両方を読み直す。写している間に写し元が変わったときも、ここで分かる
        expected, actual = digest(source[name]), digest(target[name])
        if expected != actual:
            raise RuntimeError(f"{name} の中身が一致しません（写し元 {expected[0]} 件、写し先 {actual[0]} 件）")
        print(f"OK    {name}: {actual[0]} 件", flush=True)


def copy_vectors(chroma, store):
    """作り直さずに写すので、AI は呼ばない。"""
    ids = chroma.collection.get(include=[])["ids"]
    for start in range(0, len(ids), BATCH_ROWS):
        part = chroma.collection.get(ids=ids[start : start + BATCH_ROWS], include=["embeddings", "metadatas"])
        store.upsert(part["ids"], part["embeddings"], part["metadatas"])
        saved = {row["_id"]: row for row in store.collection.find({"_id": {"$in": part["ids"]}})}
        for id, embedding, metadata in zip(part["ids"], part["embeddings"], part["metadatas"]):
            row = dict(saved.get(id) or {})
            same = np.array_equal(np.asarray(row.pop("embedding", []), dtype=float), np.asarray(embedding, dtype=float))
            row.pop("_id", None)
            if not same or row != metadata:
                raise RuntimeError(f"ベクトル {id} の中身が一致しません")
    print(f"OK    ベクトル: {len(ids)} 件", flush=True)


def main():
    source = MongoClient(os.environ["SOURCE_DB_URI"], document_class=RawBSONDocument).get_default_database()
    target_client = MongoClient(os.environ["TARGET_DB_URI"], document_class=RawBSONDocument)
    target = target_client.get_default_database()
    if not collection_names(source):
        raise RuntimeError(f"写し元の {source.name} が空です。接続先を確かめてください")
    filled = [name for name in collection_names(target) if target[name].find_one({}) is not None]
    if filled:
        raise RuntimeError(f"写し先の {target.name} に、すでにデータがあります: {'、'.join(filled)}")

    print(f"{source.name} を写します", flush=True)
    try:
        copy_database(source, target)
        if os.getenv("COPY_VECTORS") == "on":
            copy_vectors(ChromaStore(CHROMA_DB_PATH), DocumentDbStore(os.environ["TARGET_DB_URI"], use_index=False))
    except BaseException:
        # 始めたときに空だったことを確かめてあるので、消えるのは今回写した分だけ
        target_client.drop_database(target.name)
        print("失敗したので、写しかけの分を消しました", flush=True)
        raise
    print("すべて写しました")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"NG    {type(error).__name__}: {error}")
        sys.exit(1)
