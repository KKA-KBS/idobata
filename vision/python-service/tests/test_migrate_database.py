"""python -m unittest discover -s tests で動かす。データベースは要らない。"""

import unittest

from bson import encode
from bson.raw_bson import RawBSONDocument

from app import migrate_database
from app.migrate_database import batches, copy_database, digest


def raw(**fields):
    return RawBSONDocument(encode(fields))


class FakeCollection:
    def __init__(self, rows=(), change=None):
        self.rows, self.change = list(rows), change

    def find(self, _where):
        return iter(self.rows)

    def insert_many(self, rows, ordered):
        self.rows += [self.change(row) if self.change else row for row in rows]


class FakeDatabase(dict):
    def list_collections(self):
        return [{"name": name, "type": "collection"} for name in self]


class MigrateTest(unittest.TestCase):
    def test_batches_keep_all_rows_within_limits(self):
        rows = [raw(_id=n) for n in range(migrate_database.BATCH_ROWS * 2 + 1)]
        parts = list(batches(rows))
        self.assertEqual([len(part) for part in parts], [500, 500, 1])
        self.assertEqual([row for part in parts for row in part], rows)

    def test_batches_split_by_size(self):
        rows = [raw(_id=n, text="x" * (5 * 1024 * 1024)) for n in range(3)]
        self.assertEqual([len(part) for part in batches(rows)], [1, 1, 1])

    def test_digest_ignores_order_but_not_content(self):
        a, b = raw(_id=1, text="あ"), raw(_id=2, text="い")
        self.assertEqual(digest(FakeCollection([a, b])), digest(FakeCollection([b, a])))
        self.assertNotEqual(digest(FakeCollection([a])), digest(FakeCollection([raw(_id=1, text="う")])))

    def test_copy_fails_when_content_changes(self):
        source = FakeDatabase(themes=FakeCollection([raw(_id=1, title="題")]))
        copy_database(source, FakeDatabase(themes=FakeCollection()))
        with self.assertRaisesRegex(RuntimeError, "themes"):
            copy_database(source, FakeDatabase(themes=FakeCollection(change=lambda _row: raw(_id=1, title="違う"))))


if __name__ == "__main__":
    unittest.main()
