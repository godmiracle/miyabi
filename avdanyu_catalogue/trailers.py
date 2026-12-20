"""Read-only trailer lookup for the current catalogue work."""

import html
import json
import re
import secrets
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from threading import Event, Lock
from urllib.parse import urljoin, urlsplit

from dmm_series import DMM_SERIES_PREFIX_MAP


HOST = "media.javtrailers.com"
DMM_HOST = "www.dmm.co.jp"
MGS_HOST = "www.mgstage.com"
PROBE_BUDGET_SECONDS = 15
CODE = re.compile(r"[a-z0-9_-]{3,64}")
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36 Edg/138.0.0.0"),
    "Referer": "https://javtrailers.com/",
    "Accept": "video/mp4, application/octet-stream, */*",
}
DMM_HEADERS = {"User-Agent": HEADERS["User-Agent"], "Referer": "https://www.dmm.co.jp/", "Accept": "*/*"}
MGS_HEADERS = {"User-Agent": HEADERS["User-Agent"], "Referer": "https://www.mgstage.com/", "Accept": "*/*"}

# Same MGS series identifiers used by the local avdanyu-viewer.
MGS_PREFIX_MAP = {
    'AID': '326AID', 'ARA': '261ARA', 'BARE': '722BARE', 'BBH': '723BBH', 'CAN': '326CAN', 'CELE': '326CELE', 'CMP': '804CMP', 'CPDE': '296CPDE',
    'DAM': '483DAM', 'DCV': '277DCV', 'DDH': '498DDH', 'DDHP': '498DDHP', 'DEN': '326DEN', 'DHT': '522DHT', 'DKT': '326DKT', 'DNG': '817DNG',
    'DOJN': '858DOJN', 'DSOT': '434DSOT', 'DTT': '336DTT', 'ECH': '789ECH', 'ENE': '550ENE', 'EVA': '326EVA', 'FCT': '326FCT', 'FFT': '336FFT',
    'FZR': '718FZR', 'GANA': '200GANA', 'GAR': '326GAR', 'GCB': '485GCB', 'GCP': '326GCP', 'GESY': '761GESY', 'GGEN': '278GGEN', 'GOIN': '794GOIN',
    'HEN': '353HEN', 'HGP': '326HGP', 'HHH': '451HHH', 'HLM': '436HLM', 'HMT': '598HMT', 'HOI': '420HOI', 'IED': '326IED', 'INK': '326INK',
    'INS': '326INS', 'JAC': '390JAC', 'JDH': '908JDH', 'JKK': '326JKK', 'JNT': '390JNT', 'KAG': '407KAG', 'KBI': '336KBI', 'KBR': '336KBR',
    'KIRE': '107KIRE', 'KJN': '326KJN', 'KJO': '326KJO', 'KMHRS': '107KMHRS', 'KNB': '336KNB', 'KNTR': '326KNTR', 'KSS': '326KSS', 'KURO': '326KURO',
    'KUSE': '107KUSE', 'KYN': '326KYN', 'LOG': '535LOG', 'LUKE': '434LUKE', 'LUXU': '259LUXU', 'MAAN': '300MAAN', 'MAG': '719MAG', 'MAN': '326MAN',
    'MASS': '326MASS', 'MCC': '326MCC', 'MFC': '435MFC', 'MFCS': '435MFCS', 'MFCW': '435MFCW', 'MGK': '326MGK', 'MIUM': '300MIUM', 'MLA': '476MLA',
    'MMC': '812MMC', 'MMH': '430MMH', 'MOGI': '107MOGI', 'MTP': '326MTP', 'MXGS': '071MXGS', 'NAMA': '332NAMA', 'NDH': '499NDH', 'NKD': '326NKD',
    'NKR': '326NKR', 'NNG': '723NNG', 'NOL': '326NOL', 'NTK': '300NTK', 'NTR': '348NTR', 'OERO': '892OERO', 'OMG': '857OMG', 'ONS': '326ONS',
    'OPA': '326OPA', 'PAK': '483PAK', 'PAPA': '326PAPA', 'PIZ': '326PIZ', 'PLY': '500PLY', 'PPZ': '563PPZ', 'PSZ': '326PSZ', 'QRO': '326QRO',
    'RAV': '326RAV', 'RCH': '326RCH', 'REIW': '383REIW', 'SCP': '326SCP', 'SDAB': '107SDAB', 'SDAM': '107SDAM', 'SDDE': '107SDDE', 'SDJS': '107SDJS',
    'SDMF': '107SDMF', 'SDMM': '107SDMM', 'SDMU': '107SDMU', 'SDMUA': '107SDMUA', 'SDNM': '107SDNM', 'SDTH': '107SDTH', 'SEI': '502SEI', 'SGK': '483SGK',
    'SHMJ': '581SHMJ', 'SIMD': '345SIMD', 'SIMM': '345SIMM', 'SKI': '816SKI', 'SKJK': '368SKJK', 'SNB': '390SNB', 'SPB': '326SPB', 'SPOR': '326SPOR',
    'STARS': '107STARS', 'SUKE': '428SUKE', 'SYS': '332SYS', 'TEN': '459TEN', 'TNB': '336TNB', 'URA': '326URA', 'URF': '326URF', 'VOLA': '536VOLA',
    'YARIA': '547YARIA', 'YMYM': '777YMYM', 'YZF': '718YZF', 'ZAK': '326ZAK', 'SIRO': 'SIRO',
}


