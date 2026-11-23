import os
import tempfile
from datetime import date, timedelta

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["SECRET_KEY"] = "test-secret-key-test-secret-key-0123456789"

import pytest
from fastapi.testclient import TestClient

from app import app, compute_stats

D = date.today()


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
