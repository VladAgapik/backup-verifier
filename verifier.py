"""Проверка одного ZIP без изменения оригинала. Сетевые вызовы не нужны."""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path, PureWindowsPath
import hashlib
import os
import sqlite3
import stat
import ntpath
import tempfile
import zipfile
import zlib

from database import stamp

BLOCK = 1024 * 1024


@dataclass(frozen=True)
class Limits:
    archive: int = 128 * BLOCK
    expanded: int = 256 * BLOCK
    entries: int = 1000
    ratio: int = 200
    depth: int = 20


@dataclass(frozen=True)
class Result:
    status: str
    zip_status: str
    db_status: str
    message: str
    actual: str | None
    size: int
    modified: str | None
    start: str
    end: str


class Rejected(ValueError):
    """Формат или содержимое не соответствует политике проверки."""


def reserved(part):
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(part)
    return PureWindowsPath(part).is_reserved()


def destination(root, info, limits):
    raw = info.orig_filename
    if raw != info.filename or "\\" in raw or raw.startswith("/") or ":" in raw:
        raise Rejected("Недопустимый путь внутри ZIP.")
    parts = (raw[:-1] if info.is_dir() else raw).split("/")
    if len(parts) > limits.depth or any(
        p in ("", ".", "..") or p.endswith((" ", ".")) or
        any(ord(c) < 32 or c in '<>"|?*' for c in p) or
        reserved(p) for p in parts
    ):
        raise Rejected("Недопустимый путь или глубина вложения в ZIP.")
    mode = stat.S_IFMT(info.external_attr >> 16)
    if mode not in (0, stat.S_IFDIR if info.is_dir() else stat.S_IFREG):
        raise Rejected("Ссылки и специальные файлы запрещены.")
    target = root.joinpath(*parts).resolve()
    if not target.is_relative_to(root) or target == root:
        raise Rejected("Путь выходит за пределы временного каталога.")
    return target


def check_sqlite(path):
    """Только для уже извлечённой копии из ZIP с доверенной суммой."""
    uri = path.as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' "
                          "AND name NOT LIKE 'sqlite_%' LIMIT 1").fetchone():
            raise sqlite3.DatabaseError("Нет пользовательских таблиц")
        if db.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
            raise sqlite3.DatabaseError("Нарушена структура SQLite")
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise sqlite3.DatabaseError("Нарушена внешняя ссылка")


def trial_extract(stream, limits, trusted=False):
    """Сначала проверить весь перечень, затем извлечь с контролем длины и CRC."""
    with zipfile.ZipFile(stream) as archive, tempfile.TemporaryDirectory(prefix="bkcheck-") as tmp:
        root = Path(tmp).resolve()
        members = archive.infolist()
        if len(members) > limits.entries:
            raise Rejected("Превышен лимит числа записей.")
        declared = 0
        targets = {}
        folders = set()
        for item in members:
            target = destination(root, item, limits)
            key = target.relative_to(root).as_posix().casefold()
            parents = {p.as_posix().casefold() for p in target.relative_to(root).parents}
            if key in targets or (key in folders and not item.is_dir()) or any(
                p in targets and not targets[p][0].is_dir() for p in parents
            ):
                raise Rejected("Дубликат или конфликт имён в ZIP.")
            folders.update(parents)
            if item.flag_bits & 1 or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise Rejected("Шифрование или неподдерживаемый метод сжатия.")
            if item.is_dir() and item.file_size:
                raise Rejected("У каталога есть содержимое.")
            declared += item.file_size
            if declared > limits.expanded:
                raise Rejected("Превышен лимит распакованного объёма.")
            if item.file_size > limits.ratio * max(item.compress_size, 1):
                raise Rejected("Превышен лимит коэффициента сжатия.")
            targets[key] = (item, target)
        if not declared:
            raise Rejected("В ZIP нет непустых файлов.")
        total = 0
        databases = []
        for item, target in targets.values():
            if item.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            count = crc = 0
            with archive.open(item) as src, target.open("xb") as dst:
                while chunk := src.read(BLOCK):
                    count += len(chunk)
                    total += len(chunk)
                    if total > limits.expanded or count > item.file_size:
                        raise Rejected("Выход за лимит при извлечении.")
                    crc = zlib.crc32(chunk, crc)
                    dst.write(chunk)
            if count != item.file_size or crc != item.CRC:
                raise Rejected("Ошибка CRC или длины записи.")
            if trusted and target.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
                databases.append(target)
        for db_path in databases:
            check_sqlite(db_path)
        return len(databases)


