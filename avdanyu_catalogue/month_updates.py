"""Build an append-only month update in a retained database snapshot."""
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from dedupe_index import work_identity
from index_writer import IndexWriter, norm_text
from month_crawler import CrawlError, detect_latest_month, download_month, validate_month

LOG = logging.getLogger("avdanyu_updates")


class UpdateError(Exception):
    pass


def read_only(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)


def fingerprint(path):
    out = []
    for item in (path, Path(str(path) + "-wal")):
        try:
            stat = item.stat()
            out.append((stat.st_ino, stat.st_mtime_ns, stat.st_size))
        except FileNotFoundError:
            out.append(None)
    return tuple(out)


def backup_database(source, destination):
    with closing(read_only(source)) as old, closing(sqlite3.connect(destination)) as new:
        old.backup(new)
        new.execute("PRAGMA journal_mode=DELETE")
        new.commit()


def append_month(source_path, index_path, month, fetched, key_fn, public_id_fn=None, existing_public_ids=()):
    """Preserve existing records and identifiers; append genuinely new works."""
    writer = IndexWriter()
    with closing(sqlite3.connect(source_path)) as source, closing(sqlite3.connect(index_path)) as index:
        result = source.execute("SELECT data FROM months WHERE month = ?", (month,)).fetchone()
        data = json.loads(result[0]) if result else {"meta": {"key": month}, "works": []}
        old = data.get("works") if isinstance(data, dict) else None
        if not isinstance(old, list) or any(not isinstance(work, dict) for work in old):
            raise UpdateError("现有月份数据格式错误，未切换数据库。")
        positions = index.execute("SELECT ord FROM works WHERE month=? ORDER BY ord", (month,)).fetchall()
        if [row[0] for row in positions] != list(range(len(old))):
            raise UpdateError("现有月份与作品索引不一致，未切换数据库。")
        existing = {work_identity(work) for work in old}
        public_ids = set(existing_public_ids)
        new = []
        for work in fetched:
            if not isinstance(work, dict) or not work.get("title"):
                raise UpdateError("抓取到不完整的作品，未切换数据库。")
            identity = work_identity(work)
            if not identity:
                raise UpdateError("抓取到无法识别的作品，未切换数据库。")
            public_id = public_id_fn(work) if public_id_fn else None
            if identity not in existing and (public_id is None or public_id not in public_ids):
                existing.add(identity)
                if public_id:
                    public_ids.add(public_id)
                new.append(work)
        if not new:
            return 0
        all_works = old + new
        meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
        meta.update({"key": month, "count": len(all_works), "updatedAt": datetime.now(timezone.utc).isoformat()})
        data["meta"], data["works"] = meta, all_works
        with source:
            source.execute("INSERT INTO months(month,data) VALUES (?,?) ON CONFLICT(month) DO UPDATE SET data=excluded.data", (month, json.dumps(data, ensure_ascii=False)))
            source.execute("INSERT INTO month_stats(month,work_count) VALUES (?,?) ON CONFLICT(month) DO UPDATE SET work_count=excluded.work_count", (month, len(all_works)))
            count = source.execute("SELECT COALESCE(SUM(work_count),0) FROM month_stats").fetchone()[0]
            source.execute("INSERT OR REPLACE INTO meta(k,v) VALUES ('count',?)", (str(count),))
            source.execute("INSERT OR REPLACE INTO meta(k,v) VALUES ('updatedAt',?)", (meta["updatedAt"],))
        counts = [0] * 6
        with index:
            for ordinal, work in enumerate(new, start=len(old)):
                row, people, entities = writer._work_row(month, ordinal, work)
                cur = index.execute("INSERT INTO works(month,ord,work_key,title,title_norm,date,delivery_date,release_date,code_norm,search_text,cast_mask) VALUES (?,?,?,?,?,?,?,?,?,?,?)", row)
                work_id = cur.lastrowid
                for i, bit in enumerate((1, 2, 4, 8, 16, 32)):
                    if row[-1] & bit:
                        counts[i] += 1
                for token in row[8].split("\n"):
                    if not token:
                        continue
                    key = key_fn(token)
                    index.execute("INSERT OR IGNORE INTO work_codes(work_id,code_token,code_key) VALUES (?,?,?)", (work_id, token, key))
                for role, names in people.items():
                    index.executemany("INSERT INTO work_people(work_id,role,name,name_norm) VALUES (?,?,?,?)", [(work_id, role, name, norm_text(name)) for name in names])
                for kind, names in entities.items():
                    index.executemany("INSERT INTO work_entities(work_id,type,name,name_norm) VALUES (?,?,?,?)", [(work_id, kind, name, norm_text(name)) for name in names])
            index.execute("""INSERT INTO month_stats(month,work_count,c_1v1,c_1vn,c_nv1,c_nvn,c_female,c_pov)
                VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(month) DO UPDATE SET
                work_count=excluded.work_count,c_1v1=c_1v1+excluded.c_1v1,c_1vn=c_1vn+excluded.c_1vn,
                c_nv1=c_nv1+excluded.c_nv1,c_nvn=c_nvn+excluded.c_nvn,
                c_female=c_female+excluded.c_female,c_pov=c_pov+excluded.c_pov""", (month, len(all_works), *counts))
            index.execute("INSERT OR REPLACE INTO meta(k,v) VALUES ('count',?)", (str(count),))
        return len(new)


