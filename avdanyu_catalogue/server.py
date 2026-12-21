#!/usr/bin/env python3
"""Read-only catalogue API for the local avdanyu data files."""

import argparse
import json
import logging
import os
import re
import sqlite3
import unicodedata
import urllib.error
from collections import defaultdict
from contextlib import closing
from functools import lru_cache
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlsplit

from trailers import TrailerService, dmm_mapped_codes, trailer_codes, trailer_key
from community import CommunityPool, PoolError
from month_crawler import CrawlError
from month_updates import MonthUpdates, UpdateError
from dedupe_index import work_identity as source_work_identity


LOG = logging.getLogger("avdanyu_catalogue")
CAST_MODES = {"1v1": 1, "1vN": 2, "Nv1": 4, "NvN": 8, "femaleOnly": 16, "pov": 32}
LOCAL_RELEASE_MARKER = r"(?:LTX|CHS|CHT|CH|C|(?:CD|DISC|PART)\d+|(?:HD|FHD|UHD|HDR|HEVC|AVC)\d*)"
RELATION_FILTERS = {
    "actress": ("work_people", "role", "actress"),
    "actor": ("work_people", "role", "actor"),
    "director": ("work_entities", "type", "director"),
    "maker": ("work_entities", "type", "maker"),
    "label": ("work_entities", "type", "label"),
    "series": ("work_entities", "type", "series"),
    "genre": ("work_entities", "type", "genre"),
}


class CatalogueError(Exception):
    pass


class LtxIndexUnavailable(CatalogueError):
    pass


class PersonNotFound(Exception):
    pass


class AmbiguousWork(Exception):
    pass


def normalise(value):
    return unicodedata.normalize("NFKC", str(value or "")).lower().strip()


def like_value(value):
    return normalise(value).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def ltx_index_ready(conn):
    """Trust a saved mapping only when it was built for this works index."""
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('ltx_map', 'meta')")}
    if tables != {"ltx_map", "meta"}:
        return False
    meta = dict(conn.execute("SELECT k, v FROM meta WHERE k IN ('built_at', 'ltx_map_stamp')"))
    built = meta.get("built_at", "")
    stamp = meta.get("ltx_map_stamp", "")
    return bool(isinstance(built, str) and built and isinstance(stamp, str) and stamp.endswith(f":{built}:v3"))


def code_key(value):
    """Use the existing avdanyu index's number-variant matching rules."""
    value = re.sub(r"[^a-z0-9]", "", normalise(value))
    value = re.sub(r"^h\d+", "", value)
    value = re.sub(r"^\d+(?=[a-z])", "", value)
    match = re.fullmatch(r"([a-z]+)(\d+)v?", value)
    return match.group(1) + str(int(match.group(2))) if match else value


def normalise_code(value):
    value = unicodedata.normalize("NFKC", str(value or "")).strip().upper()
    return value.translate(str.maketrans({"－": "-", "﹣": "-", "–": "-", "—": "-", "＿": "_"}))


def strict_code_key(value):
    """Comparison key that preserves prefixes, suffixes and multipart dates."""
    value = normalise_code(value)
    if not value:
        return ""
    suffix = re.search(rf"(?:[-_. ]+{LOCAL_RELEASE_MARKER})+$", value)
    if suffix and suffix.start() > 0:
        base = strict_code_key(value[:suffix.start()])
        markers = re.findall(r"[A-Z0-9]+", suffix.group())
        return base + ":RELEASE:" + ":".join(markers)
    attached = re.search(r"(?<=\d)(?:LTX|CH|C)$", value)
    if attached:
        return strict_code_key(value[:attached.start()]) + ":ATTACHED:" + attached.group()
    fc2 = re.fullmatch(r"FC2[-_. ]*(?:PPV)?[-_. ]*(\d+)", value)
    if fc2:
        return f"FC2:PPV:{int(fc2.group(1))}"
    date_code = re.fullmatch(r"(\d{6})[-_](\d{2,4})", value)
    if date_code:
        return f"DATE:{date_code.group(1)}:{date_code.group(2)}"
    standard = re.fullmatch(r"([A-Z]+)[-_. ]*(\d+)([A-Z]?)", value)
    if not standard:
        standard = re.fullmatch(r"([A-Z0-9]*[A-Z][A-Z0-9]*)[-_. ]+(\d+)([A-Z]?)", value)
    if standard:
        return f"CODE:{standard.group(1)}:{int(standard.group(2))}:{standard.group(3)}"
    return "RAW:" + value


def local_code_candidates(value):
    """Try the complete identifier before removing known release markers."""
    value = normalise_code(value)
    keys = []
    while value:
        key = strict_code_key(value)
        if key and key not in keys:
            keys.append(key)
        suffix = re.search(rf"(?:[-_. ]+{LOCAL_RELEASE_MARKER}|(?<=\d)(?:LTX|CH|C))$", value)
        if not suffix:
            break
        value = value[:suffix.start()].strip()
    return tuple(keys)


