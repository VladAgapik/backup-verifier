"""Локальная однопользовательская панель. Запуск: python -m streamlit run app.py"""
from datetime import datetime, timedelta, timezone
from html import escape
import sqlite3

import streamlit as st
from database import (ROOT, Busy, data_dir, configure, database, history, mark_read,
                      overview, register, set_reference, sources, operator_database, source_path)
from service import run_checks
from verify import setup_log

st.set_page_config(page_title="Контроль копий", page_icon="🗂️", layout="wide")
st.html("<style>" + (ROOT / "style.css").read_text(encoding="utf-8") + "</style>")
setup_log()
MSK = timezone(timedelta(hours=3))
FRESH = {"FRESH": ("В срок", "good"), "STALE": ("Просрочено", "warn"),
         "EMPTY": ("Нет копий", "warn"), "UNAVAILABLE": ("Нет доступа", "bad"),
         "FUTURE": ("Часы", "warn"), None: ("Нет данных", "neutral")}
STATUS = {"SUCCESS": "good", "UNVERIFIED": "warn", "ERROR": "bad", "FAILED": "bad"}
MENU = ["Обзор", "История", "Оповещения", "Источники", "Эталоны", "Аудит", "База оператора"]


def dt(value):
    return datetime.fromisoformat(value).astimezone(MSK).strftime("%d.%m.%Y %H:%M") if value else "—"


def clean(value):
    return escape(str(value))


def label(text, color="neutral"):
    return f'<span class="pill {color}">{clean(text)}</span>'


def heading(title, sub):
    st.html(f'<div class="headline">{title}</div>'
            f'<div class="subline">{sub}</div>')


def section(title, note=""):
    st.html(f'<div class="sect">{title}<small>{note}</small></div>')


def table(headers, rows):
    th = "".join(f"<th>{h}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{v}</td>" for v in row) + "</tr>" for row in rows)
    if body:
        st.html(f'<div class="surface"><table class="grid"><thead><tr>{th}</tr></thead>'
                f'<tbody>{body}</tbody></table></div>')
    else:
        st.info("Нет записей для показа.")


def done(message):
    st.session_state.notice = message
    st.rerun()


def navigation(db):
    n = db.execute("SELECT COUNT(*) FROM alerts WHERE read_at IS NULL").fetchone()[0]
    with st.sidebar:
        st.html("""<div class="brand"><span class="mark">✓</span>Контроль</div>
        <div class="navlabel">Рабочая область</div>""")
        if "page" not in st.session_state:
            st.session_state.page = MENU[0]
        for name in MENU:
            caption = f"{name}  ({n})" if name == MENU[2] else name
            if st.button(caption, key=name, width="stretch",
                         type="primary" if st.session_state.page == name else "secondary"):
                st.session_state.page = name
                st.rerun()
        st.html('<div class="sidehint"><b>Локальный режим</b><br>SQLite · время по Москве<br>'
                'ZIP · SHA-256 · SQLite</div>')
        if st.button("Обновить", width="stretch"):
            st.rerun()
    if "notice" in st.session_state:
        st.success(st.session_state.pop("notice"))


def alerts(db, short=False):
    if not short:
        heading("Оповещения", "Ошибки файлов и нарушения срока отображаются отдельно.")
    unread = short or st.toggle("Только непрочитанные", value=True)
    records = db.execute("""SELECT a.*,s.name FROM alerts a JOIN backup_sources s ON s.id=a.source_id
                  WHERE (?=0 OR read_at IS NULL) ORDER BY a.id DESC LIMIT ?""",
                         (unread, 4 if short else 100)).fetchall()
    if not records:
        st.caption("Нет оповещений для показа.")
        return
    table(["Событие", "Источник", "Причина", "Время, МСК"], [
        [label("Ошибка", "bad") if r["severity"] == "ERROR" else label("Внимание", "warn"),
         clean(r["name"]), clean(r["message"]),
         f'<small>#{r["id"]} · {dt(r["created_at"])}{" · прочитано" if r["read_at"] else ""}</small>']
        for r in records])
    if not short and (ids := [r["id"] for r in records if not r["read_at"]]):
        aid = st.selectbox("Номер уведомления", ids, format_func=lambda k: f"#{k}")
        if st.button("Отметить прочитанным", type="primary"):
            mark_read(db, aid)
            done(f"Уведомление #{aid} прочитано.")


