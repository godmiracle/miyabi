import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from community import CommunityPool, PoolError, parse_pool, parse_response
from server import code_key, strict_code_key


class CommunityPoolTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="atlas-community-"))
        self.pool = CommunityPool(self.root, code_key, strict_code_key)

    def test_parse_removes_deleted_and_untrusted_links(self):
        items = parse_pool({"items": [
            {"code": "abc-001", "links": ["magnet:?xt=fixture", "https://example.com/", "ed2k://|file|fixture|"]},
            {"code": "ABC-002", "links": ["magnet:?xt=removed"]},
        ], "deleted": [{"link": "magnet:?xt=removed"}]})
        self.assertEqual(items, {"ABC-001": ["ed2k://|file|fixture|", "magnet:?xt=fixture"]})

    def test_invalid_response_does_not_look_like_a_valid_empty_pool(self):
        with self.assertRaises(PoolError):
            parse_pool({"items": [{"code": "ABC-001", "links": ["https://example.com"]}]})
        with self.assertRaises(PoolError):
            parse_pool({"items": [], "deleted": {}})
        self.assertEqual(parse_pool({"items": []}), {})
        with self.assertRaises(PoolError):
            parse_response({"ok": False, "items": [], "count": 0, "sync_cursor": 1})
        with self.assertRaises(PoolError):
            parse_response({"ok": True, "items": [], "count": 1, "sync_cursor": 1})

    def test_snapshot_survives_failure_and_restart(self):
        data = {"ok": True, "count": 1, "sync_cursor": 1, "items": [{"code": "ABC-001", "links": ["magnet:?xt=fixture"]}], "reported": [{"link": "magnet:?xt=fixture", "count": 2}]}
        with patch("community.fetch_pool", return_value=data):
            self.pool._run()
        self.assertTrue(self.pool.status()["available"])
        self.assertEqual(self.pool.status()["works"], 1)
        self.assertEqual(self.pool.reports["magnet:?xt=fixture"], 2)
        with patch("community.fetch_pool", side_effect=PoolError("offline")):
            self.pool._run()
        self.assertEqual(self.pool.status()["message"], "offline")
        reloaded = CommunityPool(self.root, code_key, strict_code_key)
        self.assertEqual(reloaded.items, self.pool.items)
        self.assertEqual(reloaded.reports, self.pool.reports)
        self.assertEqual(len(list(self.pool.directory.glob("*.json"))), 1)

    def test_empty_remote_pool_does_not_erase_a_previous_snapshot(self):
        self.pool.items = {"ABC-001": ["magnet:?xt=fixture"]}
        empty = {"ok": True, "count": 0, "sync_cursor": 2, "items": []}
        with patch("community.fetch_pool", return_value=empty):
            self.pool._run()
        self.assertEqual(self.pool.status()["works"], 1)
        self.assertIn("异常减少", self.pool.status()["message"])

    def test_index_mapping_and_snapshot_refresh(self):
        with sqlite3.connect(":memory:") as conn:
            conn.execute("CREATE TABLE work_codes (work_id INTEGER, code_token TEXT)")
            conn.executemany("INSERT INTO work_codes VALUES (?, ?)", [(1, "abc-001"), (2, "abc-002"), (3, "200abc-001")])
            self.pool.items = {"ABC-001": ["magnet:?xt=fixture"]}
            self.assertEqual(self.pool.work_ids(conn, "one"), frozenset({1, 3}))
            self.assertEqual(self.pool.entries_for_work(conn, "one", 1), [{"code": "ABC-001", "links": ["magnet:?xt=fixture"], "reported": {}}])
            self.assertEqual(self.pool.entries_for_work(conn, "one", 3), [])
            self.pool.items = {"ABC-002": ["magnet:?xt=fixture"]}
            self.pool.cached = None
            self.assertEqual(self.pool.work_ids(conn, "one"), frozenset({2}))
            self.assertEqual(self.pool.work_ids(conn, "two"), frozenset({2}))
            conn.execute("INSERT INTO work_codes VALUES (4, 'abc001')")
            self.pool.items = {"ABC-001": ["magnet:?xt=fixture"]}
            self.pool.cached = None
            self.assertEqual(self.pool.work_ids(conn, "three"), frozenset({1, 3, 4}))
            self.assertEqual(self.pool.entries_for_work(conn, "three", 1), [])

    def test_incomplete_file_is_not_loaded(self):
        self.pool.directory.mkdir(parents=True)
        (self.pool.directory / "future.pending").write_text(json.dumps({"version": 1, "items": {}}))
        self.assertFalse(CommunityPool(self.root, code_key, strict_code_key).status()["available"])


if __name__ == "__main__":
    unittest.main()
