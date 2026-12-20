"""Read-only trailer lookup for the current catalogue work."""

import re
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from pathlib import Path
from threading import Event, Lock
from urllib.parse import urlsplit


HOST = "media.javtrailers.com"
CODE = re.compile(r"[a-z0-9_-]{3,64}")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; avdanyu-viewer/1.0)",
    "Referer": "https://javtrailers.com/",
    "Accept": "video/mp4, application/octet-stream, */*",
}


class TrailerRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.hostname != HOST or target.username or target.password or target.port not in (None, 443):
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
            event.wait(15)
            with self.lock:
                cached = self.cache.get(online)
                return cached[1] if cached and cached[0] > time.monotonic() else {"state": "unavailable"}
        state = "missing"
        result = None
        try:
            for code in online:
                url = f"https://{HOST}/litevideo/freepv/{code[0]}/{code[:3]}/{code}/{code}_dmb_w.mp4"
                request = urllib.request.Request(url, headers={**HEADERS, "Range": "bytes=0-0"})
                try:
                    with self.opener.open(request, timeout=3) as response:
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
        headers = dict(HEADERS)
        if range_header:
            headers["Range"] = range_header
        return self.opener.open(urllib.request.Request(url, headers=headers), timeout=30)

    def invalidate(self, url):
        with self.lock:
            keys = [key for key, (_, value) in self.cache.items() if value.get("url") == url]
            for key in keys:
                self.cache.pop(key, None)