def dashboard(db):
    rows = [s for s in overview(db) if s["active"]]
    heading("Состояние резервных копий", "Здесь показан последний результат по каждому источнику. Проверка запускается вручную.")
    if not rows:
        st.info("Добавьте каталог на странице «Источники» или включите существующий источник.")
        return
    if not any(row["scan"] for row in rows):
        files = db.execute("SELECT COUNT(*) FROM backup_files").fetchone()[0]
        st.info(f"В реестре файлов — {files}. Выберите источник и нажмите «Запустить проверку».")
    opts = {0: "Все активные источники", **{s["id"]: s["name"] for s in rows}}
    left, right = st.columns([3, 1], vertical_alignment="bottom")
    sid = left.selectbox("Источник", opts, format_func=opts.get, label_visibility="collapsed")
    if right.button("Запустить проверку", type="primary", width="stretch"):
        with st.spinner("Проверка файлов…"):
            stats = run_checks(db, sid=sid or None)
        done(f"Завершено. Проверено файлов — {sum(s['files'] for s in stats)}, "
             f"замечаний — {sum(s['problems'] for s in stats)}.")
    total = sum(r["total"] for r in rows)
    cards = ""
    for key, name, color in [("total", "Проверено ZIP", "#335574"), ("ok", "Подтверждены", "#108265"),
                             ("bad", "Ошибки", "#c84c3b"), ("unknown_count", "Без эталона", "#ad680a")]:
        n = sum(r[key] for r in rows)
        cards += (f'<div class="stat"><div class="statlabel">{name}</div><div class="statval" '
                  f'style="color:{color}">{n}</div><div class="bar"><div style="background:{color};'
                  f'width:{100*n/max(total,1):.2f}%"></div></div></div>')
    st.html(f'<div class="metrics">{cards}</div>')
    section("Источники", "Свежесть определяется по времени изменения ZIP")
    def counts(row):
        return " ".join(label(f"{row[k]} {t}", c) for k, t, c in [
            ("ok", "усп.", "good"), ("bad", "ошиб.", "bad"), ("unknown_count", "без эт.", "warn")
        ] if row[k]) or "—"
    table(["Система", "Последняя копия", "Срок", "Результаты", "Проверка, МСК"], [
        [f'<b>{clean(r["name"])}</b>', dt(r["latest_at"]), label(*FRESH[r["freshness"]]),
         counts(r), dt(r["finished_at"])] for r in rows])
    section("Новые оповещения", "До четырёх последних непрочитанных")
    alerts(db, short=True)


def journal(db):
    heading("История проверок", "Выберите архив в списке ниже, чтобы сопоставить контрольные суммы.")
    by_id = {None: "Все источники", **{r["id"]: r["name"] for r in sources(db)}}
    a, b = st.columns(2)
    sid = a.selectbox("Система", list(by_id), format_func=by_id.get)
    st_code = b.selectbox("Результат", ["Все статусы", *STATUS])
    runs = history(db, sid, None if st_code == "Все статусы" else st_code)
    section("Проверки файлов", "До 200 последних записей")
    table(["№", "Файл", "Результат", "ZIP", "SQLite", "Режим", "Время, МСК"], [
        [r["id"], f'<b>{clean(r["file_path"])}</b><br><small>{clean(r["name"])}</small>',
         label(r["status"], STATUS[r["status"]]), r["zip_status"], r["db_status"],
         "По сроку" if r["mode"] == "SCHEDULED" else "Вручную", dt(r["finished_at"])] for r in runs])
    if runs:
        k = st.selectbox("Подробности проверки", range(len(runs)),
                         format_func=lambda i: f'#{runs[i]["id"]} · {runs[i]["file_path"]}')
        r = runs[k]
        st.text(r["message"])
        st.code(f"Эталон   {r['expected_sha256'] or 'не задан'}\nПо факту {r['actual_sha256'] or 'нет данных'}")
        st.caption(f"Размер {r['size_bytes']} байт · Проход #{r['scan_id']} · Срок {r['freshness']}")
    with st.expander("Проходы по источникам, включая пустые каталоги"):
        scans = db.execute("""SELECT c.*,s.name FROM source_scans c JOIN backup_sources s ON c.source_id=s.id
          WHERE (? IS NULL OR s.id=?) ORDER BY c.id DESC LIMIT 100""", (sid, sid)).fetchall()
        table(["№", "Источник", "Срок", "Сообщение", "Время"], [
            [r["id"], clean(r["name"]), label(*FRESH[r["freshness"]]), clean(r["message"]),
             dt(r["finished_at"])] for r in scans])


