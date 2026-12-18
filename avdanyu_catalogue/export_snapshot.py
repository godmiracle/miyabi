#!/usr/bin/env python3
"""Export separate SQLite snapshots suitable for a read-only container mount."""

import argparse
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path


DATABASES = ("avdanyu.db", "avdanyu-index.db")


def export_snapshot(source, destination):
    source = Path(source).resolve()
    destination = Path(destination).resolve()
    if destination == source or source in destination.parents:
        raise ValueError("导出目录必须位于原始数据目录之外。")
    for name in DATABASES:
        if not (source / name).is_file():
            raise ValueError(f"缺少数据库文件：{name}")
    # Never overwrite a previous snapshot, including after an incomplete export.
    destination.mkdir(parents=True, exist_ok=False)
    for name in DATABASES:
        source_uri = (source / name).as_uri() + "?mode=ro"
        with closing(sqlite3.connect(source_uri, uri=True, timeout=5)) as src:
            with closing(sqlite3.connect(destination / name)) as dst:
                src.backup(dst)
                mode = dst.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
                if mode.lower() != "delete":
                    raise RuntimeError(f"无法设置只读副本的日志模式：{name}")
    translations = source / "translations.json"
    if translations.is_file():
        shutil.copy2(translations, destination / translations.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="现有 avdanyu 数据目录")
    parser.add_argument("destination", help="尚不存在的副本目录")
    args = parser.parse_args()
    try:
        export_snapshot(args.source, args.destination)
    except (ValueError, OSError, sqlite3.Error, RuntimeError) as error:
        parser.error(str(error))
    print("作品数据副本已导出。")


if __name__ == "__main__":
    main()
