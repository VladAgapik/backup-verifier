from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
import subprocess
import sys
import shutil
import pytest

from database import (ROOT, Busy, configure, database, exclusive, history, mark_read,
                      overview, register, set_reference, sources)
import os
import time
import zipfile
from service import is_due, run_checks


def count(db, table):
    return db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_catalog(db):
    assert count(db, "source_scans")==0
    runs = run_checks(db)
    assert [r["problems"] for r in runs] == [0]*4
    assert [r["freshness"] for r in runs] == ["FRESH"]*4
    assert count(db, "alerts") == 0 and count(db, "verification_runs") == 8
    assert len(history(db, status="SUCCESS")) == 8
    assert {r["db_status"] for r in history(db)} == {"PASSED"}
    assert not db.execute("PRAGMA foreign_key_check").fetchall()
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_repacked_and_stale(db, isolated):
    folder = isolated / "backups" / "crm"
    path = folder / "crm_02.zip"
    with zipfile.ZipFile(path) as z:
        raw = z.read("crm.db")
    with zipfile.ZipFile(path,"w") as z:
        z.writestr("crm.db",raw)
    for p in folder.iterdir():
        os.utime(p,(time.time()-48*3600,)*2)
    assert run_checks(db,sid=2)[0]["problems"]==2
    r = history(db)[0]
    assert (r["status"],r["zip_status"],r["db_status"])==("FAILED","PASSED","SKIPPED")
    assert r["freshness"]=="STALE"
    assert count(db,"alerts")==2


def test_schedule(db):
    assert len(run_checks(db, scheduled=True)) == 4
    assert run_checks(db, scheduled=True) == []
    r = sources(db)[0]
    t = datetime.fromisoformat(r["last_run_at"])
    assert not is_due(r, t + timedelta(minutes=59))
    assert is_due(r, t + timedelta(minutes=60))
    run_checks(db, sid=1)
    assert sources(db)[0]["last_run_at"] == r["last_run_at"]
    assert sum(r["total"] for r in overview(db)) == 8
    assert count(db, "verification_runs") == 10


def test_enabled_flags_and_lock(db):
    configure(db, 2, 24, 10, True, False)
    configure(db, 3, 24, 10, False, True)
    assert len(run_checks(db, scheduled=True)) == 2
    assert len(run_checks(db)) == 3
    with pytest.raises(ValueError):
        run_checks(db, sid=3)
    with exclusive(), pytest.raises(Busy):
        run_checks(db)


def test_reference_does_not_change_history(db):
    file = db.execute("SELECT id,reference_sha256 FROM backup_files WHERE file_path='network_02.zip'").fetchone()
    trusted = file["reference_sha256"]
    set_reference(db,file["id"],"")
    run_checks(db, sid=3)
    item = history(db, status="UNVERIFIED")[0]
    fid = item["file_id"]
    with pytest.raises(ValueError):
        set_reference(db, fid, "xy")
    set_reference(db, fid, trusted)
    run_checks(db, sid=3)
    assert len(history(db, sid=3, status="SUCCESS")) == 3
    assert history(db, status="UNVERIFIED")[0]["expected_sha256"] is None
    assert overview(db)[2]["freshness"] == "FRESH"
    set_reference(db, fid, "")
    run_checks(db, sid=3)
    assert len(history(db, status="UNVERIFIED")) == 2


def test_new_source_and_rotation(tmp_path, db):
    folder = tmp_path / "folder"
    folder.mkdir()
    sid = register(db, "Резерв", "Тест", folder, 24, 30)
    assert run_checks(db, sid=sid)[0]["freshness"] == "EMPTY"
    assert db.execute("SELECT run_id FROM alerts").fetchone()[0] is None
    (folder / "readme.txt").write_text("skip")
    path = folder / "test.ZIP"
    shutil.copyfile(ROOT / "data/backups/billing/billing_01.zip", path)
    assert run_checks(db, sid=sid)[0]["files"] == 1
    assert history(db, sid)[0]["status"] == "UNVERIFIED"
    path.unlink()
    assert run_checks(db, sid=sid)[0]["freshness"] == "EMPTY"
    assert overview(db)[-1]["total"] == 0
    assert len(history(db, sid)) == 1
    folder.rename(tmp_path / "other")
    assert run_checks(db, sid=sid)[0]["freshness"] == "UNAVAILABLE"


def test_audit_and_alert(db):
    run_checks(db)
    set_reference(db,1,"")
    run_checks(db,sid=1)
    n = count(db, "audit_events")
    mark_read(db, 1)
    mark_read(db, 1)
    assert count(db, "audit_events") == n + 1
    assert db.execute("SELECT count(*) FROM alerts WHERE read_at IS NULL").fetchone()[0] == 0


def test_transaction_rolls_back(db,isolated):
    for p in (isolated / "backups" / "network").iterdir():
        os.utime(p,(time.time()-48*3600,)*2)
    db.execute("""CREATE TRIGGER stop_run BEFORE INSERT ON verification_runs
        BEGIN SELECT RAISE(ABORT, 'test rollback'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        run_checks(db, scheduled=True, sid=3)
    assert count(db, "source_scans") == 0
    assert count(db, "alerts") == 0
    assert sources(db)[2]["last_run_at"] is None


def test_cli_outside_working_dir(tmp_path, db):
    def execute(*args):
        return subprocess.run([sys.executable, str(ROOT / "verify.py"), *args],
                              cwd=tmp_path, capture_output=True, timeout=30).returncode
    assert execute("--source", "1") == 0
    assert execute("--due") == 0
    assert execute("--due") == 0
    assert execute("--source", "999") == 2
    assert count(db, "source_scans") == 5
    assert {r["mode"] for r in history(db)} == {"MANUAL", "SCHEDULED"}


def test_missing_does_not_create(tmp_path,monkeypatch):
    from database import database
    monkeypatch.setenv("BACKUP_DATA",str(tmp_path))
    with pytest.raises(FileNotFoundError),database():
        pass
    assert not (tmp_path/"monitor.db").exists()


def test_operator_readonly_and_copy(isolated):
    from database import operator_database
    with operator_database() as op:
        assert op.execute("SELECT count(*) FROM contracts").fetchone()[0] == 1000
        assert op.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        assert not op.execute("PRAGMA foreign_key_check").fetchall()
        with pytest.raises(sqlite3.OperationalError):
            op.execute("DELETE FROM payments")
    with zipfile.ZipFile(isolated / "backups/full/full_02.zip") as z:
        assert z.read("telecom.db") == (isolated / "telecom.db").read_bytes()


def test_no_implicit_run(db):
    out = subprocess.run([sys.executable,str(ROOT / "verify.py")], capture_output=True,timeout=30)
    assert out.returncode==2
    assert count(db,"source_scans")==0


def test_reject_duplicate_source(db,isolated):
    with pytest.raises(sqlite3.IntegrityError):
        register(db,"Архивы","Сеть",isolated / "backups/network",12,60)