def registry(db):
    heading("Источники", "Интервал применяется при вызове verify.py --due. Команду запускает пользователь.")
    rows = sources(db)
    if rows:
        table(["Источник", "Возраст до", "Проверка", "По сроку, МСК", "Состояние"], [
            [f'<b>{clean(r["name"])}</b><br><small>{clean(r["system_type"])}</small>',
             f'{r["expected_interval_hours"]} ч', f'{r["interval_minutes"]} мин' if r["enabled"] else "Выкл.",
             dt(r["last_run_at"]), label("Активен", "good") if r["active"] else label("Отключён")] for r in rows])
        section("Настройки источника")
        i = st.selectbox("Выберите источник", range(len(rows)), format_func=lambda i: rows[i]["name"])
        r = rows[i]
        folder = source_path(r["directory_path"])
        if folder.is_relative_to(data_dir()):
            st.text("Каталог данных / " + folder.relative_to(data_dir()).as_posix())
        else:
            st.text(str(folder))
        with st.form(f"edit_{r['id']}"):
            a, b = st.columns(2)
            hours = a.number_input("Допустимый возраст, ч", 1, 87600, r["expected_interval_hours"])
            minutes = b.number_input("Интервал проверок, мин", 1, 525600, r["interval_minutes"])
            active = a.checkbox("Источник активен", bool(r["active"]))
            enabled = b.checkbox("Учитывать при отборе по сроку", bool(r["enabled"]))
            if st.form_submit_button("Сохранить настройки", type="primary"):
                configure(db, r["id"], hours, minutes, active, enabled)
                done("Настройки сохранены. Срок пересчитается при следующей проверке.")
    with st.expander("Добавить источник", expanded=not rows):
        with st.form("register"):
            name = st.text_input("Название")
            kind = st.text_input("Тип системы")
            path = st.text_input("Абсолютный путь к каталогу ZIP")
            a, b = st.columns(2)
            hours = a.number_input("Порог, ч", 1, 87600, 24)
            minutes = b.number_input("Период, мин", 1, 525600, 60)
            if st.form_submit_button("Добавить", type="primary"):
                register(db, name, kind, path, hours, minutes)
                done("Источник добавлен. Запустите проверку на странице «Обзор».")


def references(db):
    heading("Эталоны SHA-256", "Используйте значения из независимого доверенного источника.")
    rows = db.execute("""SELECT f.*,s.name FROM backup_files f JOIN backup_sources s
                         ON s.id=f.source_id ORDER BY s.id,f.file_path""").fetchall()
    if not rows:
        st.info("Сначала запустите проверку.")
        return
    i = st.selectbox("Зарегистрированный файл", range(len(rows)),
                     format_func=lambda i: f'{rows[i]["name"]} / {rows[i]["file_path"]}')
    f = rows[i]
    st.caption("Текущий эталон")
    st.code(f["reference_sha256"] or "не задан")
    with st.form(f"reference_{f['id']}", clear_on_submit=True):
        value = st.text_input("Доверенная контрольная сумма (64 символа)")
        clear = st.checkbox("Удалить эталон для этого файла")
        confirmed = st.checkbox("Подтверждаю изменение эталона")
        if st.form_submit_button("Сохранить эталон", type="primary"):
            if not confirmed or (not value.strip() and not clear) or (value.strip() and clear):
                st.error("Укажите сумму или выберите удаление и подтвердите изменение.")
            else:
                set_reference(db, f["id"], value)
                done("Эталон изменён. Запустите новую проверку, чтобы сравнить файл.")
    st.caption("Прошлые записи в истории остаются без изменений.")


