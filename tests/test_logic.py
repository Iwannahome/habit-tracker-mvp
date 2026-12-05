"""Тесты чистой логики этапа 4: часовой пояс, расписание, серии, огонёк, календарь, аналитика.

Не требуют FastAPI и базы данных.
"""
from datetime import date, datetime, timedelta, timezone

from habit_logic import (
    ALL_DAYS, calendar_month, compute_stats, flame_level, is_scheduled, is_valid_timezone,
    mask_to_weekdays, next_flame_step, overview, user_today, weekdays_to_mask,
)

# 2026-12-02 - среда, удобная опорная дата
TODAY = date(2026, 12, 2)
MON_WED_FRI = weekdays_to_mask([0, 2, 4])


def ago(*offsets, today=TODAY):
    return {today - timedelta(days=o) for o in offsets}


# ---------- часовой пояс (NFR-6) ----------
def test_today_depends_on_timezone():
    moment = datetime(2026, 12, 1, 22, 30, tzinfo=timezone.utc)  # в Москве уже 02.12, в Нью-Йорке ещё 01.12
    assert user_today("UTC", moment) == date(2026, 12, 1)
    assert user_today("Europe/Moscow", moment) == date(2026, 12, 2)
    assert user_today("America/New_York", moment) == date(2026, 12, 1)


def test_unknown_timezone_falls_back_to_utc():
    moment = datetime(2026, 12, 1, 23, 0, tzinfo=timezone.utc)
    assert user_today("Mars/Olympus", moment) == date(2026, 12, 1)
    assert not is_valid_timezone("Mars/Olympus") and is_valid_timezone("Europe/Moscow")


# ---------- расписание (US-9) ----------
def test_mask_roundtrip():
    assert mask_to_weekdays(weekdays_to_mask([4, 0, 2])) == [0, 2, 4]
    assert weekdays_to_mask(range(7)) == ALL_DAYS


def test_is_scheduled_uses_weekday():
    assert is_scheduled(MON_WED_FRI, date(2026, 11, 30))      # понедельник
    assert not is_scheduled(MON_WED_FRI, date(2026, 12, 1))   # вторник


def test_unscheduled_days_do_not_break_streak():
    # пн 30.11, ср 02.12 отмечены; вторник вне расписания - серия 2, а не 1
    s = compute_stats({date(2026, 11, 30), date(2026, 12, 2)}, TODAY, MON_WED_FRI)
    assert s["current_streak"] == 2 and s["best_streak"] == 2


def test_missed_scheduled_day_breaks_streak():
    s = compute_stats({date(2026, 11, 27), date(2026, 12, 2)}, TODAY, MON_WED_FRI)  # пропущен понедельник 30.11
    assert s["current_streak"] == 1 and s["best_streak"] == 1


def test_today_unmarked_scheduled_keeps_streak_alive():
    s = compute_stats({date(2026, 11, 30)}, TODAY, MON_WED_FRI)  # сегодня среда, ещё можно отметить
    assert s["current_streak"] == 1 and s["flame_at_risk"] is True


def test_unscheduled_today_is_not_at_risk():
    tuesday = date(2026, 12, 1)
    s = compute_stats({date(2026, 11, 30)}, tuesday, MON_WED_FRI)
    assert s["current_streak"] == 1 and s["flame_at_risk"] is False


def test_rate_counts_only_scheduled_days():
    # за 7 дней (26.11-02.12) запланировано: пт 27, пн 30, ср 02 = 3; отмечены 2
    s = compute_stats({date(2026, 11, 27), date(2026, 12, 2)}, TODAY, MON_WED_FRI)
    assert s["rate_7_days"] == 66.7


def test_all_days_mask_matches_old_behaviour():
    s = compute_stats(ago(0, 1, 2), TODAY)
    assert s["current_streak"] == 3 and s["rate_7_days"] == 42.9 and s["rate_30_days"] == 10.0


