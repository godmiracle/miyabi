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
from unittest.mock import Mock, patch

from server import AmbiguousWork, Catalogue, CatalogueError, LtxIndexUnavailable, PersonNotFound, cover_url, display_code, ltx_index_ready, make_handler, month_works, strict_code_key, work_identity
from export_snapshot import export_snapshot


class CatalogueTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data_dir = Path(tempfile.mkdtemp(prefix="miyabi-catalogue-test-"))
        works = [
            {"title": "Original one", "makerCode": "ABC-001\nAdditional description", "cover": "https://example.org/1.jpg",
             "url": "https://example.org/posts/one", "releaseDate": "2025-02-01",
             "actresses": {"text": "Example actor"}, "maleActors": {"text": "Another actor"},
             "series": {"text": "Series One / Series Two"}, "genres": ["Drama"]},
            {"title": "Original two", "code": "118abc00002", "cover": "javascript:alert(1)",
             "url": "https://example.org/posts/two", "releaseDate": "2024-01-01", "genres": [{"name": "Action"}]},
        ]
        with sqlite3.connect(cls.data_dir / "avdanyu.db") as conn:
            conn.execute("CREATE TABLE months (month TEXT PRIMARY KEY, data TEXT NOT NULL)")
            conn.execute("INSERT INTO months VALUES (?, ?)", ("2025-02", json.dumps({"works": works})))
        with sqlite3.connect(cls.data_dir / "avdanyu-index.db") as conn:
            conn.execute("CREATE TABLE works (id INTEGER PRIMARY KEY, month TEXT, ord INTEGER, work_key TEXT, title TEXT, date TEXT, delivery_date TEXT, search_text TEXT, cast_mask INTEGER)")
            conn.execute("CREATE TABLE work_codes (work_id INTEGER, code_token TEXT, code_key TEXT)")
            conn.execute("CREATE TABLE work_people (work_id INTEGER, role TEXT, name TEXT, name_norm TEXT)")
            conn.execute("CREATE TABLE work_entities (work_id INTEGER, type TEXT, name TEXT, name_norm TEXT)")
            conn.execute("CREATE TABLE ltx_map (code TEXT, work_id INTEGER, source TEXT, matched_by TEXT)")
            conn.execute("CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT)")
            conn.executemany("INSERT INTO meta VALUES (?, ?)", [
                ("built_at", "2026-01-01T12:00:00"),
                ("ltx_map_stamp", "1:2:2026-01-01T12:00:00:v3"),
            ])
            conn.executemany("INSERT INTO works VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
                (1, "2025-02", 0, "code:abc001|Original one", "Original one", "2025-02-01", "", "abc-001 original one example actor", 1),
                (2, "2025-02", 1, "code:abc002|Original two", "Original two", "2024-01-01", "", "abc-002 original two", 2),
            ])
            conn.executemany("INSERT INTO work_codes VALUES (?, ?, ?)", [(1, "abc-001", "abc1"), (2, "abc-002", "abc2")])
            conn.executemany("INSERT INTO ltx_map VALUES (?, ?, ?, ?)", [
                ("abc-001", 1, "official", "code"),
                ("abc-001", 1, "community", "code"),
                ("abc-002", 2, "community", "code"),
            ])
            conn.executemany("INSERT INTO work_people VALUES (?, ?, ?, ?)", [
                (1, "actress", "Example actor", "example actor"),
                (1, "actress", "Example actor", "example actor"),
                (1, "actor", "Another actor", "another actor"),
                (2, "actor", "Example actor", "example actor"),
            ])
            conn.executemany("INSERT INTO work_entities VALUES (?, ?, ?, ?)", [
                (1, "director", "Director One", "director one"),
                (1, "maker", "Studio One", "studio one"),
                (1, "label", "Label One", "label one"),
                (1, "series", "Series One", "series one"),
                (1, "series", "Series Two", "series two"),
                (1, "genre", "Drama", "drama"),
                (2, "maker", "Studio Two", "studio two"),
                (2, "genre", "Action", "action"),
            ])
        (cls.data_dir / "translations.json").write_text(json.dumps({"Original one": "测试中文标题"}), encoding="utf-8")
        cls.catalogue = Catalogue(cls.data_dir)

    def test_page_and_detail(self):
        page = self.catalogue.list_works(page=1, page_size=1)
        self.assertEqual((page["total"], len(page["items"])), (2, 1))
        self.assertEqual(page["items"][0]["title"], "测试中文标题")
        self.assertEqual(page["items"][0]["actresses"], "Example actor")
        self.assertEqual(self.catalogue.list_works(page=2, page_size=1)["items"][0]["id"], self.catalogue.get_work(2)["id"])
        self.assertEqual(self.catalogue.get_work(2)["code"], "ABC-002")
        self.assertEqual(self.catalogue.get_work(2)["genres"], ["Action"])
        self.assertIsNone(self.catalogue.get_work(999))

    def test_local_filter_applies_before_pagination_and_counts_works(self):
        codes = ("ABC-1", "ABC-001", "MISSING-999")
        page = self.catalogue.list_works(page=1, page_size=1, local_codes=codes)
        self.assertEqual(page["total"], 2)
        self.assertEqual(page["local_summary"], {"matched": 1, "unmatched": 1, "ambiguous": 0})
        self.assertTrue(page["items"][0]["local"])
        filtered = self.catalogue.list_works(page=1, page_size=1, local_codes=codes, only_local=True)
        self.assertEqual((filtered["total"], filtered["catalogue_total"]), (1, 2))
        self.assertEqual(filtered["items"][0]["code"], "ABC-001")
        self.assertEqual(self.catalogue.list_works(page=2, page_size=1, local_codes=codes, only_local=True)["items"], [])
        self.assertEqual(self.catalogue.list_works(query="not found", local_codes=codes, only_local=True)["total"], 0)

    def test_ltx_filter_combines_sources_and_local_before_pagination(self):
        page = self.catalogue.list_works(only_ltx=True, page_size=1)
        self.assertEqual((page["total"], len(page["items"])), (2, 1))
        self.assertTrue(page["items"][0]["ltx"])
        local = self.catalogue.list_works(only_ltx=True, only_local=True, local_codes=("ABC-001",), page_size=1)
        self.assertEqual(local["total"], 1)
        self.assertEqual(local["items"][0]["code"], "ABC-001")
        self.assertTrue(local["items"][0]["ltx"])
        self.assertEqual(self.catalogue.list_works(only_ltx=True, query="not found")["total"], 0)

    def test_fresh_community_pool_replaces_old_community_mapping(self):
        pool = self.catalogue.community
        try:
            pool.items = {}
            pool.cached = None
            official_only = self.catalogue.list_works(only_ltx=True)
            self.assertEqual(official_only["total"], 1)
            self.assertEqual(official_only["items"][0]["code"], "ABC-001")
            pool.items = {"ABC-002": ["magnet:?xt=fixture"]}
            pool.cached = None
            combined = self.catalogue.list_works(only_ltx=True, only_local=True, local_codes=("ABC-002",))
            self.assertEqual(combined["total"], 1)
            self.assertEqual(combined["items"][0]["code"], "ABC-002")
            self.assertTrue(combined["items"][0]["ltx"])
        finally:
            pool.items = None
            pool.cached = None

    def test_missing_ltx_index_is_reported_without_breaking_the_catalogue(self):
        parent = Path(tempfile.mkdtemp(prefix="miyabi-no-ltx-test-"))
        for name in ("avdanyu.db", "avdanyu-index.db"):
            shutil.copyfile(self.data_dir / name, parent / name)
        with sqlite3.connect(parent / "avdanyu-index.db") as conn:
            conn.execute("ALTER TABLE ltx_map RENAME TO unused_ltx_map")
        catalogue = Catalogue(parent)
        self.assertFalse(catalogue.list_works()["ltx_available"])
        with self.assertRaises(LtxIndexUnavailable):
            catalogue.list_works(only_ltx=True)

    def test_stale_ltx_map_never_marks_the_wrong_work(self):
        parent = Path(tempfile.mkdtemp(prefix="miyabi-stale-ltx-test-"))
        for name in ("avdanyu.db", "avdanyu-index.db"):
            shutil.copyfile(self.data_dir / name, parent / name)
        with sqlite3.connect(parent / "avdanyu-index.db") as conn:
            conn.execute("UPDATE meta SET v = ? WHERE k = 'built_at'", ("2026-01-02T00:00:00",))
        catalogue = Catalogue(parent)
        page = catalogue.list_works()
        self.assertFalse(page["ltx_available"])
        self.assertFalse(any(item["ltx"] for item in page["items"]))
        with self.assertRaises(LtxIndexUnavailable):
            catalogue.list_works(only_ltx=True)

    def test_null_ltx_stamp_is_treated_as_unavailable(self):
        with sqlite3.connect(":memory:") as conn:
            conn.execute("CREATE TABLE ltx_map (work_id INTEGER)")
            conn.execute("CREATE TABLE meta (k TEXT, v)")
            conn.executemany("INSERT INTO meta VALUES (?, ?)", [("built_at", "2026-01-01"), ("ltx_map_stamp", None)])
            self.assertFalse(ltx_index_ready(conn))
            conn.execute("UPDATE meta SET v = 42 WHERE k = 'ltx_map_stamp'")
            self.assertFalse(ltx_index_ready(conn))

    def test_local_work_files_use_same_unambiguous_match_as_filter(self):
        codes = ("ABC-001", "ABC-001-LTX-C", "ABC-002-C", "MISSING-999")
        one, two = self.catalogue.get_work(1), self.catalogue.get_work(2)
        self.assertCountEqual(self.catalogue.local_work_files(one["id"], codes)["codes"], ["ABC-001", "ABC-001-LTX-C"])
        self.assertEqual(self.catalogue.local_work_files(two["id"], codes)["codes"], ["ABC-002-C"])
        self.assertEqual(self.catalogue.local_work_files(1, ())["codes"], [])
        self.assertIsNone(self.catalogue.local_work_files("w1_" + "0" * 64, codes))
        self.assertIsNone(self.catalogue.local_work_files(999, codes))

    def test_ambiguous_local_code_does_not_mark_multiple_works(self):
        parent = Path(tempfile.mkdtemp(prefix="miyabi-local-ambiguous-test-"))
        for name in ("avdanyu.db", "avdanyu-index.db"):
            shutil.copyfile(self.data_dir / name, parent / name)
        with sqlite3.connect(parent / "avdanyu-index.db") as conn:
            conn.execute("UPDATE work_codes SET code_token = ?, code_key = ? WHERE work_id = 2", ("abc-001", "abc1"))
        catalogue = Catalogue(parent)
        page = catalogue.list_works(local_codes=("ABC-001",), only_local=True)
        self.assertEqual(page["total"], 0)
        self.assertEqual(page["local_summary"], {"matched": 0, "unmatched": 0, "ambiguous": 1})
        self.assertEqual(catalogue.local_report(("ABC-001",))["ambiguous"], ["ABC-001"])
        self.assertEqual(catalogue.local_work_files(1, ("ABC-001",))["codes"], [])
        self.assertEqual(catalogue.local_work_files(2, ("ABC-001",))["codes"], [])

    def test_local_code_matching_keeps_distinct_prefixes_and_suffixes(self):
        self.assertEqual(strict_code_key("ＡＢＣ－００１"), strict_code_key("abc1"))
        self.assertNotEqual(strict_code_key("259ABC-001"), strict_code_key("ABC-001"))
        self.assertNotEqual(strict_code_key("ABC-001A"), strict_code_key("ABC-001"))
        self.assertEqual(strict_code_key("FC2-PPV-123"), strict_code_key("FC2-123"))
        self.assertNotEqual(strict_code_key("060326-001"), strict_code_key("060326-01"))
        self.assertEqual(strict_code_key("ABC-001-LTX-C"), strict_code_key("abc-1-ltx-c"))
        self.assertEqual(strict_code_key("ABC-001-C"), strict_code_key("abc-1-c"))
        self.assertEqual(strict_code_key("ABC-001LTX"), strict_code_key("abc-1ltx"))
        self.assertEqual(strict_code_key("ABC-001CH"), strict_code_key("abc-1ch"))
        self.assertNotEqual(strict_code_key("ABC-001-LTX"), strict_code_key("ABC-001"))
        self.assertNotEqual(strict_code_key("ABC-001C"), strict_code_key("ABC-001"))
        self.assertNotEqual(strict_code_key("ABC-001C"), strict_code_key("ABC-001-C"))

    def test_local_release_markers_fall_back_to_base_code(self):
        for code in (
            "ABC-001-C", "ABC-001-LTX", "abc-001-ltx-c", "ABC-001-C-LTX",
            "ABC_001_LTX_C", "ABC-001C", "ABC-001CH", "ABC-001LTX",
            "ABC-001-LTX-CHS", "ABC-001-CHT",
            "ABC-001-CD1-LTX-C", "ABC-001-DISC2-C", "ABC-001-PART3-LTX",
            "ABC-001-HD1080-LTX-C", "ABC-001-UHD-C",
        ):
            with self.subTest(code=code):
                page = self.catalogue.list_works(local_codes=(code,), only_local=True)
                self.assertEqual(page["total"], 1)
                self.assertEqual(page["items"][0]["code"], "ABC-001")
                self.assertEqual(self.catalogue.local_report((code,))["unmatched"], [])

    def test_local_release_marker_fallback_keeps_unknown_suffixes_and_prefixes(self):
        codes = ("ABC-001A", "ABC-001-A", "ABC-001-UNKNOWN", "259ABC-001-LTX", "MISSING-999-LTX-C")
        page = self.catalogue.list_works(local_codes=codes, only_local=True)
        self.assertEqual(page["total"], 0)
        self.assertCountEqual(self.catalogue.local_report(codes)["unmatched"], codes)

    def test_local_release_marker_prefers_most_specific_matching_code(self):
        for code, indexed in (
            ("ABC-001-LTX-C", "abc-001-ltx-c"),
            ("ABC-001-LTX-C", "abc-001-ltx"),
            ("ABC-001-LTX-C", "abc-1-ltx-c"),
            ("ABC-001-LTX-C", "abc-1-ltx"),
            ("ABC-001-C", "abc-1-c"),
            ("ABC-001-CD1-LTX-C", "abc-1-cd1-ltx"),
            ("ABC-001C", "abc-001c"),
            ("ABC-001C", "abc-1c"),
            ("ABC-001LTX", "abc-1ltx"),
            ("ABC-001CH", "abc-1ch"),
            ("ABC-001LTX-C", "abc-1ltx"),
        ):
            with self.subTest(code=code, indexed=indexed):
                parent = Path(tempfile.mkdtemp(prefix="miyabi-local-exact-variant-test-"))
                for name in ("avdanyu.db", "avdanyu-index.db"):
                    shutil.copyfile(self.data_dir / name, parent / name)
                with sqlite3.connect(parent / "avdanyu-index.db") as conn:
                    conn.execute("UPDATE work_codes SET code_token = ? WHERE work_id = 2", (indexed,))
                catalogue = Catalogue(parent)
                page = catalogue.list_works(local_codes=(code,), only_local=True)
                self.assertEqual(page["total"], 1)
                self.assertEqual(page["items"][0]["id"], catalogue.get_work(2)["id"])

    def test_local_release_marker_fallback_preserves_ambiguity(self):
        parent = Path(tempfile.mkdtemp(prefix="miyabi-local-variant-ambiguous-test-"))
        for name in ("avdanyu.db", "avdanyu-index.db"):
            shutil.copyfile(self.data_dir / name, parent / name)
        with sqlite3.connect(parent / "avdanyu-index.db") as conn:
            conn.execute("UPDATE work_codes SET code_token = ? WHERE work_id = 2", ("abc-001",))
        catalogue = Catalogue(parent)
        code = "ABC-001-LTX-C"
        page = catalogue.list_works(local_codes=(code,), only_local=True)
        self.assertEqual(page["total"], 0)
        self.assertEqual(catalogue.local_report((code,))["ambiguous"], [code])

    def test_local_release_marker_does_not_skip_more_specific_ambiguity(self):
        parent = Path(tempfile.mkdtemp(prefix="miyabi-local-variant-specific-ambiguous-test-"))
        for name in ("avdanyu.db", "avdanyu-index.db"):
            shutil.copyfile(self.data_dir / name, parent / name)
        with sqlite3.connect(parent / "avdanyu-index.db") as conn:
            conn.executemany("INSERT INTO work_codes VALUES (?, ?, ?)", [
                (1, "abc-001-ltx", "unused"), (2, "abc-1-ltx", "unused"),
            ])
        catalogue = Catalogue(parent)
        code = "ABC-001-LTX-C"
        self.assertEqual(catalogue.list_works(local_codes=(code,), only_local=True)["total"], 0)
        self.assertEqual(catalogue.local_report((code,))["ambiguous"], [code])

    def test_local_matches_fc2_and_padded_suffix_variants(self):
        parent = Path(tempfile.mkdtemp(prefix="miyabi-local-variants-test-"))
        for name in ("avdanyu.db", "avdanyu-index.db"):
            shutil.copyfile(self.data_dir / name, parent / name)
        with sqlite3.connect(parent / "avdanyu-index.db") as conn:
            conn.execute("UPDATE work_codes SET code_token = ?, code_key = ? WHERE work_id = 1", ("fc2-123", "fc2123"))
            conn.execute("UPDATE work_codes SET code_token = ?, code_key = ? WHERE work_id = 2", ("abc-1a", "abc1a"))
        page = Catalogue(parent).list_works(local_codes=("FC2-PPV-123", "ABC-001A"), only_local=True)
        self.assertEqual(page["total"], 2)
        self.assertEqual(page["local_summary"]["matched"], 2)

    def test_local_equivalent_spellings_on_multiple_works_are_ambiguous(self):
        parent = Path(tempfile.mkdtemp(prefix="miyabi-local-conflict-test-"))
        for name in ("avdanyu.db", "avdanyu-index.db"):
            shutil.copyfile(self.data_dir / name, parent / name)
        with sqlite3.connect(parent / "avdanyu-index.db") as conn:
            conn.execute("UPDATE work_codes SET code_token = ?, code_key = ? WHERE work_id = 1", ("fc2-ppv-123", "fc2ppv123"))
            conn.execute("UPDATE work_codes SET code_token = ?, code_key = ? WHERE work_id = 2", ("fc2-123", "fc2123"))
        page = Catalogue(parent).list_works(local_codes=("FC2-PPV-123",), only_local=True)
        self.assertEqual(page["total"], 0)
        self.assertEqual(page["local_summary"]["ambiguous"], 1)

    def test_stable_work_and_person_links(self):
        work = self.catalogue.get_work(1)
        self.assertRegex(work["id"], r"^w1_[0-9a-f]{64}$")
        self.assertEqual(self.catalogue.get_work(work["id"])["code"], "ABC-001")
        self.assertEqual(work["source_url"], "https://example.org/posts/one")
        self.assertEqual(len(work["people"]), 2)  # Duplicate indexed names are shown once.
        person = work["people"][0]
        self.assertRegex(person["id"], r"^p1_[0-9a-f]{64}$")
        self.assertEqual(person["role"], "actress")
        filtered = self.catalogue.list_works(person_id=person["id"])
        self.assertEqual(filtered["total"], 1)
        self.assertEqual(filtered["items"][0]["id"], work["id"])
        self.assertEqual(filtered["person"], person)
        self.assertEqual(self.catalogue.list_works(person_id=person["id"], query="not found")["total"], 0)
        self.assertEqual(self.catalogue.list_works(person_id=person["id"], year="2023")["total"], 0)
        # The same name with a different indexed role is not silently merged.
        other_role = self.catalogue.get_work(2)["people"][0]
        self.assertNotEqual(person["id"], other_role["id"])
        self.assertEqual(self.catalogue.list_works(person_id=other_role["id"])["items"][0]["id"], self.catalogue.get_work(2)["id"])
        with self.assertRaises(PersonNotFound):
            self.catalogue.list_works(person_id="p1_" + "0" * 64)
        with self.assertRaises(ValueError):
            self.catalogue.list_works(person_id="invalid")

    def test_ids_survive_reindex_reordering_and_title_edit(self):
        parent = Path(tempfile.mkdtemp(prefix="miyabi-identity-test-"))
        for name in ("avdanyu.db", "avdanyu-index.db", "translations.json"):
            shutil.copyfile(self.data_dir / name, parent / name)
        before = Catalogue(parent).get_work(1)
        with sqlite3.connect(parent / "avdanyu.db") as conn:
            data = json.loads(conn.execute("SELECT data FROM months").fetchone()[0])
            data["works"][0]["title"] = "Changed source title"
            data["works"].reverse()
            conn.execute("UPDATE months SET data = ?", (json.dumps(data),))
        with sqlite3.connect(parent / "avdanyu-index.db") as conn:
            conn.execute("UPDATE works SET id = id + 100, ord = 1 - ord")
            conn.execute("UPDATE works SET work_key = ? WHERE id = 101", ("code:abc001|Changed source title",))
            conn.execute("UPDATE work_people SET work_id = work_id + 100")
            conn.execute("UPDATE work_codes SET work_id = work_id + 100")
        after = Catalogue(parent).get_work(before["id"])
        self.assertEqual(after["original_title"], "Changed source title")
        self.assertEqual(after["id"], before["id"])
        self.assertEqual(after["people"][0]["id"], before["people"][0]["id"])
        self.assertEqual(Catalogue(parent).list_works(person_id=before["people"][0]["id"])["items"][0]["id"], before["id"])

    def test_duplicate_source_never_resolves_to_the_wrong_work(self):
        parent = Path(tempfile.mkdtemp(prefix="miyabi-duplicate-test-"))
        for name in ("avdanyu.db", "avdanyu-index.db"):
            shutil.copyfile(self.data_dir / name, parent / name)
        old_id = Catalogue(parent).get_work(1)["id"]
        with sqlite3.connect(parent / "avdanyu.db") as conn:
            data = json.loads(conn.execute("SELECT data FROM months").fetchone()[0])
            data["works"][1]["url"] = data["works"][0]["url"]
            conn.execute("UPDATE months SET data = ?", (json.dumps(data),))
        catalogue = Catalogue(parent)
        first, second = catalogue.get_work(1), catalogue.get_work(2)
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(first["id"], old_id)
        self.assertEqual(catalogue.get_work(first["id"])["code"], first["code"])
        self.assertEqual(catalogue.get_work(second["id"])["code"], second["code"])

        # A later snapshot has only the second work at the same source URL.
        remaining = Path(tempfile.mkdtemp(prefix="miyabi-remaining-test-"))
        shutil.copyfile(parent / "avdanyu.db", remaining / "avdanyu.db")
        with sqlite3.connect(parent / "avdanyu-index.db") as source, sqlite3.connect(remaining / "avdanyu-index.db") as index:
            for table in ("works", "work_codes", "work_people", "work_entities"):
                definition = source.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()[0]
                index.execute(definition)
                column = "id" if table == "works" else "work_id"
                rows = source.execute(f"SELECT * FROM {table} WHERE {column} = 2").fetchall()
                if rows:
                    index.executemany(f"INSERT INTO {table} VALUES ({','.join('?' for _ in rows[0])})", rows)
        later = Catalogue(remaining)
        self.assertIsNone(later.get_work(old_id))
        self.assertEqual(later.get_work(second["id"])["code"], second["code"])

    def test_identical_records_are_reported_as_ambiguous(self):
        parent = Path(tempfile.mkdtemp(prefix="miyabi-identical-test-"))
        for name in ("avdanyu.db", "avdanyu-index.db"):
            shutil.copyfile(self.data_dir / name, parent / name)
        with sqlite3.connect(parent / "avdanyu.db") as conn:
            data = json.loads(conn.execute("SELECT data FROM months").fetchone()[0])
            data["works"][1] = data["works"][0]
            conn.execute("UPDATE months SET data = ?", (json.dumps(data),))
        with sqlite3.connect(parent / "avdanyu-index.db") as conn:
            conn.execute("UPDATE works SET work_key = (SELECT work_key FROM works WHERE id = 1) WHERE id = 2")
        catalogue = Catalogue(parent)
        identifier = catalogue.get_work(1)["id"]
        self.assertEqual(catalogue.get_work(2)["id"], identifier)
        with self.assertRaises(AmbiguousWork):
            catalogue.get_work(identifier)

    def test_work_identity_fallbacks(self):
        self.assertEqual(work_identity({"url": "https://example.org/posts/a", "postId": 12, "code": "AB-001"}, "key"), "url:https://example.org/posts/a\0number:ab001")
        self.assertEqual(work_identity({"url": "https://example.org/2025/02/", "postId": 12}, "key"), "post:12\0key:key")
        self.assertEqual(work_identity({"url": "javascript:bad"}, "key"), "key:key")

    def test_identity_cache_rebuilds_when_source_changes(self):
        parent = Path(tempfile.mkdtemp(prefix="miyabi-reload-test-"))
        for name in ("avdanyu.db", "avdanyu-index.db"):
            shutil.copyfile(self.data_dir / name, parent / name)
        catalogue = Catalogue(parent)
        old_id = catalogue.get_work(1)["id"]
        with sqlite3.connect(parent / "avdanyu.db") as conn:
            data = json.loads(conn.execute("SELECT data FROM months").fetchone()[0])
            data["works"][0]["url"] = "https://example.org/posts/a-different-source"
            conn.execute("UPDATE months SET data = ?", (json.dumps(data),))
        self.assertNotEqual(catalogue.get_work(1)["id"], old_id)
        self.assertIsNone(catalogue.get_work(old_id))

    def test_display_code_formats(self):
        self.assertEqual(display_code({"code": "fc2ppv12345"}), "FC2-PPV-12345")
        self.assertEqual(display_code({"code": "h_086fuga00041"}), "FUGA-041")
        self.assertEqual(display_code({"code": "20ABC-123"}), "ABC-123")
        self.assertEqual(display_code({"widgetCode": "abc00003"}), "ABC-003")

    def test_search_code_actor_and_translation(self):
        for query in ("abc-001", "ABC001", "abc00001", "Example actor", "中文标题"):
            self.assertEqual(self.catalogue.list_works(query=query)["total"], 1)
        self.assertEqual(self.catalogue.list_works(query="=Another actor")["total"], 1)
        self.assertEqual(self.catalogue.list_works(query="=Example actor")["total"], 2)
        self.assertEqual(self.catalogue.get_work(1)["maker_code"], "ABC-001")
        self.assertEqual(self.catalogue.list_works(code="ABC-001\nAdditional description")["total"], 1)
        self.assertEqual(self.catalogue.list_works(query="%")['total'], 0)
        self.assertEqual(self.catalogue.list_works(query="_ ")["total"], 0)

    def test_viewer_filters_and_literal_search(self):
        first = self.catalogue.get_work(1)["id"]
        for params in (
            {"code": "abc00001"}, {"actress": "Example actor"}, {"actress": "=Example actor"},
            {"actress": "=Example"}, {"actor": "Another"}, {"director": "Director"},
            {"maker": "studio one"}, {"label": "label"}, {"series": "series"},
            {"genre": "drama"}, {"cast_mode": "1v1"},
            {"code": "ABC-001", "maker": "Studio", "genre": "Drama"},
        ):
            result = self.catalogue.list_works(**params)
            if params == {"actress": "=Example"}:
                self.assertEqual(result["total"], 0)
            else:
                self.assertEqual([work["id"] for work in result["items"]], [first], params)
        self.assertEqual(self.catalogue.list_works(maker="%")["total"], 0)
        self.assertEqual(self.catalogue.list_works(code="ABC")["total"], 2)
        series = [item["name"] for item in self.catalogue.get_work(1)["entities"] if item["type"] == "series"]
        self.assertEqual(series, ["Series One", "Series Two"])
        for name in series:
            self.assertEqual(self.catalogue.list_works(series="=" + name)["total"], 1)
        self.assertEqual(self.catalogue.list_works(code="abc-001", genre="Action")["total"], 0)

    def test_viewer_sort_and_page_size(self):
        asc = self.catalogue.list_works(order="asc")
        self.assertEqual(asc["items"][0]["id"], self.catalogue.get_work(2)["id"])
        random_page = self.catalogue.list_works(random_seed=123, page_size=1)
        self.assertEqual(random_page["items"], self.catalogue.list_works(random_seed=123, page_size=1)["items"])
        orders = {tuple(item["id"] for item in self.catalogue.list_works(random_seed=seed)["items"])
                  for seed in range(1, 12)}
        self.assertGreater(len(orders), 1)
        self.assertEqual(self.catalogue.list_works(page_size=200)["page_size"], 200)
        self.assertEqual(self.catalogue.list_works(genre="Action")["catalogue_total"], 2)
        for params in ({"cast_mode": "invalid"}, {"order": "drop table"}, {"random_seed": -1}, {"maker": "x" * 201}):
            with self.assertRaises(ValueError):
                self.catalogue.list_works(**params)

    def test_interleaved_months_are_hydrated_once_without_reordering(self):
        parent = Path(tempfile.mkdtemp(prefix="miyabi-month-groups-"))
        with sqlite3.connect(parent / "avdanyu.db") as source, sqlite3.connect(parent / "avdanyu-index.db") as index:
            source.execute("CREATE TABLE months (month TEXT PRIMARY KEY, data TEXT NOT NULL)")
            index.execute("CREATE TABLE works (id INTEGER PRIMARY KEY, month TEXT, ord INTEGER, work_key TEXT, title TEXT, date TEXT, delivery_date TEXT, search_text TEXT, cast_mask INTEGER)")
            index.execute("CREATE TABLE work_codes (work_id INTEGER, code_token TEXT, code_key TEXT)")
            index.execute("CREATE TABLE work_people (work_id INTEGER, role TEXT, name TEXT, name_norm TEXT)")
            index.execute("CREATE TABLE work_entities (work_id INTEGER, type TEXT, name TEXT, name_norm TEXT)")
            for month_number in range(1, 11):
                month = f"2025-{month_number:02d}"
                works = []
                for ordinal in range(2):
                    work_id = month_number + ordinal * 10
                    code = f"TST-{work_id:03d}"
                    works.append({"title": f"Work {work_id}", "code": code, "url": f"https://example.org/work/{work_id}"})
                    index.execute("INSERT INTO works VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (
                        work_id, month, ordinal, f"key-{work_id}", f"Work {work_id}",
                        f"2025-12-{32 - work_id:02d}", "", "", 0,
                    ))
                source.execute("INSERT INTO months VALUES (?, ?)", (month, json.dumps({"works": works})))
        catalogue = Catalogue(parent)
        catalogue.identity_indexes()
        month_works.cache_clear()
        result = catalogue.list_works(page_size=20)
        self.assertEqual([item["code"] for item in result["items"]], [f"TST-{number:03d}" for number in range(1, 21)])
        self.assertEqual(month_works.cache_info().misses, 10)

    def test_year_and_invalid_input(self):
        self.assertEqual(self.catalogue.list_works(year="2025")["total"], 2)
        self.assertEqual(self.catalogue.list_works(year="2023")["total"], 0)
        for params in ({"page": 0}, {"page_size": 201}, {"year": "2025 OR 1=1"}):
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
            payload = json.dumps({"works": [{"title": "From WAL"}, {"title": "Second work"}]})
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
                self.assertEqual(json.load(response)["items"][0]["id"], self.catalogue.get_work(2)["id"])
            with urllib.request.urlopen(base + "/api/avdanyu/works/1") as response:
                self.assertEqual(json.load(response)["item"]["id"], self.catalogue.get_work(1)["id"])
            stable_work = self.catalogue.get_work(1)
            with urllib.request.urlopen(base + "/api/avdanyu/works/" + stable_work["id"]) as response:
                self.assertEqual(json.load(response)["item"]["id"], stable_work["id"])
            with urllib.request.urlopen(base + "/api/avdanyu/works?person=" + stable_work["people"][0]["id"]) as response:
                self.assertEqual(json.load(response)["total"], 1)
            with urllib.request.urlopen(base + "/api/avdanyu/works?code=ABC-001&genre=Drama&cast=1v1&page_size=200") as response:
                result = json.load(response)
                self.assertEqual((result["total"], result["page_size"]), (1, 200))
            with urllib.request.urlopen(base + "/api/avdanyu/works?only_ltx=1") as response:
                self.assertEqual(json.load(response)["total"], 2)
            local_data = json.dumps({"local_codes": ["ABC-001-LTX-C", "MISSING-999"]}).encode()
            local_request = urllib.request.Request(base + "/api/avdanyu/works?only_local=1", data=local_data, method="POST")
            with urllib.request.urlopen(local_request) as response:
                result = json.load(response)
                self.assertEqual((result["total"], result["items"][0]["local"]), (1, True))
            combined_request = urllib.request.Request(base + "/api/avdanyu/works?only_local=1&only_ltx=1", data=local_data, method="POST")
            with urllib.request.urlopen(combined_request) as response:
                self.assertEqual(json.load(response)["total"], 1)
            files_request = urllib.request.Request(base + "/api/avdanyu/works/" + stable_work["id"] + "/files", data=local_data, method="POST")
            with urllib.request.urlopen(files_request) as response:
                self.assertEqual(json.load(response)["codes"], ["ABC-001-LTX-C"])
            report_request = urllib.request.Request(base + "/api/avdanyu/local-report", data=local_data, method="POST")
            with urllib.request.urlopen(report_request) as response:
                self.assertEqual(json.load(response)["unmatched"], ["MISSING-999"])
            for path, status in (("/api/avdanyu/works/999", 404), ("/api/avdanyu/works/99999999999999999999", 404), ("/api/avdanyu/works?page=0", 400), ("/api/avdanyu/works?cast=bad", 400), ("/api/avdanyu/works?only_ltx=bad", 400), ("/api/avdanyu/works?person=bad", 400), ("/api/avdanyu/works?person=p1_" + "0" * 64, 404), ("/other", 404)):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(base + path)
                self.assertEqual(error.exception.code, status)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


