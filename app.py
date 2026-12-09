"""Трекер привычек: MVP серверной части (FastAPI + SQLite + JWT)."""
import hashlib
import hmac
import os
import secrets
import sqlite3
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal, Optional

import jwt
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

import habit_logic as logic
from habit_logic import compute_stats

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
    created_at    TEXT NOT NULL,
    timezone      TEXT NOT NULL DEFAULT 'UTC'
);
CREATE TABLE IF NOT EXISTS habits (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    archived    INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
    created_at  TEXT NOT NULL,
    kind        TEXT NOT NULL DEFAULT 'good' CHECK (kind IN ('good', 'bad')),
    weekdays    INTEGER NOT NULL DEFAULT 127 CHECK (weekdays BETWEEN 1 AND 127),
    color       TEXT NOT NULL DEFAULT '#176b55',
    category    TEXT NOT NULL DEFAULT '',
    reminder_time TEXT
);
CREATE TABLE IF NOT EXISTS checkins (
    habit_id INTEGER NOT NULL REFERENCES habits(id) ON DELETE CASCADE,
    day      TEXT NOT NULL,
    PRIMARY KEY (habit_id, day)
);
CREATE INDEX IF NOT EXISTS idx_habits_user ON habits(user_id);
"""

# Новые колонки добавляются в существующую базу без потери пользовательских данных.
MIGRATIONS = [
    ("users", "timezone", "TEXT NOT NULL DEFAULT 'UTC'"),
    ("habits", "kind", "TEXT NOT NULL DEFAULT 'good'"),
    ("habits", "weekdays", "INTEGER NOT NULL DEFAULT 127"),
    ("habits", "color", "TEXT NOT NULL DEFAULT '#176b55'"),
    ("habits", "category", "TEXT NOT NULL DEFAULT ''"),
    ("habits", "reminder_time", "TEXT"),
]


def migrate(conn: sqlite3.Connection) -> None:
    for table, column, ddl in MIGRATIONS:
        existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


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
    migrate(conn)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS user_settings (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            theme TEXT NOT NULL DEFAULT 'system' CHECK(theme IN ('light','dark','system'))
        );
        CREATE TABLE IF NOT EXISTS achievements (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            icon TEXT NOT NULL,
            threshold INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS user_achievements (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            achievement_id TEXT NOT NULL REFERENCES achievements(id) ON DELETE CASCADE,
            unlocked_at TEXT NOT NULL,
            PRIMARY KEY(user_id, achievement_id)
        );
        CREATE TABLE IF NOT EXISTS routines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            position INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS routine_items (
            routine_id INTEGER NOT NULL REFERENCES routines(id) ON DELETE CASCADE,
            habit_id INTEGER NOT NULL REFERENCES habits(id) ON DELETE CASCADE,
            position INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(routine_id, habit_id)
        );
    """)
    conn.executemany(
        "INSERT OR IGNORE INTO achievements(id,title,description,icon,threshold) VALUES(?,?,?,?,?)",
        [
            ("first_checkin", "Первый шаг", "Поставьте первую отметку", "🌱", 1),
            ("ten_checkins", "В ритме", "Наберите 10 отметок", "✨", 10),
            ("fifty_checkins", "Упорство", "Наберите 50 отметок", "🏅", 50),
            ("hundred_checkins", "Мастер привычек", "Наберите 100 отметок", "🏆", 100),
            ("three_day_streak", "Три дня подряд", "Достигните серии в 3 дня", "🔥", 3),
            ("seven_day_streak", "Неделя силы", "Достигните серии в 7 дней", "💪", 7),
            ("first_habit", "Начало пути", "Создайте первую привычку", "📌", 1),
            ("five_habits", "Система", "Создайте 5 привычек", "🧩", 5),
        ],
    )
    conn.commit()
    conn.commit()
    conn.close()
    yield


app = FastAPI(title="Habit Tracker", version="0.4.0", lifespan=lifespan)

@app.get("/", include_in_schema=False)
def home():
    return RedirectResponse(url="/app-ui/", status_code=307)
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


Kind = Literal["good", "bad"]
Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
Category = Annotated[str, StringConstraints(strip_whitespace=True, max_length=30)]
ReminderTime = Optional[Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]]
Weekdays = Annotated[list[int], Field(min_length=1, max_length=7)]


def check_weekdays(value):
    """Дни недели: числа 0-6 (понедельник = 0), без повторов."""
    if value is None:
        return value
    if any(not 0 <= w <= 6 for w in value):
        raise ValueError("Дни недели - числа от 0 (понедельник) до 6 (воскресенье)")
    return sorted(set(value))


