"""Chroma と DocumentDB の検索結果と速さを比べる。

使い方: VECTOR_DB_URI のデータベース名を dbcheck で始めて、python -m app.compare_vector_stores
  --local  AI を呼ばず、文字の並びから作った簡易なベクトルを使う。索引も使わない（普通の MongoDB で動く）

合成した意見だけを使う。Chroma は一時フォルダに作り、DocumentDB のコレクションは終わると消す。
動いているいどばたのデータには触れない。

「正解」は、条件に合う意見すべてとの距離を計算して選んだ上位 K 件。
"""

import argparse
import itertools
import os
import sys
import tempfile
import time
import uuid
import zlib
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from app.vector_store import ChromaStore, DocumentDbStore, nearest

K = 10
# テーマごとの意見の数。小さいテーマは、ほかのテーマに上位を占められやすい
THEMES = {"公園": 200, "バス": 160, "子育て": 100, "防災": 60, "図書館": 30, "ごみ": 10}
WHO = ["高齢者", "小学生の親", "通勤する人", "車いすの利用者", "若い世代", "商店の人", "外国籍の住民", "移住した人"]
PROBLEMS = ["が使いにくいと感じている", "について知る機会がない", "の数が足りず困っている", "の時間が合わず利用できない", "の古さが気になっている"]
SOLUTIONS = ["を地域で支える仕組みを作る", "の予約をスマートフォンでできるようにする", "を夜や休日にも開く", "の案内をわかりやすくする", "に若い人の意見を取り入れる"]
PLACES = ["駅前の", "北部の", "ニュータウンの", "学校の近くの", "市役所の周りの"]


def make_items():
    items = []
    for theme, size in THEMES.items():
        combos = list(itertools.product(PLACES, WHO, range(5)))
        order = np.random.default_rng(zlib.crc32(theme.encode())).permutation(len(combos))
        for n in range(size):
            place, who, ending = combos[order[n]]
            kind = "problem" if n % 2 == 0 else "solution"
            text = f"{who}は、{place}{theme}{(PROBLEMS if kind == 'problem' else SOLUTIONS)[ending]}"
            meta = {"topicId": theme, "itemType": kind, "questionId": f"{theme}-q{n % 3}" if n % 4 < 2 else ""}
            items.append((f"{theme}-{n}", text, meta))
    return items


def make_queries():
    phrases = ["{}が古くて危ない", "{}をもっと便利にしたい", "お年寄りが{}を使えない", "{}の情報が見つからない"]
    queries = []
    for theme in THEMES:
        for n, phrase in enumerate(phrases):
            where = {"topicId": theme, "itemType": "problem" if n % 2 == 0 else "solution"}
            queries.append((phrase.format(theme), where))
            queries.append((phrase.format(theme), {**where, "questionId": f"{theme}-q{n % 3}"}))
            # 話題がテーマと合わない質問。全体の上位はほかのテーマの意見になる
            queries.append((phrase.format("公園" if theme != "公園" else "バス"), where))
    return queries


def embed_locally(texts):
    vectors = np.zeros((len(texts), 1024))
    for row, text in enumerate(texts):
        for size in (1, 2, 3):
            for i in range(len(text) - size + 1):
                vectors[row, zlib.crc32(text[i : i + size].encode()) % 1024] += size
    return (vectors / np.linalg.norm(vectors, axis=1, keepdims=True)).tolist()


def embed_with_ai(texts):
    from openai import OpenAI

    client, model = OpenAI(), os.environ["EMBEDDING_MODEL"]

    def one(batch):
        return [row.embedding for row in client.embeddings.create(input=batch, model=model, encoding_format="float").data]

    batches = [texts[i : i + 20] for i in range(0, len(texts), 20)]
    with ThreadPoolExecutor(4) as pool:
        return [vector for part in pool.map(one, batches) for vector in part]


def add_noise(items, vectors, count):
    """別のテーマの意見に見立てた、本物に近いベクトルを足して件数を増やす。"""
    rng = np.random.default_rng(7)
    base = np.asarray(vectors)
    picks = base[rng.integers(0, len(base), count)]
    noisy = picks + rng.normal(0, 0.5 / np.sqrt(base.shape[1]), picks.shape)
    noisy /= np.linalg.norm(noisy, axis=1, keepdims=True)
    extra = [(f"noise-{n}", "", {"topicId": f"other-{n % 20}", "itemType": "problem", "questionId": ""}) for n in range(count)]
    return items + extra, vectors + noisy.tolist()


