"""Однократная проверка из командной строки по запросу пользователя."""
import argparse
import logging
import sqlite3
import sys
from database import database, Busy, data_dir
from service import run_checks


def setup_log():
    logger = logging.getLogger("backups")
    if not logger.handlers:
        handler = logging.FileHandler(data_dir() / "monitor.log", encoding="utf-8", delay=True)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)


def main():
    parser = argparse.ArgumentParser(description="Верификация резервных копий")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--all", action="store_true", help="все активные источники вручную")
    group.add_argument("--source", type=int, help="один активный источник по ID вручную")
    group.add_argument("--due", action="store_true", help="разовый отбор по сроку проверки")
    args = parser.parse_args()
    try:
        setup_log()
        with database() as db:
            stats = run_checks(db, scheduled=args.due, sid=args.source)
        for item in stats:
            print("#{scan} {name} | {freshness} | ZIP: {files} | замечаний: {problems}".format(**item))
        if not stats:
            print("Нет источников, требующих проверки.")
        return 1 if any(s["problems"] for s in stats) else 0
    except (Busy, OSError, sqlite3.Error, ValueError) as exc:
        try:
            logging.getLogger("backups").error("%s", exc)
        except OSError:
            # При потере каталога данных сам файл журнала тоже недоступен.
            pass
        print(exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    # При перенаправлении вывода в файл кодировка ОС может не поддерживать кириллицу.
    for channel in (sys.stdout, sys.stderr):
        if channel is not None and not channel.isatty():
            channel.reconfigure(encoding="utf-8")
    sys.exit(main())