class HabitIn(BaseModel):
    name: Name
    description: Description = ""
    kind: Kind = "good"
    weekdays: Weekdays = [0, 1, 2, 3, 4, 5, 6]
    color: Color = "#176b55"
    category: Category = ""
    reminder_time: ReminderTime = None

    _weekdays = field_validator("weekdays")(check_weekdays)


class HabitPatch(BaseModel):
    name: Optional[Name] = None
    description: Optional[Description] = None
    archived: Optional[bool] = None
    kind: Optional[Kind] = None
    weekdays: Optional[Weekdays] = None
    color: Optional[Color] = None
    category: Optional[Category] = None
    reminder_time: ReminderTime = None

    _weekdays = field_validator("weekdays")(check_weekdays)

    @model_validator(mode="after")
    def check_fields(self):
        if not self.model_fields_set:
            raise ValueError("Нужно передать хотя бы одно поле")
        for field in self.model_fields_set:
            if getattr(self, field) is None and field != "reminder_time":
                raise ValueError(f"Поле {field} не может быть null")
        return self


class MeIn(BaseModel):
    timezone: str = Field(min_length=1, max_length=64)

    @field_validator("timezone")
    @classmethod
    def known_timezone(cls, value: str) -> str:
        if not logic.is_valid_timezone(value):
            raise ValueError("Неизвестный часовой пояс")
        return value


class RoutineIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)
    habit_ids: list[int] = Field(default_factory=list, max_length=100)


class SettingsIn(BaseModel):
    theme: Literal["light", "dark", "system"]


class BackupIn(BaseModel):
    version: int = Field(ge=1, le=1)
    habits: list[dict] = Field(max_length=500)
    routines: list[dict] = Field(default_factory=list, max_length=100)
    settings: dict = Field(default_factory=dict)
    timezone: Optional[str] = None
    mode: Literal["merge", "replace"] = "merge"

    @field_validator("timezone")
    @classmethod
    def valid_backup_timezone(cls, value):
        if value is not None and not logic.is_valid_timezone(value):
            raise ValueError("Неизвестный часовой пояс в резервной копии")
        return value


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


def habit_dict(row: sqlite3.Row, today: Optional[date] = None) -> dict:
    data = {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"],
        "archived": bool(row["archived"]),
        "created_at": row["created_at"],
        "kind": row["kind"],
        "weekdays": logic.mask_to_weekdays(row["weekdays"]),
        "color": row["color"],
        "category": row["category"],
        "reminder_time": row["reminder_time"],
    }
    if today is not None:
        data["scheduled_today"] = logic.is_scheduled(row["weekdays"], today)
    return data


def today_of(user: sqlite3.Row) -> date:
    """Сегодня по часовому поясу пользователя."""
    return logic.user_today(user["timezone"])


def habit_days(conn: sqlite3.Connection, habit_id: int) -> set:
    rows = conn.execute("SELECT day FROM checkins WHERE habit_id = ?", (habit_id,)).fetchall()
    return {date.fromisoformat(r["day"]) for r in rows}


def days_by_habit(conn: sqlite3.Connection, user_id: int) -> dict:
    """Отметки всех привычек пользователя одним запросом: {habit_id: {даты}}."""
    rows = conn.execute(
        "SELECT c.habit_id, c.day FROM checkins c JOIN habits h ON h.id = c.habit_id WHERE h.user_id = ?",
        (user_id,),
    ).fetchall()
    result: dict = {}
    for r in rows:
        result.setdefault(r["habit_id"], set()).add(date.fromisoformat(r["day"]))
    return result


def active_habit_rows(conn: sqlite3.Connection, user_id: int) -> list:
    return conn.execute("SELECT * FROM habits WHERE user_id = ? AND archived = 0 ORDER BY id", (user_id,)).fetchall()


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


# ---------- профиль и часовой пояс ----------
@app.get("/me")
def me(user=Depends(current_user)):
    return {"id": user["id"], "username": user["username"], "timezone": user["timezone"], "today": today_of(user).isoformat()}


