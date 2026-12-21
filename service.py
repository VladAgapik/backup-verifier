"""Общий порядок проверки из веб-панели и терминала."""
from datetime import datetime, timedelta
import logging
import sqlite3

from database import audit, exclusive, now, sources, source_path, stamp
from verifier import freshness, verify_file

logger = logging.getLogger("backups")


def is_due(source, moment):
    last = source["last_run_at"]
    if not source["enabled"]:
        return False
    if last is None:
        return True
    period = timedelta(minutes=source["interval_minutes"])
    return moment >= datetime.fromisoformat(last) + period


def scan_source(db, source, mode):
    sid, started = source["id"], stamp()
    records = []
    refs = {r["file_path"]: r["reference_sha256"] for r in db.execute(
        "SELECT file_path,reference_sha256 FROM backup_files WHERE source_id=?", (sid,))}
    latest = None
    hours = source["expected_interval_hours"]
    try:
        folder = source_path(source["directory_path"])
        if folder.resolve(strict=True) != folder:
            raise OSError("Путь к каталогу изменился")
        paths = sorted(p for p in folder.iterdir() if p.suffix.lower() == ".zip")
    except (OSError, RuntimeError, ValueError) as err:
        state, message = "UNAVAILABLE", f"Каталог недоступен: {err}"
    else:
        for path in paths:
            expected = refs.get(path.name)
            check = verify_file(path, expected)
            records.append((path.name, expected, check))
            if check.modified:
                t = datetime.fromisoformat(check.modified)
                latest = t if latest is None else max(t, latest)
        if paths and not latest:
            state, message = "UNAVAILABLE", "Не удалось получить метки времени ZIP."
        else:
            state, message = freshness(latest, now(), hours)
    end = stamp()
    # Никаких длительных файловых операций в транзакции.
    with db:
        scan = db.execute("""INSERT INTO source_scans
           (source_id,started_at,finished_at,mode,freshness,latest_at,threshold_hours,message)
           VALUES(?,?,?,?,?,?,?,?)""",
           (sid, started, end, mode, state, stamp(latest) if latest else None, hours, message)).lastrowid

        def alert(severity, text, run=None):
            db.execute("""INSERT INTO alerts
                (source_id,scan_id,run_id,severity,message,created_at) VALUES(?,?,?,?,?,?)""",
                       (sid, scan, run, severity, text, end))

        if state != "FRESH":
            alert("ERROR" if state == "UNAVAILABLE" else "WARNING", message)
        for name, expected, r in records:
            fid = db.execute("""INSERT INTO backup_files
              (source_id,file_path,size_bytes,first_seen_at,modified_at) VALUES(?,?,?,?,?)
              ON CONFLICT(source_id,file_path) DO UPDATE SET
              size_bytes=excluded.size_bytes,modified_at=excluded.modified_at RETURNING id""",
              (sid, name, r.size, r.start, r.modified)).fetchone()[0]
            key = db.execute("""INSERT INTO verification_runs
              (scan_id,file_id,started_at,finished_at,size_bytes,actual_sha256,
               expected_sha256,status,zip_status,db_status,message) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
              (scan, fid, r.start, r.end, r.size, r.actual, expected,
               r.status, r.zip_status, r.db_status, r.message)).lastrowid
            if r.status != "SUCCESS":
                alert("WARNING" if r.status == "UNVERIFIED" else "ERROR", f"{name} · {r.message}", key)
        if mode == "SCHEDULED":
            db.execute("UPDATE verification_schedules SET last_run_at=? WHERE source_id=?", (end, sid))
        detail = f"{source['name']} · #{scan} · {mode} · {state} · ZIP: {len(records)}"
        audit(db, "SCAN", detail)
    logger.info(detail)
    for name, _, r in records:
        if r.status != "SUCCESS":
            logger.warning("%s · %s · %s", name, r.status, r.message)
    return dict(scan=scan, name=source["name"], freshness=state, files=len(records),
                problems=sum(r.status != "SUCCESS" for _, _, r in records) + int(state != "FRESH"))


def run_checks(db: sqlite3.Connection, scheduled=False, sid=None):
    """Плановые проходы не затрагивают выключенные задачи. Ручные не сдвигают план."""
    with exclusive():
        items = [s for s in sources(db) if s["active"] and (sid is None or sid == s["id"])]
        if sid is not None and not items:
            raise ValueError("Активный источник с таким номером не найден.")
        mode = "SCHEDULED" if scheduled else "MANUAL"
        return [scan_source(db, s, mode) for s in items if not scheduled or is_due(s, now())]