def verify_file(path, expected=None, limits=Limits()):
    start = stamp()
    size, modified, digest, zip_state = 0, None, None, "SKIPPED"

    db_state = "SKIPPED"

    def result(status, msg):
        return Result(status, zip_state, db_state, msg, digest, size, modified, start, stamp())

    try:
        meta = path.lstat()
        if not stat.S_ISREG(meta.st_mode) or path.is_symlink() or path.is_junction():
            return result("ERROR", "Запись не является обычным файлом.")
        size = meta.st_size
        modified = stamp(datetime.fromtimestamp(meta.st_mtime, timezone.utc))
        if not size or size > limits.archive:
            return result("FAILED", "Пустой файл." if not size else "Превышен лимит размера ZIP.")
        with path.open("rb") as stream:
            def stable():
                return all(os.path.samestat(meta, s) and
                           (s.st_size, s.st_mtime_ns) == (size, meta.st_mtime_ns)
                           for s in (os.fstat(stream.fileno()), path.lstat()))
            if not stable():
                return result("ERROR", "Файл изменился до начала чтения.")
            sha = hashlib.sha256()
            consumed = 0
            while chunk := stream.read(BLOCK):
                consumed += len(chunk)
                if consumed > size:
                    return result("ERROR", "Файл растёт во время чтения.")
                sha.update(chunk)
            if consumed != size or not stable():
                return result("ERROR", "Файл изменился при чтении.")
            digest = sha.hexdigest()
            mismatch = bool(expected and digest != expected.lower())
            stream.seek(0)
            try:
                n = trial_extract(stream, limits, bool(expected) and not mismatch)
                if n:
                    db_state = "PASSED"
            except sqlite3.Error as err:
                zip_state, db_state = "PASSED", "FAILED"
                return result("FAILED", f"Ошибка SQLite: {err}")
            except (Rejected, zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError,
                    NotImplementedError, zlib.error, EOFError, ValueError, OverflowError) as err:
                zip_state = "FAILED"
                reason = "Ошибка CRC" if "CRC" in str(err) else str(err) or type(err).__name__
                return result("FAILED", f"ZIP: {reason}" + (" · SHA-256 не совпадает." if mismatch else ""))
            zip_state = "PASSED"
            if not stable():
                return result("ERROR", "Файл изменился во время проверки.")
    except (OSError, OverflowError, ValueError) as err:
        return result("ERROR", f"Ошибка доступа или ввода-вывода: {err}")
    if mismatch:
        return result("FAILED", "SHA-256 не совпадает с эталоном. ZIP читается.")
    if not expected:
        return result("UNVERIFIED", "ZIP читается. Нет доверенного эталона SHA-256.")
    msg = "Эталон SHA-256 совпал. CRC и извлечение успешны."
    if db_state == "PASSED":
        msg += f" Проверены структура и внешние ключи SQLite. Баз — {n}."
    return result("SUCCESS", msg)


def freshness(latest, moment, hours):
    if latest is None:
        return "EMPTY", "В каталоге нет ZIP-файлов."
    age = moment - latest
    if age < timedelta(0):
        hint = "Метка времени находится в будущем. Проверьте часы."
        return "FUTURE", hint
    if age > timedelta(hours=hours):
        elapsed = age.total_seconds() / 3600
        text = (f"Нет новой копии за {hours} ч. "
                f"Возраст последней — {elapsed:.1f} ч.")
        return "STALE", text
    return "FRESH", "Срок появления копии соблюдён."
