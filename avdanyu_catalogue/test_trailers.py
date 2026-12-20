import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from server import Catalogue, db_fingerprint, make_handler
from trailers import TrailerRedirect, TrailerService, trailer_codes, trailer_key


class TrailerTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="miyabi-trailer-test-"))
        self.media = self.root / "trailer_media"
        self.media.mkdir()
        self.service = TrailerService(self.root)
        self.work = {"code": "ABC-001", "delivery_code": "abc00001"}

    def test_local_cache_wins_without_network(self):
        (self.media / "ABC-001.mp4").write_bytes(b"0123456789")
        self.service.opener.open = Mock(side_effect=AssertionError("unexpected network"))
        result = self.service.resolve(self.work)
        self.assertEqual((result["state"], result["source"]), ("available", "local"))
        self.assertEqual(result["path"].name, "ABC-001.mp4")

    def test_normalized_local_filename_and_ambiguity(self):
        (self.media / "abc1.mp4").write_bytes(b"fixture")
        self.assertEqual(self.service.local_file(("abc-001",)).name, "abc1.mp4")
        (self.media / "abc01.mp4").write_bytes(b"fixture")
        self.assertIsNone(self.service.local_file(("abc-001",)))

    def test_online_miss_and_network_failure_are_distinct(self):
        missing = urllib.error.HTTPError("https://example.invalid", 404, "missing", {}, None)
        self.service.opener.open = Mock(side_effect=missing)
        self.assertEqual(self.service.resolve(self.work)["state"], "missing")
        # Network errors remain distinct from an unavailable catalogue entry.
        other = TrailerService(self.root)
        other.opener.open = Mock(side_effect=OSError("offline"))
        self.assertEqual(other.resolve(self.work)["state"], "unavailable")
        self.assertEqual(other.opener.open.call_count, 2)  # JavTrailers and DMM
        self.assertEqual(other.resolve(self.work)["state"], "unavailable")
        self.assertEqual(other.opener.open.call_count, 2)
        for key, (_, result) in list(other.cache.items()):
            other.cache[key] = (0, result)
        self.assertEqual(other.resolve(self.work)["state"], "unavailable")
        self.assertEqual(other.opener.open.call_count, 4)

    def test_online_success_is_probed_and_cached(self):
        response = Mock(status=206, headers={"Content-Type": "video/mp4"})
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        self.service.opener.open = Mock(return_value=response)
        result = self.service.resolve(self.work)
        self.assertEqual((result["state"], result["source"]), ("available", "online"))
        self.assertTrue(result["url"].startswith("https://media.javtrailers.com/"))
        self.assertEqual(self.service.resolve(self.work), result)
        self.service.opener.open.assert_called_once()
        self.service.invalidate(result["url"])
        self.assertEqual(self.service.resolve(self.work), result)
        self.assertEqual(self.service.opener.open.call_count, 2)

    def test_dmm_fallback_resolves_a_validated_mp4_after_javtrailers_fails(self):
        forbidden = urllib.error.HTTPError("https://example.invalid", 403, "blocked", {}, None)
        player = Mock(status=200, headers={"Content-Type": "text/html"})
        player.read.return_value = b'const args = {"bitrates":[{"bitrate":"576p","src":"https://tencc3001.dmm.co.jp/example.mp4"}]};'
        player.__enter__ = Mock(return_value=player)
        player.__exit__ = Mock(return_value=False)
        video = Mock(status=206, headers={"Content-Type": "video/mp4"})
        video.__enter__ = Mock(return_value=video)
        video.__exit__ = Mock(return_value=False)
        self.service.opener.open = Mock(side_effect=[forbidden, player, video])
        result = self.service.resolve({"delivery_code": "mida00871"})
        self.assertEqual((result["state"], result["source"]), ("available", "online"))
        self.assertEqual(result["url"], "https://tencc3001.dmm.co.jp/example.mp4")
        self.assertEqual(self.service.opener.open.call_count, 3)

    def test_dmm_fallback_rejects_untrusted_player_media(self):
        forbidden = urllib.error.HTTPError("https://example.invalid", 403, "blocked", {}, None)
        player = Mock(status=200, headers={"Content-Type": "text/html"})
        player.read.return_value = b'const args = {"bitrates":[{"bitrate":"576p","src":"https://dmm.co.jp.untrusted.invalid/example.mp4"}]};'
        player.__enter__ = Mock(return_value=player)
        player.__exit__ = Mock(return_value=False)
        self.service.opener.open = Mock(side_effect=[forbidden, player])
        result = self.service.resolve({"delivery_code": "mida00871"})
        self.assertEqual(result["state"], "unavailable")
        self.assertEqual(self.service.opener.open.call_count, 2)

    def test_dmm_unexpected_html_is_retryable_not_reported_missing(self):
        missing = urllib.error.HTTPError("https://example.invalid", 404, "missing", {}, None)
        player = Mock(status=200, headers={"Content-Type": "text/html"})
        player.read.return_value = b'<html>unexpected player structure</html>'
        player.__enter__ = Mock(return_value=player)
        player.__exit__ = Mock(return_value=False)
        self.service.opener.open = Mock(side_effect=[missing, player])
        self.assertEqual(self.service.resolve({"delivery_code": "mida00871"})["state"], "unavailable")

    def test_probe_budget_exhaustion_is_retryable(self):
        clock = [0.0]
        def missing_after_timeout(_request, timeout):
            clock[0] += timeout
            raise urllib.error.HTTPError("https://example.invalid", 404, "missing", {}, None)
        self.service.opener.open = Mock(side_effect=missing_after_timeout)
        with patch("trailers.time.monotonic", side_effect=lambda: clock[0]):
            result = self.service.resolve({}, ("aaa00001", "bbb00002", "ccc00003", "ddd00004"))
        self.assertEqual(result["state"], "unavailable")
        self.assertLessEqual(clock[0], 15)
        self.assertEqual(self.service.opener.open.call_count, 5)

    def test_candidate_codes_only_accept_safe_identifiers(self):
        codes = trailer_codes({"delivery_code": "../../secret", "code": "ABC-001"})
        self.assertEqual(codes, ())
        codes = trailer_codes({"maker_code": "259ABC-001", "code": "ABC-001"})
        self.assertEqual(codes, ("259abc-001", "259abc00001", "259abc1"))
        self.assertEqual(trailer_key("259abc-001"), trailer_key("259abc00001"))
        self.assertNotEqual(trailer_key("259abc-001"), trailer_key("abc-001"))

    def test_catalogue_rejects_ambiguous_numbers_and_keeps_prefixes(self):
        catalogue = Catalogue.__new__(Catalogue)
        catalogue.source = self.root / "source.db"
        catalogue.index = self.root / "index.db"
        with sqlite3.connect(catalogue.index) as conn:
            conn.execute("CREATE TABLE work_codes (work_id INTEGER, code_token TEXT, code_key TEXT)")
            conn.executemany("INSERT INTO work_codes VALUES (?, ?, ?)", [
                (1, "259abc-001", "abc1"), (2, "abc-001", "abc1"),
            ])
        catalogue.identity_indexes = lambda: ((db_fingerprint(catalogue.source), db_fingerprint(catalogue.index)), {}, {}, {})
        work = {"maker_code": "259ABC-001", "code": "ABC-001"}
        self.assertEqual(catalogue.unique_trailer_codes(1, work), ("259abc-001", "259abc00001", "259abc1"))
        with sqlite3.connect(catalogue.index) as conn:
            conn.execute("INSERT INTO work_codes VALUES (?, ?, ?)", (2, "259abc-001", "abc1"))
        self.assertEqual(catalogue.unique_trailer_codes(1, work), ())

    def test_mixed_series_without_delivery_code_is_not_guessed_online(self):
        catalogue = Catalogue.__new__(Catalogue)
        catalogue.source = self.root / "source.db"
        catalogue.index = self.root / "index.db"
        with sqlite3.connect(catalogue.index) as conn:
            conn.execute("CREATE TABLE work_codes (work_id INTEGER, code_token TEXT, code_key TEXT)")
            conn.execute("INSERT INTO work_codes VALUES (?, ?, ?)", (1, "ab1-002", "ab1002"))
        catalogue.identity_indexes = lambda: ((db_fingerprint(catalogue.source), db_fingerprint(catalogue.index)), {}, {}, {})
        work = {"maker_code": "AB1-002"}
        codes = catalogue.unique_trailer_codes(1, work)
        self.assertEqual(codes, ("ab1-002",))
        self.assertEqual(self.service.resolve(work, codes)["state"], "unsupported")

    def test_online_redirect_rejects_other_hosts(self):
        request = urllib.request.Request("https://media.javtrailers.com/example")
        with self.assertRaises(urllib.error.HTTPError):
            TrailerRedirect().redirect_request(request, None, 302, "Found", {}, "https://untrusted.invalid/example")

    def test_concurrent_probe_for_same_work_is_coalesced(self):
        started, release = threading.Event(), threading.Event()
        response = Mock(status=206, headers={"Content-Type": "video/mp4"})
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        def open_response(*_args, **_kwargs):
            started.set()
            release.wait(2)
            return response
        self.service.opener.open = Mock(side_effect=open_response)
        results = []
        first = threading.Thread(target=lambda: results.append(self.service.resolve(self.work)))
        second = threading.Thread(target=lambda: results.append(self.service.resolve(self.work)))
        first.start()
        self.assertTrue(started.wait(2))
        second.start()
        release.set()
        first.join(2)
        second.join(2)
        self.assertEqual([result["state"] for result in results], ["available", "available"])
        self.service.opener.open.assert_called_once()

    def test_authenticated_gateway_can_forward_local_ranges(self):
        (self.media / "abc00001.mp4").write_bytes(b"0123456789")
        catalogue = Mock()
        catalogue.get_work.return_value = self.work
        catalogue.unique_trailer_codes.return_value = trailer_codes(self.work)
        catalogue.trailers = self.service
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(catalogue))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}/api/avdanyu/works/1/trailer"
        try:
            with urllib.request.urlopen(base) as response:
                self.assertEqual(json.load(response), {"state": "available", "source": "local"})
            request = urllib.request.Request(base + "/media", headers={"Range": "bytes=2-5"})
            with urllib.request.urlopen(request) as response:
                self.assertEqual(response.status, 206)
                self.assertEqual(response.headers["Content-Range"], "bytes 2-5/10")
                self.assertEqual(response.read(), b"2345")
            request = urllib.request.Request(base + "/media", method="HEAD")
            with urllib.request.urlopen(request) as response:
                self.assertEqual(response.headers["Content-Length"], "10")
                self.assertEqual(response.read(), b"")
            request = urllib.request.Request(base + "/media", headers={"Range": "bytes=20-"})
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(request)
            self.assertEqual(error.exception.code, 416)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_online_media_rejects_html_and_preserves_range_error(self):
        catalogue = Mock()
        catalogue.get_work.return_value = self.work
        catalogue.unique_trailer_codes.return_value = trailer_codes(self.work)
        catalogue.trailers = self.service
        self.service.resolve = Mock(return_value={"state": "available", "source": "online", "url": "https://media.javtrailers.com/example"})
        response = Mock(status=200, headers={"Content-Type": "text/html"})
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        self.service.open_online = Mock(return_value=response)
        self.service.invalidate = Mock()
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(catalogue))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}/api/avdanyu/works/1/trailer/media"
        try:
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(url)
            self.assertEqual(error.exception.code, 503)
            self.assertIn("application/json", error.exception.headers["Content-Type"])
            self.service.invalidate.assert_called_once()
            self.service.open_online = Mock(side_effect=urllib.error.HTTPError(url, 416, "range", {"Content-Range": "bytes */100"}, None))
            request = urllib.request.Request(url, headers={"Range": "bytes=200-"})
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(request)
            self.assertEqual(error.exception.code, 416)
            self.assertEqual(error.exception.headers["Content-Range"], "bytes */100")
            self.service.invalidate.assert_called_once()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
