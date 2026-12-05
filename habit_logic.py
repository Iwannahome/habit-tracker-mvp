"""Чистая логика трекера привычек: даты, расписание, серии, «огонёк», календарь, аналитика.

Модуль не зависит от FastAPI и базы данных, поэтому его легко проверять отдельными тестами.
Дни недели нумеруются как в Python: понедельник = 0, воскресенье = 6.
Расписание привычки хранится битовой маской: бит N включён — привычка выполняется в день недели N.
"""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ALL_DAYS = 0b1111111  # каждый день
WEEKDAY_NAMES = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

# (минимальная серия, уровень огонька): чем длиннее серия, тем больше пламя
FLAME_STEPS = [(30, 5), (14, 4), (7, 3), (3, 2), (1, 1)]
KINDS = ("good", "bad")  # полезная и вредная привычка


# ---------- часовой пояс ----------
def is_valid_timezone(name: str) -> bool:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return False
    return True


def user_today(tz_name: str, now: datetime = None) -> date:
    """Сегодняшняя дата в часовом поясе пользователя (а не сервера)."""
    now = now or datetime.now(timezone.utc)
    try:
        tz = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        tz = timezone.utc
    return now.astimezone(tz).date()


# ---------- расписание ----------
def weekdays_to_mask(weekdays) -> int:
    mask = 0
    for w in weekdays:
        mask |= 1 << w
    return mask


def mask_to_weekdays(mask: int) -> list:
    return [w for w in range(7) if mask >> w & 1]


def is_scheduled(mask: int, day: date) -> bool:
    return bool(mask >> day.weekday() & 1)


# ---------- серии, проценты, огонёк ----------
def flame_level(streak: int) -> int:
    """Уровень огонька 0…5 по длине текущей серии."""
    for threshold, level in FLAME_STEPS:
        if streak >= threshold:
            return level
    return 0


def next_flame_step(streak: int):
    """(сколько дней осталось до следующего уровня, номер уровня) или None на максимуме."""
    for threshold, level in reversed(FLAME_STEPS):
        if streak < threshold:
            return threshold - streak, level
    return None


def compute_stats(days: set, today: date, mask: int = ALL_DAYS) -> dict:
    """Серии и процент выполнения. Дни вне расписания серию не обрывают и в проценты не входят."""
    one = timedelta(days=1)

    current = 0
    if days:
        floor = min(days)
        d = today
        if is_scheduled(mask, d) and d not in days:
            d -= one  # сегодня ещё можно отметить: серия не обрывается до конца дня
        while d >= floor:
            if d in days:
                current += 1
            elif is_scheduled(mask, d):
                break
            d -= one

    best = run = 0
    if days:
        d, end = min(days), max(days)
        while d <= end:
            if d in days:
                run += 1
                best = max(best, run)
            elif is_scheduled(mask, d):
                run = 0
            d += one

    def rate(window: int) -> float:
        start = today - timedelta(days=window - 1)
        scheduled = [start + timedelta(days=i) for i in range(window) if is_scheduled(mask, start + timedelta(days=i))]
        if not scheduled:
            return 0.0
        done = sum(1 for x in scheduled if x in days)
        return round(done * 100 / len(scheduled), 1)

    marked_today = today in days
    return {
        "current_streak": current,
        "best_streak": best,
        "total_checkins": len(days),
        "rate_7_days": rate(7),
        "rate_30_days": rate(30),
        "flame_level": flame_level(current),
        "flame_at_risk": current > 0 and not marked_today and is_scheduled(mask, today),
        "marked_today": marked_today,
        "next_flame": next_flame_step(current),
    }


# ---------- календарь ----------
def calendar_month(days: set, mask: int, today: date, year: int, month: int, backdate: int = 7) -> dict:
    first = date(year, month, 1)
    after = date(year + (month == 12), month % 12 + 1, 1)
    cells, d = [], first
    while d < after:
        scheduled = is_scheduled(mask, d)
        cells.append({
            "date": d.isoformat(),
            "weekday": d.weekday(),
            "scheduled": scheduled,
            "done": d in days,
            "future": d > today,
            "editable": scheduled and today - timedelta(days=backdate) <= d <= today,
        })
        d += timedelta(days=1)
    planned = sum(1 for c in cells if c["scheduled"] and not c["future"])
    done = sum(1 for c in cells if c["done"])
    return {
        "month": f"{year:04d}-{month:02d}",
        "first_weekday": first.weekday(),
        "days": cells,
        "done": done,
        "planned": planned,
        "rate": round(sum(1 for c in cells if c["done"] and c["scheduled"]) * 100 / planned, 1) if planned else 0.0,
    }


