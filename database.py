"""Локальное хранилище, операции реестра и чтение снимков."""
from contextlib import contextmanager, closing
from datetime import datetime, timezone
from pathlib import Path
import os
import re
import sqlite3

ROOT = Path(__file__).resolve().parent


def data_dir():
    return Path(os.getenv("BACKUP_DATA") or ROOT / "data").resolve()


def now():
    return datetime.now(timezone.utc)


def stamp(moment=None):
    return (moment or now()).isoformat(timespec="microseconds")


def source_path(location):
    """Пути комплекта считаются от каталога БД. Внешние пути абсолютны."""
    path = Path(location)
    if path.is_absolute():
        return path
    if not path.parts or path.anchor or ".." in path.parts:
        raise ValueError("Недопустимый относительный путь.")
    return data_dir() / path


@contextmanager
def database():
    path = data_dir() / "monitor.db"
    if not path.is_file():
        raise FileNotFoundError("Не найден data/monitor.db. Распакуйте проект целиком.")
    # mode=rw не позволяет создать пустой файл вместо потерянного журнала.
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        if db.execute("PRAGMA application_id").fetchone()[0] != 0x42564D31:
            raise ValueError("Выбранная база не является журналом проверки.")
        yield db


@contextmanager
def operator_database():
    path = data_dir() / "telecom.db"
    if not path.is_file():
        raise FileNotFoundError("Отсутствует data/telecom.db.")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        yield db


class Busy(RuntimeError):
    pass


@contextmanager
def exclusive():
    """Один сканер или редактор на БД. ОС снимает блокировку при выходе."""
    with (data_dir() / "monitor.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Busy("Уже выполняется проверка или изменение настроек.") from exc
        yield


def audit(db, action, details):
    db.execute("INSERT INTO audit_events(action,details,created_at) VALUES(?,?,?)",
               (action, details, stamp()))


def sources(db):
    return db.execute("""SELECT s.*, v.interval_minutes, v.enabled, v.last_run_at
        FROM backup_sources s JOIN verification_schedules v ON s.id=v.source_id
        ORDER BY s.id""").fetchall()


def register(db, name, kind, path, hours, minutes, enabled=True):
    path = Path(path).expanduser()
    if not name.strip() or not kind.strip() or not path.is_absolute() or not path.is_dir():
        raise ValueError("Укажите название, тип и доступный абсолютный путь к папке.")
    if min(hours, minutes) < 1:
        raise ValueError("Интервалы должны быть положительными.")
    canonical = path.resolve(strict=True)
    folder = os.path.normcase(str(canonical))
    if canonical.is_relative_to(data_dir()):
        folder = canonical.relative_to(data_dir()).as_posix()
        if folder == ".":
            raise ValueError("Выберите отдельный каталог для архивов.")
    with exclusive(), db:
        key = db.execute("""INSERT INTO backup_sources
            (name,system_type,directory_path,expected_interval_hours) VALUES(?,?,?,?)""",
            (name.strip(), kind.strip(), folder, hours)).lastrowid
        db.execute("""INSERT INTO verification_schedules
            (source_id,interval_minutes,enabled) VALUES(?,?,?)""", (key, minutes, int(enabled)))
        audit(db, "REGISTER", f"#{key} {name} · {folder} · {hours} ч · {minutes} мин")
    return key


def configure(db, sid, hours, minutes, active, enabled):
    if min(hours, minutes) < 1:
        raise ValueError("Интервалы должны быть положительными.")
    with exclusive(), db:
        if not db.execute("UPDATE backup_sources SET expected_interval_hours=?, active=? WHERE id=?",
                          (hours, int(active), sid)).rowcount:
            raise ValueError("Источник отсутствует.")
        db.execute("UPDATE verification_schedules SET interval_minutes=?, enabled=? WHERE source_id=?",
                   (minutes, int(enabled), sid))
        audit(db, "CONFIGURE", f"#{sid} · {hours} ч · {minutes} мин · активен={active} · план={enabled}")


def set_reference(db, fid, value):
    """Только явный ввод сверенного значения. Пустая строка снимает эталон."""
    value = value.strip().lower()
    if value and not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("У SHA-256 должно быть 64 шестнадцатеричных символа.")
    with exclusive(), db:
        if not db.execute("UPDATE backup_files SET reference_sha256=? WHERE id=?",
                          (value or None, fid)).rowcount:
            raise ValueError("Файл отсутствует в реестре.")
        audit(db, "REFERENCE", f"Файл #{fid} · {value or 'эталон снят'}")


def mark_read(db, aid):
    with db:
        if db.execute("UPDATE alerts SET read_at=? WHERE id=? AND read_at IS NULL",
                      (stamp(), aid)).rowcount:
            audit(db, "READ", f"Уведомление #{aid}")


def overview(db):
    return db.execute("""SELECT s.*, c.id scan, c.freshness, c.finished_at, c.latest_at,
        c.message, c.threshold_hours, c.mode, count(r.id) total,
        count(CASE WHEN r.status='SUCCESS' THEN 1 END) ok,
        count(CASE WHEN r.status IN ('FAILED','ERROR') THEN 1 END) bad,
        count(CASE WHEN r.status='UNVERIFIED' THEN 1 END) unknown_count
        FROM backup_sources s LEFT JOIN source_scans c
          ON c.id=(SELECT max(id) FROM source_scans WHERE source_id=s.id)
        LEFT JOIN verification_runs r ON r.scan_id=c.id
        GROUP BY s.id ORDER BY s.id""").fetchall()


def history(db, sid=None, status=None, limit=200):
    return db.execute("""SELECT r.*, f.file_path, s.name, c.mode, c.freshness
        FROM verification_runs r JOIN backup_files f ON r.file_id=f.id
        JOIN source_scans c ON c.id=r.scan_id JOIN backup_sources s ON s.id=c.source_id
        WHERE (? IS NULL OR s.id=?) AND (? IS NULL OR r.status=?)
        ORDER BY r.id DESC LIMIT ?""", (sid, sid, status, status, limit)).fetchall()
