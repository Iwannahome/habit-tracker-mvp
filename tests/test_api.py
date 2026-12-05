import os
import tempfile
from datetime import date, timedelta

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["SECRET_KEY"] = "test-secret-key-test-secret-key-0123456789"

import pytest
from fastapi.testclient import TestClient

from app import app, compute_stats
from habit_logic import user_today

D = user_today("UTC")  # новые пользователи по умолчанию живут в UTC


def days(*offsets):
    return {D - timedelta(days=o) for o in offsets}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def auth(client, username):
    client.post("/auth/register", json={"username": username, "password": "S3cretPass!"})
    token = client.post("/auth/login", json={"username": username, "password": "S3cretPass!"}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


# ---------- статистика ----------
def test_streak_counts_consecutive_days():
    s = compute_stats(days(0, 1, 2), D)
    assert s["current_streak"] == 3 and s["best_streak"] == 3


def test_streak_not_broken_until_day_ends():
    s = compute_stats(days(1, 2), D)  # сегодня ещё не отмечено
    assert s["current_streak"] == 2


def test_streak_breaks_after_missed_day():
    s = compute_stats(days(2, 3), D)  # вчера пропущено
    assert s["current_streak"] == 0 and s["best_streak"] == 2


def test_best_streak_after_gap():
    s = compute_stats(days(0, 1, 3, 4, 5), D)
    assert s["current_streak"] == 2 and s["best_streak"] == 3


def test_rates():
    s = compute_stats(days(0, 1, 2), D)
    assert s["rate_7_days"] == 42.9 and s["rate_30_days"] == 10.0


def test_empty_stats():
    s = compute_stats(set(), D)
    assert s["current_streak"] == 0 and s["best_streak"] == 0 and s["rate_7_days"] == 0


# ---------- аутентификация ----------
def test_duplicate_username(client):
    auth(client, "dup")
    r = client.post("/auth/register", json={"username": "dup", "password": "S3cretPass!"})
    assert r.status_code == 409


def test_wrong_password_and_unknown_user_same_answer(client):
    auth(client, "known")
    a = client.post("/auth/login", json={"username": "known", "password": "WrongPass123"})
    b = client.post("/auth/login", json={"username": "nobody", "password": "WrongPass123"})
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


def test_validation_error_does_not_echo_password(client):
    r = client.post("/auth/register", json={"username": "abc", "password": "Zq9-x"})
    assert r.status_code == 422
    assert "Zq9-x" not in r.text and "input" not in r.text


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer abc.def.ghi"}])
def test_protected_routes_need_valid_token(client, headers):
    assert client.get("/habits", headers=headers).status_code == 401


# ---------- привычки ----------
def test_crud_cycle(client):
    h = auth(client, "crud")
    r = client.post("/habits", json={"name": "  Читать  "}, headers=h)
    assert r.status_code == 201 and r.json()["name"] == "Читать"
    hid = r.json()["id"]
    assert client.get("/habits", headers=h).json()["habits"][0]["id"] == hid
    assert client.patch(f"/habits/{hid}", json={"name": "Читать 20 минут"}, headers=h).json()["name"] == "Читать 20 минут"
    assert client.delete(f"/habits/{hid}", headers=h).status_code == 204
    assert client.get(f"/habits/{hid}", headers=h).status_code == 404


@pytest.mark.parametrize("body", [{"name": "   "}, {"name": ""}, {"name": "x" * 101}])
def test_bad_names_rejected(client, body):
    assert client.post("/habits", json=body, headers=auth(client, "names")).status_code == 422


@pytest.mark.parametrize("body", [{}, {"name": None}, {"description": None}, {"archived": None}, {"name": "  "}])
def test_patch_rejects_empty_and_null(client, body):
    h = auth(client, "patcher")
    hid = client.post("/habits", json={"name": "Вода"}, headers=h).json()["id"]
    assert client.patch(f"/habits/{hid}", json=body, headers=h).status_code == 422


def test_other_user_cannot_touch_habit(client):
    owner, other = auth(client, "owner"), auth(client, "intruder")
    hid = client.post("/habits", json={"name": "Бег"}, headers=owner).json()["id"]
    today = D.isoformat()
    assert client.get(f"/habits/{hid}", headers=other).status_code == 404
    assert client.patch(f"/habits/{hid}", json={"name": "x"}, headers=other).status_code == 404
    assert client.delete(f"/habits/{hid}", headers=other).status_code == 404
    assert client.put(f"/habits/{hid}/checkins/{today}", headers=other).status_code == 404
    assert client.get(f"/habits/{hid}/stats", headers=other).status_code == 404


# ---------- отметки ----------
def test_checkin_rules(client):
    h = auth(client, "checker")
    hid = client.post("/habits", json={"name": "Зарядка"}, headers=h).json()["id"]
    today = D.isoformat()
    assert client.put(f"/habits/{hid}/checkins/{today}", headers=h).status_code == 201
    assert client.put(f"/habits/{hid}/checkins/{today}", headers=h).status_code == 200  # без дубля
    assert client.put(f"/habits/{hid}/checkins/{(D + timedelta(days=1)).isoformat()}", headers=h).status_code == 422
    assert client.put(f"/habits/{hid}/checkins/{(D - timedelta(days=8)).isoformat()}", headers=h).status_code == 422
    assert client.put(f"/habits/{hid}/checkins/not-a-date", headers=h).status_code == 422
    assert client.get("/today", headers=h).json()["done"] == 1
    assert client.delete(f"/habits/{hid}/checkins/{today}", headers=h).status_code == 204
    assert client.get("/today", headers=h).json()["done"] == 0


def test_archived_habit_rejects_checkins_and_leaves_today(client):
    h = auth(client, "archiver")
    hid = client.post("/habits", json={"name": "Йога"}, headers=h).json()["id"]
    client.patch(f"/habits/{hid}", json={"archived": True}, headers=h)
    assert client.put(f"/habits/{hid}/checkins/{D.isoformat()}", headers=h).status_code == 409
    assert client.get("/today", headers=h).json()["total"] == 0


def test_stats_endpoint_matches_checkins(client):
    h = auth(client, "stater")
    hid = client.post("/habits", json={"name": "Сон до 23:00"}, headers=h).json()["id"]
    for off in (0, 1, 2, 4):
        client.put(f"/habits/{hid}/checkins/{(D - timedelta(days=off)).isoformat()}", headers=h)
    s = client.get(f"/habits/{hid}/stats", headers=h).json()
    assert s["current_streak"] == 3 and s["best_streak"] == 3 and s["total_checkins"] == 4
    assert client.get("/stats", headers=h).json()["habits"][0]["habit_id"] == hid


def test_deleting_habit_removes_its_checkins(client):
    h = auth(client, "cascade")
    hid = client.post("/habits", json={"name": "Вода"}, headers=h).json()["id"]
    client.put(f"/habits/{hid}/checkins/{D.isoformat()}", headers=h)
    client.delete(f"/habits/{hid}", headers=h)
    from app import connect
    conn = connect()
    assert conn.execute("SELECT COUNT(*) FROM checkins WHERE habit_id = ?", (hid,)).fetchone()[0] == 0
    conn.close()


# ---------- этап 4: тип, расписание, цвет, категория ----------
def test_new_habit_fields_and_defaults(client):
    h = auth(client, "fields")
    d = client.post("/habits", json={"name": "Зарядка"}, headers=h).json()
    assert d["kind"] == "good" and d["weekdays"] == [0, 1, 2, 3, 4, 5, 6] and d["color"] == "#176b55" and d["category"] == ""
    d = client.post("/habits", json={"name": "Сладкое", "kind": "bad", "weekdays": [4, 0, 0], "color": "#b84242", "category": " Еда "}, headers=h).json()
    assert d["kind"] == "bad" and d["weekdays"] == [0, 4] and d["category"] == "Еда"


@pytest.mark.parametrize("body", [
    {"kind": "evil"}, {"weekdays": []}, {"weekdays": [7]}, {"weekdays": [-1]}, {"color": "red"}, {"category": "x" * 31},
])
def test_bad_new_fields_rejected(client, body):
    h = auth(client, "badfields")
    assert client.post("/habits", json={"name": "Тест", **body}, headers=h).status_code == 422


def test_patch_changes_kind_and_weekdays(client):
    h = auth(client, "patchnew")
    hid = client.post("/habits", json={"name": "Бег"}, headers=h).json()["id"]
    d = client.patch(f"/habits/{hid}", json={"kind": "bad", "weekdays": [1, 3]}, headers=h).json()
    assert d["kind"] == "bad" and d["weekdays"] == [1, 3] and d["name"] == "Бег"
    assert client.patch(f"/habits/{hid}", json={"weekdays": None}, headers=h).status_code == 422


def test_checkin_rejected_on_unscheduled_weekday(client):
    h = auth(client, "weekday")
    other = (D.weekday() + 1) % 7
    hid = client.post("/habits", json={"name": "Йога", "weekdays": [D.weekday()]}, headers=h).json()["id"]
    day_off = next(D - timedelta(days=i) for i in range(1, 7) if (D - timedelta(days=i)).weekday() == other)
    assert client.put(f"/habits/{hid}/checkins/{day_off.isoformat()}", headers=h).status_code == 422
    assert client.put(f"/habits/{hid}/checkins/{D.isoformat()}", headers=h).status_code == 201


def test_today_counts_only_scheduled_habits(client):
    h = auth(client, "todaysched")
    client.post("/habits", json={"name": "Каждый день"}, headers=h)
    client.post("/habits", json={"name": "Не сегодня", "weekdays": [(D.weekday() + 1) % 7]}, headers=h)
    t = client.get("/today", headers=h).json()
    assert t["total"] == 1 and len(t["habits"]) == 2
    assert [x["scheduled"] for x in t["habits"]] == [True, False]


# ---------- этап 4: часовой пояс ----------
def test_me_and_timezone(client):
    h = auth(client, "tzuser")
    assert client.get("/me", headers=h).json()["timezone"] == "UTC"
    r = client.patch("/me", json={"timezone": "Pacific/Kiritimati"}, headers=h)  # UTC+14
    assert r.status_code == 200 and r.json()["timezone"] == "Pacific/Kiritimati"
    assert client.get("/me", headers=h).json()["today"] == user_today("Pacific/Kiritimati").isoformat()
    assert client.patch("/me", json={"timezone": "Mars/Olympus"}, headers=h).status_code == 422
    assert client.get("/me").status_code == 401


# ---------- этап 4: календарь, огонёк, аналитика ----------
def test_calendar_endpoint(client):
    h = auth(client, "calendar")
    hid = client.post("/habits", json={"name": "Чтение"}, headers=h).json()["id"]
    client.put(f"/habits/{hid}/checkins/{D.isoformat()}", headers=h)
    cal = client.get(f"/habits/{hid}/calendar", params={"month": D.strftime("%Y-%m")}, headers=h).json()
    assert cal["done"] == 1 and cal["month"] == D.strftime("%Y-%m")
    assert any(c["date"] == D.isoformat() and c["done"] and c["editable"] for c in cal["days"])
    assert client.get(f"/habits/{hid}/calendar", params={"month": "2026-13"}, headers=h).status_code == 422
    assert client.get(f"/habits/{hid}/calendar", params={"month": "1999-01"}, headers=h).status_code == 422
    assert client.get(f"/habits/{hid}/calendar", headers=auth(client, "calendar2")).status_code == 404


def test_flame_in_today_and_stats(client):
    h = auth(client, "flame")
    hid = client.post("/habits", json={"name": "Вода"}, headers=h).json()["id"]
    for off in range(3):
        client.put(f"/habits/{hid}/checkins/{(D - timedelta(days=off)).isoformat()}", headers=h)
    item = client.get("/today", headers=h).json()["habits"][0]
    assert item["current_streak"] == 3 and item["flame_level"] == 2
    assert client.get(f"/habits/{hid}/stats", headers=h).json()["flame_level"] == 2


def test_overview_endpoint(client):
    h = auth(client, "overview")
    good = client.post("/habits", json={"name": "Бег"}, headers=h).json()["id"]
    bad = client.post("/habits", json={"name": "Сладкое", "kind": "bad"}, headers=h).json()["id"]
    for hid in (good, bad):
        client.put(f"/habits/{hid}/checkins/{D.isoformat()}", headers=h)
    o = client.get("/stats/overview", headers=h).json()
    assert o["active_habits"] == 2 and o["by_kind"]["good"]["habits"] == 1 and o["by_kind"]["bad"]["habits"] == 1
    assert len(o["heatmap"]["days"]) == 365 and len(o["trend"]) == 8 and o["perfect_days_30"] == 1
    assert client.get("/stats/overview").status_code == 401


def test_old_database_is_migrated(tmp_path, monkeypatch):
    """База этапов 2-3 без новых колонок открывается и получает значения по умолчанию."""
    import sqlite3
    import app as app_module
    old = tmp_path / "old.db"
    conn = sqlite3.connect(old)
    conn.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE, salt TEXT NOT NULL,
                            password_hash TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE habits (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, name TEXT NOT NULL,
                             description TEXT NOT NULL DEFAULT '', archived INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
        INSERT INTO users VALUES (1, 'old', 'aa', 'bb', '2026-11-01');
        INSERT INTO habits VALUES (1, 1, 'Старая привычка', '', 0, '2026-11-01');
    """)
    conn.row_factory = sqlite3.Row
    app_module.migrate(conn)
    row = conn.execute("SELECT * FROM habits WHERE id = 1").fetchone()
    assert (row["kind"], row["weekdays"], row["color"], row["category"]) == ("good", 127, "#176b55", "")
    assert conn.execute("SELECT timezone FROM users WHERE id = 1").fetchone()[0] == "UTC"
    app_module.migrate(conn)  # повторный запуск безопасен


def test_reminder_time_can_be_created_and_updated(client):
    h = auth(client, "reminders")
    created = client.post("/habits", json={"name": "Читать", "reminder_time": "20:30"}, headers=h)
    assert created.status_code == 201
    habit_id = created.json()["id"]
    assert created.json()["reminder_time"] == "20:30"
    updated = client.patch(f"/habits/{habit_id}", json={"reminder_time": "07:15"}, headers=h)
    assert updated.status_code == 200 and updated.json()["reminder_time"] == "07:15"
    cleared = client.patch(f"/habits/{habit_id}", json={"reminder_time": None}, headers=h)
    assert cleared.status_code == 200 and cleared.json()["reminder_time"] is None


@pytest.mark.parametrize("value", ["25:00", "12:60", "7:30", "abc"])
def test_invalid_reminder_time_rejected(client, value):
    h = auth(client, "badreminder")
    response = client.post("/habits", json={"name": "Читать", "reminder_time": value}, headers=h)
    assert response.status_code == 422


# ---------- дополнительные функции этапа 4 ----------
def test_theme_settings_are_user_scoped(client):
    h = auth(client, "theme-user")
    assert client.get("/settings", headers=h).json()["theme"] == "system"
    assert client.patch("/settings", json={"theme": "dark"}, headers=h).json()["theme"] == "dark"
    assert client.get("/settings", headers=h).json()["theme"] == "dark"
    assert client.patch("/settings", json={"theme": "neon"}, headers=h).status_code == 422


def test_invalid_replace_backup_does_not_delete_existing_data(client):
    h = auth(client, "backup-safety")
    client.post("/habits", json={"name": "Оставить"}, headers=h)
    invalid = {"version": 1, "mode": "replace", "habits": [{"name": "Плохая", "color": "red"}]}
    assert client.post("/backup/restore", json=invalid, headers=h).status_code == 422
    habits = client.get("/habits", headers=h).json()["habits"]
    assert len(habits) == 1 and habits[0]["name"] == "Оставить"


def test_routines_do_not_duplicate_or_delete_habits(client):
    h = auth(client, "routine-user")
    a = client.post("/habits", json={"name": "Вода"}, headers=h).json()["id"]
    b = client.post("/habits", json={"name": "Зарядка"}, headers=h).json()["id"]
    created = client.post("/routines", json={"name": "Утро", "habit_ids": [a, b, a]}, headers=h)
    assert created.status_code == 201
    assert created.json()["habit_ids"] == [a, b]
    assert client.delete(f"/routines/{created.json()['id']}", headers=h).status_code == 204
    assert client.get("/habits", headers=h).json()["habits"]
    assert client.post("/routines", json={"name": "Чужая", "habit_ids": [999999]}, headers=h).status_code == 422


def test_achievements_unlock_idempotently(client):
    h = auth(client, "achievement-user")
    habit_id = client.post("/habits", json={"name": "Чтение"}, headers=h).json()["id"]
    first = client.get("/achievements", headers=h).json()
    assert any(x["id"] == "first_habit" and x["unlocked"] for x in first["items"])
    client.put(f"/habits/{habit_id}/checkins/{D.isoformat()}", headers=h)
    second = client.get("/achievements", headers=h).json()
    assert any(x["id"] == "first_checkin" and x["unlocked"] for x in second["items"])
    third = client.get("/achievements", headers=h).json()
    assert third["unlocked"] == second["unlocked"]


def test_backup_export_and_restore_preserve_history_and_routines(client):
    h = auth(client, "backup-user")
    habit_id = client.post("/habits", json={"name": "Читать"}, headers=h).json()["id"]
    client.put(f"/habits/{habit_id}/checkins/{D.isoformat()}", headers=h)
    client.post("/routines", json={"name": "Вечер", "habit_ids": [habit_id]}, headers=h)
    client.patch("/settings", json={"theme": "dark"}, headers=h)
    client.patch("/me", json={"timezone": "Europe/Moscow"}, headers=h)
    backup = client.get("/backup/export", headers=h).json()
    assert backup["habits"][0]["checkins"] == [D.isoformat()]
    assert backup["routines"][0]["habit_ids"] == [habit_id]
    result = client.post("/backup/restore", json={**backup, "mode": "merge"}, headers=h)
    assert result.status_code == 200 and result.json()["restored_routines"] == 1
    data = client.get("/habits", headers=h).json()["habits"]
    assert len(data) == 2
    assert client.get("/settings", headers=h).json()["theme"] == "dark"
    assert client.get("/me", headers=h).json()["timezone"] == "Europe/Moscow"


def test_invalid_replace_backup_does_not_delete_existing_data(client):
    h = auth(client, "backup-safety")
    client.post("/habits", json={"name": "Оставить"}, headers=h)
    invalid = {"version": 1, "mode": "replace", "habits": [{"name": "Плохая", "color": "red"}]}
    assert client.post("/backup/restore", json=invalid, headers=h).status_code == 422
    habits = client.get("/habits", headers=h).json()["habits"]
    assert len(habits) == 1 and habits[0]["name"] == "Оставить"
