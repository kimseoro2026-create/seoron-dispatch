"""화면이 쓰는 '오늘'(서비스 날짜 기준, 한국 시간).

테스트·시연에서는 환경변수 SEORON_TODAY(YYYY-MM-DD)로 오늘을 정할 수 있다.
"""
from __future__ import annotations

import datetime as dt
import os


def today_str() -> str:
    v = os.environ.get("SEORON_TODAY")
    if v:
        return dt.date.fromisoformat(v).isoformat()
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date().isoformat()


def from_today(dates: list[str]) -> tuple[list[str], bool]:
    """오늘 이후(오늘 포함) 날짜만. 남는 날이 없으면 전체를 돌려주고 False(지난 날짜만 남음)."""
    t = today_str()
    future = [d for d in dates if d >= t]
    return (future, True) if future else (list(dates), False)