@lru_cache(maxsize=2)
def local_associations(index_path, _fingerprint, local_codes):
    """Resolve local numbers conservatively; ambiguous catalogue matches stay unassigned."""
    representatives = defaultdict(list)
    for code in local_codes:
        keys = local_code_candidates(code)
        if keys:
            representatives[keys].append(code)
    if not representatives:
        return frozenset(), (), (), {}
    lookup_keys = {key for keys in representatives for key in keys}
    candidates = defaultdict(set)
    with closing(read_only_connection(Path(index_path))) as conn:
        # The catalogue's search key deliberately collapses prefixes and does
        # not group all zero-padding variants. Scan the read-only code index
        # once per snapshot and verify using the stricter presence key instead.
        rows = conn.execute("SELECT work_id, code_token FROM work_codes")
        for work_id, token in rows:
            key = strict_code_key(token)
            if key in lookup_keys:
                candidates[key].add(work_id)
    matched, unmatched, ambiguous, by_work = set(), [], [], defaultdict(list)
    for keys, codes in representatives.items():
        refs = next((candidates[key] for key in keys if key in candidates), set())
        if len(refs) == 1:
            work_id = next(iter(refs))
            matched.add(work_id)
            by_work[work_id].extend(codes)
        elif refs:
            ambiguous.extend(codes)
        else:
            unmatched.extend(codes)
    return frozenset(matched), tuple(unmatched), tuple(ambiguous), {key: tuple(value) for key, value in by_work.items()}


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


def clean_code(value):
    value = text(value)
    return value.splitlines()[0].strip() if value else ""


def cover_url(value):
    value = text(value)
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
            return ""
        return value
    except ValueError:
        return ""


def stable_id(prefix, value):
    return prefix + sha256(value.encode("utf-8")).hexdigest()


def work_identity(work, work_key):
    """Combine the source with this work's own code, not a mutable SQLite row ID."""
    url = cover_url(work.get("url"))
    source = ""
    if url:
        path = urlsplit(url).path
        # An archive or home page may contain many unrelated works.
        if path not in ("", "/") and not re.fullmatch(r"/\d{4}/\d{1,2}/?", path):
            source = "url:" + url
    post_id = work.get("postId")
    if not source and isinstance(post_id, (str, int)) and not isinstance(post_id, bool) and str(post_id).strip():
        source = "post:" + str(post_id).strip()
    if not source:
        return "key:" + work_key
    for field in ("code", "deliveryCode", "makerCode", "widgetCode"):
        value = work.get(field)
        if isinstance(value, str) and value.strip():
            # Preserve prefixes and zeroes: fuzzy search equivalence is not identity.
            number = re.sub(r"[^a-z0-9]", "", normalise(value.splitlines()[0]))
            if number:
                return source + "\0number:" + number
    return source + "\0key:" + work_key


def primary_work_id(work):
    return stable_id("w1_", work_identity(work, source_work_identity(work)))


def read_only_connection(path):
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)


