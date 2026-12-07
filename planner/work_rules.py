"""근무 규정과 어르신 월 지원 한도(2026-12-05 사용자 확정). 값은 config/region.yaml 의 work_rules · beneficiary_quota.

- 기본 근무 시간표: 오전 09~13시, 오후 13~18시, 종일 09~18시, 단축종일 09~16:30. 인력은 요일마다 하나를 고르거나 쉰다(week_slots).
- 휴게: 근무가 4시간 이상이면 30분, 9시간(종일) 이상이면 1시간(2026-12-08 기관 확인). 휴게창(12~14시)과
  근무시간이 겹치는 부분 안에서 계산이 시각을 고른다.
- 주 근무 한도: 휴게 제외 15시간 이하(월~일 한 주, 2026-12-08 기관 확인 — 전일 근무자는 종일 8시간 + 다른 날 7시간).
- 어르신 월 한도: 가사지원 32시간, 병원동행 12시간.

시간은 모두 자정 기준 분이다. week_slots 는 {요일(0=월): 시간표 이름} — JSON 에 저장하면 키가 문자열이 되므로 둘 다 받는다.
"""
from __future__ import annotations

import datetime as dt
from functools import lru_cache
from pathlib import Path

CONFIG = Path(__file__).resolve().parent.parent / "config" / "region.yaml"
SLOT_ORDER = ("오전", "오후", "종일", "단축종일")
WEEKDAY_KO = "월화수목금토일"
QUOTA_KO = {"household_support": "가사지원", "hospital_escort": "병원동행"}


def _hm(t: str) -> int:
    return int(str(t)[:2]) * 60 + int(str(t)[3:5])


@lru_cache(maxsize=1)
def _cfg() -> dict:
    import yaml
    data = yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}
    return {"work": data.get("work_rules") or {}, "quota": data.get("beneficiary_quota") or {},
            "break_window": ((data.get("simulation") or {}).get("break_rule") or {})}


def slots() -> dict[str, tuple[int, int]]:
    """시간표 이름 → (시작 분, 끝 분)."""
    raw = _cfg()["work"].get("shift_slots") or {"오전": ["09:00", "13:00"], "오후": ["13:00", "18:00"],
                                               "종일": ["09:00", "18:00"], "단축종일": ["09:00", "16:30"]}
    return {k: (_hm(v[0]), _hm(v[1])) for k, v in raw.items()}


def slot_label(name: str) -> str:
    s, e = slots()[name]
    return f"{name} {s // 60:02d}:{s % 60:02d}~{e // 60:02d}:{e % 60:02d}"


def break_after_minutes() -> int:
    return int(_cfg()["work"].get("break_after_minutes", 240))


def rule_break_minutes() -> int:
    return int(_cfg()["work"].get("break_minutes", 30))


def long_break_after_minutes() -> int:
    return int(_cfg()["work"].get("long_break_after_minutes", 540))


def long_break_minutes() -> int:
    return int(_cfg()["work"].get("long_break_minutes", 60))


def weekly_max_minutes() -> int:
    return int(_cfg()["work"].get("weekly_max_minutes", 900))


def required_break(start: int, end: int) -> int:
    """이 근무에 필요한 최소 휴게(분). 9시간(종일) 이상이면 1시간, 4시간 이상이면 30분, 아니면 0."""
    span = int(end) - int(start)
    if span >= long_break_after_minutes():
        return long_break_minutes()
    return rule_break_minutes() if span >= break_after_minutes() else 0


def net_minutes(start: int, end: int, break_minutes: int | None = None) -> int:
    """하루 근무 시간(휴게 제외 분). break_minutes 가 없으면 규정 휴게를 뺀다."""
    b = required_break(start, end) if break_minutes is None else int(break_minutes)
    return max(0, int(end) - int(start) - b)


def break_window() -> tuple[int, int]:
    bw = _cfg()["break_window"]
    return _hm(bw.get("window_start", "12:00")), _hm(bw.get("window_end", "14:00"))


def default_break_start(start: int, end: int, minutes: int | None = None) -> int:
    """휴게 시작 기본값: 휴게창과 근무가 겹치는 부분의 시작. 겹침이 휴게보다 짧으면 근무 한가운데."""
    dur = required_break(start, end) if minutes is None else int(minutes)
    lo, hi = break_window()
    lo, hi = max(lo, int(start)), min(hi, int(end))
    if dur <= 0:
        return int(start)
    if hi - lo >= dur:
        return lo
    return int(start) + (int(end) - int(start) - dur) // 2


def slot_shift(name: str) -> dict:
    """시간표 하나 → 그날 근무 값(shift_start_min, shift_end_min, break_start_min, break_minutes)."""
    s, e = slots()[name]
    b = required_break(s, e)
    return {"shift_start_min": s, "shift_end_min": e, "break_start_min": default_break_start(s, e, b),
            "break_minutes": b}


def normalize_week(week_slots: dict | None) -> dict[int, str]:
    """{요일: 시간표} — 키를 정수로, 모르는 시간표 이름은 오류."""
    out: dict[int, str] = {}
    known = slots()
    for k, v in (week_slots or {}).items():
        d = int(k)
        if not 0 <= d <= 6:
            raise ValueError(f"요일은 0(월)~6(일)이어야 합니다: {k}")
        if v not in known:
            raise ValueError(f"모르는 근무 시간표: {v} (가능: {', '.join(known)})")
        out[d] = v
    return dict(sorted(out.items()))