# ---------- огонёк ----------
def test_flame_levels():
    assert [flame_level(n) for n in (0, 1, 2, 3, 6, 7, 13, 14, 29, 30, 100)] == [0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5]


def test_next_flame_step():
    assert next_flame_step(0) == (1, 1)
    assert next_flame_step(5) == (2, 3)
    assert next_flame_step(30) is None


def test_flame_in_stats():
    s = compute_stats(ago(0, 1, 2, 3, 4, 5, 6), TODAY)
    assert s["current_streak"] == 7 and s["flame_level"] == 3 and s["marked_today"] is True


# ---------- календарь (US-8) ----------
def test_calendar_month_shape_and_flags():
    cal = calendar_month({date(2026, 12, 1), date(2026, 12, 2)}, ALL_DAYS, TODAY, 2026, 12)
    assert cal["month"] == "2026-12" and len(cal["days"]) == 31
    assert cal["first_weekday"] == 1  # 1 декабря 2026 - вторник
    assert cal["done"] == 2 and cal["planned"] == 2 and cal["rate"] == 100.0
    by_date = {c["date"]: c for c in cal["days"]}
    assert by_date["2026-12-03"]["future"] and not by_date["2026-12-03"]["editable"]
    assert by_date["2026-12-02"]["editable"]


def test_calendar_editable_window_and_schedule():
    cal = calendar_month(set(), MON_WED_FRI, TODAY, 2026, 11)
    by_date = {c["date"]: c for c in cal["days"]}
    assert len(cal["days"]) == 30
    assert by_date["2026-11-30"]["editable"]        # понедельник, 2 дня назад
    assert not by_date["2026-11-29"]["editable"]    # воскресенье вне расписания
    assert not by_date["2026-11-20"]["editable"]    # старше 7 дней


def test_calendar_december_to_january_boundary():
    assert len(calendar_month(set(), ALL_DAYS, date(2027, 1, 5), 2026, 12)["days"]) == 31


# ---------- аналитика ----------
def habit(hid, kind, mask, days, name=None):
    return {"id": hid, "name": name or f"h{hid}", "kind": kind, "mask": mask, "days": days}


def test_overview_empty():
    o = overview([], TODAY)
    assert o["active_habits"] == 0 and o["top_current"] is None and o["best_weekday"] is None
    assert len(o["heatmap"]["days"]) == 365 and len(o["trend"]) == 8


def test_overview_kinds_and_tops():
    good = habit(1, "good", ALL_DAYS, ago(0, 1, 2, 3), "Бег")
    bad = habit(2, "bad", ALL_DAYS, ago(0, 1), "Сладкое")
    o = overview([good, bad], TODAY)
    assert o["by_kind"]["good"]["habits"] == 1 and o["by_kind"]["good"]["best_streak"] == 4
    assert o["by_kind"]["bad"]["current_streak"] == 2
    assert o["top_current"] == {"name": "Бег", "streak": 4}
    assert o["total_checkins"] == 6


def test_overview_perfect_days_and_heatmap_levels():
    a, b = habit(1, "good", ALL_DAYS, ago(0, 1)), habit(2, "good", ALL_DAYS, ago(0))
    o = overview([a, b], TODAY)
    assert o["perfect_days_30"] == 1  # только сегодня сделаны обе
    last, prev = o["heatmap"]["days"][-1], o["heatmap"]["days"][-2]
    assert last["level"] == 4 and prev["done"] == 1 and prev["planned"] == 2 and prev["level"] == 2


def test_overview_weekday_and_trend():
    wed_only = habit(1, "good", weekdays_to_mask([2]), {TODAY, TODAY - timedelta(days=7)})
    o = overview([wed_only], TODAY)
    wed = o["weekdays"][2]
    assert wed["done"] == 2 and wed["planned"] == 53 and o["best_weekday"] == "Ср"
    assert o["weekdays"][0]["planned"] == 0
    assert o["trend"][-1]["rate"] == 100.0  # последняя неделя: одна среда из одной запланированной
