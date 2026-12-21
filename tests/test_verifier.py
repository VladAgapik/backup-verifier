from datetime import datetime, timedelta, timezone
from pathlib import Path
import hashlib
import stat
import tempfile
import zipfile

import pytest

from database import ROOT
from verifier import Limits, freshness, verify_file

ARCHIVES = ROOT / "data" / "backups"


def make(tmp_path, entries, compression=zipfile.ZIP_STORED):
    path = tmp_path / "test.zip"
    with zipfile.ZipFile(path, "w", compression) as z:
        for name, value in entries:
            z.writestr(name, value)
    return path


def test_hash_and_no_reference(tmp_path):
    p = make(tmp_path, [("данные/реестр.txt", "Пример")], zipfile.ZIP_DEFLATED)
    original = p.read_bytes()
    ref = hashlib.sha256(original).hexdigest()
    assert verify_file(p, ref).status == "SUCCESS"
    assert verify_file(p).status == "UNVERIFIED"
    changed = verify_file(p, "0" * 64)
    assert (changed.status, changed.zip_status) == ("FAILED", "PASSED")
    assert original == p.read_bytes()


def break_crc(folder):
    archive = make(folder,[("records.txt","DATA-123")])
    archive.write_bytes(archive.read_bytes().replace(b"DATA-123",b"DATA-456",1))
    return archive


def test_broken_crc(tmp_path):
    r = verify_file(break_crc(tmp_path))
    assert r.status == "FAILED" and r.zip_status == "FAILED" and "CRC" in r.message


def test_missing_empty_broken(tmp_path):
    p = tmp_path / "new.zip"
    assert verify_file(p).status == "ERROR"
    p.touch()
    assert verify_file(p).zip_status == "SKIPPED"
    p.write_bytes(b"not a zip")
    assert verify_file(p).zip_status == "FAILED"
    assert verify_file(make(tmp_path, [("d/", "")])).status == "FAILED"


@pytest.mark.parametrize("name", ["../outside.txt", "/rooted", "C:/bad.txt", "dir\\file",
                                   "dir/../x", "NUL.txt", "ads:a", "a//b", "foo./x"])
def test_name_policy(tmp_path, monkeypatch, name):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    # ZipInfo при создании на Windows заменяет обратную черту на '/'.
    # Сохраним буквально проверяемое имя, чтобы пример был одинаковым во всех ОС.
    entry = zipfile.ZipInfo("member")
    entry.filename = entry.orig_filename = name
    p = make(tmp_path, [("ok.txt", "text"), (entry, "test")])
    r = verify_file(p)
    assert r.status == "FAILED" and r.zip_status == "FAILED"
    assert list(tmp_path.iterdir()) == [p]


def test_special_member_and_conflicts(tmp_path):
    link = zipfile.ZipInfo("member")
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    assert verify_file(make(tmp_path, [(link, "text")])).status == "FAILED"
    for pair in [("A", "a"), ("a", "a/c"), ("a/b", "a")]:
        assert verify_file(make(tmp_path, [(n, "data") for n in pair])).status == "FAILED"


@pytest.mark.parametrize("opts", [{"archive": 64}, {"entries": 1}, {"expanded": 31},
                                   {"depth": 1}, {"ratio": 1}])
def test_limits(tmp_path, opts):
    p = make(tmp_path, [("folder/a", "a" * 50), ("b", "b")], zipfile.ZIP_DEFLATED)
    assert verify_file(p, limits=Limits(**opts)).status == "FAILED"


def test_cleanup_after_success_and_crc(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    verify_file(ARCHIVES / "billing/billing_01.zip")
    assert not list(tmp_path.iterdir())
    bad = break_crc(tmp_path)
    verify_file(bad)
    assert list(tmp_path.iterdir()) == [bad]


def test_boundary():
    t = datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert freshness(None, t, 24)[0] == "EMPTY"
    assert freshness(t, t + timedelta(hours=24), 24)[0] == "FRESH"
    assert freshness(t, t + timedelta(hours=24, microseconds=1), 24)[0] == "STALE"
    assert freshness(t, t - timedelta(seconds=1), 24)[0] == "FUTURE"


def test_invalid_database(tmp_path):
    p=make(tmp_path,[("snapshot.db",b"invalid")])
    result=verify_file(p,hashlib.sha256(p.read_bytes()).hexdigest())
    assert (result.status,result.zip_status,result.db_status)==("FAILED","PASSED","FAILED")
    assert verify_file(p).db_status=="SKIPPED"


def test_foreign_key_check(tmp_path):
    import sqlite3
    from contextlib import closing
    target=tmp_path/"dangling.db"
    with closing(sqlite3.connect(target)) as db:
        db.executescript('''PRAGMA foreign_keys=OFF;
            CREATE TABLE parent(id INTEGER PRIMARY KEY);
            CREATE TABLE child(pid INTEGER REFERENCES parent(id));
            INSERT INTO child VALUES(14);''')
    p=make(tmp_path,[("snapshot.db",target.read_bytes())])
    result=verify_file(p,hashlib.sha256(p.read_bytes()).hexdigest())
    assert result.db_status=="FAILED" and "ссылк" in result.message
