"""python -m unittest discover -s tests で動かす。データベースも AI も要らない。"""

import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest import mock

with mock.patch("app.vector_store.create_store"), mock.patch.dict(os.environ, {"OPENAI_API_KEY": "test"}):
    from app import main


class SearchApiTest(unittest.TestCase):
    def test_closer_items_come_first_with_higher_similarity(self):
        store = SimpleNamespace(search=lambda query, where, k: [("near", 0.25), ("far", 0.75)])
        request = main.SearchRequest(queryVector=[1.0], filter={"topicId": "t", "itemType": "problem"}, k=2)
        with mock.patch.object(main, "store", store):
            results = asyncio.run(main.search_vectors(request)).results
        self.assertEqual([(r.id, r.similarity) for r in results], [("near", 0.75), ("far", 0.25)])


if __name__ == "__main__":
    unittest.main()