@app.patch("/me")
def update_me(body: MeIn, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    conn.execute("UPDATE users SET timezone = ? WHERE id = ?", (body.timezone, user["id"]))
    conn.commit()
    return {"id": user["id"], "username": user["username"], "timezone": body.timezone,
            "today": logic.user_today(body.timezone).isoformat()}


# ---------- привычки (CRUD) ----------
@app.post("/habits", status_code=201)
def create_habit(body: HabitIn, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    cur = conn.execute(
        """INSERT INTO habits (user_id, name, description, created_at, kind, weekdays, color, category, reminder_time)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (user["id"], body.name, body.description, datetime.now(timezone.utc).isoformat(),
         body.kind, logic.weekdays_to_mask(body.weekdays), body.color, body.category, body.reminder_time),
    )
    conn.commit()
    return habit_dict(own_habit(conn, user["id"], cur.lastrowid), today_of(user))


@app.get("/habits")
def list_habits(include_archived: bool = False, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    sql = "SELECT * FROM habits WHERE user_id = ?"
    if not include_archived:
        sql += " AND archived = 0"
    rows = conn.execute(sql + " ORDER BY id", (user["id"],)).fetchall()
    today = today_of(user)
    return {"habits": [habit_dict(r, today) for r in rows]}


@app.get("/habits/{habit_id}")
def get_habit(habit_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    return habit_dict(own_habit(conn, user["id"], habit_id), today_of(user))


@app.patch("/habits/{habit_id}")
def update_habit(habit_id: int, body: HabitPatch, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    habit = own_habit(conn, user["id"], habit_id)
    data = body.model_dump(exclude_unset=True)
    mask = logic.weekdays_to_mask(data["weekdays"]) if "weekdays" in data else habit["weekdays"]
    conn.execute(
        """UPDATE habits SET name = ?, description = ?, archived = ?, kind = ?, weekdays = ?, color = ?, category = ?, reminder_time = ?
           WHERE id = ?""",
        (
            data.get("name", habit["name"]),
            data.get("description", habit["description"]),
            int(data.get("archived", bool(habit["archived"]))),
            data.get("kind", habit["kind"]),
            mask,
            data.get("color", habit["color"]),
            data.get("category", habit["category"]),
            data.get("reminder_time", habit["reminder_time"]),
            habit_id,
        ),
    )
    conn.commit()
    return habit_dict(own_habit(conn, user["id"], habit_id), today_of(user))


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
    today = today_of(user)
    if day > today:
        raise HTTPException(422, "Нельзя отметить будущий день")
    if day < today - timedelta(days=BACKDATE_DAYS):
        raise HTTPException(422, f"Отметить можно не более чем за {BACKDATE_DAYS} дней назад")
    if not logic.is_scheduled(habit["weekdays"], day):
        raise HTTPException(422, "Привычка не запланирована на этот день недели")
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
    today = today_of(user)
    all_days = days_by_habit(conn, user["id"])
    habits = []
    for r in active_habit_rows(conn, user["id"]):
        days = all_days.get(r["id"], set())
        st = compute_stats(days, today, r["weekdays"])
        habits.append({
            "id": r["id"], "name": r["name"], "kind": r["kind"], "color": r["color"], "category": r["category"],
            "scheduled": logic.is_scheduled(r["weekdays"], today),
            "done": today in days,
            "current_streak": st["current_streak"], "flame_level": st["flame_level"], "flame_at_risk": st["flame_at_risk"],
        })
    planned = [h for h in habits if h["scheduled"]]
    return {"date": today.isoformat(), "done": sum(h["done"] for h in planned), "total": len(planned), "habits": habits}


# ---------- календарь ----------
@app.get("/habits/{habit_id}/calendar")
def habit_calendar(
    habit_id: int,
    month: Optional[str] = Query(None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
    user=Depends(current_user),
    conn: sqlite3.Connection = Depends(get_db),
):
    habit = own_habit(conn, user["id"], habit_id)
    today = today_of(user)
    year, mon = (int(month[:4]), int(month[5:])) if month else (today.year, today.month)
    if not 2000 <= year <= 2100:
        raise HTTPException(422, "Год вне допустимого диапазона 2000-2100")
    result = logic.calendar_month(habit_days(conn, habit_id), habit["weekdays"], today, year, mon, BACKDATE_DAYS)
    return {"habit_id": habit_id, "name": habit["name"], "kind": habit["kind"], "color": habit["color"], **result}


# ---------- статистика ----------
@app.get("/habits/{habit_id}/stats")
def habit_stats(habit_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    habit = own_habit(conn, user["id"], habit_id)
    stats = compute_stats(habit_days(conn, habit_id), today_of(user), habit["weekdays"])
    return {"habit_id": habit_id, "name": habit["name"], **stats}


@app.get("/stats")
def overall_stats(user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    today = today_of(user)
    all_days = days_by_habit(conn, user["id"])
    items = [
        {"habit_id": r["id"], "name": r["name"], "kind": r["kind"], "color": r["color"],
         **compute_stats(all_days.get(r["id"], set()), today, r["weekdays"])}
        for r in active_habit_rows(conn, user["id"])
    ]
    return {"date": today.isoformat(), "habits": items}


@app.get("/stats/overview")
def stats_overview(user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    """Общая аналитика: полезные и вредные, дни недели, динамика по неделям, тепловая карта."""
    all_days = days_by_habit(conn, user["id"])
    habits = [
        {"id": r["id"], "name": r["name"], "kind": r["kind"], "mask": r["weekdays"], "days": all_days.get(r["id"], set())}
        for r in active_habit_rows(conn, user["id"])
    ]
    return logic.overview(habits, today_of(user))



# ---------- достижения ----------
ACHIEVEMENT_DEFS = [
    {"id": "first_checkin", "title": "Первый шаг", "description": "Поставьте первую отметку", "icon": "🌱", "threshold": 1, "metric": "checkins"},
    {"id": "ten_checkins", "title": "В ритме", "description": "Наберите 10 отметок", "icon": "✨", "threshold": 10, "metric": "checkins"},
    {"id": "fifty_checkins", "title": "Упорство", "description": "Наберите 50 отметок", "icon": "🏅", "threshold": 50, "metric": "checkins"},
    {"id": "hundred_checkins", "title": "Мастер привычек", "description": "Наберите 100 отметок", "icon": "🏆", "threshold": 100, "metric": "checkins"},
    {"id": "three_day_streak", "title": "Три дня подряд", "description": "Достигните серии в 3 дня", "icon": "🔥", "threshold": 3, "metric": "streak"},
    {"id": "seven_day_streak", "title": "Неделя силы", "description": "Достигните серии в 7 дней", "icon": "💪", "threshold": 7, "metric": "streak"},
    {"id": "first_habit", "title": "Начало пути", "description": "Создайте первую привычку", "icon": "📌", "threshold": 1, "metric": "habits"},
    {"id": "five_habits", "title": "Система", "description": "Создайте 5 привычек", "icon": "🧩", "threshold": 5, "metric": "habits"},
]


@app.get("/achievements")
def get_achievements(user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    uid = user["id"]
    total = conn.execute(
        "SELECT COUNT(*) FROM checkins c JOIN habits h ON h.id=c.habit_id WHERE h.user_id=?", (uid,)
    ).fetchone()[0]
    habits_count = conn.execute("SELECT COUNT(*) FROM habits WHERE user_id=? AND archived=0", (uid,)).fetchone()[0]
    today = today_of(user)
    best_streak = 0
    for habit in active_habit_rows(conn, uid):
        stats = compute_stats(habit_days(conn, habit["id"]), today, habit["weekdays"])
        best_streak = max(best_streak, stats["best_streak"])
    metrics = {"checkins": total, "habits": habits_count, "streak": best_streak}
    now = datetime.now(timezone.utc).isoformat()
    for item in ACHIEVEMENT_DEFS:
        if metrics[item["metric"]] >= item["threshold"]:
            conn.execute(
                "INSERT OR IGNORE INTO user_achievements(user_id,achievement_id,unlocked_at) VALUES(?,?,?)",
                (uid, item["id"], now),
            )
    conn.commit()
    unlocked = {
        row["achievement_id"]: row["unlocked_at"]
        for row in conn.execute("SELECT achievement_id,unlocked_at FROM user_achievements WHERE user_id=?", (uid,))
    }
    return {
        "unlocked": len(unlocked), "total": len(ACHIEVEMENT_DEFS),
        "items": [{**item, "unlocked": item["id"] in unlocked, "unlocked_at": unlocked.get(item["id"])} for item in ACHIEVEMENT_DEFS],
    }


# ---------- ритуалы ----------
def own_routine(conn, user_id: int, routine_id: int):
    row = conn.execute("SELECT * FROM routines WHERE id=? AND user_id=?", (routine_id, user_id)).fetchone()
    if row is None:
        raise HTTPException(404, "Ритуал не найден")
    return row


def routine_dict(conn, routine):
    rows = conn.execute(
        """SELECT h.id,h.name,h.kind,h.color,ri.position FROM routine_items ri
           JOIN habits h ON h.id=ri.habit_id WHERE ri.routine_id=? AND h.archived=0
           ORDER BY ri.position,h.id""", (routine["id"],)
    ).fetchall()
    return {"id": routine["id"], "name": routine["name"], "description": routine["description"],
            "habit_ids": [r["id"] for r in rows], "habits": [dict(r) for r in rows]}


@app.get("/routines")
def list_routines(user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    rows = conn.execute("SELECT * FROM routines WHERE user_id=? ORDER BY position,id", (user["id"],)).fetchall()
    return {"routines": [routine_dict(conn, r) for r in rows]}


@app.post("/routines", status_code=201)
def create_routine(body: RoutineIn, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    ids = list(dict.fromkeys(body.habit_ids))
    if ids:
        placeholders = ",".join("?" for _ in ids)
        count = conn.execute(
            f"SELECT COUNT(*) FROM habits WHERE user_id=? AND archived=0 AND id IN ({placeholders})",
            (user["id"], *ids),
        ).fetchone()[0]
        if count != len(ids):
            raise HTTPException(422, "В ритуале могут быть только ваши активные привычки")
    pos = conn.execute("SELECT COALESCE(MAX(position),-1)+1 FROM routines WHERE user_id=?", (user["id"],)).fetchone()[0]
    cur = conn.execute(
        "INSERT INTO routines(user_id,name,description,position,created_at) VALUES(?,?,?,?,?)",
        (user["id"], body.name.strip(), body.description.strip(), pos, datetime.now(timezone.utc).isoformat()),
    )
    rid = cur.lastrowid
    conn.executemany("INSERT INTO routine_items(routine_id,habit_id,position) VALUES(?,?,?)",
                     [(rid, hid, i) for i, hid in enumerate(ids)])
    conn.commit()
    return routine_dict(conn, own_routine(conn, user["id"], rid))


@app.put("/routines/{routine_id}")
def update_routine(routine_id: int, body: RoutineIn, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    routine = own_routine(conn, user["id"], routine_id)
    ids = list(dict.fromkeys(body.habit_ids))
    if ids:
        placeholders = ",".join("?" for _ in ids)
        count = conn.execute(
            f"SELECT COUNT(*) FROM habits WHERE user_id=? AND archived=0 AND id IN ({placeholders})",
            (user["id"], *ids),
        ).fetchone()[0]
        if count != len(ids):
            raise HTTPException(422, "В ритуале могут быть только ваши активные привычки")
    conn.execute("UPDATE routines SET name=?,description=? WHERE id=?",
                 (body.name.strip(), body.description.strip(), routine_id))
    conn.execute("DELETE FROM routine_items WHERE routine_id=?", (routine_id,))
    conn.executemany("INSERT INTO routine_items(routine_id,habit_id,position) VALUES(?,?,?)",
                     [(routine_id, hid, i) for i, hid in enumerate(ids)])
    conn.commit()
    return routine_dict(conn, routine)


@app.delete("/routines/{routine_id}", status_code=204)
def delete_routine(routine_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    own_routine(conn, user["id"], routine_id)
    conn.execute("DELETE FROM routines WHERE id=?", (routine_id,))
    conn.commit()
    return Response(status_code=204)


# ---------- настройки интерфейса ----------
@app.get("/settings")
def get_settings(user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute("SELECT theme FROM user_settings WHERE user_id=?", (user["id"],)).fetchone()
    return {"theme": row["theme"] if row else "system"}


@app.patch("/settings")
def update_settings(body: SettingsIn, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    conn.execute(
        "INSERT INTO user_settings(user_id,theme) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET theme=excluded.theme",
        (user["id"], body.theme),
    )
    conn.commit()
    return {"theme": body.theme}


# ---------- резервное копирование ----------
@app.get("/backup/export")
def export_backup(user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    habits = conn.execute(
        "SELECT id,name,description,archived,created_at,kind,weekdays,color,category,reminder_time FROM habits WHERE user_id=? ORDER BY id",
        (user["id"],),
    ).fetchall()
    result = []
    for habit in habits:
        item = dict(habit)
        item["checkins"] = [r[0] for r in conn.execute("SELECT day FROM checkins WHERE habit_id=? ORDER BY day", (habit["id"],))]
        result.append(item)
    routines = [routine_dict(conn, r) for r in conn.execute("SELECT * FROM routines WHERE user_id=? ORDER BY position,id", (user["id"],))]
    settings = get_settings(user, conn)
    return {"version": 1, "exported_at": datetime.now(timezone.utc).isoformat(),
            "timezone": user["timezone"], "habits": result, "routines": routines, "settings": settings}


@app.post("/backup/restore")
def restore_backup(body: BackupIn, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    # Проверяем весь файл до изменения данных.
    allowed = {"name", "description", "archived", "created_at", "kind", "weekdays", "color", "category", "reminder_time", "checkins"}
    for routine in body.routines:
        if not isinstance(routine, dict) or not isinstance(routine.get("name"), str) or not routine["name"].strip():
            raise HTTPException(422, "Некорректный ритуал в резервной копии")
        if not isinstance(routine.get("habit_ids", []), list):
            raise HTTPException(422, "Некорректный состав ритуала в резервной копии")
    for item in body.habits:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"].strip():
            raise HTTPException(422, "Некорректная привычка в резервной копии")
        import re
        color = item.get("color", "#176b55")
        if item.get("kind", "good") not in ("good", "bad") or not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise HTTPException(422, "Некорректные параметры привычки в резервной копии")
        reminder = item.get("reminder_time")
        if reminder is not None and (not isinstance(reminder, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", reminder)):
            raise HTTPException(422, "Некорректное время напоминания в резервной копии")
        if not isinstance(item.get("checkins", []), list) or any(not isinstance(day, str) for day in item.get("checkins", [])):
            raise HTTPException(422, "Некорректная история отметок")
        for day in item.get("checkins", []):
            try: date.fromisoformat(day)
            except ValueError: raise HTTPException(422, "Некорректная дата отметки")
    if body.mode == "replace":
        conn.execute("DELETE FROM routines WHERE user_id=?", (user["id"],))
        conn.execute("DELETE FROM habits WHERE user_id=?", (user["id"],))
    restored_ids = {}
    for item in body.habits:
        weekdays = item.get("weekdays", 127)
        if not isinstance(weekdays, int) or not 1 <= weekdays <= 127:
            raise HTTPException(422, "Некорректное расписание в резервной копии")
        cur = conn.execute(
            """INSERT INTO habits(user_id,name,description,archived,created_at,kind,weekdays,color,category,reminder_time)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (user["id"], item["name"].strip(), item.get("description", ""), int(bool(item.get("archived", False))),
             item.get("created_at") or datetime.now(timezone.utc).isoformat(), item.get("kind", "good"), weekdays,
             item.get("color", "#176b55"), item.get("category", ""), item.get("reminder_time")),
        )
        hid = cur.lastrowid
        if item.get("id") is not None:
            restored_ids[str(item["id"])] = hid
        for day in sorted(set(item.get("checkins", []))):
            conn.execute("INSERT OR IGNORE INTO checkins(habit_id,day) VALUES(?,?)", (hid, day))
    for routine in body.routines:
        if not isinstance(routine, dict) or not isinstance(routine.get("name"), str) or not routine["name"].strip():
            raise HTTPException(422, "Некорректный ритуал в резервной копии")
        cur = conn.execute(
            "INSERT INTO routines(user_id,name,description,position,created_at) VALUES(?,?,?,?,?)",
            (user["id"], routine["name"].strip(), str(routine.get("description", ""))[:300],
             conn.execute("SELECT COALESCE(MAX(position),-1)+1 FROM routines WHERE user_id=?", (user["id"],)).fetchone()[0],
             datetime.now(timezone.utc).isoformat()),
        )
        routine_id = cur.lastrowid
        for position, old_id in enumerate(routine.get("habit_ids", [])):
            new_id = restored_ids.get(str(old_id))
            if new_id:
                conn.execute("INSERT OR IGNORE INTO routine_items(routine_id,habit_id,position) VALUES(?,?,?)",
                             (routine_id, new_id, position))
    if body.mode == "replace":
        conn.execute("DELETE FROM user_achievements WHERE user_id=?", (user["id"],))
    theme = body.settings.get("theme", "system")
    if theme not in ("light", "dark", "system"):
        raise HTTPException(422, "Некорректная тема в резервной копии")
    conn.execute(
        "INSERT INTO user_settings(user_id,theme) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET theme=excluded.theme",
        (user["id"], theme),
    )
    backup_timezone = body.timezone
    if backup_timezone:
        conn.execute("UPDATE users SET timezone=? WHERE id=?", (backup_timezone, user["id"]))
    conn.commit()
    return {"restored_habits": len(body.habits), "restored_routines": len(body.routines), "mode": body.mode}


# Полноценный пользовательский интерфейс; docs/ с визиткой остаётся без изменений.
app.mount("/app-ui", StaticFiles(directory="frontend", html=True), name="app-ui")