def week_minutes(week_slots: dict | None) -> int:
    """요일별 시간표의 주 합계(휴게 제외 분, 2026-12-08 기관 확인)."""
    sl = slots()
    return sum(net_minutes(*sl[v]) for v in normalize_week(week_slots).values())


def week_text(week_slots: dict | None) -> str:
    """화면용: '월 종일, 수 오전 (주 13시간)'."""
    w = normalize_week(week_slots)
    if not w:
        return "근무 요일 없음"
    m = week_minutes(w)
    return ", ".join(f"{WEEKDAY_KO[d]} {v}" for d, v in w.items()) + f" (주 {_hours(m)})"


def _hours(m: int) -> str:
    return f"{m // 60}시간" + (f" {m % 60}분" if m % 60 else "")


def parse_week_slots(text: str) -> dict[int, str]:
    """'0:종일|2:오전' → {0: '종일', 2: '오전'} (workers.csv 형식). 빈 값이면 빈 dict."""
    text = str(text or "").strip()
    if not text or text.lower() == "nan":
        return {}
    return normalize_week({p.split(":")[0]: p.split(":")[1] for p in text.split("|") if ":" in p})


def format_week_slots(week_slots: dict) -> str:
    return "|".join(f"{d}:{v}" for d, v in normalize_week(week_slots).items())


def legacy_week_minutes(shift_start: int, shift_end: int, weekdays: list[int] | None) -> int:
    """예전 설정(한 가지 근무 + 근무 요일)의 주 합계(휴게 제외). 요일이 없으면 평일 5일로 본다."""
    days = len(set(weekdays)) if weekdays else 5
    return days * net_minutes(shift_start, shift_end)


def profile_week_minutes(profile: dict) -> int:
    """인력 설정의 주 근무 합계(휴게 제외 분). week_slots 가 있으면 그것, 없으면 예전 방식."""
    if profile.get("week_slots"):
        return week_minutes(profile["week_slots"])
    return legacy_week_minutes(profile["shift_start_min"], profile["shift_end_min"], profile.get("weekdays"))


def day_minutes_by_weekday(profile: dict) -> dict[int, int]:
    """요일별 기본 근무 길이(휴게 제외 분). 쉬는 요일은 빠진다."""
    if profile.get("week_slots"):
        sl = slots()
        return {d: net_minutes(*sl[v]) for d, v in normalize_week(profile["week_slots"]).items()}
    days = profile.get("weekdays") or [0, 1, 2, 3, 4]
    return {int(d): net_minutes(profile["shift_start_min"], profile["shift_end_min"]) for d in days}


def week_total_with_changes(day: str, base_by_weekday: dict[int, int], changes: dict[str, int | None]) -> int:
    """day 가 든 주(월~일)의 근무 합계. changes[날짜] = 그날 근무 분(휴게 제외, 휴무면 0, None 이면 기본대로)."""
    d0 = dt.date.fromisoformat(day)
    monday = d0 - dt.timedelta(days=d0.weekday())
    total = 0
    for i in range(7):
        d = (monday + dt.timedelta(days=i)).isoformat()
        c = changes.get(d)
        total += int(c) if c is not None else int(base_by_weekday.get(i, 0))
    return total


def check_shift(start: int, end: int, break_minutes: int, what: str = "근무") -> None:
    """하루 근무가 휴게 규정을 지키는지. 어기면 ValueError."""
    need = required_break(start, end)
    if int(break_minutes) < need:
        raise ValueError(f"{what}: {(int(end) - int(start)) // 60}시간 근무는 휴게 {need}분 이상이 필요합니다")


def check_week(minutes: int, what: str = "근무") -> None:
    mx = weekly_max_minutes()
    if int(minutes) > mx:
        raise ValueError(f"{what}: 주 근무가 {_hours(int(minutes))}입니다. 휴게 제외 주 {_hours(mx)} 이하여야 합니다")


# ── 어르신 월 지원 한도 ─────────────────────────────────────────────

def quota_minutes() -> dict[str, int]:
    q = (_cfg()["quota"].get("minutes") or {"household_support": 1920, "hospital_escort": 720})
    return {k: int(v) for k, v in q.items()}


def month_of(day: str) -> str:
    return str(day)[:7]


def remaining_quota(used: dict[tuple[str, str], int], beneficiary_ids: set[str] | None = None,
                    ) -> dict[tuple[str, str], int]:
    """(대상자, 서비스) → 남은 분. used 에 없는 대상자는 한도 전체."""
    q = quota_minutes()
    bens = {b for b, _ in used} | set(beneficiary_ids or set())
    keys = {(b, s) for b in bens for s in q}
    return {(b, s): max(0, q[s] - int(used.get((b, s), 0))) for b, s in keys if s in q}


def request_quota_minutes(req: dict) -> int:
    """한도에서 빼는 시간: 요청의 서비스 시간(병원동행은 이동+체류+이동)."""
    return int(req.get("service_minutes") or 0)