# ---------- общая аналитика ----------
HEATMAP_DAYS = 365  # скользящий год
TREND_WEEKS = 8


def _day_score(habits, d):
    """(выполнено, запланировано) по всем привычкам за день."""
    scheduled = [h for h in habits if is_scheduled(h["mask"], d)]
    return sum(1 for h in scheduled if d in h["days"]), len(scheduled)


def overview(habits: list, today: date) -> dict:
    """habits: список словарей {id, name, kind, mask, days}. Только активные привычки."""
    one = timedelta(days=1)
    per_habit = {h["id"]: compute_stats(h["days"], today, h["mask"]) for h in habits}

    by_kind = {}
    for kind in KINDS:
        group = [h for h in habits if h["kind"] == kind]
        stats = [per_habit[h["id"]] for h in group]
        by_kind[kind] = {
            "habits": len(group),
            "checkins": sum(s["total_checkins"] for s in stats),
            "avg_rate_30": round(sum(s["rate_30_days"] for s in stats) / len(stats), 1) if stats else 0.0,
            "best_streak": max((s["best_streak"] for s in stats), default=0),
            "current_streak": max((s["current_streak"] for s in stats), default=0),
        }

    start = today - timedelta(days=HEATMAP_DAYS - 1)
    heatmap, weekday_done, weekday_planned = [], [0] * 7, [0] * 7
    for i in range(HEATMAP_DAYS):
        d = start + timedelta(days=i)
        done, planned = _day_score(habits, d)
        weekday_done[d.weekday()] += done
        weekday_planned[d.weekday()] += planned
        if planned == 0 or done == 0:
            level = 0
        else:
            ratio = done / planned
            level = 4 if ratio >= 1 else 3 if ratio > 0.66 else 2 if ratio > 0.33 else 1
        heatmap.append({"date": d.isoformat(), "done": done, "planned": planned, "level": level})

    weekdays = [
        {"name": WEEKDAY_NAMES[w], "done": weekday_done[w], "planned": weekday_planned[w],
         "rate": round(weekday_done[w] * 100 / weekday_planned[w], 1) if weekday_planned[w] else 0.0}
        for w in range(7)
    ]
    with_data = [w for w in weekdays if w["planned"]]
    best_weekday = max(with_data, key=lambda w: w["rate"])["name"] if with_data and max(w["rate"] for w in with_data) > 0 else None

    trend = []
    for k in range(TREND_WEEKS - 1, -1, -1):
        end = today - timedelta(days=7 * k)
        begin = end - timedelta(days=6)
        done = planned = 0
        for i in range(7):
            dn, pl = _day_score(habits, begin + timedelta(days=i))
            done, planned = done + dn, planned + pl
        trend.append({"from": begin.isoformat(), "to": end.isoformat(),
                      "rate": round(done * 100 / planned, 1) if planned else 0.0})

    perfect = 0
    for i in range(30):
        done, planned = _day_score(habits, today - timedelta(days=i))
        if planned and done == planned:
            perfect += 1

    top_current = max(habits, key=lambda h: per_habit[h["id"]]["current_streak"], default=None)
    top_best = max(habits, key=lambda h: per_habit[h["id"]]["best_streak"], default=None)
    return {
        "date": today.isoformat(),
        "active_habits": len(habits),
        "total_checkins": sum(s["total_checkins"] for s in per_habit.values()),
        "perfect_days_30": perfect,
        "top_current": {"name": top_current["name"], "streak": per_habit[top_current["id"]]["current_streak"]}
        if top_current and per_habit[top_current["id"]]["current_streak"] else None,
        "top_best": {"name": top_best["name"], "streak": per_habit[top_best["id"]]["best_streak"]}
        if top_best and per_habit[top_best["id"]]["best_streak"] else None,
        "by_kind": by_kind,
        "weekdays": weekdays,
        "best_weekday": best_weekday,
        "best_rate": (
            {"name": max(habits, key=lambda h: per_habit[h["id"]]["rate_30_days"])["name"],
             "rate": max(per_habit[h["id"]]["rate_30_days"] for h in habits)}
            if habits else None
        ),
        "worst_rate": (
            {"name": min(habits, key=lambda h: per_habit[h["id"]]["rate_30_days"])["name"],
             "rate": min(per_habit[h["id"]]["rate_30_days"] for h in habits)}
            if habits else None
        ),
        "trend": trend,
        "heatmap": {"first_weekday": start.weekday(), "days": heatmap},
    }
