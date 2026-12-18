#!/usr/bin/env python3
"""Read-only catalogue API for the local avdanyu data files."""

import argparse
import json
import logging
import os
import re
import sqlite3
import unicodedata
from contextlib import closing
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


LOG = logging.getLogger("avdanyu_catalogue")


class CatalogueError(Exception):
    pass


def normalise(value):
    return unicodedata.normalize("NFKC", str(value or "")).lower().strip()


def code_key(value):
    """Use the existing avdanyu index's number-variant matching rules."""
    value = re.sub(r"[^a-z0-9]", "", normalise(value))
    value = re.sub(r"^h\d+", "", value)
    value = re.sub(r"^\d+(?=[a-z])", "", value)
    match = re.fullmatch(r"([a-z]+)(\d+)v?", value)
    return match.group(1) + str(int(match.group(2))) if match else value


def display_code(work):
    """Match the original viewer's displayed catalogue-number preference."""
    raw = ""
    for field in ("makerCode", "code", "deliveryCode", "widgetCode"):
        value = work.get(field)
        if isinstance(value, str) and value.strip():
            candidate = value.splitlines()[0].strip()
            if candidate:
                raw = candidate
                break
    if not raw:
        return ""
    fc2 = re.fullmatch(r"fc2[_-]?ppv[_-]?(\d+)", raw, re.I)
    if fc2:
        return "FC2-PPV-" + fc2.group(1)
    prefixed = re.fullmatch(r"\d{1,4}([a-z]{2,}-\d+[a-z]?)", raw, re.I)
    if prefixed:
        return prefixed.group(1).upper()
    if "-" in raw:
        return raw.upper()
    clean = re.sub(r"^h_\d+([a-z]+)", r"\1", raw, flags=re.I)
    clean = re.sub(r"^\d+([a-z]+)", r"\1", clean, flags=re.I)
    match = re.fullmatch(r"([a-z]+)(\d+)([a-z]?)", clean, re.I)
    if not match:
        return raw.upper()
    digits = match.group(2).lstrip("0") or "0"
    if match.group(2).startswith("0") and len(digits) < 3:
        digits = digits.zfill(3)
    return f"{match.group(1).upper()}-{digits}{match.group(3).upper()}"


def text(value):
    if isinstance(value, dict):
        value = value.get("text", "")
    return value.strip() if isinstance(value, str) else ""


def cover_url(value):
    value = text(value)
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
            return ""
        return value
    except ValueError:
        return ""


def read_only_connection(path):
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)


def db_fingerprint(path):
    result = []
    for candidate in (path, Path(f"{path}-wal")):
        try:
            stat = candidate.stat()
            result.append((stat.st_mtime_ns, stat.st_size))
        except FileNotFoundError:
            result.append(None)
    return tuple(result)


@lru_cache(maxsize=8)
def month_works(path, month, _fingerprint):
    with closing(read_only_connection(Path(path))) as conn:
        row = conn.execute("SELECT data FROM months WHERE month = ?", (month,)).fetchone()
    if not row:
        raise CatalogueError("作品索引与原始数据库不一致，请检查数据文件。")
    data = json.loads(row[0])
    works = data.get("works") if isinstance(data, dict) else None
    if not isinstance(works, list):
        raise CatalogueError("作品数据库格式不正确。")
    return works