def audit_log(db):
    heading("Журнал действий", "Регистрация, изменение настроек и проходы проверки.")
    rows = db.execute("SELECT * FROM audit_events ORDER BY id DESC LIMIT 100").fetchall()
    table(["Время, МСК", "Действие", "Подробности"],
          [[dt(r["created_at"]), label(r["action"]), clean(r["details"].replace(str(data_dir()), "Каталог данных"))] for r in rows])


def rub(kopecks):
    return f"{kopecks / 100:,.2f}".replace(",", " ").replace(".", ",") + " ₽"


def operator_view(_journal):
    heading("База оператора", "data/telecom.db · Только чтение · Состояние на 19 декабря 2026 года")
    with operator_database() as op:
        counts = op.execute("""SELECT (SELECT COUNT(*) FROM contracts),
            (SELECT COUNT(*) FROM charges), (SELECT COUNT(*) FROM payments),
            (SELECT COUNT(*) FROM tickets), (SELECT COUNT(*) FROM equipment)""").fetchone()
        table(["Договоры", "Начисления", "Платежи", "Обращения", "Оборудование"], [list(counts)])
        options = [r[0] for r in op.execute("SELECT number FROM contracts ORDER BY number")]
        if not options:
            st.info("Договоры отсутствуют.")
            return
        selected = st.selectbox("Номер договора", options, index=min(24, len(options)-1))
        row = op.execute("""SELECT c.id, c.site_id, t.name, t.speed_mbps, s.code, c.started_on,
            c.status, t.monthly_kopecks FROM contracts c JOIN tariffs t ON c.tariff_id=t.id
            JOIN sites s ON c.site_id=s.id WHERE c.number=?""", (selected,)).fetchone()
        table(["Тариф", "Скорость", "Абонплата", "Узел", "С даты", "Состояние"], [[
            clean(row["name"]), f'{row["speed_mbps"]} Мбит/с', rub(row["monthly_kopecks"]),
            clean(row["code"]), clean(row["started_on"]),
            label("Активен","good") if row["status"]=="ACTIVE" else label("Приостановлен","warn")]])
        billed = op.execute("SELECT COALESCE(SUM(amount_kopecks),0) FROM charges WHERE contract_id=?",
                            (row["id"],)).fetchone()[0]
        paid = op.execute("SELECT COALESCE(SUM(amount_kopecks),0) FROM payments WHERE contract_id=?",
                          (row["id"],)).fetchone()[0]
        section("Расчёты", "Итого за весь период")
        table(["Начислено", "Оплачено", "Остаток к оплате"], [
            [rub(billed), rub(paid), f"<b>{rub(billed-paid)}</b>"]])
        section("Оборудование узла", clean(row["code"]))
        items = op.execute("""SELECT asset_tag,kind,firmware,configured_on FROM equipment
                               WHERE site_id=? ORDER BY id""", (row["site_id"],))
        table(["Код", "Устройство", "Версия ПО", "Настройка"], [[clean(x) for x in item] for item in items])
        with st.expander("Обращения по договору"):
            reqs = op.execute("""SELECT id,opened_on,category,status FROM tickets
                              WHERE contract_id=? ORDER BY id DESC""", (row["id"],))
            table(["№", "Дата", "Тема", "Статус"], [[clean(x) for x in item] for item in reqs])


try:
    with database() as conn:
        navigation(conn)
        pages = [dashboard, journal, alerts, registry, references, audit_log, operator_view]
        pages[MENU.index(st.session_state.page)](conn)
except sqlite3.IntegrityError:
    st.error("Проверьте значения. Название и путь к каталогу должны быть уникальными.")
except (Busy, OSError, ValueError, sqlite3.Error) as err:
    st.error(str(err))