def db_fingerprint(path):
    result = []
    for candidate in (path, Path(f"{path}-wal")):
        try:
            stat = candidate.stat()
            result.append((stat.st_ino, stat.st_mtime_ns, stat.st_size))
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
    def __init__(self, data_dir, assets_dir=None, community=None, trailers=None):
        version_dir = Path(data_dir)
        self.data_dir = Path(assets_dir) if assets_dir is not None else version_dir
        self.source = version_dir / "avdanyu.db"
        self.index = version_dir / "avdanyu-index.db"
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
        self._indexes = None
        self._indexes_lock = Lock()
        self._local_lock = Lock()
        self.trailers = trailers if trailers is not None else TrailerService(self.data_dir)
        self.community = community if community is not None else CommunityPool(self.data_dir, code_key, strict_code_key)

    def identity_indexes(self):
        """Build read-only lookup maps; SQLite row IDs are only temporary references."""
        with self._indexes_lock:
            fingerprint = (db_fingerprint(self.source), db_fingerprint(self.index))
            if self._indexes and self._indexes[0] == fingerprint:
                return self._indexes

            groups = defaultdict(list)
            people = {}
            with closing(read_only_connection(self.index)) as index, closing(read_only_connection(self.source)) as source:
                month, works = None, None
                rows = index.execute("SELECT id, month, ord, work_key FROM works ORDER BY month, ord")
                for work_id, current_month, ordinal, work_key in rows:
                    if current_month != month:
                        month = current_month
                        row = source.execute("SELECT data FROM months WHERE month = ?", (month,)).fetchone()
                        if not row:
                            raise CatalogueError("作品索引与原始数据库不一致，请检查数据文件。")
                        data = json.loads(row[0])
                        works = data.get("works") if isinstance(data, dict) else None
                    if not isinstance(works, list) or ordinal < 0 or ordinal >= len(works) or not isinstance(works[ordinal], dict):
                        raise CatalogueError("作品索引与原始数据库不一致，请检查数据文件。")
                    primary = stable_id("w1_", work_identity(works[ordinal], work_key))
                    groups[primary].append((work_id, work_key, month, ordinal))
                for role, name_norm, name in index.execute(
                    "SELECT role, name_norm, min(name) FROM work_people "
                    "WHERE role IN ('actress', 'actor') AND name_norm <> '' GROUP BY role, name_norm"
                ):
                    person_id = stable_id("p1_", role + "\0" + name_norm)
                    people[person_id] = {"id": person_id, "name": name, "role": role, "name_norm": name_norm}

            by_row, by_stable = {}, {}

            def add(identifier, refs):
                # Identical records cannot be distinguished safely. Never select one silently.
                by_stable[identifier] = refs[0][0] if len(refs) == 1 else None
                for ref in refs:
                    by_row[ref[0]] = identifier

            for primary, refs in groups.items():
                if len(refs) == 1:
                    add(primary, refs)
                    continue
                # Preserve an ambiguity marker for links made before a duplicate appeared.
                by_stable[primary] = None
                variants = defaultdict(list)
                for ref in refs:
                    variants[stable_id("w1_", primary + "\0" + ref[1])].append(ref)
                for variant, same_key in variants.items():
                    if len(same_key) == 1:
                        add(variant, same_key)
                        continue
                    by_stable[variant] = None
                    distinct = defaultdict(list)
                    for ref in same_key:
                        work = month_works(str(self.source.resolve()), ref[2], fingerprint[0])[ref[3]]
                        content = json.dumps(work, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                        distinct[stable_id("w1_", variant + "\0" + content)].append(ref)
                    for identifier, identical in distinct.items():
                        add(identifier, identical)

            if fingerprint != (db_fingerprint(self.source), db_fingerprint(self.index)):
                raise CatalogueError("数据正在更新，请稍后重试。")
            self._indexes = (fingerprint, by_row, by_stable, people)
            return self._indexes

    def work_from_row(self, row, fingerprint, by_row, people=None, entities=None):
        work_id, month, ordinal = row
        if work_id not in by_row:
            raise CatalogueError("数据正在更新，请稍后重试。")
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
            "id": by_row[work_id],
            "code": display_code(work),
            "title": self.translations.get(original_title) or original_title,
            "original_title": original_title,
            "cover": cover_url(work.get("cover")),
            "date": text(work.get("releaseDate")) or text(work.get("date")),
            "published_date": text(work.get("date")),
            "release_date": text(work.get("releaseDate")),
            "delivery_date": text(work.get("deliveryDate")),
            "delivery_code": clean_code(work.get("deliveryCode")),
            "maker_code": clean_code(work.get("makerCode")),
            "raw_code": clean_code(work.get("code")),
            "duration": text(work.get("duration")),
            "actresses": text(work.get("actresses")),
            "actors": text(work.get("maleActors")),
            "director": text(work.get("director")),
            "series": text(work.get("series")),
            "maker": text(work.get("maker")),
            "label": text(work.get("label")),
            "genres": [item for item in genres if item],
            "source_url": cover_url(work.get("url")),
            "people": people or [],
            "entities": entities or [],
        }

    def list_works(self, page=1, page_size=25, query="", year="", person_id="", code="",
                   actress="", actor="", director="", maker="", label="", series="", genre="",
                   cast_mode="", order="desc", random_seed=0, local_codes=None, only_local=False, only_ltx=False):
        if not 1 <= page <= 1_000_000 or not 1 <= page_size <= 200:
            raise ValueError("分页参数无效。")
        query = query.strip()
        filters = {"actress": actress, "actor": actor, "director": director, "maker": maker,
                   "label": label, "series": series, "genre": genre}
        if any(len(value) > 200 for value in (query, code, *filters.values())):
            raise ValueError("搜索内容过长。")
        if year and not re.fullmatch(r"[0-9]{4}", year):
            raise ValueError("年份格式无效。")
        if person_id and not re.fullmatch(r"p1_[0-9a-f]{64}", person_id):
            raise ValueError("演员标识无效。")
        if cast_mode and cast_mode not in CAST_MODES:
            raise ValueError("人数筛选无效。")
        if order not in ("asc", "desc") or not 0 <= random_seed <= 1_000_000_000:
            raise ValueError("排序参数无效。")
        if only_local and local_codes is None:
            raise ValueError("本地数据尚未扫描。")
        fingerprint, by_row, _, people = self.identity_indexes()
        conditions, values = [], []
        local = None
        if local_codes is not None:
            with self._local_lock:
                local = local_associations(str(self.index.resolve()), fingerprint[1], tuple(sorted(set(local_codes))))
            if only_local:
                conditions.append("w.id IN (SELECT value FROM json_each(?))")
                values.append(json.dumps(sorted(local[0])))
        person = people.get(person_id) if person_id else None
        if person_id and not person:
            raise PersonNotFound()
        if person:
            conditions.append("w.id IN (SELECT work_id FROM work_people WHERE role = ? AND name_norm = ?)")
            values.extend((person["role"], person["name_norm"]))
        if year:
            conditions.append("w.month >= ? AND w.month < ?")
            values.extend((f"{year}-01", f"{int(year) + 1:04d}-01"))
        terms = [query] if query.startswith("=") else query.split()
        for term in terms:
            if term.startswith("="):
                target = normalise(term.lstrip("="))
                if target:
                    conditions.append("w.id IN (SELECT work_id FROM work_people WHERE name_norm = ?)")
                    values.append(target)
                continue
            normal = normalise(term)
            if not normal:
                continue
            escaped = like_value(normal)
            translated_titles = [title for title, translated in self.translated_search if normal in translated]
            alternatives = ["w.search_text LIKE ? ESCAPE '\\'", "w.title IN (SELECT value FROM json_each(?))"]
            values.extend((f"%{escaped}%", json.dumps(translated_titles, ensure_ascii=False)))
            if re.search(r"[a-z]", normal) and re.search(r"\d", normal):
                alternatives.append("w.id IN (SELECT work_id FROM work_codes WHERE code_key = ?)")
                values.append(code_key(normal))
            conditions.append("(" + " OR ".join(alternatives) + ")")
        if code.strip():
            normal_code = code_key(clean_code(code))
            if not normal_code:
                conditions.append("0")
            elif re.search(r"[a-z]", normal_code) and re.search(r"\d", normal_code):
                conditions.append("w.id IN (SELECT work_id FROM work_codes WHERE code_key = ?)")
                values.append(normal_code)
            else:
                conditions.append("w.id IN (SELECT work_id FROM work_codes WHERE code_key LIKE ? ESCAPE '\\')")
                values.append(f"%{like_value(normal_code)}%")
        for key, raw in filters.items():
            table, kind, expected = RELATION_FILTERS[key]
            # An exact name can contain spaces; match it as a single value.
            terms = [raw.strip()] if raw.strip().startswith("=") else raw.split()
            for term in terms:
                exact = term.startswith("=")
                target = term.lstrip("=") if exact else term
                if not target:
                    continue
                comparator = "= ?" if exact else "LIKE ? ESCAPE '\\'"
                conditions.append(f"w.id IN (SELECT work_id FROM {table} WHERE {kind} = ? AND name_norm {comparator})")
                values.extend((expected, normalise(target) if exact else f"%{like_value(target)}%"))
        if cast_mode:
            conditions.append("(w.cast_mask & ?) != 0")
            values.append(CAST_MODES[cast_mode])
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        with closing(read_only_connection(self.index)) as conn:
            ltx_available = ltx_index_ready(conn)
            if only_ltx and not ltx_available:
                raise LtxIndexUnavailable("当前数据快照缺少 LTX 索引。")
            community_ids = self.community.work_ids(conn, fingerprint[1]) if ltx_available else None
            if only_ltx:
                if community_ids is None:
                    conditions.append("w.id IN (SELECT work_id FROM ltx_map WHERE source IN ('official', 'community'))")
                else:
                    conditions.append("(w.id IN (SELECT work_id FROM ltx_map WHERE source = 'official') OR w.id IN (SELECT value FROM json_each(?)))")
                    values.append(json.dumps(sorted(community_ids)))
                where = " WHERE " + " AND ".join(conditions)
            total = conn.execute(f"SELECT count(*) FROM works w{where}", values).fetchone()[0]
            catalogue_total = conn.execute("SELECT count(*) FROM works").fetchone()[0] if conditions else total
            if random_seed:
                ordering = "((w.id * ? + ?) % 2147483647) ASC, w.id ASC"
                multiplier = (random_seed * 1103515245 + 12345) % 2147483647 or 1
                offset = (random_seed * 1664525 + 1013904223) % 2147483647
                sort_values = [multiplier, offset]
            else:
                direction = "ASC" if order == "asc" else "DESC"
                date = "COALESCE(NULLIF(w.date, ''), NULLIF(w.delivery_date, ''), '')"
                empty_last = f"CASE WHEN {date} = '' THEN 1 ELSE 0 END, " if order == "asc" else ""
                ordering = f"{empty_last}{date} {direction}, w.id {direction}"
                sort_values = []
            rows = conn.execute(
                f"SELECT w.id, w.month, w.ord FROM works w{where} "
                f"ORDER BY {ordering} "
                "LIMIT ? OFFSET ?",
                [*values, *sort_values, page_size, (page - 1) * page_size],
            ).fetchall()
            ltx_ids = set()
            if ltx_available and rows:
                placeholders = ",".join("?" for _ in rows)
                sources = "source IN ('official', 'community')" if community_ids is None else "source = 'official'"
                ltx_ids = {row[0] for row in conn.execute(
                    f"SELECT DISTINCT work_id FROM ltx_map WHERE {sources} AND work_id IN ({placeholders})",
                    [row[0] for row in rows],
                )}
                if community_ids is not None:
                    ltx_ids.update(row[0] for row in rows if row[0] in community_ids)
            years = [row[0] for row in conn.execute(
                "SELECT DISTINCT substr(month, 1, 4) FROM works WHERE length(month) = 7 ORDER BY 1 DESC"
            )]
        # Random pages may span hundreds of months. Hydrate each month together,
        # then restore the requested order so the small month cache is effective.
        items = [None] * len(rows)
        for position, row in sorted(enumerate(rows), key=lambda item: item[1][1]):
            items[position] = self.work_from_row(row, fingerprint[0], by_row)
            items[position]["ltx"] = row[0] in ltx_ids
            if local is not None:
                items[position]["local"] = row[0] in local[0]
        if fingerprint != (db_fingerprint(self.source), db_fingerprint(self.index)):
            raise CatalogueError("数据正在更新，请稍后重试。")
        public_person = {key: value for key, value in person.items() if key != "name_norm"} if person else None
        result = {"items": items, "total": total, "catalogue_total": catalogue_total, "page": page,
                  "page_size": page_size, "years": years, "person": public_person, "ltx_available": ltx_available}
        if local is not None:
            result["local_summary"] = {"matched": len(local[0]), "unmatched": len(local[1]), "ambiguous": len(local[2])}
        return result

    def local_report(self, local_codes):
        fingerprint = db_fingerprint(self.index)
        with self._local_lock:
            matched, unmatched, ambiguous, _ = local_associations(
                str(self.index.resolve()), fingerprint, tuple(sorted(set(local_codes)))
            )
        if fingerprint != db_fingerprint(self.index):
            raise CatalogueError("数据正在更新，请稍后重试。")
        return {"matched": len(matched), "unmatched": list(unmatched), "ambiguous": list(ambiguous)}

    def local_work_files(self, work_id, local_codes):
        fingerprint, by_row, by_stable, _ = self.identity_indexes()
        if isinstance(work_id, str):
            if work_id not in by_stable:
                return None
            work_id = by_stable[work_id]
            if work_id is None:
                raise AmbiguousWork()
        if work_id not in by_row:
            return None
        with self._local_lock:
            associations = local_associations(
                str(self.index.resolve()), fingerprint[1], tuple(sorted(set(local_codes)))
            )
        if fingerprint != (db_fingerprint(self.source), db_fingerprint(self.index)):
            raise CatalogueError("数据正在更新，请稍后重试。")
        return {"codes": list(associations[3].get(work_id, ()))}

    def unique_trailer_codes(self, work_id, work):
        fingerprint, _, by_stable, _ = self.identity_indexes()
        if isinstance(work_id, str):
            work_id = by_stable.get(work_id)
        if work_id is None:
            return ()
        safe, derived_codes, matches, coarse_matches = [], [], {}, {}
        codes = trailer_codes(work)
        explicit_prefixes = {code_key(code) for code in codes if re.fullmatch(r"(?:h_\d+|\d+)[a-z]+[-_]?\d+", code)}
        with closing(read_only_connection(self.index)) as conn:
            for code in codes:
                strict = trailer_key(code)
                if strict not in matches:
                    rows = list(conn.execute("SELECT work_id, code_token FROM work_codes WHERE code_key = ?", (code_key(code),)))
                    matches[strict] = {row_id for row_id, token in rows if trailer_key(token) == strict}
                    coarse_matches[code_key(code)] = {row_id for row_id, _ in rows}
                if matches[strict] == {work_id}:
                    # Only derive a manufacturer CID when the bare number is unique
                    # even after stripping manufacturer prefixes from the index.
                    bare = bool(re.fullmatch(r"[a-z]+[-_]?\d+", code))
                    if bare and coarse_matches[code_key(code)] != {work_id}:
                        continue
                    if code not in safe:
                        safe.append(code)
                    for candidate in (() if code_key(code) in explicit_prefixes else dmm_mapped_codes(code)):
                        if candidate not in derived_codes:
                            derived_codes.append(candidate)
        safe.extend(candidate for candidate in derived_codes if candidate not in safe)
        if fingerprint != (db_fingerprint(self.source), db_fingerprint(self.index)):
            raise CatalogueError("数据正在更新，请稍后重试。")
        return tuple(safe)

    def get_work(self, work_id):
        fingerprint, by_row, by_stable, _ = self.identity_indexes()
        if isinstance(work_id, str):
            if work_id not in by_stable:
                return None
            work_id = by_stable[work_id]
            if work_id is None:
                raise AmbiguousWork()
        with closing(read_only_connection(self.index)) as conn:
            row = conn.execute("SELECT id, month, ord FROM works WHERE id = ?", (work_id,)).fetchone()
            person_rows = conn.execute(
                "SELECT role, name, name_norm FROM work_people WHERE work_id = ? ORDER BY rowid", (work_id,)
            ).fetchall() if row else []
            entity_rows = conn.execute(
                "SELECT type, name, name_norm FROM work_entities WHERE work_id = ? ORDER BY rowid", (work_id,)
            ).fetchall() if row else []
        if row is None:
            return None
        seen, people = set(), []
        for role, name, name_norm in person_rows:
            if role not in ("actress", "actor") or not name or not name_norm or (role, name_norm) in seen:
                continue
            seen.add((role, name_norm))
            people.append({"id": stable_id("p1_", role + "\0" + name_norm), "name": name, "role": role})
        seen_entities, entities = set(), []
        for kind, name, name_norm in entity_rows:
            if kind not in ("director", "maker", "label", "series", "genre") or not name or not name_norm or (kind, name_norm) in seen_entities:
                continue
            seen_entities.add((kind, name_norm))
            entities.append({"type": kind, "name": name})
        work = self.work_from_row(row, fingerprint[0], by_row, people, entities)
        if fingerprint != (db_fingerprint(self.source), db_fingerprint(self.index)):
            raise CatalogueError("数据正在更新，请稍后重试。")
        return work

    def community_links(self, work_id):
        fingerprint, by_row, by_stable, _ = self.identity_indexes()
        if isinstance(work_id, str):
            if work_id not in by_stable:
                return None
            work_id = by_stable[work_id]
            if work_id is None:
                raise AmbiguousWork()
        if work_id not in by_row:
            return None
        with closing(read_only_connection(self.index)) as conn:
            entries = self.community.entries_for_work(conn, fingerprint[1], work_id)
        if fingerprint != (db_fingerprint(self.source), db_fingerprint(self.index)):
            raise CatalogueError("数据正在更新，请稍后重试。")
        return {"available": entries is not None, "items": entries or []}


