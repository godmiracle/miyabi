"""Read-only trailer lookup for the current catalogue work."""

import json
import re
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from pathlib import Path
from threading import Event, Lock
from urllib.parse import urlsplit


HOST = "media.javtrailers.com"
DMM_HOST = "www.dmm.co.jp"
PROBE_BUDGET_SECONDS = 15
CODE = re.compile(r"[a-z0-9_-]{3,64}")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; avdanyu-viewer/1.0)",
    "Referer": "https://javtrailers.com/",
    "Accept": "video/mp4, application/octet-stream, */*",
}
DMM_HEADERS = {"User-Agent": HEADERS["User-Agent"], "Referer": "https://www.dmm.co.jp/", "Accept": "*/*"}


def allowed_url(url):
    try:
        target = urlsplit(url)
        host = target.hostname or ""
        return (target.scheme == "https" and not target.username and not target.password
                and target.port in (None, 443) and (host == HOST or host.endswith(".dmm.co.jp")))
    except ValueError:
        return False


class TrailerRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed_url(newurl):
            raise urllib.error.HTTPError(newurl, 403, "invalid trailer redirect", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def trailer_codes(work):
    """Prefer the source's CID; use the displayed number as a fallback."""
    candidates = []
    cover = re.search(r"/(?:digital/video|mono/movie/adult|mono/movie|digital/amateur|amateur)/([a-z0-9_]+)/", work.get("cover") or "", re.I)
    values = [work.get("delivery_code"), work.get("raw_code"), cover.group(1) if cover else "", work.get("maker_code")]
    if not any(values):
        values.append(work.get("code"))
    for value in values:
        value = str(value or "").split("\n", 1)[0].strip().lower()
        if CODE.fullmatch(value) and value not in candidates:
            candidates.append(value)
        match = re.fullmatch(r"([a-z0-9]*[a-z][a-z0-9]*)[-_](\d+)", value) if len(value) <= 64 else None
        if match:
            for variant in (f"{match.group(1)}{int(match.group(2)):05d}", f"{match.group(1)}{int(match.group(2))}"):
                if variant not in candidates:
                    candidates.append(variant)
    return tuple(candidates)


def trailer_key(code):
    """Ignore number padding without collapsing manufacturer prefixes."""
    match = re.fullmatch(r"([a-z0-9]*[a-z][a-z0-9]*?)[-_]?(\d+)", code.lower())
    return f"{match.group(1)}:{int(match.group(2))}" if match else code.lower()


class TrailerService:
    def __init__(self, data_dir):
        self.directory = Path(data_dir) / "trailer_media"
        self.opener = urllib.request.build_opener(TrailerRedirect())
        self.cache = OrderedDict()
        self.lock = Lock()
        self.inflight = {}

    def local_file(self, codes):
        if self.directory.is_symlink() or not self.directory.is_dir():
            return None
        files = [p for p in self.directory.iterdir() if p.suffix.lower() == ".mp4" and not p.is_symlink() and p.is_file() and p.stat().st_size > 0]
        for code in codes:
            exact = [p for p in files if p.stem.lower() == code]
            if len(exact) == 1:
                return exact[0]
        keys = {trailer_key(code) for code in codes}
        aliases = [p for p in files if trailer_key(p.stem) in keys]
        return aliases[0] if len(aliases) == 1 else None

    def dmm_preview(self, code, deadline):
        """Try the official player's MP4 for a validated catalogue CID."""
        url = (f"https://{DMM_HOST}/service/digitalapi/-/html5_player/=/cid={code}/"
               "mtype=AhRVVwUGWgI_/service=digital/floor=videoa/mode=part/")
        request = urllib.request.Request(url, headers={**DMM_HEADERS, "Cookie": "age_check_done=1;"})
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None, "unavailable"
            with self.opener.open(request, timeout=min(3, remaining)) as response:
                if response.status != 200:
                    return None, "unavailable"
                html = response.read(1024 * 1024).decode("utf-8", "replace")
            match = re.search(r"\bconst\s+args\s*=\s*(\{.*?\})\s*;", html, re.S)
            if not match:
                return None, "unavailable"
            info = json.loads(match.group(1))
            if not isinstance(info, dict):
                return None, "unavailable"
            bitrates = info.get("bitrates") if isinstance(info.get("bitrates"), list) else []
            media = ""
            for quality in ("576p", "432p", "404p", "720p"):
                media = next((row.get("src", "") for row in bitrates if isinstance(row, dict)
                              and quality in str(row.get("bitrate", "")) and isinstance(row.get("src"), str)), "")
                if media:
                    break
            media = media or (info.get("src") if isinstance(info.get("src"), str) else "")
            if media.startswith("//"):
                media = "https:" + media
            if not media:
                return None, "unavailable"
            if not allowed_url(media) or not (urlsplit(media).hostname or "").endswith(".dmm.co.jp"):
                return None, "unavailable"
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None, "unavailable"
            with self.opener.open(urllib.request.Request(media, headers={**DMM_HEADERS, "Range": "bytes=0-0"}), timeout=min(3, remaining)) as response:
                kind = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
                if response.status in (200, 206) and kind in ("video/mp4", "application/octet-stream", "binary/octet-stream"):
                    return {"state": "available", "source": "online", "url": media}, "available"
            return None, "unavailable"
        except urllib.error.HTTPError as error:
            return None, "missing" if error.code in (404, 410) else "unavailable"
        except (OSError, ValueError, json.JSONDecodeError):
            return None, "unavailable"

    def resolve(self, work, codes=None):
        codes = trailer_codes(work) if codes is None else codes
        try:
            local = self.local_file(codes)
        except OSError:
            return {"state": "unavailable"}
        if local:
            return {"state": "available", "source": "local", "path": local}
        online = tuple(code for code in codes if "-" not in code and not code.startswith("mgs_"))[:4]
        if not online:
            return {"state": "unsupported"}
        with self.lock:
            cached = self.cache.get(online)
            if cached and cached[0] > time.monotonic():
                self.cache.move_to_end(online)
                return cached[1]
            event = self.inflight.get(online)
            owner = event is None
            if owner:
                event = self.inflight[online] = Event()
        if not owner:
            event.wait(PROBE_BUDGET_SECONDS + 3)
            with self.lock:
                cached = self.cache.get(online)
                return cached[1] if cached and cached[0] > time.monotonic() else {"state": "unavailable"}
        state = "missing"
        result = None
        deadline = time.monotonic() + PROBE_BUDGET_SECONDS
        try:
            for code in online:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    state = "unavailable"
                    break
                url = f"https://{HOST}/litevideo/freepv/{code[0]}/{code[:3]}/{code}/{code}_dmb_w.mp4"
                request = urllib.request.Request(url, headers={**HEADERS, "Range": "bytes=0-0"})
                try:
                    with self.opener.open(request, timeout=min(3, remaining)) as response:
                        media_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
                        if response.status in (200, 206) and media_type in ("video/mp4", "application/octet-stream", "binary/octet-stream"):
                            result = {"state": "available", "source": "online", "url": url}
                            break
                        state = "unavailable"
                except urllib.error.HTTPError as error:
                    if error.code not in (404, 410):
                        state = "unavailable"
                except (OSError, ValueError):
                    state = "unavailable"
                result, fallback_state = self.dmm_preview(code, deadline)
                if result:
                    break
                if fallback_state == "unavailable":
                    state = "unavailable"
        except Exception:
            result = {"state": "unavailable"}
        finally:
            result = result or {"state": state}
            with self.lock:
                ttl = 1800 if result["state"] == "available" else 300 if result["state"] == "missing" else 5
                self.cache[online] = (time.monotonic() + ttl, result)
                self.cache.move_to_end(online)
                while len(self.cache) > 128:
                    self.cache.popitem(last=False)
                self.inflight.pop(online, None)
                event.set()
        return result

    def open_online(self, url, range_header=None):
        if not allowed_url(url):
            raise ValueError("invalid trailer URL")
        host = urlsplit(url).hostname or ""
        headers = dict(DMM_HEADERS if host.endswith(".dmm.co.jp") else HEADERS)
        if range_header:
            headers["Range"] = range_header
        return self.opener.open(urllib.request.Request(url, headers=headers), timeout=30)

    def invalidate(self, url):
        with self.lock:
            keys = [key for key, (_, value) in self.cache.items() if value.get("url") == url]
            for key in keys:
                self.cache.pop(key, None)