def allowed_url(url):
    try:
        target = urlsplit(url)
        host = target.hostname or ""
        return (target.scheme == "https" and not target.username and not target.password
                and target.port in (None, 443) and (host == HOST or host.endswith(".dmm.co.jp") or host == "sample.mgstage.com"))
    except ValueError:
        return False


class TrailerRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        lookup = (target.scheme == "https" and not target.username and not target.password and target.port in (None, 443)
                  and target.hostname in (MGS_HOST, "javtrailers.com", "www.javtrailers.com"))
        if not allowed_url(newurl) and not lookup:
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
        match = (re.fullmatch(r"((?:h_\d+|\d+)[a-z]+)[-_]?(\d+)", value)
                 or re.fullmatch(r"([a-z0-9]*[a-z][a-z0-9]*)[-_](\d+)", value)) if len(value) <= 64 else None
        if match:
            for variant in (f"{match.group(1)}{int(match.group(2)):05d}", f"{match.group(1)}{int(match.group(2))}"):
                if variant not in candidates:
                    candidates.append(variant)
    return tuple(candidates)


def trailer_key(code):
    """Ignore number padding without collapsing manufacturer prefixes."""
    match = re.fullmatch(r"((?:h_\d+)?[a-z0-9]*[a-z][a-z0-9]*?)[-_]?(\d+)", code.lower())
    return f"{match.group(1)}:{int(match.group(2))}" if match else code.lower()


def trailer_series_key(code):
    match = re.fullmatch(r"(?:(?:h_\d+|\d+))?([a-z]+)[-_]?(\d+)", code)
    return (match.group(1), int(match.group(2))) if match else None


def dmm_mapped_codes(code):
    """Derive viewer-compatible manufacturer CIDs from a verified bare series."""
    match = re.fullmatch(r"([a-z]+)[-_]?(\d+)", code)
    if not match:
        return ()
    letters, number = match.groups()
    prefix = DMM_SERIES_PREFIX_MAP.get(letters)
    if not prefix:
        return ()
    number = int(number)
    return tuple(dict.fromkeys((f"{prefix}{letters}{number:05d}", f"{prefix}{letters}{number}")))