def validate_snapshot(source_path, index_path, month):
    with closing(read_only(source_path)) as source, closing(read_only(index_path)) as index:
        if source.execute("PRAGMA quick_check").fetchone()[0] != "ok" or index.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise UpdateError("数据库完整性校验失败，未切换版本。")
        data = json.loads(source.execute("SELECT data FROM months WHERE month=?", (month,)).fetchone()[0])
        rows = index.execute("SELECT ord FROM works WHERE month=? ORDER BY ord", (month,)).fetchall()
        if [row[0] for row in rows] != list(range(len(data["works"]))):
            raise UpdateError("月份数据和索引校验不一致，未切换版本。")
        if source.execute("SELECT SUM(work_count) FROM month_stats").fetchone()[0] != index.execute("SELECT COUNT(*) FROM works").fetchone()[0]:
            raise UpdateError("作品总数校验不一致，未切换版本。")


class MonthUpdates:
    def __init__(self, root, factory, key_fn, public_id_fn):
        self.root = Path(root)
        self.state_dir = self.root / ".av-atlas"
        self.versions = self.state_dir / "versions"
        self.pointer = self.state_dir / "active.json"
        self.factory, self.key_fn, self.public_id_fn = factory, key_fn, public_id_fn
        self.lock = threading.RLock()
        self.running = False
        self.message = "尚未开始月份更新。"
        self.progress = {"page": 0, "pages": 0, "works": 0}
        self.month = ""
        self.added = 0
        self.job_id = ""
        path = self._active_path()
        self.catalogue = factory(path, self.root, None, None)
        self.community = self.catalogue.community

    def _active_path(self):
        if not self.pointer.exists():
            return self.root
        try:
            data = json.loads(self.pointer.read_text(encoding="utf-8"))
            name = data.get("version") if isinstance(data, dict) else None
            if not isinstance(name, str) or not re.fullmatch(r"[0-9TZ.\-a-f]+", name):
                raise ValueError("invalid version")
            path = self.versions / name
            if not (path / "avdanyu.db").is_file() or not (path / "avdanyu-index.db").is_file():
                raise ValueError("missing snapshot")
            return path
        except (OSError, ValueError, json.JSONDecodeError) as error:
            raise UpdateError("当前数据库版本记录损坏；为避免回退到旧数据，服务已停止。") from error

    def current(self):
        with self.lock:
            return self.catalogue

    def status(self):
        with self.lock:
            return {"running": self.running, "message": self.message, "month": self.month,
                    "added": self.added, "job_id": self.job_id, **self.progress}

    def start(self, month):
        if month != "latest":
            validate_month(month)
        with self.lock:
            if self.running:
                raise UpdateError("月份更新正在进行，请稍后再试。")
            self.running, self.month, self.added = True, month, 0
            self.job_id = uuid.uuid4().hex
            self.message = "正在获取月份数据…"
            self.progress = {"page": 0, "pages": 0, "works": 0}
        threading.Thread(target=self._run, args=(month,), daemon=True).start()

    def _set_progress(self, page, pages, works):
        with self.lock:
            self.progress = {"page": page, "pages": pages, "works": works}

    def _run(self, month):
        try:
            if month == "latest":
                with self.lock:
                    self.message = "正在检测源站最新月份…"
                month = detect_latest_month()
                with self.lock:
                    self.month = month
            works = download_month(month, self._set_progress)
            with self.lock:
                self.message = "抓取完成，正在复制和校验数据库…"
                current = self.catalogue
            source, index = current.source, current.index
            if self._active_path().resolve() != source.parent.resolve():
                raise UpdateError("当前数据版本已被其他服务切换，请重启容器后再更新。")
            before = (fingerprint(source), fingerprint(index))
            pointer_before = self.pointer.read_bytes() if self.pointer.exists() else None
            with closing(read_only(source)) as conn:
                row = conn.execute("SELECT data FROM months WHERE month=?", (month,)).fetchone()
                existing = json.loads(row[0]).get("works", []) if row else []
            if isinstance(existing, list) and all(isinstance(work, dict) for work in existing):
                existing_keys = {work_identity(work) for work in existing}
                if all(work_identity(work) in existing_keys for work in works):
                    pointer_now = self.pointer.read_bytes() if self.pointer.exists() else None
                    if before != (fingerprint(source), fingerprint(index)) or pointer_now != pointer_before:
                        raise UpdateError("检查期间原数据库发生变化，请停止其他写入后重试。")
                    with self.lock:
                        self.message = "该月份没有发现新作品；现有数据保持不变。"
                    return
            _, _, old_ids, _ = current.identity_indexes()
            works = [work for work in works if self.public_id_fn(work) not in old_ids]
            if not works:
                pointer_now = self.pointer.read_bytes() if self.pointer.exists() else None
                if before != (fingerprint(source), fingerprint(index)) or pointer_now != pointer_before:
                    raise UpdateError("检查期间原数据库或版本发生变化，请停止其他写入后重试。")
                with self.lock:
                    self.message = "该月份没有发现新作品；现有数据保持不变。"
                return
            required = 2 * (source.stat().st_size + index.stat().st_size) + 256 * 1024 * 1024
            if shutil.disk_usage(self.root).free < required:
                raise UpdateError("数据目录可用空间不足，未切换数据库；请预留至少两份数据库大小及额外空间。")
            version = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ-") + uuid.uuid4().hex
            folder = self.versions / version
            folder.mkdir(parents=True, exist_ok=False)
            source_copy, index_copy = folder / "avdanyu.db", folder / "avdanyu-index.db"
            backup_database(source, source_copy)
            backup_database(index, index_copy)
            if before != (fingerprint(source), fingerprint(index)):
                raise UpdateError("复制期间原数据库发生变化，未切换；请停止其他写入后重试。")
            added = append_month(source_copy, index_copy, month, works, self.key_fn, self.public_id_fn, old_ids)
            if not added:
                with self.lock:
                    self.message = "该月份没有发现新作品；现有数据保持不变。"
                return
            validate_snapshot(source_copy, index_copy, month)
            replacement = self.factory(folder, self.root, self.community, current.trailers)
            _, _, new_ids, _ = replacement.identity_indexes()
            if any(new_ids.get(identifier) != work_id for identifier, work_id in old_ids.items() if work_id is not None):
                raise UpdateError("更新后出现作品标识冲突，未切换数据库。")
            self.state_dir.mkdir(parents=True, exist_ok=True)
            if self.pointer.exists():
                backup = self.state_dir / ("active-before-" + version + ".json")
                with backup.open("x", encoding="utf-8") as file:
                    file.write(self.pointer.read_text(encoding="utf-8"))
                    file.flush()
                    os.fsync(file.fileno())
            pending = self.state_dir / ("active-" + version + ".pending")
            with pending.open("x", encoding="utf-8") as file:
                json.dump({"version": version}, file)
                file.flush()
                os.fsync(file.fileno())
            with self.lock:
                pointer_now = self.pointer.read_bytes() if self.pointer.exists() else None
                if self.catalogue is not current or self._active_path().resolve() != source.parent.resolve() or before != (fingerprint(source), fingerprint(index)) or pointer_now != pointer_before:
                    raise UpdateError("更新期间原数据库或版本发生变化，未切换；请停止其他写入后重试。")
                os.replace(pending, self.pointer)
                self.catalogue = replacement
                self.added = added
                self.message = f"{month} 更新完成，新增 {added} 部作品；旧数据库已保留。"
        except (CrawlError, UpdateError) as error:
            with self.lock:
                self.message = str(error)
        except (OSError, sqlite3.Error, ValueError, json.JSONDecodeError) as error:
            with self.lock:
                self.message = "更新失败，现有数据库未切换；请检查目录读写权限、空间及数据库完整性。"
        except Exception:
            LOG.exception("Month update failed")
            with self.lock:
                self.message = "更新过程中发生异常，现有数据库未切换。"
        finally:
            with self.lock:
                self.running = False
