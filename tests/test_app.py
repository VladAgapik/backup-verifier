import logging
import pytest
from streamlit.testing.v1 import AppTest
from database import ROOT, database


@pytest.fixture
def panel_log():
    # На Windows занятый журнал нельзя удалить вместе с временной папкой.
    logger = logging.getLogger("backups")
    before, level = set(logger.handlers), logger.level
    yield
    for handler in set(logger.handlers) - before:
        logger.removeHandler(handler)
        handler.close()
    logger.setLevel(level)


def test_operator_routes(isolated, panel_log):
    panel = AppTest.from_file(str(ROOT / "app.py"), default_timeout=20).run()
    assert not panel.exception
    with database() as db:
        assert db.execute("SELECT COUNT(*) FROM verification_runs").fetchone()[0] == 0
    next(button for button in panel.button if button.label=="Запустить проверку").click().run()
    with database() as db:
        assert db.execute("SELECT count(*) FROM verification_runs").fetchone()[0] == 8
    for name in ("История", "Оповещения", "Источники", "Эталоны", "Аудит", "База оператора", "Обзор"):
        panel.button(key=name).click().run()
        assert panel.session_state.page == name
        assert not panel.exception and not panel.error
    with database() as db:
        assert db.execute("SELECT COUNT(*) FROM verification_runs").fetchone()[0] == 8
