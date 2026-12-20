import io
import json
import re
import sqlite3
import tempfile
import threading
import time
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
        self.assertEqual(other.opener.open.call_count, 4)  # DMM, MP4, HLS and JavTrailers page
        self.assertEqual(other.resolve(self.work)["state"], "unavailable")
        self.assertEqual(other.opener.open.call_count, 4)
        for key, (_, result) in list(other.cache.items()):
            other.cache[key] = (0, result)
        self.assertEqual(other.resolve(self.work)["state"], "unavailable")
        self.assertEqual(other.opener.open.call_count, 8)

    def test_online_success_is_probed_and_cached(self):
        response = Mock(status=206, headers={"Content-Type": "video/mp4"})
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        self.service.dmm_preview = Mock(return_value=(None, "missing"))
        self.service.opener.open = Mock(return_value=response)
        result = self.service.resolve(self.work)
        self.assertEqual((result["state"], result["source"]), ("available", "online"))
        self.assertTrue(result["url"].startswith("https://media.javtrailers.com/"))
        self.assertEqual(self.service.resolve(self.work), result)
        self.service.opener.open.assert_called_once()
        self.service.invalidate(result["url"])
        self.assertEqual(self.service.resolve(self.work), result)
        self.assertEqual(self.service.opener.open.call_count, 2)

    def test_dmm_resolves_a_validated_mp4(self):
        player = Mock(status=200, headers={"Content-Type": "text/html"})
        player.read.return_value = b'const args = {"bitrates":[{"bitrate":"576p","src":"https://tencc3001.dmm.co.jp/example.mp4"}]};'
        player.__enter__ = Mock(return_value=player)
        player.__exit__ = Mock(return_value=False)
        video = Mock(status=206, headers={"Content-Type": "video/mp4"})
        video.__enter__ = Mock(return_value=video)
        video.__exit__ = Mock(return_value=False)
        self.service.opener.open = Mock(side_effect=[player, video])
        result, state = self.service.dmm_preview("mida00871", time.monotonic() + 10)
        self.assertEqual(state, "available")
        self.assertEqual((result["state"], result["source"]), ("available", "online"))
        self.assertEqual(result["url"], "https://tencc3001.dmm.co.jp/example.mp4")
        self.assertEqual((result["kind"], result["provider"]), ("video", "dmm"))
        self.assertEqual(self.service.opener.open.call_count, 2)

    def test_dmm_fallback_rejects_untrusted_player_media(self):
        player = Mock(status=200, headers={"Content-Type": "text/html"})
        player.read.return_value = b'const args = {"bitrates":[{"bitrate":"576p","src":"https://dmm.co.jp.untrusted.invalid/example.mp4"}]};'
        player.__enter__ = Mock(return_value=player)
        player.__exit__ = Mock(return_value=False)
        self.service.opener.open = Mock(return_value=player)
        result, state = self.service.dmm_preview("mida00871", time.monotonic() + 10)
        self.assertIsNone(result)
        self.assertEqual(state, "unavailable")
        self.service.opener.open.assert_called_once()

    def test_dmm_unexpected_html_is_retryable_not_reported_missing(self):
        player = Mock(status=200, headers={"Content-Type": "text/html"})
        player.read.return_value = b'<html>unexpected player structure</html>'
        player.__enter__ = Mock(return_value=player)
        player.__exit__ = Mock(return_value=False)
        self.service.opener.open = Mock(return_value=player)
        result, state = self.service.dmm_preview("mida00871", time.monotonic() + 10)
        self.assertIsNone(result)
        self.assertEqual(state, "unavailable")
        self.assertEqual(self.service.opener.open.call_count, 3)

    def test_dmm_uses_alternative_original_player_floor(self):
        missing = urllib.error.HTTPError("https://example.invalid", 404, "missing", {}, None)
        player = Mock(status=200, headers={"Content-Type": "text/html"})
        player.read.return_value = b'const args = {"bitrates":[{"bitrate":"576p","src":"https://tencc3001.dmm.co.jp/example.mp4"}]};'
        player.__enter__ = Mock(return_value=player)
        player.__exit__ = Mock(return_value=False)
        video = Mock(status=206, headers={"Content-Type": "video/mp4"})
        video.__enter__ = Mock(return_value=video)
        video.__exit__ = Mock(return_value=False)
        self.service.opener.open = Mock(side_effect=[missing, player, video])
        result, state = self.service.dmm_preview("hmn00932", time.monotonic() + 10)
        self.assertEqual((result["state"], result["kind"], state), ("available", "video", "available"))
        self.assertIn("floor=videoc", self.service.opener.open.call_args_list[1].args[0].full_url)

    def test_hls_manifest_rewrites_and_binds_resources_to_work(self):
        manifest = '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000\nchild/index.m3u8\n#EXT-X-MAP:URI="init.mp4"\nsegment.ts?ticket=opaque\n'
        base = 'https://media.javtrailers.com/hlsvideo/freepv/a/abc/abc00001/playlist.m3u8'
        rewritten = self.service.rewrite_hls('w1_test', manifest, base)
        self.assertNotIn('media.javtrailers.com', rewritten)
        self.assertNotIn('ticket=opaque', rewritten)
        tokens = re.findall(r'/api/avdanyu/works/w1_test/trailer/asset/([a-f0-9]{32})', rewritten)
        self.assertEqual(len(tokens), 3)
        self.assertEqual(self.service.hls_asset('w1_test', tokens[0]), ('https://media.javtrailers.com/hlsvideo/freepv/a/abc/abc00001/child/index.m3u8', base))
        self.assertIsNone(self.service.hls_asset('w1_other', tokens[0]))
        with self.assertRaises(ValueError):
            self.service.rewrite_hls('w1_test', '#EXTM3U\nhttps://untrusted.invalid/segment.ts\n', base)

    def test_hls_is_used_when_dmm_and_mp4_are_missing(self):
        self.service.dmm_preview = Mock(return_value=(None, "missing"))
        missing = urllib.error.HTTPError("https://example.invalid", 404, "missing", {}, None)
        response = Mock(status=200, headers={"Content-Type": "application/vnd.apple.mpegurl"})
        response.read.return_value = b"#EXTM3U\n"
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        self.service.opener.open = Mock(side_effect=[missing, response])
        result = self.service.resolve({"delivery_code": "abc00001"})
        self.assertEqual((result["state"], result["provider"], result["kind"]), ("available", "javtrailers", "hls"))
        self.assertIn("/hlsvideo/", result["url"])

    def test_mgs_official_player_uses_known_series_and_checks_media(self):
        detail = Mock(status=200, headers={"Content-Type": "text/html"})
        detail.read.return_value = b'/sampleplayer/sampleplayer.html/abcdef12-3456'
        detail.__enter__ = Mock(return_value=detail)
        detail.__exit__ = Mock(return_value=False)
        player = Mock(status=200, headers={"Content-Type": "application/json"})
        player.read.return_value = b'{"url":"https://sample.mgstage.com/path/sample.ism/request?example=1"}'
        player.__enter__ = Mock(return_value=player)
        player.__exit__ = Mock(return_value=False)
        video = Mock(status=206, headers={"Content-Type": "video/mp4"})
        video.__enter__ = Mock(return_value=video)
        video.__exit__ = Mock(return_value=False)
        self.service.opener.open = Mock(side_effect=[detail, player, video])
        result, state = self.service.mgs_preview("luxu00123", time.monotonic() + 10)
        self.assertEqual((state, result["provider"], result["kind"]), ("available", "mgs", "video"))
        self.assertEqual(result["url"], "https://sample.mgstage.com/path/sample.mp4")
        request = self.service.opener.open.call_args_list[0].args[0]
        self.assertIn("/259LUXU-123/", request.full_url)
        self.assertIsNone(request.get_header("X-forwarded-for"))

    def test_mgs_unknown_or_conflicting_series_is_not_guessed(self):
        self.service.opener.open = Mock(side_effect=AssertionError("unexpected network"))
        self.assertEqual(self.service.mgs_preview("abc00001", time.monotonic() + 10), (None, "missing"))
        self.assertEqual(self.service.mgs_preview("123luxu00123", time.monotonic() + 10), (None, "missing"))

    def test_javtrailers_page_resolves_alternative_media_path(self):
        self.service.dmm_preview = Mock(return_value=(None, "missing"))
        missing = urllib.error.HTTPError("https://example.invalid", 404, "missing", {}, None)
        page = Mock(status=200, headers={"Content-Type": "text/html"})
        page.read.return_value = b'<video src="https://media.javtrailers.com/litevideo/freepv/a/abc/abc1/video.mp4"></video>'
        page.__enter__ = Mock(return_value=page)
        page.__exit__ = Mock(return_value=False)
        video = Mock(status=206, headers={"Content-Type": "video/mp4"})
        video.__enter__ = Mock(return_value=video)
        video.__exit__ = Mock(return_value=False)
        self.service.opener.open = Mock(side_effect=[missing, missing, page, video])
        result = self.service.resolve({"delivery_code": "abc00001"})
        self.assertEqual((result["state"], result["provider"], result["kind"]), ("available", "javtrailers", "video"))
        self.assertTrue(result["url"].endswith("/abc1/video.mp4"))

    def test_hls_gateway_rewrites_nested_playlists_and_forwards_segment_ranges(self):
        root = "https://media.javtrailers.com/hlsvideo/freepv/a/abc/abc00001/playlist.m3u8"
        child = root.rsplit("/", 1)[0] + "/child.m3u8"
        segment = root.rsplit("/", 1)[0] + "/segment.ts?opaque=query"
        subtitle = root.rsplit("/", 1)[0] + "/subtitle.vtt"
        class Response(io.BytesIO):
            def __init__(self, url, body, status, headers):
                super().__init__(body)
                self.url, self.status, self.headers = url, status, headers
            def geturl(self):
                return self.url
        def open_online(url, range_header=None):
            if url == root:
                return Response(url, b'#EXTM3U\n#EXT-X-MEDIA:TYPE=SUBTITLES,URI="subtitle.vtt"\n#EXT-X-STREAM-INF:BANDWIDTH=1000\nchild.m3u8\n', 200, {"Content-Type": "application/vnd.apple.mpegurl"})
            if url == child:
                return Response(url, b'#EXTM3U\n#EXTINF:1,\nsegment.ts?opaque=query\n', 200, {"Content-Type": "application/vnd.apple.mpegurl"})
            if url == subtitle:
                return Response(url, b"WEBVTT\n", 200, {"Content-Type": "text/vtt", "Content-Length": "7"})
            self.assertEqual((url, range_header), (segment, "bytes=2-5"))
            return Response(url, b"2345", 206, {"Content-Type": "video/mp2t", "Content-Length": "4", "Content-Range": "bytes 2-5/10"})
        catalogue = Mock()
        catalogue.get_work.return_value = self.work
        catalogue.unique_trailer_codes.return_value = trailer_codes(self.work)
        catalogue.trailers = self.service
        self.service.resolve = Mock(return_value={"state": "available", "source": "online", "kind": "hls", "provider": "javtrailers", "url": root})
        self.service.open_online = Mock(side_effect=open_online)
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(catalogue))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host = f"http://127.0.0.1:{server.server_port}"
        base = host + "/api/avdanyu/works/1/trailer"
        try:
            with urllib.request.urlopen(base) as response:
                self.assertEqual(json.load(response)["kind"], "hls")
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(base + "/media?kind=video")
            self.assertEqual(error.exception.code, 409)
            self.service.open_online.assert_not_called()
            with urllib.request.urlopen(base + "/media?kind=hls") as response:
                playlist = response.read().decode()
                self.assertIn("application/vnd.apple.mpegurl", response.headers["Content-Type"])
            self.assertNotIn("media.javtrailers.com", playlist)
            subtitle_path, child_path = re.findall(r"/api/avdanyu/works/1/trailer/asset/[a-f0-9]{32}", playlist)
            with urllib.request.urlopen(host + subtitle_path) as response:
                self.assertEqual((response.headers["Content-Type"], response.read()), ("text/vtt", b"WEBVTT\n"))
            with urllib.request.urlopen(host + child_path) as response:
                nested = response.read().decode()
            self.assertNotIn("opaque=query", nested)
            segment_path = re.search(r"/api/avdanyu/works/1/trailer/asset/[a-f0-9]{32}", nested).group()
            request = urllib.request.Request(host + segment_path, headers={"Range": "bytes=2-5"})
            with urllib.request.urlopen(request) as response:
                self.assertEqual((response.status, response.read(), response.headers["Content-Range"]), (206, b"2345", "bytes 2-5/10"))
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(host + segment_path.replace("/works/1/", "/works/2/"))
            self.assertEqual(error.exception.code, 404)
            self.service.cache[("abc00001",)] = (time.monotonic() + 100, {"state": "available", "url": root})
            self.service.open_online = Mock(side_effect=urllib.error.HTTPError(segment, 403, "expired", {}, None))
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(host + segment_path)
            self.assertEqual(error.exception.code, 503)
            self.assertNotIn(("abc00001",), self.service.cache)
            self.service.cache[("abc00001",)] = (time.monotonic() + 100, {"state": "available", "url": root})
            self.service.open_online = Mock(side_effect=ConnectionResetError("upstream reset"))
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(host + segment_path)
            self.assertEqual(error.exception.code, 503)
            self.assertNotIn(("abc00001",), self.service.cache)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_available_source_is_not_starved_by_slow_official_sources(self):
        dmm_started, mgs_started, release = threading.Event(), threading.Event(), threading.Event()
        def slow(started, *_args):
            started.set()
            release.wait(2)
            return None, "unavailable"
        def available(url, kind, provider, _deadline):
            self.assertTrue(dmm_started.wait(1))
            self.assertTrue(mgs_started.wait(1))
            return {"state": "available", "source": "online", "kind": kind, "provider": provider, "url": url}, "available"
        self.service.dmm_preview = Mock(side_effect=lambda *args: slow(dmm_started, *args))
        self.service.mgs_preview = Mock(side_effect=lambda *args: slow(mgs_started, *args))
        self.service.probe_media = Mock(side_effect=available)
        try:
            result = self.service.resolve({}, ("luxu00123",))
            self.assertEqual((result["state"], result["provider"]), ("available", "javtrailers"))
            self.assertTrue(self.service.dmm_preview.called)
            self.service.probe_media.assert_called_once()
        finally:
            release.set()

    def test_budget_is_shared_fairly_between_a_providers_cids(self):
        codes = ("aaa00001", "bbb00002", "ccc00003")
        seen = []
        def dmm(code, deadline, _cancelled):
            seen.append(code)
            if code != codes[-1]:
                time.sleep(max(0, deadline - time.monotonic()))
                return None, "missing"
            return {"state": "available", "source": "online", "kind": "video", "provider": "dmm", "url": "https://www.dmm.co.jp/example.mp4"}, "available"
        self.service.dmm_preview = Mock(side_effect=dmm)
        self.service.mgs_preview = Mock(return_value=(None, "missing"))
        self.service.probe_media = Mock(return_value=(None, "missing"))
        self.service.javtrailers_page = Mock(return_value=(None, "missing"))
        with patch("trailers.PROBE_BUDGET_SECONDS", 1.2):
            result = self.service.resolve({}, codes)
        self.assertEqual((result["state"], result["provider"]), ("available", "dmm"))
        self.assertEqual(seen, list(codes))

    def test_resolve_deadline_cancels_followup_requests(self):
        release = threading.Event()
        started = [threading.Event() for _ in range(3)]
        finished = [threading.Event() for _ in range(3)]
        def blocked(index, *_args):
            started[index].set()
            release.wait(2)
            finished[index].set()
            return None, "missing"
        self.service.dmm_preview = Mock(side_effect=lambda *args: blocked(0, *args))
        self.service.mgs_preview = Mock(side_effect=lambda *args: blocked(1, *args))
        self.service.probe_media = Mock(side_effect=lambda *args: blocked(2, *args))
        self.service.javtrailers_page = Mock(return_value=(None, "missing"))
        try:
            before = time.monotonic()
            with patch("trailers.PROBE_BUDGET_SECONDS", 0.2):
                result = self.service.resolve({}, ("aaa00001", "bbb00002"))
            self.assertEqual(result["state"], "unavailable")
            self.assertLess(time.monotonic() - before, 1.5)
            self.assertTrue(all(event.wait(1) for event in started))
        finally:
            release.set()
        self.assertTrue(all(event.wait(1) for event in finished))
        self.service.dmm_preview.assert_called_once()
        self.service.mgs_preview.assert_called_once()
        self.service.probe_media.assert_called_once()
        self.service.javtrailers_page.assert_not_called()

    def test_concurrent_works_share_a_bounded_probe_pool(self):
        release = threading.Event()
        thread_ids, results = set(), []
        ids_lock = threading.Lock()
        def blocked(*_args):
            with ids_lock:
                thread_ids.add(threading.get_ident())
            release.wait(2)
            return None, "unavailable"
        self.service.dmm_preview = Mock(side_effect=blocked)
        self.service.mgs_preview = Mock(side_effect=blocked)
        self.service.probe_media = Mock(side_effect=blocked)
        threads = [threading.Thread(target=lambda i=i: results.append(self.service.resolve({}, (f"aaa{i:05d}",)))) for i in range(12)]
        try:
            with patch("trailers.PROBE_BUDGET_SECONDS", 0.2):
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join(2)
            self.assertTrue(all(not thread.is_alive() for thread in threads))
            self.assertEqual(len(results), 12)
            self.assertTrue(all(result["state"] == "unavailable" for result in results))
            self.assertGreater(len(thread_ids), 0)
            self.assertLessEqual(len(thread_ids), 8)
        finally:
            release.set()
            self.service.probe_pool.shutdown(wait=True, cancel_futures=True)

    def test_expired_probe_budget_never_opens_network(self):
        self.service.opener.open = Mock(side_effect=AssertionError("unexpected network"))
        self.assertEqual(self.service.dmm_preview("mida00871", time.monotonic() - 1), (None, "unavailable"))
        self.assertEqual(self.service.probe_media("https://media.javtrailers.com/example.mp4", "video", "javtrailers", time.monotonic() - 1), (None, "unavailable"))
        self.service.opener.open.assert_not_called()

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

    def test_dmm_prefix_mapping_requires_coarse_number_uniqueness(self):
        catalogue = Catalogue.__new__(Catalogue)
        catalogue.source = self.root / "source.db"
        catalogue.index = self.root / "index.db"
        with sqlite3.connect(catalogue.index) as conn:
            conn.execute("CREATE TABLE work_codes (work_id INTEGER, code_token TEXT, code_key TEXT)")
            conn.execute("INSERT INTO work_codes VALUES (?, ?, ?)", (1, "abw-613", "abw613"))
        catalogue.identity_indexes = lambda: ((db_fingerprint(catalogue.source), db_fingerprint(catalogue.index)), {}, {}, {})
        work = {"maker_code": "ABW-613"}
        codes = catalogue.unique_trailer_codes(1, work)
        self.assertIn("118abw00613", codes)
        self.assertIn("118abw613", codes)
        with sqlite3.connect(catalogue.index) as conn:
            conn.execute("INSERT INTO work_codes VALUES (?, ?, ?)", (2, "118abw-613", "abw613"))
        codes = catalogue.unique_trailer_codes(1, work)
        self.assertNotIn("abw00613", codes)
        self.assertNotIn("118abw00613", codes)
        self.assertNotIn("118abw613", codes)

    def test_explicit_delivery_cid_takes_precedence_over_derived_series(self):
        catalogue = Catalogue.__new__(Catalogue)
        catalogue.source = self.root / "source.db"
        catalogue.index = self.root / "index.db"
        with sqlite3.connect(catalogue.index) as conn:
            conn.execute("CREATE TABLE work_codes (work_id INTEGER, code_token TEXT, code_key TEXT)")
            conn.executemany("INSERT INTO work_codes VALUES (?, ?, ?)", [
                (1, "123abw00613", "abw613"), (1, "abw-613", "abw613"),
            ])
        catalogue.identity_indexes = lambda: ((db_fingerprint(catalogue.source), db_fingerprint(catalogue.index)), {}, {}, {})
        codes = catalogue.unique_trailer_codes(1, {"delivery_code": "123abw00613", "maker_code": "ABW-613"})
        self.assertIn("123abw00613", codes)
        self.assertIn("123abw613", codes)
        self.assertNotIn("118abw00613", codes)
        self.assertNotIn("118abw613", codes)
        (self.media / "ABW-613.mp4").write_bytes(b"fixture")
        result = self.service.resolve({}, codes)
        self.assertEqual((result["state"], result["source"]), ("available", "local"))

    def test_prefixed_cid_filters_unprefixed_online_guesses(self):
        self.service.dmm_preview = Mock(return_value=(None, "missing"))
        self.service.mgs_preview = Mock(return_value=(None, "missing"))
        self.service.probe_media = Mock(return_value=(None, "missing"))
        self.service.javtrailers_page = Mock(return_value=(None, "missing"))
        codes = ("123abw00613", "123abw613", "abw-613", "abw00613", "abw613")
        self.service.resolve({"delivery_code": "123abw00613", "maker_code": "ABW-613"}, codes)
        probed = {call.args[0] for call in self.service.dmm_preview.call_args_list}
        self.assertEqual(probed, {"123abw00613", "123abw613"})

    def test_derived_cid_does_not_suppress_the_original_bare_number(self):
        def dmm(code, *_args):
            if code == "abw00613":
                return {"state": "available", "source": "online", "kind": "video", "provider": "dmm", "url": "https://www.dmm.co.jp/example.mp4"}, "available"
            return None, "missing"
        self.service.dmm_preview = Mock(side_effect=dmm)
        self.service.mgs_preview = Mock(return_value=(None, "missing"))
        self.service.probe_media = Mock(return_value=(None, "missing"))
        self.service.javtrailers_page = Mock(return_value=(None, "missing"))
        codes = ("abw-613", "abw00613", "abw613", "118abw00613", "118abw613")
        result = self.service.resolve({"maker_code": "ABW-613"}, codes)
        self.assertEqual((result["state"], result["provider"]), ("available", "dmm"))
        self.assertEqual(self.service.dmm_preview.call_args_list[0].args[0], "abw00613")

    def test_mgs_bare_series_is_not_used_when_prefixed_work_conflicts(self):
        catalogue = Catalogue.__new__(Catalogue)
        catalogue.source = self.root / "source.db"
        catalogue.index = self.root / "index.db"
        with sqlite3.connect(catalogue.index) as conn:
            conn.execute("CREATE TABLE work_codes (work_id INTEGER, code_token TEXT, code_key TEXT)")
            conn.executemany("INSERT INTO work_codes VALUES (?, ?, ?)", [
                (1, "ara-001", "ara1"), (2, "261ara-001", "ara1"),
            ])
        catalogue.identity_indexes = lambda: ((db_fingerprint(catalogue.source), db_fingerprint(catalogue.index)), {}, {}, {})
        self.assertEqual(catalogue.unique_trailer_codes(1, {"maker_code": "ARA-001"}), ())
        self.assertIn("261ara00001", catalogue.unique_trailer_codes(2, {"maker_code": "261ARA-001"}))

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
        self.service.dmm_preview = Mock(return_value=(None, "missing"))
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