def measure(store, queries, query_vectors, truth):
    recalls, gaps, times, short = [], [], [], 0
    for (_, where), vector, expected in zip(queries, query_vectors, truth):
        start = time.perf_counter()
        found = store.search(vector, where, K)
        times.append((time.perf_counter() - start) * 1000)
        # 同じ距離の意見はどれが入ってもよいので、ID ではなく距離で数える
        limit = expected[-1][1] + 1e-4 if expected else 0
        recalls.append(sum(d <= limit for _, d in found) / len(expected) if expected else 1.0)
        gaps += [abs(a[1] - b[1]) for a, b in zip(found, expected)]
        short += len(found) < len(expected)
    return {
        "recall": float(np.mean(recalls)),
        "worst": float(np.min(recalls)),
        "gap": max(gaps, default=0.0),
        "short": short,
        "p50": float(np.percentile(times, 50)),
        "p95": float(np.percentile(times, 95)),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--noise", type=int, default=3000)
    args = parser.parse_args()

    uri = os.environ["VECTOR_DB_URI"]
    from pymongo.uri_parser import parse_uri

    if not (parse_uri(uri, validate=False)["database"] or "").startswith("dbcheck"):
        sys.exit("データベースの名前は dbcheck で始めてください")

    items, queries = make_items(), make_queries()
    embed = embed_locally if args.local else embed_with_ai
    start = time.perf_counter()
    vectors = embed([text for _, text, _ in items])
    query_vectors = embed([text for text, _ in queries])
    print(f"意見 {len(items)} 件、質問 {len(queries)} 件、ベクトル {len(vectors[0])} 次元（作成 {time.perf_counter() - start:.1f} 秒）")
    items, vectors = add_noise(items, vectors, args.noise)

    def truth_for(where, vector):
        rows = [i for i, (_, _, meta) in enumerate(items) if all(meta[key] == value for key, value in where.items())]
        return nearest(vector, [items[i][0] for i in rows], [vectors[i] for i in rows], K)

    truth = [truth_for(where, vector) for (_, where), vector in zip(queries, query_vectors)]

    documentdb = DocumentDbStore(uri, collection=f"compare_{uuid.uuid4().hex[:8]}", use_index=not args.local)
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            chroma = ChromaStore(folder)
            for name, store in (("Chroma", chroma), ("DocumentDB", documentdb)):
                start = time.perf_counter()
                for i in range(0, len(items), 200):
                    part = items[i : i + 200]
                    store.upsert([id for id, _, _ in part], vectors[i : i + 200], [meta for _, _, meta in part])
                print(f"{name}: {len(items)} 件の保存に {time.perf_counter() - start:.1f} 秒")

            results = {"Chroma": measure(chroma, queries, query_vectors, truth)}
            if not args.local:
                results["DocumentDB（索引）"] = measure(documentdb, queries, query_vectors, truth)
                print(f"索引だけでは件数が足りず総当たりにした検索: {documentdb.fallbacks} / {len(queries)}")
                documentdb.use_index = False
            results["DocumentDB（総当たり）"] = measure(documentdb, queries, query_vectors, truth)

            # グループ分けは、同じ意見が同じベクトルで読めれば結果も同じになる
            where = {"topicId": "公園", "itemType": "problem"}
            (a_ids, a), (b_ids, b) = chroma.fetch(where), documentdb.fetch(where)
            a, b = dict(zip(a_ids, a)), dict(zip(b_ids, b))
            fetch_ok = a.keys() == b.keys() and all(np.allclose(a[id], b[id], atol=1e-6) for id in a)
    finally:
        documentdb.collection.drop()

    print(f"\n上位 {K} 件が正解と一致した割合")
    for name, r in results.items():
        print(
            f"  {name}: 平均 {r['recall']:.1%}、最低 {r['worst']:.0%}、件数不足 {r['short']} 件、"
            f"距離の差 最大 {r['gap']:.5f}、時間 中央値 {r['p50']:.1f}ms / 95% {r['p95']:.1f}ms"
        )
    print(f"  グループ分け用の読み出し: {'一致' if fetch_ok else '不一致'}")

    base = results.pop("Chroma")
    ok = fetch_ok and all(r["recall"] >= base["recall"] - 0.02 and r["short"] == 0 for r in results.values())
    print("判定: " + ("DocumentDB は Chroma と同じ程度以上です" if ok else "DocumentDB の結果が Chroma に届いていません"))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
