"""인력 계약 기간(화면용): 1개월 계약 + 1회(1개월) 연장. 2026-12-07 사용자 확정.

배정 계산에는 쓰지 않는다(사용자 결정 12-07: 화면 표시만). 계약은 인력 설정(worker_profiles)의 'contract' 에 저장한다.
시작일은 첫 근무일(사용자 확정 12-07). 저장된 계약이 없으면: 지원자 승인 인력은 승인일 이후 첫 근무 요일부터, 가상 기본 인력은 시연용으로 시작일을 조금씩 다르게 잡는다.
"""
from __future__ import annotations

import calendar
import datetime as dt
import re

SOON_DAYS = 7          # 이 날수 이내로 남으면 '만료 임박'
MAX_EXTENSIONS = 1


def add_months(d: dt.date, n: int) -> dt.date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return dt.date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def end_of(start: dt.date, extended: bool) -> dt.date:
    """시작일 기준 1개월(연장이면 2개월) 뒤 전날까지. 예: 12/7 시작 → 1/6 종료."""
    return add_months(start, 2 if extended else 1) - dt.timedelta(days=1)


def make(start: dt.date, extended: bool = False, **extra) -> dict:
    return {"start": start.isoformat(), "end": end_of(start, extended).isoformat(), "extended": bool(extended), **extra}


def demo_default(worker_id: str, today: dt.date) -> dict:
    """가상 기본 인력의 시연용 계약: 계약 중·만료 임박·연장됨이 고루 보이게(만료된 사람은 만들지 않음)."""
    m = re.search(r"(\d+)$", str(worker_id))
    n = int(m.group(1)) if m else sum(map(ord, str(worker_id)))
    extended = n % 5 == 0
    ago = (n * 7) % 27 + 1                       # 1~27일 전 시작
    if extended:
        ago += 30                                # 연장한 사람은 한 달 더 전에 시작
    return make(today - dt.timedelta(days=ago), extended)


def first_work_day(after: dt.date, workdays) -> dt.date:
    """after 날짜 또는 그 뒤로 처음 근무하는 요일(0=월). 근무 요일이 없으면 after."""
    days = set(workdays or ())
    for i in range(7):
        d = after + dt.timedelta(days=i)
        if d.weekday() in days:
            return d
    return after


def of(profile: dict, worker_id: str, today: dt.date, approved_on: str | None = None, workdays=()) -> dict:
    """인력의 계약(저장된 것 → 승인일 뒤 첫 근무일 → 시연용 기본값)."""
    c = profile.get("contract")
    if c and c.get("start"):
        return c
    if approved_on:
        return make(first_work_day(dt.date.fromisoformat(str(approved_on)[:10]), workdays))
    return demo_default(worker_id, today)


def status(c: dict, today: dt.date) -> tuple[str, int]:
    """(상태, 남은 날). 상태: 계약 중 / 만료 임박 / 만료."""
    left = (dt.date.fromisoformat(c["end"]) - today).days
    if left < 0:
        return "만료", left
    return ("만료 임박" if left <= SOON_DAYS else "계약 중"), left


def can_extend(c: dict) -> bool:
    return not c.get("extended")


def short(c: dict, today: dt.date) -> str:
    """표용: '1/6 · D-30' / '12/1 · 만료'."""
    end = dt.date.fromisoformat(c["end"])
    st_, left = status(c, today)
    tail = "만료" if st_ == "만료" else ("D-day" if left == 0 else f"D-{left}")
    return f"{end.month}/{end.day} · {tail}" + (" (연장)" if c.get("extended") else "")