class ClientDisconnectTest(unittest.TestCase):
    def make_request(self, error=None, stage="body", database_error=None):
        catalogue = Mock()
        catalogue.list_works.return_value = {"items": []}
        if database_error:
            catalogue.list_works.side_effect = database_error
        handler_type = make_handler(catalogue)
        handler = handler_type.__new__(handler_type)
        handler.path = "/api/avdanyu/works"
        handler.close_connection = False
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler.wfile = Mock()
        if error:
            (handler.end_headers if stage == "headers" else handler.wfile.write).side_effect = error
        return handler

    def test_disconnected_client_does_not_trigger_database_error_response(self):
        for stage in ("headers", "body"):
            for error_type in (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                with self.subTest(stage=stage, error=error_type.__name__):
                    handler = self.make_request(error_type("client disconnected"), stage)
                    with patch("server.LOG.exception") as log_error:
                        handler.do_GET()
                    handler.send_response.assert_called_once_with(200)
                    log_error.assert_not_called()
                    self.assertTrue(handler.close_connection)

    def test_real_database_error_is_still_reported(self):
        for disconnect in (None, BrokenPipeError("client disconnected")):
            with self.subTest(disconnect=bool(disconnect)):
                handler = self.make_request(disconnect, database_error=sqlite3.OperationalError("database failure"))
                with patch("server.LOG.exception") as log_error:
                    handler.do_GET()
                handler.send_response.assert_called_once_with(503)
                log_error.assert_called_once_with("Catalogue request failed")
                if disconnect:
                    self.assertTrue(handler.close_connection)


if __name__ == "__main__":
    unittest.main()
