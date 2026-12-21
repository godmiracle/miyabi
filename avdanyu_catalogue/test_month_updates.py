import json
import sqlite3
import tempfile
import unittest
from collections import namedtuple
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from month_crawler import CrawlError, detect_latest_month, download_month, parse_page, validate_month
from month_updates import MonthUpdates, UpdateError, append_month, backup_database, validate_snapshot
from server import Catalogue, code_key, primary_work_id


HTML = """<html><div id="list"><article class="entry-card" id="post-123">
<h2>Sample title</h2><a class="report-list-link" href="https://avdanyuwiki.com/2025/02/03/post/">link</a>
<img src="https://example.org/cover.jpg"><div>品番：ABC-002<br>
出演者：<a href="/actor/a">Actress A</a><br>メーカー：<a href="/maker/a">Maker A</a><br>
ジャンル：<a href="/genre/a">Drama</a><br>商品発売日：2025/02/03</div></article></div>
<span class="page-numbers">1</span><a class="page-numbers">2</a></html>"""


class MonthCrawlerTest(unittest.TestCase):
    def test_parser_extracts_original_fields_and_pages(self):
        works, pages = parse_page(HTML)
        self.assertEqual(pages, 2)
        self.assertEqual(works[0]["title"], "Sample title")
        self.assertEqual(works[0]["code"], "ABC-002")
        self.assertEqual(works[0]["date"], "2025/02/03")
        self.assertEqual(works[0]["actresses"]["links"][0]["name"], "Actress A")
        self.assertEqual(works[0]["maker"]["text"], "Maker A")
        self.assertEqual(works[0]["genres"][0]["name"], "Drama")

    def test_challenge_or_invalid_page_stops_before_merge(self):
        for page in ("<title>Just a moment...</title>", "<div>no articles</div>"):
            with self.assertRaises(CrawlError):
                parse_page(page)
        with patch("month_crawler.fetch_page", side_effect=[HTML, CrawlError("page failed")]), patch("month_crawler.time.sleep"):
            with self.assertRaises(CrawlError):
                download_month("2025-02")
        with patch("month_crawler.fetch_page", return_value=HTML), patch("month_crawler.time.sleep"):
            with self.assertRaises(CrawlError):
                download_month("2025-02")
        with self.assertRaises(CrawlError):
            parse_page(HTML.replace("品番：ABC-002", "番号：unknown"))

    def test_missing_image_uses_original_cover_fallbacks(self):
        without_image = HTML.replace('<img src="https://example.org/cover.jpg">', '')
        widget = without_image.replace('<div>品番', '<script id="mgs_Widget_affiliate" src="https://example.org/?p=ABP-123"></script><div>品番')
        self.assertIn('image.mgstage.com', parse_page(widget)[0][0]['cover'])
        aff = without_image.replace('<div>品番', '<a href="https://al.dmm.co.jp/?lurl=cid%3Dabc123">ad</a><div>品番')
        self.assertIn('/abc00123/abc00123pl.jpg', parse_page(aff)[0][0]['cover'])
        numbered = without_image.replace('品番：ABC-002', '品番：abc123')
        self.assertIn('/abc00123/abc00123pl.jpg', parse_page(numbered)[0][0]['cover'])

    def test_mixed_linked_and_plain_genres_are_retained(self):
        page = HTML.replace('>Drama</a><br>', '>Drama</a> Extra<br>')
        genres = parse_page(page)[0][0]['genres']
        self.assertEqual(genres[0]['name'], 'Drama')
        self.assertIn('Extra', genres)

    def test_month_validation(self):
        self.assertEqual(validate_month("2025-02"), "2025-02")
        for value in ("2025-13", "2025/02", "9999-01", "../../etc", None):
            with self.assertRaises(CrawlError):
                validate_month(value)

    def test_latest_month_is_detected_from_source_dates(self):
        with patch("month_crawler.fetch_page", return_value=HTML):
            self.assertEqual(detect_latest_month(), "2025-02")
        without_date = HTML.replace("https://avdanyuwiki.com/2025/02/03/post/", "https://avdanyuwiki.com/post/")
        with patch("month_crawler.fetch_page", return_value=without_date):
            with self.assertRaises(CrawlError):
                detect_latest_month()


class MonthUpdateTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="atlas-month-"))
        self.old = {"title": "Old title", "code": "ABC-001", "url": "https://example.org/old", "date": "2025/02/01"}
        self.new = {"title": "New title", "code": "ABC-002", "url": "https://example.org/new", "date": "2025/02/02", "maker": {"text": "Studio"}}
        with sqlite3.connect(self.root / "avdanyu.db") as c:
            c.executescript("CREATE TABLE months(month TEXT PRIMARY KEY,data TEXT); CREATE TABLE month_stats(month TEXT PRIMARY KEY,work_count INTEGER); CREATE TABLE meta(k TEXT PRIMARY KEY,v TEXT);")
            c.execute("INSERT INTO months VALUES (?,?)", ("2025-02", json.dumps({"meta": {"count": 1}, "works": [self.old]})))
            c.execute("INSERT INTO month_stats VALUES ('2025-02',1)")
            c.execute("INSERT INTO meta VALUES ('count','1')")
        with sqlite3.connect(self.root / "avdanyu-index.db") as c:
            c.executescript("""
                CREATE TABLE works(id INTEGER PRIMARY KEY,month TEXT,ord INTEGER,work_key TEXT,title TEXT,title_norm TEXT,date TEXT,delivery_date TEXT,release_date TEXT,code_norm TEXT,search_text TEXT,cast_mask INTEGER,UNIQUE(month,ord));
                CREATE TABLE work_codes(work_id INTEGER,code_token TEXT,code_key TEXT,PRIMARY KEY(work_id,code_token));
                CREATE TABLE work_people(work_id INTEGER,role TEXT,name TEXT,name_norm TEXT);
                CREATE TABLE work_entities(work_id INTEGER,type TEXT,name TEXT,name_norm TEXT);
                CREATE TABLE ltx_map(code TEXT,work_id INTEGER,source TEXT,matched_by TEXT,PRIMARY KEY(code,work_id,source));
                CREATE TABLE month_stats(month TEXT PRIMARY KEY,work_count INTEGER,c_1v1 INTEGER,c_1vn INTEGER,c_nv1 INTEGER,c_nvn INTEGER,c_female INTEGER,c_pov INTEGER);
                CREATE TABLE meta(k TEXT PRIMARY KEY,v TEXT);
            """)
            c.execute("INSERT INTO works VALUES (1,'2025-02',0,'code:abc-001|Old title','Old title','old title','2025/02/01','','','abc-001','old title abc-001',0)")
            c.execute("INSERT INTO work_codes VALUES (1,'abc-001','abc1')")
            c.execute("INSERT INTO ltx_map VALUES ('abc1',1,'official','exact')")
            c.execute("INSERT INTO month_stats VALUES ('2025-02',1,0,0,0,0,0,0)")
            c.executemany("INSERT INTO meta VALUES (?,?)", [("built_at", "fixture"), ("ltx_map_stamp", "1:fixture:v3")])

    def test_append_is_idempotent_and_preserves_existing_record(self):
        s, i = self.root / "avdanyu.db", self.root / "avdanyu-index.db"
        self.assertEqual(append_month(s, i, "2025-02", [self.old, self.new, self.new], code_key), 1)
        self.assertEqual(append_month(s, i, "2025-02", [self.old, self.new], code_key), 0)
        validate_snapshot(s, i, "2025-02")
        with sqlite3.connect(s) as c:
            works = json.loads(c.execute("SELECT data FROM months WHERE month='2025-02'").fetchone()[0])["works"]
            self.assertEqual(works, [self.old, self.new])
        with sqlite3.connect(i) as c:
            self.assertEqual(c.execute("SELECT id,ord FROM works ORDER BY id").fetchall(), [(1, 0), (2, 1)])
            self.assertEqual(c.execute("SELECT name FROM work_entities WHERE type='maker'").fetchone()[0], "Studio")

    def test_new_work_does_not_inherit_a_fuzzy_official_ltx_mapping(self):
        s, i = self.root / "avdanyu.db", self.root / "avdanyu-index.db"
        prefixed = {"title": "Different work", "code": "200ABC-001", "url": "https://example.org/other"}
        self.assertEqual(append_month(s, i, "2025-02", [prefixed], code_key), 1)
        with sqlite3.connect(i) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM ltx_map WHERE work_id=2").fetchone()[0], 0)

    def test_verified_snapshot_switch_and_restart_keep_original(self):
        updates = MonthUpdates(self.root, Catalogue, code_key, primary_work_id)
        old_catalogue = updates.current()
        old_id = old_catalogue.get_work(1)["id"]
        usage = namedtuple("Usage", "total used free")(10**12, 0, 10**12)
        with patch("month_updates.download_month", return_value=[self.old, self.new]), patch("month_updates.shutil.disk_usage", return_value=usage):
            updates._run("2025-02")
        self.assertEqual(updates.status()["added"], 1, updates.status())
        self.assertEqual(updates.current().list_works()["total"], 2)
        self.assertEqual(updates.current().get_work(1)["id"], old_id)
        self.assertIs(updates.current().trailers, old_catalogue.trailers)
        self.assertEqual(old_catalogue.list_works()["total"], 1)
        self.assertEqual(MonthUpdates(self.root, Catalogue, code_key, primary_work_id).current().list_works()["total"], 2)
        self.assertTrue((self.root / "avdanyu.db").exists())

    def test_latest_job_detects_month_before_download(self):
        updates = MonthUpdates(self.root, Catalogue, code_key, primary_work_id)
        with patch("month_updates.detect_latest_month", return_value="2025-02"), patch("month_updates.download_month", return_value=[self.old]) as download:
            updates._run("latest")
        self.assertEqual(download.call_args.args[0], "2025-02")
        self.assertEqual(updates.status()["month"], "2025-02")

    def test_fetch_failure_does_not_create_or_switch_snapshot(self):
        updates = MonthUpdates(self.root, Catalogue, code_key, primary_work_id)
        with patch("month_updates.download_month", side_effect=CrawlError("HTTP 403")):
            updates._run("2025-02")
        self.assertEqual(updates.status()["message"], "HTTP 403")
        self.assertFalse(updates.pointer.exists())
        self.assertEqual(updates.current().list_works()["total"], 1)

    def test_no_new_work_does_not_copy_large_databases(self):
        updates = MonthUpdates(self.root, Catalogue, code_key, primary_work_id)
        with patch("month_updates.download_month", return_value=[self.old]), patch("month_updates.backup_database") as backup:
            updates._run("2025-02")
        backup.assert_not_called()
        self.assertFalse(updates.pointer.exists())
        self.assertIn("没有发现新作品", updates.status()["message"])

    def test_failed_validation_never_switches_current(self):
        updates = MonthUpdates(self.root, Catalogue, code_key, primary_work_id)
        usage = namedtuple("Usage", "total used free")(10**12, 0, 10**12)
        with patch("month_updates.download_month", return_value=[self.new]), patch("month_updates.shutil.disk_usage", return_value=usage), patch("month_updates.validate_snapshot", side_effect=UpdateError("bad index")):
            updates._run("2025-02")
        self.assertEqual(updates.status()["message"], "bad index")
        self.assertFalse(updates.pointer.exists())
        self.assertEqual(updates.current().list_works()["total"], 1)

    def test_external_change_during_validation_prevents_switch(self):
        updates = MonthUpdates(self.root, Catalogue, code_key, primary_work_id)
        usage = namedtuple("Usage", "total used free")(10**12, 0, 10**12)
        def change_original(*_):
            with sqlite3.connect(self.root / "avdanyu.db") as c:
                c.execute("INSERT INTO meta VALUES ('external-change','1')")
        with patch("month_updates.download_month", return_value=[self.new]), patch("month_updates.shutil.disk_usage", return_value=usage), patch("month_updates.validate_snapshot", side_effect=change_original):
            updates._run("2025-02")
        self.assertIn("发生变化", updates.status()["message"])
        self.assertFalse(updates.pointer.exists())

    def test_external_pointer_change_before_job_prevents_switch(self):
        updates = MonthUpdates(self.root, Catalogue, code_key, primary_work_id)
        version = "20250101T000000.000000Z-abcdef"
        folder = updates.versions / version
        folder.mkdir(parents=True)
        for name in ("avdanyu.db", "avdanyu-index.db"):
            backup_database(self.root / name, folder / name)
        updates.pointer.write_text(json.dumps({"version": version}))
        before = updates.pointer.read_bytes()
        with patch("month_updates.download_month", return_value=[self.new]):
            updates._run("2025-02")
        self.assertIn("其他服务切换", updates.status()["message"])
        self.assertEqual(updates.pointer.read_bytes(), before)

    def test_bad_pointer_refuses_silent_rollback(self):
        pointer = self.root / ".av-atlas" / "active.json"
        pointer.parent.mkdir()
        pointer.write_text('{"version":"../../invalid"}')
        with self.assertRaises(UpdateError):
            MonthUpdates(self.root, Catalogue, code_key, primary_work_id)

    def test_same_public_identity_different_title_and_month_does_not_break_old_link(self):
        updates = MonthUpdates(self.root, Catalogue, code_key, primary_work_id)
        old_id = updates.current().get_work(1)["id"]
        renamed = dict(self.old, title="Changed title")
        usage = namedtuple("Usage", "total used free")(10**12, 0, 10**12)
        with patch("month_updates.download_month", return_value=[renamed, self.new]), patch("month_updates.shutil.disk_usage", return_value=usage):
            updates._run("2025-03")
        self.assertEqual(updates.status()["added"], 1, updates.status())
        self.assertEqual(updates.current().get_work(old_id)["id"], old_id)
        self.assertEqual(updates.current().list_works()["total"], 2)


if __name__ == "__main__":
    unittest.main()
