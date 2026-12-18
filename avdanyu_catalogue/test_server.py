import json
import os
import shutil
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from server import Catalogue, CatalogueError, cover_url, display_code, make_handler
from export_snapshot import export_snapshot


class CatalogueTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data_dir = Path(tempfile.mkdtemp(prefix="miyabi-catalogue-test-"))
        works = [
            {"title": "Original one", "makerCode": "ABC-001", "cover": "https://example.org/1.jpg",
             "releaseDate": "2025-02-01", "actresses": {"text": "Example actor"}, "genres": ["Drama"]},
            {"title": "Original two", "code": "118abc00002", "cover": "javascript:alert(1)",
             "releaseDate": "2024-01-01", "genres": [{"name": "Action"}]},
        ]
        with sqlite3.connect(cls.data_dir / "avdanyu.db") as conn:
            conn.execute("CREATE TABLE months (month TEXT PRIMARY KEY, data TEXT NOT NULL)")
            conn.execute("INSERT INTO months VALUES (?, ?)", ("2025-02", json.dumps({"works": works})))
        with sqlite3.connect(cls.data_dir / "avdanyu-index.db") as conn:
            conn.execute("CREATE TABLE works (id INTEGER PRIMARY KEY, month TEXT, ord INTEGER, title TEXT, date TEXT, delivery_date TEXT, search_text TEXT)")
            conn.execute("CREATE TABLE work_codes (work_id INTEGER, code_token TEXT, code_key TEXT)")
            conn.executemany("INSERT INTO works VALUES (?, ?, ?, ?, ?, ?, ?)", [
                (1, "2025-02", 0, "Original one", "2025-02-01", "", "abc-001 original one example actor"),
                (2, "2025-02", 1, "Original two", "2024-01-01", "", "abc-002 original two"),
            ])
            conn.executemany("INSERT INTO work_codes VALUES (?, ?, ?)", [(1, "abc-001", "abc1"), (2, "abc-002", "abc2")])
        (cls.data_dir / "translations.json").write_text(json.dumps({"Original one": "测试中文标题"}), encoding="utf-8")
        cls.catalogue = Catalogue(cls.data_dir)

    def test_page_and_detail(self):
        page = self.catalogue.list_works(page=1, page_size=1)
        self.assertEqual((page["total"], len(page["items"])), (2, 1))
        self.assertEqual(page["items"][0]["title"], "测试中文标题")
        self.assertEqual(page["items"][0]["actresses"], "Example actor")
        self.assertEqual(self.catalogue.list_works(page=2, page_size=1)["items"][0]["id"], "2")
        self.assertEqual(self.catalogue.get_work(2)["code"], "ABC-002")
        self.assertEqual(self.catalogue.get_work(2)["genres"], ["Action"])
        self.assertIsNone(self.catalogue.get_work(999))

    def test_display_code_formats(self):
        self.assertEqual(display_code({"code": "fc2ppv12345"}), "FC2-PPV-12345")
        self.assertEqual(display_code({"code": "h_086fuga00041"}), "FUGA-041")
        self.assertEqual(display_code({"code": "20ABC-123"}), "ABC-123")
        self.assertEqual(display_code({"widgetCode": "abc00003"}), "ABC-003")

    def test_search_code_actor_and_translation(self):
        for query in ("abc-001", "ABC001", "abc00001", "Example actor", "中文标题"):
            self.assertEqual(self.catalogue.list_works(query=query)["total"], 1)
        self.assertEqual(self.catalogue.list_works(query="%")['total'], 0)
        self.assertEqual(self.catalogue.list_works(query="_ ")["total"], 0)

    def test_year_and_invalid_input(self):
        self.assertEqual(self.catalogue.list_works(year="2025")["total"], 2)
        self.assertEqual(self.catalogue.list_works(year="2023")["total"], 0)
        for params in ({"page": 0}, {"page_size": 101}, {"year": "2025 OR 1=1"}):
            with self.assertRaises(ValueError):
                self.catalogue.list_works(**params)

    def test_bad_cover_is_dropped(self):
        self.assertEqual(self.catalogue.get_work(2)["cover"], "")
        self.assertEqual(cover_url("https://user:pass@example.org/a.jpg"), "")

    def test_missing_database(self):
        with self.assertRaises(CatalogueError):
            Catalogue(self.data_dir / "missing")

    def test_snapshot_is_readable_and_never_overwrites(self):
        parent = Path(tempfile.mkdtemp(prefix="miyabi-snapshot-test-"))
        destination = parent / "snapshot"
        export_snapshot(self.data_dir, destination)
        self.assertEqual(Catalogue(destination).list_works()["total"], 2)
        for name in ("avdanyu.db", "avdanyu-index.db"):
            with sqlite3.connect(destination / name) as conn:
                self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "delete")
        for file in destination.iterdir():
            os.chmod(file, 0o444)
        os.chmod(destination, 0o555)
        self.assertEqual(Catalogue(destination).list_works()["total"], 2)
        with self.assertRaises(FileExistsError):
            export_snapshot(self.data_dir, destination)
        with self.assertRaises(ValueError):
            export_snapshot(self.data_dir, self.data_dir / "inside")

    def test_snapshot_includes_committed_wal_data(self):
        parent = Path(tempfile.mkdtemp(prefix="miyabi-wal-test-"))
        source = parent / "source"
        source.mkdir()
        for name in ("avdanyu.db", "avdanyu-index.db"):
            shutil.copyfile(self.data_dir / name, source / name)
        conn = sqlite3.connect(source / "avdanyu.db")
        try:
            self.assertEqual(conn.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
            payload = json.dumps({"works": [{"title": "From WAL"}]})
            conn.execute("UPDATE months SET data = ? WHERE month = ?", (payload, "2025-02"))
            conn.commit()
            destination = parent / "snapshot"
            export_snapshot(source, destination)
            self.assertEqual(Catalogue(destination).get_work(1)["title"], "From WAL")
            with sqlite3.connect(destination / "avdanyu.db") as snapshot:
                self.assertEqual(snapshot.execute("PRAGMA journal_mode").fetchone()[0], "delete")
        finally:
            conn.close()

    def test_http_endpoints(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.catalogue))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            with urllib.request.urlopen(base + "/api/avdanyu/works?page=2&page_size=1") as response:
                self.assertEqual(json.load(response)["items"][0]["id"], "2")
            with urllib.request.urlopen(base + "/api/avdanyu/works/1") as response:
                self.assertEqual(json.load(response)["item"]["id"], "1")
            for path, status in (("/api/avdanyu/works/999", 404), ("/api/avdanyu/works/99999999999999999999", 404), ("/api/avdanyu/works?page=0", 400), ("/other", 404)):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(base + path)
                self.assertEqual(error.exception.code, status)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