class Catalogue:
    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        self.source = self.data_dir / "avdanyu.db"
        self.index = self.data_dir / "avdanyu-index.db"
        self.translations_path = self.data_dir / "translations.json"
        for path in (self.source, self.index):
            if not path.is_file():
                raise CatalogueError(f"缺少数据库文件：{path.name}")
        self.translations = {}
        if self.translations_path.is_file():
            with self.translations_path.open(encoding="utf-8") as file:
                translations = json.load(file)
            if not isinstance(translations, dict):
                raise CatalogueError("翻译数据格式不正确。")
            self.translations = {k: v for k, v in translations.items() if isinstance(k, str) and isinstance(v, str)}
        self.translated_search = [(title, normalise(value)) for title, value in self.translations.items()]

    def work_from_row(self, row, fingerprint):
        work_id, month, ordinal = row
        works = month_works(str(self.source.resolve()), month, fingerprint)
        if ordinal < 0 or ordinal >= len(works) or not isinstance(works[ordinal], dict):
            raise CatalogueError("作品索引与原始数据库不一致，请检查数据文件。")
        work = works[ordinal]
        original_title = text(work.get("title"))
        genres = work.get("genres")
        if isinstance(genres, list):
            genres = [text(item.get("name")) if isinstance(item, dict) else text(item) for item in genres]
        elif isinstance(genres, str):
            genres = [text(genres)]
        else:
            genres = []
        return {
            "id": str(work_id),
            "code": display_code(work),
            "title": self.translations.get(original_title) or original_title,
            "original_title": original_title,
            "cover": cover_url(work.get("cover")),
            "date": text(work.get("releaseDate")) or text(work.get("date")),
            "delivery_date": text(work.get("deliveryDate")),
            "duration": text(work.get("duration")),
            "actresses": text(work.get("actresses")),
            "actors": text(work.get("maleActors")),
            "director": text(work.get("director")),
            "series": text(work.get("series")),
            "maker": text(work.get("maker")),
            "label": text(work.get("label")),
            "genres": [item for item in genres if item],
        }

    def list_works(self, page=1, page_size=36, query="", year=""):
        if not 1 <= page <= 1_000_000 or not 1 <= page_size <= 100:
            raise ValueError("分页参数无效。")
        query = query.strip()
        if len(query) > 200:
            raise ValueError("搜索内容过长。")
        if year and not re.fullmatch(r"[0-9]{4}", year):
            raise ValueError("年份格式无效。")
        conditions, values = [], []
        if year:
            conditions.append("w.month >= ? AND w.month < ?")
            values.extend((f"{year}-01", f"{int(year) + 1:04d}-01"))
        for term in query.split():
            normal = normalise(term)
            if not normal:
                continue
            escaped = normal.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            translated_titles = [title for title, translated in self.translated_search if normal in translated]
            alternatives = ["w.search_text LIKE ? ESCAPE '\\'", "w.title IN (SELECT value FROM json_each(?))"]
            values.extend((f"%{escaped}%", json.dumps(translated_titles, ensure_ascii=False)))
            if re.search(r"[a-z]", normal) and re.search(r"\d", normal):
                alternatives.append("w.id IN (SELECT work_id FROM work_codes WHERE code_key = ?)")
                values.append(code_key(normal))
            conditions.append("(" + " OR ".join(alternatives) + ")")
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        with closing(read_only_connection(self.index)) as conn:
            total = conn.execute(f"SELECT count(*) FROM works w{where}", values).fetchone()[0]
            rows = conn.execute(
                f"SELECT w.id, w.month, w.ord FROM works w{where} "
                "ORDER BY COALESCE(NULLIF(w.date, ''), NULLIF(w.delivery_date, ''), '') DESC, w.id DESC "
                "LIMIT ? OFFSET ?",
                [*values, page_size, (page - 1) * page_size],
            ).fetchall()
            years = [row[0] for row in conn.execute(
                "SELECT DISTINCT substr(month, 1, 4) FROM works WHERE length(month) = 7 ORDER BY 1 DESC"
            )]
        fingerprint = db_fingerprint(self.source)
        items = [self.work_from_row(row, fingerprint) for row in rows]
        return {"items": items, "total": total, "page": page, "page_size": page_size, "years": years}

    def get_work(self, work_id):
        with closing(read_only_connection(self.index)) as conn:
            row = conn.execute("SELECT id, month, ord FROM works WHERE id = ?", (work_id,)).fetchone()
        if row is None:
            return None
        return self.work_from_row(row, db_fingerprint(self.source))


def make_handler(catalogue):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _format, *_args):
            # Search terms may be private; do not put request URLs in logs.
            pass

        def respond(self, status, value):
            body = json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            request = urlsplit(self.path)
            try:
                if request.path == "/api/avdanyu/works":
                    params = parse_qs(request.query)
                    first = lambda key, default="": params.get(key, [default])[0]
                    result = catalogue.list_works(
                        page=int(first("page", "1")), page_size=int(first("page_size", "36")),
                        query=first("q"), year=first("year"),
                    )
                    self.respond(200, result)
                    return
                match = re.fullmatch(r"/api/avdanyu/works/([0-9]+)", request.path)
                if match:
                    work_id = int(match.group(1))
                    work = catalogue.get_work(work_id) if work_id <= 2**63 - 1 else None
                    self.respond(200, {"item": work}) if work else self.respond(404, {"error": "作品不存在。"})
                    return
                self.respond(404, {"error": "接口不存在。"})
            except (CatalogueError, sqlite3.Error, OSError, json.JSONDecodeError):
                LOG.exception("Catalogue request failed")
                self.respond(503, {"error": "作品数据暂不可用，请检查数据库及索引。"})
            except ValueError:
                self.respond(400, {"error": "请求参数无效。"})

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default=os.environ.get("AVDANYU_DATA_DIR", "/data"))
    parser.add_argument("--host", default=os.environ.get("AVDANYU_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("AVDANYU_PORT", "8090")))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        catalogue = Catalogue(args.data_dir)
    except (CatalogueError, OSError, json.JSONDecodeError) as error:
        parser.error(str(error))
    ThreadingHTTPServer((args.host, args.port), make_handler(catalogue)).serve_forever()


if __name__ == "__main__":
    main()
