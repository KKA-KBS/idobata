"""python -m unittest discover -s tests で動かす。データベースは要らない。"""

import unittest
from types import SimpleNamespace

from app.vector_store import DocumentDbStore, make_where, nearest

WHERE = {"topicId": "t", "itemType": "problem"}


class FakeCollection:
    """aggregate は索引で見つかった行、find は条件に合うすべての行を返す。"""

    name = "fake"

    def __init__(self, indexed, all_rows):
        self.indexed, self.all_rows, self.pipeline = indexed, all_rows, None

    def aggregate(self, pipeline):
        self.pipeline = pipeline
        return iter(self.indexed)

    def find(self, where, projection):
        return SimpleNamespace(sort=lambda *_: iter(self.all_rows))


def store_with(indexed, all_rows, use_index=True):
    store = DocumentDbStore.__new__(DocumentDbStore)
    store.collection, store.use_index, store.fallbacks = FakeCollection(indexed, all_rows), use_index, 0
    return store


ROWS = [
    {"_id": "far", "embedding": [0.0, 1.0]},
    {"_id": "near", "embedding": [1.0, 0.0]},
    {"_id": "middle", "embedding": [1.0, 1.0]},
]


class VectorStoreTest(unittest.TestCase):
    def test_nearest_returns_cosine_distance(self):
        found = nearest([2, 0], ["far", "near"], [[0, 1], [1, 0]], 5)
        self.assertEqual([id for id, _ in found], ["near", "far"])
        self.assertAlmostEqual(found[0][1], 0)
        self.assertAlmostEqual(found[1][1], 1)
        self.assertEqual(nearest([1, 0], [], [], 5), [])

    def test_index_result_is_used_when_enough(self):
        store = store_with(ROWS, [])
        self.assertEqual([id for id, _ in store.search([1, 0], WHERE, 2)], ["near", "middle"])
        self.assertEqual(store.fallbacks, 0)
        # 条件での絞り込みは、必ず検索のあとに入る
        self.assertIn("$search", store.collection.pipeline[0])
        self.assertEqual(store.collection.pipeline[1], {"$match": WHERE})

    def test_falls_back_to_all_rows_when_index_result_is_short(self):
        store = store_with(ROWS[:1], ROWS)
        self.assertEqual([id for id, _ in store.search([1, 0], WHERE, 2)], ["near", "middle"])
        self.assertEqual(store.fallbacks, 1)

    def test_index_can_be_turned_off(self):
        store = store_with([], ROWS, use_index=False)
        self.assertEqual(len(store.search([1, 0], WHERE, 10)), 3)
        self.assertIsNone(store.collection.pipeline)

    def test_where_has_question_only_when_given(self):
        filter = SimpleNamespace(topicId="t", itemType="problem", questionId=None)
        self.assertEqual(make_where(filter), WHERE)
        filter.questionId = "q"
        self.assertEqual(make_where(filter), {**WHERE, "questionId": "q"})


if __name__ == "__main__":
    unittest.main()
