"""Read-only synchronization of the public LTX community pool.

The pool is fetched as a full snapshot, so remote removals are reflected even
if the NAS has been offline. Previously downloaded snapshots are retained.
"""

import json
import logging
import os
import re
import threading
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

POOL_URL = "https://ltx-pool.98t.workers.dev/api/sync"
MAX_RESPONSE = 32 * 1024 * 1024
MAX_LINK = 8192
LOG = logging.getLogger("avdanyu_community")


class PoolError(Exception):
    pass


def valid_link(value):
    if not isinstance(value, str) or len(value) > MAX_LINK or any(ord(c) < 32 for c in value):
        return False
    low = value.lower()
    return low.startswith("magnet:?") or low.startswith("ed2k://|file|")


def parse_pool(data):
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise PoolError("公共池返回的数据格式不正确。")
    rows = data["items"]
    if len(rows) > 200_000:
        raise PoolError("公共池数据过大，未进行更新。")
    deleted = data.get("deleted", [])
    if not isinstance(deleted, list):
        raise PoolError("公共池撤回记录格式不正确。")
    removed = {item.get("link") for item in deleted if isinstance(item, dict) and isinstance(item.get("link"), str)}
    items = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        code = row.get("code")
        links = row.get("links", [])
        if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{3,80}", code.strip()):
            continue
        if not isinstance(links, list):
            continue
        if isinstance(row.get("link"), str):
            links = [*links, row["link"]]
        safe = [link for link in links if valid_link(link) and link not in removed]
        if safe:
            items.setdefault(code.strip().upper(), set()).update(safe)
    if rows and not items:
        raise PoolError("公共池数据无法识别，已保留上次结果。")
    return {code: sorted(links) for code, links in items.items()}


def parse_reports(data):
    reported = data.get("reported", [])
    if not isinstance(reported, list):
        raise PoolError("公共池举报记录格式不正确。")
    result = {}
    for row in reported:
        if not isinstance(row, dict) or not valid_link(row.get("link")):
            continue
        try:
            count = int(row.get("count") or 0)
        except (TypeError, ValueError, OverflowError):
            raise PoolError("公共池举报计数格式不正确。")
        if 0 < count <= 1_000_000:
            result[row["link"]] = count
    return result


def parse_response(data):
    if not isinstance(data, dict) or data.get("ok") is not True:
        raise PoolError("公共池报告同步失败，已保留上次结果。")
    rows, count, cursor = data.get("items"), data.get("count"), data.get("sync_cursor")
    if not isinstance(rows, list) or type(count) is not int or count != len(rows) or type(cursor) is not int or cursor < 0:
        raise PoolError("公共池响应不完整，已保留上次结果。")
    return parse_pool(data), parse_reports(data)


class PoolRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.hostname != "ltx-pool.98t.workers.dev":
            raise PoolError("公共池返回了不受支持的跳转地址。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_pool():
    request = urllib.request.Request(POOL_URL, headers={"Accept": "application/json", "User-Agent": "AV-Atlas/1.0"})
    try:
        with urllib.request.build_opener(PoolRedirect).open(request, timeout=30) as response:
            final = urlsplit(response.geturl())
            if final.scheme != "https" or final.hostname != "ltx-pool.98t.workers.dev":
                raise PoolError("公共池返回了不受支持的跳转地址。")
            body = response.read(MAX_RESPONSE + 1)
    except urllib.error.HTTPError as error:
        raise PoolError(f"公共池请求失败（HTTP {error.code}），请检查 NAS 网络。") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise PoolError("无法连接公共池，请检查 NAS 网络；上次数据仍保留。") from error
    if len(body) > MAX_RESPONSE:
        raise PoolError("公共池响应过大，未进行更新。")
    try:
        return json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise PoolError("公共池响应不是有效的 JSON。") from error


class CommunityPool:
    def __init__(self, data_dir, code_key, strict_code_key):
        self.directory = Path(data_dir) / ".av-atlas" / "community"
        self.code_key, self.strict_code_key = code_key, strict_code_key
        self.lock = threading.RLock()
        self.items = None
        self.reports = {}
        self.updated_at = ""
        self.running = False
        self.message = "尚未同步公共池，仍使用原有索引。"
        self.cached = None
        self._load()

    def _load(self):
        if not self.directory.is_dir():
            return
        # Incomplete writes have a .pending suffix and are never loaded.
        for path in sorted(self.directory.glob("*.json"), reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("items"), dict):
                    continue
                items = parse_pool({"items": [{"code": code, "links": links} for code, links in data["items"].items()]})
                raw_reports = data.get("reports", {})
                if not isinstance(raw_reports, dict):
                    continue
                reports = parse_reports({"reported": [{"link": link, "count": count} for link, count in raw_reports.items()]})
                self.items, self.updated_at = items, str(data.get("updated_at", ""))
                self.reports = reports
                self.message = "已加载上次同步的公共池数据。"
                return
            except (OSError, ValueError, PoolError):
                continue

    def status(self):
        with self.lock:
            return {"running": self.running, "available": self.items is not None,
                    "works": len(self.items or {}), "updated_at": self.updated_at, "message": self.message}

    def start(self):
        with self.lock:
            if self.running:
                raise PoolError("公共池正在同步，请稍后再试。")
            self.running = True
            self.message = "正在获取公共池数据…"
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            items, reports = parse_response(fetch_pool())
            with self.lock:
                previous = len(self.items or {})
            if previous and (not items or (previous >= 100 and len(items) * 10 < previous)):
                raise PoolError("公共池数量异常减少，已保留上次结果，请稍后重试。")
            now = datetime.now(timezone.utc)
            stamp = now.strftime("%Y%m%dT%H%M%S.%fZ") + "-" + uuid.uuid4().hex
            self.directory.mkdir(parents=True, exist_ok=True)
            pending = self.directory / (stamp + ".pending")
            final = self.directory / (stamp + ".json")
            updated_at = now.isoformat()
            with pending.open("x", encoding="utf-8") as file:
                json.dump({"version": 1, "updated_at": updated_at, "items": items, "reports": reports}, file, ensure_ascii=False)
                file.flush()
                os.fsync(file.fileno())
            os.rename(pending, final)
            with self.lock:
                self.items, self.reports, self.updated_at, self.cached = items, reports, updated_at, None
                self.message = f"同步完成，公共池收录 {len(items)} 个番号。"
        except (PoolError, OSError, ValueError) as error:
            with self.lock:
                self.message = str(error) if isinstance(error, PoolError) else "保存公共池失败，请检查数据目录的读写权限和可用空间。"
        except Exception:
            LOG.exception("Community update failed")
            with self.lock:
                self.message = "公共池同步发生异常，已保留上次结果。"
        finally:
            with self.lock:
                self.running = False

    def work_ids(self, conn, fingerprint):
        with self.lock:
            if self.items is None:
                return None
            if self.cached and self.cached[0] == fingerprint:
                return self.cached[1]
            exact, broad = {}, {}
            for work_id, token in conn.execute("SELECT work_id, code_token FROM work_codes"):
                key = self.strict_code_key(token)
                exact.setdefault(key, set()).add(work_id)
                broad.setdefault(self.code_key(token), set()).add(work_id)
            by_work = {}
            filter_ids = set()
            for code, links in self.items.items():
                loose_key = self.code_key(code)
                loose_matches = broad.get(loose_key)
                if not loose_matches:
                    loose_matches = broad.get(re.sub(r"[a-z]$", "", loose_key), ())
                filter_ids.update(loose_matches)
                key = self.strict_code_key(code)
                if not key:
                    continue
                matches = exact.get(key, set())
                if len(matches) != 1:
                    continue
                for work_id in matches:
                    by_work.setdefault(work_id, []).append({"code": code, "links": links, "reported": {link: self.reports[link] for link in links if link in self.reports}})
            self.cached = (fingerprint, frozenset(filter_ids), by_work)
            return self.cached[1]

    def entries_for_work(self, conn, fingerprint, work_id):
        with self.lock:
            if self.work_ids(conn, fingerprint) is None:
                return None
            return list(self.cached[2].get(work_id, ()))