class TrailerService:
    def __init__(self, data_dir):
        self.directory = Path(data_dir) / "trailer_media"
        self.opener = urllib.request.build_opener(TrailerRedirect())
        self.cache = OrderedDict()
        self.assets = OrderedDict()
        self.lock = Lock()
        self.inflight = {}
        # One bounded pool for all works avoids accumulating per-request threads
        # when a source or DNS lookup is slow.
        self.probe_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="trailer-probe")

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

    def dmm_preview(self, code, deadline, cancelled=None):
        """Try the official player's MP4 for a validated catalogue CID."""
        state = "missing"
        for service, floor in (("digital", "videoa"), ("digital", "videoc"), ("mono", "dvd")):
            if cancelled and cancelled.is_set():
                return None, "unavailable"
            url = (f"https://{DMM_HOST}/service/digitalapi/-/html5_player/=/cid={code}/"
                   f"mtype=AhRVVwUGWgI_/service={service}/floor={floor}/mode=part/")
            request = urllib.request.Request(url, headers={**DMM_HEADERS, "Cookie": "age_check_done=1;"})
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None, "unavailable"
            try:
                with self.opener.open(request, timeout=min(3, remaining)) as response:
                    if response.status != 200:
                        state = "unavailable"
                        continue
                    html = response.read(1024 * 1024).decode("utf-8", "replace")
                match = re.search(r"\bconst\s+args\s*=\s*(\{.*?\})\s*;", html, re.S)
                if not match:
                    state = "unavailable"
                    continue
                info = json.loads(match.group(1))
                if not isinstance(info, dict):
                    state = "unavailable"
                    continue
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
                    state = "unavailable"
                    continue
                if not allowed_url(media) or not (urlsplit(media).hostname or "").endswith(".dmm.co.jp"):
                    return None, "unavailable"
                if cancelled and cancelled.is_set():
                    return None, "unavailable"
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None, "unavailable"
                with self.opener.open(urllib.request.Request(media, headers={**DMM_HEADERS, "Range": "bytes=0-0"}), timeout=min(3, remaining)) as response:
                    kind = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
                    if response.status in (200, 206) and kind in ("video/mp4", "application/octet-stream", "binary/octet-stream"):
                        return {"state": "available", "source": "online", "kind": "video", "provider": "dmm", "url": media}, "available"
                state = "unavailable"
            except urllib.error.HTTPError as error:
                if error.code not in (404, 410):
                    return None, "unavailable"
            except (OSError, ValueError, json.JSONDecodeError):
                return None, "unavailable"
        return None, state

    def probe_media(self, url, kind, provider, deadline):
        if not allowed_url(url):
            return None, "unavailable"
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None, "unavailable"
        headers = dict(MGS_HEADERS if (urlsplit(url).hostname or "").endswith(".mgstage.com") else HEADERS)
        if kind == "video":
            headers["Range"] = "bytes=0-0"
        try:
            with self.opener.open(urllib.request.Request(url, headers=headers), timeout=min(3, remaining)) as response:
                media_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
                valid_video = kind == "video" and media_type in ("video/mp4", "application/octet-stream", "binary/octet-stream")
                valid_hls = kind == "hls" and response.read(16).lstrip(b"\xef\xbb\xbf").startswith(b"#EXTM3U")
                if response.status in (200, 206) and (valid_video or valid_hls):
                    return {"state": "available", "source": "online", "kind": kind, "provider": provider, "url": url}, "available"
        except urllib.error.HTTPError as error:
            return None, "missing" if error.code in (404, 410) else "unavailable"
        except (OSError, ValueError):
            return None, "unavailable"
        return None, "unavailable"

    def mgs_preview(self, code, deadline, cancelled=None):
        """Look up known MGS series through the official sample player."""
        match = re.fullmatch(r"(?:(\d{3}))?([a-z]{2,6})[-_]?(\d+)", code)
        if not match:
            return None, "missing"
        prefix, letters, number = match.groups()
        mapped = MGS_PREFIX_MAP.get(letters.upper())
        if not mapped or (prefix and not mapped.startswith(prefix)):
            return None, "missing"
        number = int(number)
        candidates = dict.fromkeys((f"{mapped}-{number}", f"{mapped}-{number:03d}", f"{mapped}-{number:04d}"))
        for pid in candidates:
            if cancelled and cancelled.is_set():
                return None, "unavailable"
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None, "unavailable"
            detail = f"https://{MGS_HOST}/product/product_detail/{pid}/"
            try:
                request = urllib.request.Request(detail, headers={**MGS_HEADERS, "Cookie": "adc=1"})
                with self.opener.open(request, timeout=min(3, remaining)) as response:
                    page = response.read(1024 * 1024).decode("utf-8", "replace")
                player = re.search(r"/sampleplayer/sampleplayer\.html/([a-f0-9-]{8,64})", page, re.I)
                if not player:
                    continue
                if cancelled and cancelled.is_set():
                    return None, "unavailable"
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None, "unavailable"
                url = f"https://{MGS_HOST}/sampleplayer/sampleRespons.php?pid={player.group(1)}"
                headers = {**MGS_HEADERS, "Referer": detail, "Cookie": "adc=1", "X-Requested-With": "XMLHttpRequest"}
                with self.opener.open(urllib.request.Request(url, headers=headers), timeout=min(3, remaining)) as response:
                    data = json.loads(response.read(1024 * 1024))
                media = data.get("url", "") if isinstance(data, dict) else ""
                if not isinstance(media, str):
                    return None, "unavailable"
                media = re.sub(r"\.ism/request\?.+$", ".mp4", media)
                if media.startswith("http://sample.mgstage.com/"):
                    media = "https://" + media[len("http://"):]
                if (urlsplit(media).hostname or "") != "sample.mgstage.com":
                    return None, "unavailable"
                if cancelled and cancelled.is_set():
                    return None, "unavailable"
                return self.probe_media(media, "video", "mgs", deadline)
            except urllib.error.HTTPError as error:
                if error.code not in (404, 410):
                    return None, "unavailable"
            except (OSError, ValueError, json.JSONDecodeError):
                return None, "unavailable"
        return None, "missing"

    def javtrailers_page(self, code, deadline, cancelled=None):
        """Resolve the page only when its predictable CDN paths miss."""
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None, "unavailable"
        try:
            request = urllib.request.Request(f"https://javtrailers.com/video/{code}", headers=HEADERS)
            with self.opener.open(request, timeout=min(3, remaining)) as response:
                page = html.unescape(response.read(1024 * 1024).decode("utf-8", "replace").replace("\\/", "/"))
            match = re.search(r'''https://(?:media\.javtrailers\.com/(?:hlsvideo|litevideo)/|sample\.mgstage\.com/)[^\s"'<>\\]+''', page)
            if not match:
                return None, "missing"
            url = match.group(0)
            kind = "hls" if urlsplit(url).path.lower().endswith(".m3u8") else "video"
            if kind == "video" and not urlsplit(url).path.lower().endswith(".mp4"):
                return None, "unavailable"
            if cancelled and cancelled.is_set():
                return None, "unavailable"
            return self.probe_media(url, kind, "javtrailers", deadline)
        except urllib.error.HTTPError as error:
            return None, "missing" if error.code in (404, 410) else "unavailable"
        except (OSError, ValueError):
            return None, "unavailable"

    def rewrite_hls(self, work_id, manifest, base_url, root_url=None):
        """Keep playlist resources on the authenticated same-origin gateway."""
        if not allowed_url(base_url) or not manifest.lstrip("\ufeff").startswith("#EXTM3U") or len(manifest) > 1024 * 1024:
            raise ValueError("invalid playlist")

        def resource(reference):
            url = urljoin(base_url, reference)
            if not allowed_url(url):
                raise ValueError("invalid playlist resource")
            token = secrets.token_hex(16)
            with self.lock:
                self.assets[token] = (str(work_id), url, root_url or base_url, time.monotonic() + 1800)
                while len(self.assets) > 8192:
                    self.assets.popitem(last=False)
            return f"/api/avdanyu/works/{work_id}/trailer/asset/{token}"

        lines = []
        for line in manifest.splitlines():
            if line.startswith("#"):
                line = re.sub(r'URI="([^"]+)"', lambda match: 'URI="' + resource(match.group(1)) + '"', line)
                if re.search(r'URI=(?!")', line):
                    raise ValueError("unsupported playlist resource")
            elif line.strip():
                line = resource(line.strip())
            lines.append(line)
        return "\n".join(lines) + "\n"

    def hls_asset(self, work_id, token):
        with self.lock:
            asset = self.assets.get(token)
            if not asset or asset[0] != str(work_id) or asset[3] <= time.monotonic():
                return None
            self.assets.move_to_end(token)
            return asset[1], asset[2]

    def resolve(self, work, codes=None):
        codes = trailer_codes(work) if codes is None else codes
        try:
            local = self.local_file(codes)
        except OSError:
            return {"state": "unavailable"}
        if local:
            return {"state": "available", "source": "local", "path": local}
        # Distinguish an actual recorded CID from a manufacturer CID derived
        # from a bare number. Derived codes must not suppress that bare number.
        explicit = {trailer_series_key(code) for code in trailer_codes(work) if re.fullmatch(r"(?:h_\d+|\d+)[a-z]+[-_]?\d+", code)}
        online = tuple(code for code in codes if "-" not in code and not code.startswith("mgs_")
                       and not (re.fullmatch(r"[a-z]+_?\d+", code) and trailer_series_key(code) in explicit))[:4]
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
        cancelled = Event()

        def check_provider(provider):
            provider_state = "missing"
            for index, code in enumerate(online):
                if cancelled.is_set():
                    break
                now = time.monotonic()
                remaining = deadline - now
                if remaining <= 0:
                    provider_state = "unavailable"
                    break
                # Reserve time for later CIDs instead of letting the first one
                # consume the complete budget with slow alternate player floors.
                code_deadline = now + remaining / (len(online) - index)
                if provider == "dmm":
                    attempts = ((self.dmm_preview, (code, code_deadline, cancelled)),)
                elif provider == "mgs":
                    attempts = ((self.mgs_preview, (code, code_deadline, cancelled)),)
                else:
                    attempts = (
                        (self.probe_media, (f"https://{HOST}/litevideo/freepv/{code[0]}/{code[:3]}/{code}/{code}_dmb_w.mp4", "video", "javtrailers", code_deadline)),
                        (self.probe_media, (f"https://{HOST}/hlsvideo/freepv/{code[0]}/{code[:3]}/{code}/playlist.m3u8", "hls", "javtrailers", code_deadline)),
                        (self.javtrailers_page, (code, code_deadline, cancelled)),
                    )
                for attempt, args in attempts:
                    if cancelled.is_set():
                        break
                    found, attempt_state = attempt(*args)
                    if found:
                        return found, "available"
                    if attempt_state == "unavailable":
                        provider_state = "unavailable"
            return None, provider_state

        pending = set()
        try:
            pending = {self.probe_pool.submit(check_provider, provider) for provider in ("dmm", "mgs", "javtrailers")}
            while pending:
                done, pending = wait(pending, timeout=max(0, deadline - time.monotonic()), return_when=FIRST_COMPLETED)
                if not done:
                    state = "unavailable"
                    break
                for future in done:
                    try:
                        found, attempt_state = future.result()
                    except Exception:
                        found, attempt_state = None, "unavailable"
                    if found:
                        result = found
                        break
                    if attempt_state == "unavailable":
                        state = "unavailable"
                if result:
                    break
        except Exception:
            result = {"state": "unavailable"}
        finally:
            cancelled.set()
            for future in pending:
                future.cancel()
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
        headers = dict(DMM_HEADERS if host.endswith(".dmm.co.jp") else MGS_HEADERS if host == "sample.mgstage.com" else HEADERS)
        if range_header:
            headers["Range"] = range_header
        return self.opener.open(urllib.request.Request(url, headers=headers), timeout=30)

    def invalidate(self, url):
        with self.lock:
            keys = [key for key, (_, value) in self.cache.items() if value.get("url") == url]
            for key in keys:
                self.cache.pop(key, None)