def make_handler(catalogue, updates=None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _format, *_args):
            # Search terms may be private; do not put request URLs in logs.
            pass

        def respond(self, status, value):
            body = json.dumps(value, ensure_ascii=False).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if getattr(self, "command", "GET") != "HEAD":
                    self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                # The gateway or browser has already gone away; do not attempt a
                # second response or report the disconnect as a database error.
                self.close_connection = True
                LOG.debug("Catalogue response client disconnected")

        def do_GET(self):
            self.handle_request()

        def do_HEAD(self):
            if re.fullmatch(r"/api/avdanyu/works/(?:[0-9]+|w1_[0-9a-f]{64})/trailer/(?:media|asset/[0-9a-f]{32})", urlsplit(self.path).path):
                self.handle_request()
            else:
                self.send_error(405)

        def trailer_media(self, result, work_id, asset=False):
            catalogue = updates.current() if updates is not None else catalogue_initial
            if result["state"] != "available":
                self.respond(503 if result["state"] == "unavailable" else 404, {"error": "预告片暂不可用。"})
                return
            range_header = self.headers.get("Range", "")
            if range_header and (len(range_header) > 128 or not re.fullmatch(r"bytes=(?:\d+-\d*|-\d+)", range_header)):
                self.send_response(416)
                self.end_headers()
                return
            headers_sent = False
            try:
                if result["source"] == "local":
                    with result["path"].open("rb") as file:
                        size = os.fstat(file.fileno()).st_size
                        start, end = 0, size - 1
                        if range_header:
                            first, last = range_header[6:].split("-", 1)
                            if first:
                                start, end = int(first), min(int(last), end) if last else end
                            else:
                                start = max(size - int(last), 0)
                            if start > end or start >= size:
                                self.send_response(416)
                                self.send_header("Content-Range", f"bytes */{size}")
                                self.end_headers()
                                return
                        self.send_response(206 if range_header else 200)
                        self.send_header("Content-Type", "video/mp4")
                        self.send_header("X-Content-Type-Options", "nosniff")
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("Content-Length", str(end - start + 1))
                        if range_header:
                            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                        self.send_header("Cache-Control", "private, no-store")
                        self.end_headers()
                        headers_sent = True
                        if self.command != "HEAD":
                            file.seek(start)
                            remaining = end - start + 1
                            while remaining > 0:
                                chunk = file.read(min(64 * 1024, remaining))
                                if not chunk:
                                    break
                                self.wfile.write(chunk)
                                remaining -= len(chunk)
                else:
                    with catalogue.trailers.open_online(result["url"], range_header) as response:
                        media_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
                        playlist = (result.get("kind") == "hls" or
                                    (asset and (urlsplit(result["url"]).path.lower().endswith(".m3u8") or
                                     media_type in ("application/vnd.apple.mpegurl", "application/x-mpegurl", "audio/mpegurl", "audio/x-mpegurl"))))
                        if response.status not in (200, 206):
                            catalogue.trailers.invalidate(result.get("root_url", result["url"]))
                            self.respond(503, {"error": "预告片来源未返回视频。"})
                            return
                        if playlist:
                            body = response.read(1024 * 1024 + 1)
                            if len(body) > 1024 * 1024:
                                raise ValueError("playlist too large")
                            final_url = response.geturl()
                            body = catalogue.trailers.rewrite_hls(str(work_id), body.decode("utf-8-sig"), final_url,
                                                                 result.get("root_url", result["url"])).encode("utf-8")
                            self.send_response(200)
                            self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                            self.send_header("Content-Length", str(len(body)))
                            self.send_header("Cache-Control", "private, no-store")
                            self.send_header("X-Content-Type-Options", "nosniff")
                            self.end_headers()
                            headers_sent = True
                            if self.command != "HEAD":
                                self.wfile.write(body)
                            return
                        video_types = ("video/mp4", "application/octet-stream", "binary/octet-stream")
                        valid_asset = asset and (media_type.startswith(("video/", "audio/")) or media_type in (*video_types, "text/vtt"))
                        if not valid_asset and media_type not in video_types:
                            catalogue.trailers.invalidate(result.get("root_url", result["url"]))
                            self.respond(503, {"error": "预告片来源未返回视频。"})
                            return
                        self.send_response(response.status)
                        self.send_header("Content-Type", media_type if asset else "video/mp4")
                        self.send_header("X-Content-Type-Options", "nosniff")
                        for header in ("Content-Length", "Content-Range", "Accept-Ranges"):
                            value = response.headers.get(header)
                            if value:
                                self.send_header(header, value)
                        self.send_header("Cache-Control", "private, no-store")
                        self.end_headers()
                        headers_sent = True
                        if self.command != "HEAD":
                            while True:
                                chunk = response.read(64 * 1024)
                                if not chunk:
                                    break
                                self.wfile.write(chunk)
            except BrokenPipeError:
                self.close_connection = True
            except (ConnectionResetError, ConnectionAbortedError):
                if result["source"] == "online":
                    catalogue.trailers.invalidate(result.get("root_url", result["url"]))
                if headers_sent:
                    self.close_connection = True
                else:
                    self.respond(503, {"error": "预告片连接中断，请稍后重试。"})
            except urllib.error.HTTPError as error:
                if not headers_sent and error.code == 416:
                    self.send_response(416)
                    content_range = error.headers.get("Content-Range", "") if error.headers else ""
                    if re.fullmatch(r"bytes \*/\d+", content_range):
                        self.send_header("Content-Range", content_range)
                    self.end_headers()
                elif not headers_sent:
                    if result["source"] == "online":
                        catalogue.trailers.invalidate(result.get("root_url", result["url"]))
                    self.respond(503, {"error": "预告片暂不可用，请稍后重试。"})
                else:
                    self.close_connection = True
            except (OSError, ValueError, UnicodeDecodeError):
                if result["source"] == "online":
                    catalogue.trailers.invalidate(result.get("root_url", result["url"]))
                if headers_sent:
                    self.close_connection = True
                else:
                    self.respond(503, {"error": "预告片暂不可用，请稍后重试。"})

        def do_POST(self):
            catalogue = updates.current() if updates is not None else catalogue_initial
            request = urlsplit(self.path)
            if request.path == "/api/avdanyu/update/month":
                if updates is None:
                    self.respond(503, {"error": "月份更新服务未启用。"})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 1024:
                        raise ValueError("invalid body")
                    body = json.loads(self.rfile.read(length))
                    if not isinstance(body, dict):
                        raise ValueError("invalid body")
                    updates.start(body.get("month"))
                    self.respond(202, updates.status())
                except (CrawlError, UpdateError) as error:
                    self.respond(400, {"error": str(error)})
                except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
                    self.respond(400, {"error": "请求参数无效。"})
                return
            if request.path == "/api/avdanyu/update/community":
                try:
                    catalogue.community.start()
                    self.respond(202, catalogue.community.status())
                except PoolError as error:
                    self.respond(409, {"error": str(error)})
                return
            files_path = re.fullmatch(r"/api/avdanyu/works/(?:[0-9]+|w1_[0-9a-f]{64})/files", request.path)
            if request.path not in ("/api/avdanyu/works", "/api/avdanyu/local-report") and not files_path:
                self.respond(404, {"error": "接口不存在。"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 16 * 1024 * 1024:
                    raise ValueError("请求体大小无效")
                body = json.loads(self.rfile.read(length))
                codes = body.get("local_codes") if isinstance(body, dict) else None
                if not isinstance(codes, list) or len(codes) > 200_000 or any(
                    not isinstance(code, str) or not code.strip() or len(code) > 120 for code in codes
                ):
                    raise ValueError("本地番号格式无效")
            except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
                self.respond(400, {"error": "请求参数无效。"})
                return
            self.handle_request(tuple(codes))

        def handle_request(self, local_codes=None):
            catalogue = updates.current() if updates is not None else catalogue_initial
            request = urlsplit(self.path)
            try:
                if request.path == "/api/avdanyu/update/month" and updates is not None:
                    self.respond(200, updates.status())
                    return
                if request.path == "/api/avdanyu/update/community":
                    self.respond(200, catalogue.community.status())
                    return
                if request.path == "/api/avdanyu/local-report" and local_codes is not None:
                    self.respond(200, catalogue.local_report(local_codes))
                    return
                match = re.fullmatch(r"/api/avdanyu/works/([0-9]+|w1_[0-9a-f]{64})/files", request.path)
                if match and local_codes is not None:
                    work_id = match.group(1)
                    if work_id.isdecimal():
                        work_id = int(work_id)
                    result = catalogue.local_work_files(work_id, local_codes)
                    self.respond(200, result) if result is not None else self.respond(404, {"error": "作品不存在。"})
                    return
                if request.path == "/api/avdanyu/works":
                    params = parse_qs(request.query)
                    first = lambda key, default="": params.get(key, [default])[0]
                    local_filter = first("only_local")
                    if local_filter not in ("", "0", "1"):
                        raise ValueError("本地筛选参数无效。")
                    ltx_filter = first("only_ltx")
                    if ltx_filter not in ("", "0", "1"):
                        raise ValueError("LTX 筛选参数无效。")
                    result = catalogue.list_works(
                        page=int(first("page", "1")), page_size=int(first("page_size", "25")),
                        query=first("q"), year=first("year"), person_id=first("person"),
                        code=first("code"), actress=first("actress"), actor=first("actor"),
                        director=first("director"), maker=first("maker"), label=first("label"),
                        series=first("series"), genre=first("genre"), cast_mode=first("cast"),
                        order=first("order", "desc"), random_seed=int(first("seed", "0")),
                        local_codes=local_codes, only_local=local_filter == "1", only_ltx=ltx_filter == "1",
                    )
                    self.respond(200, result)
                    return
                match = re.fullmatch(r"/api/avdanyu/works/([0-9]+|w1_[0-9a-f]{64})/trailer/asset/([0-9a-f]{32})", request.path)
                if match:
                    asset = catalogue.trailers.hls_asset(match.group(1), match.group(2))
                    if not asset:
                        self.respond(404, {"error": "预告资源已过期，请重新播放。"})
                    else:
                        asset_url, root_url = asset
                        self.trailer_media({"state": "available", "source": "online", "url": asset_url, "root_url": root_url}, match.group(1), asset=True)
                    return
                match = re.fullmatch(r"/api/avdanyu/works/([0-9]+|w1_[0-9a-f]{64})/trailer(/media)?", request.path)
                if match:
                    work_id = match.group(1)
                    if work_id.isdecimal():
                        work_id = int(work_id)
                    work = catalogue.get_work(work_id) if isinstance(work_id, str) or work_id <= 2**63 - 1 else None
                    if not work:
                        self.respond(404, {"error": "作品不存在。"})
                        return
                    result = catalogue.trailers.resolve(work, catalogue.unique_trailer_codes(work_id, work))
                    if match.group(2):
                        requested_kind = parse_qs(request.query, keep_blank_values=True).get("kind", [])
                        if len(requested_kind) > 1 or (requested_kind and requested_kind[0] not in ("video", "hls")):
                            self.respond(400, {"error": "预告播放格式无效。"})
                            return
                        if result["state"] == "available" and requested_kind and requested_kind[0] != result.get("kind", "video"):
                            self.respond(409, {"error": "预告来源已变化，请重新播放。"})
                            return
                        self.trailer_media(result, work_id)
                    else:
                        self.respond(200, {key: result[key] for key in ("state", "source", "kind", "provider") if key in result})
                    return
                match = re.fullmatch(r"/api/avdanyu/works/([0-9]+|w1_[0-9a-f]{64})/community", request.path)
                if match:
                    work_id = match.group(1)
                    if work_id.isdecimal():
                        work_id = int(work_id)
                    result = catalogue.community_links(work_id)
                    self.respond(200, result) if result is not None else self.respond(404, {"error": "作品不存在。"})
                    return
                match = re.fullmatch(r"/api/avdanyu/works/([0-9]+|w1_[0-9a-f]{64})", request.path)
                if match:
                    work_id = match.group(1)
                    if work_id.isdecimal():
                        work_id = int(work_id)
                    work = catalogue.get_work(work_id) if isinstance(work_id, str) or work_id <= 2**63 - 1 else None
                    self.respond(200, {"item": work}) if work else self.respond(404, {"error": "作品不存在。"})
                    return
                self.respond(404, {"error": "接口不存在。"})
            except PersonNotFound:
                self.respond(404, {"error": "演员不存在。"})
            except AmbiguousWork:
                self.respond(409, {"error": "存在无法区分的重复作品，请检查作品数据。"})
            except LtxIndexUnavailable:
                self.respond(503, {"error": "当前 LTX 映射缺失或已过期，请重新生成作品与 LTX 索引。"})
            except (CatalogueError, sqlite3.Error, OSError, json.JSONDecodeError):
                LOG.exception("Catalogue request failed")
                self.respond(503, {"error": "作品数据暂不可用，请检查数据库及索引。"})
            except ValueError:
                self.respond(400, {"error": "请求参数无效。"})

    catalogue_initial = catalogue
    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default=os.environ.get("AVDANYU_DATA_DIR", "/data"))
    parser.add_argument("--host", default=os.environ.get("AVDANYU_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("AVDANYU_PORT", "8090")))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        updates = MonthUpdates(args.data_dir, Catalogue, code_key, primary_work_id)
        catalogue = updates.current()
    except (CatalogueError, UpdateError, OSError, json.JSONDecodeError) as error:
        parser.error(str(error))
    ThreadingHTTPServer((args.host, args.port), make_handler(catalogue, updates)).serve_forever()


if __name__ == "__main__":
    main()
