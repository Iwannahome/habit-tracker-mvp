"""Трекер привычек: MVP серверной части (FastAPI + SQLite + JWT)."""
import hashlib
import hmac
import os
import secrets
import sqlite3
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Optional

import jwt
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, StringConstraints, model_validator

DB_PATH = os.getenv("DB_PATH", "data/habits.db")
SECRET_KEY = os.getenv("SECRET_KEY") or secrets.token_urlsafe(48)  # без SECRET_KEY токены живут до перезапуска
TOKEN_TTL_MIN = 30
BACKDATE_DAYS = 7  # отмечать можно сегодня и ещё 7 дней назад

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE,
    salt          TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS habits (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    archived    INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS checkins (
    habit_id INTEGER NOT NULL REFERENCES habits(id) ON DELETE CASCADE,
    day      TEXT NOT NULL,
    PRIMARY KEY (habit_id, day)
);
CREATE INDEX IF NOT EXISTS idx_habits_user ON habits(user_id);
"""


def connect() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@asynccontextmanager
async def lifespan(_: FastAPI):
    conn = connect()
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()
    yield


app = FastAPI(title="Habit Tracker MVP", version="0.1.0", lifespan=lifespan)
# Веб-клиент может быть открыт с локального адреса или GitHub Pages.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)
bearer = HTTPBearer(auto_error=False)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_: Request, exc: RequestValidationError):
    """Оставляем только поле, текст и тип ошибки: введённое значение (например, пароль) не возвращаем."""
    errors = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": errors})


def get_db():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


# ---------- схемы запросов ----------
class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=8, max_length=128)


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class HabitIn(BaseModel):
    name: Name
    description: Description = ""


class HabitPatch(BaseModel):
    name: Optional[Name] = None
    description: Optional[Description] = None
    archived: Optional[bool] = None

    @model_validator(mode="after")
    def check_fields(self):
        if not self.model_fields_set:
            raise ValueError("Нужно передать хотя бы одно поле")
        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError(f"Поле {field} не может быть null")
        return self


# ---------- пароли и токены ----------
def hash_password(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()


DUMMY_SALT = secrets.token_bytes(16)


def make_token(user_id: int) -> str:
    exp = datetime.now(timezone.utc) + timedelta(minutes=TOKEN_TTL_MIN)
    return jwt.encode({"sub": str(user_id), "exp": exp}, SECRET_KEY, algorithm="HS256")


def current_user(
    creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer),
    conn: sqlite3.Connection = Depends(get_db),
) -> sqlite3.Row:
    unauthorized = HTTPException(401, "Нужен действующий токен", headers={"WWW-Authenticate": "Bearer"})
    if creds is None:
        raise unauthorized
    try:
        payload = jwt.decode(creds.credentials, SECRET_KEY, algorithms=["HS256"])
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise unauthorized
    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        raise unauthorized
    return user


def own_habit(conn: sqlite3.Connection, user_id: int, habit_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM habits WHERE id = ? AND user_id = ?", (habit_id, user_id)
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Привычка не найдена")
    return row


def habit_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"],
        "archived": bool(row["archived"]),
        "created_at": row["created_at"],
    }


# ---------- статистика ----------
def compute_stats(days: set, today: date) -> dict:
    """Серии и процент выполнения по множеству дат с отметками."""
    current = 0
    d = today if today in days else today - timedelta(days=1)
    while d in days:
        current += 1
        d -= timedelta(days=1)

    best = run = 0
    prev = None
    for d in sorted(days):
        run = run + 1 if prev is not None and d - prev == timedelta(days=1) else 1
        best = max(best, run)
        prev = d

    def rate(window: int) -> float:
        start = today - timedelta(days=window - 1)
        done = sum(1 for x in days if start <= x <= today)
        return round(done * 100 / window, 1)

    return {
        "current_streak": current,
        "best_streak": best,
        "total_checkins": len(days),
        "rate_7_days": rate(7),
        "rate_30_days": rate(30),
    }


def habit_days(conn: sqlite3.Connection, habit_id: int) -> set:
    rows = conn.execute("SELECT day FROM checkins WHERE habit_id = ?", (habit_id,)).fetchall()
    return {date.fromisoformat(r["day"]) for r in rows}


# ---------- служебное ----------
@app.get("/health")
def health(conn: sqlite3.Connection = Depends(get_db)):
    conn.execute("SELECT 1")
    return {"status": "ok", "db": "ok"}


# ---------- аутентификация ----------
@app.post("/auth/register", status_code=201)
def register(body: Credentials, conn: sqlite3.Connection = Depends(get_db)):
    salt = secrets.token_bytes(16)
    try:
        cur = conn.execute(
            "INSERT INTO users (username, salt, password_hash, created_at) VALUES (?, ?, ?, ?)",
            (body.username, salt.hex(), hash_password(body.password, salt), datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Такой логин уже занят")
    return {"id": cur.lastrowid, "username": body.username}


@app.post("/auth/login")
def login(body: Credentials, conn: sqlite3.Connection = Depends(get_db)):
    user = conn.execute("SELECT * FROM users WHERE username = ?", (body.username,)).fetchone()
    if user is None:
        hash_password(body.password, DUMMY_SALT)  # то же время ответа, что и при неверном пароле
        raise HTTPException(401, "Неверный логин или пароль")
    candidate = hash_password(body.password, bytes.fromhex(user["salt"]))
    if not hmac.compare_digest(candidate, user["password_hash"]):
        raise HTTPException(401, "Неверный логин или пароль")
    return {"access_token": make_token(user["id"]), "token_type": "bearer", "expires_in": TOKEN_TTL_MIN * 60}


# ---------- привычки (CRUD) ----------
@app.post("/habits", status_code=201)
def create_habit(body: HabitIn, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    cur = conn.execute(
        "INSERT INTO habits (user_id, name, description, created_at) VALUES (?, ?, ?, ?)",
        (user["id"], body.name, body.description, datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
    return habit_dict(own_habit(conn, user["id"], cur.lastrowid))


@app.get("/habits")
def list_habits(include_archived: bool = False, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    sql = "SELECT * FROM habits WHERE user_id = ?"
    if not include_archived:
        sql += " AND archived = 0"
    rows = conn.execute(sql + " ORDER BY id", (user["id"],)).fetchall()
    return {"habits": [habit_dict(r) for r in rows]}


@app.get("/habits/{habit_id}")
def get_habit(habit_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    return habit_dict(own_habit(conn, user["id"], habit_id))


@app.patch("/habits/{habit_id}")
def update_habit(habit_id: int, body: HabitPatch, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    habit = own_habit(conn, user["id"], habit_id)
    data = body.model_dump(exclude_unset=True)
    name = data.get("name", habit["name"])
    description = data.get("description", habit["description"])
    archived = int(data.get("archived", bool(habit["archived"])))
    conn.execute(
        "UPDATE habits SET name = ?, description = ?, archived = ? WHERE id = ?",
        (name, description, archived, habit_id),
    )
    conn.commit()
    return habit_dict(own_habit(conn, user["id"], habit_id))


@app.delete("/habits/{habit_id}", status_code=204)
def delete_habit(habit_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    own_habit(conn, user["id"], habit_id)
    conn.execute("DELETE FROM habits WHERE id = ?", (habit_id,))
    conn.commit()
    return Response(status_code=204)


# ---------- отметки за день ----------
@app.put("/habits/{habit_id}/checkins/{day}")
def mark_done(habit_id: int, day: date, response: Response, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    habit = own_habit(conn, user["id"], habit_id)
    if habit["archived"]:
        raise HTTPException(409, "Привычка в архиве: сначала верните её из архива")
    today = date.today()
    if day > today:
        raise HTTPException(422, "Нельзя отметить будущий день")
    if day < today - timedelta(days=BACKDATE_DAYS):
        raise HTTPException(422, f"Отметить можно не более чем за {BACKDATE_DAYS} дней назад")
    cur = conn.execute("INSERT OR IGNORE INTO checkins (habit_id, day) VALUES (?, ?)", (habit_id, day.isoformat()))
    conn.commit()
    response.status_code = 201 if cur.rowcount else 200
    return {"habit_id": habit_id, "day": day.isoformat(), "done": True}


@app.delete("/habits/{habit_id}/checkins/{day}", status_code=204)
def unmark(habit_id: int, day: date, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    own_habit(conn, user["id"], habit_id)
    conn.execute("DELETE FROM checkins WHERE habit_id = ? AND day = ?", (habit_id, day.isoformat()))
    conn.commit()
    return Response(status_code=204)


@app.get("/today")
def today_screen(user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    today = date.today().isoformat()
    rows = conn.execute(
        """SELECT h.id, h.name,
                  EXISTS (SELECT 1 FROM checkins c WHERE c.habit_id = h.id AND c.day = ?) AS done
           FROM habits h WHERE h.user_id = ? AND h.archived = 0 ORDER BY h.id""",
        (today, user["id"]),
    ).fetchall()
    habits = [{"id": r["id"], "name": r["name"], "done": bool(r["done"])} for r in rows]
    return {"date": today, "done": sum(h["done"] for h in habits), "total": len(habits), "habits": habits}


# ---------- статистика ----------
@app.get("/habits/{habit_id}/stats")
def habit_stats(habit_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    habit = own_habit(conn, user["id"], habit_id)
    return {"habit_id": habit_id, "name": habit["name"], **compute_stats(habit_days(conn, habit_id), date.today())}


@app.get("/stats")
def overall_stats(user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    rows = conn.execute("SELECT * FROM habits WHERE user_id = ? AND archived = 0 ORDER BY id", (user["id"],)).fetchall()
    today = date.today()
    items = [
        {"habit_id": r["id"], "name": r["name"], **compute_stats(habit_days(conn, r["id"]), today)} for r in rows
    ]
    return {"date": today.isoformat(), "habits": items}


# Полноценный пользовательский интерфейс; docs/ с визиткой остаётся без изменений.
app.mount("/app-ui", StaticFiles(directory="frontend", html=True), name="app-ui")
