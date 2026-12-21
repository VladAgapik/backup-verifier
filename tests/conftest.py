"""Индивидуальная рабочая папка для каждого теста. Файлы проекта не изменяются."""
import os
import shutil
import sqlite3
from contextlib import closing
from time import time
import pytest
from database import ROOT, database


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    folder = tmp_path / "Данные оператора"
    folder.mkdir()
    original = ROOT / "data"
    shutil.copytree(original / "backups", folder / "backups")
    shutil.copyfile(original / "telecom.db", folder / "telecom.db")
    monkeypatch.setenv("BACKUP_DATA", str(folder))
    # Собственный журнал исключает зависимость от действий пользователя в панели.
    with closing(sqlite3.connect(folder / "monitor.db")) as db:
        db.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
        db.executescript((ROOT / "docs" / "registry.sql").read_text(encoding="utf-8"))
    moment = time() - 1800
    for p in (folder / "backups").rglob("*.zip"):
        os.utime(p, (moment, moment))
    return folder


@pytest.fixture
def db(isolated):
    with database() as conn:
        yield conn
