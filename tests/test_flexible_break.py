"""휴게는 12~14시 중 1시간(2026-12-03). 고정 12시였을 때 아무도 못 맡던 일이 가능해져야 하고,
휴게 1시간은 여전히 반드시 지켜져야 한다."""
from __future__ import annotations

import pytest

from planner.baseline import nearest, request_order
from planner.breaks import label, slot
from planner.optimize import optimize
from verifier import BREAK_VIOLATION, verify

NODES = ["B1", "H1", "H2", "HOSP"]


def _travel():
    return [{"from_node": a, "to_node": b, "minutes": 0 if a == b else 10, "source": "estimate"}
            for a in NODES for b in NODES]


def _worker(flex=True):
    w = {"worker_id": "W1", "skills": ["escort", "household"], "base_node": "B1",
         "shift_start_min": 540, "shift_end_min": 1080, "break_start_min": 720, "break_minutes": 60}
    if flex:
        w["break_latest_min"] = 780      # 12:00~13:00 사이 시작 → 14:00 까지 끝
    return w


def _household(rid, home, lo, hi):
    return {"request_id": rid, "beneficiary_id": rid, "service_type": "household_support",
            "service_date": "2026-12-03", "home_node": home, "earliest_start_min": lo,
            "latest_start_min": hi, "service_minutes": 120, "priority": 1,
            "requested_at": "2026-12-01T09:00", "required_skills": ["household"]}


def _inst(reqs, flex=True):
    return {"workers": [_worker(flex)], "requests": reqs, "travel": _travel()}


# ── 공통 함수 ────────────────────────────────────────────────────────────

def test_slot_finds_earliest_free_hour_in_window():
    w = _worker()
    assert slot([], w) == 720
    assert slot([(650, 760)], w) == 760          # 12:40 에 끝나면 12:40 부터
    assert slot([(650, 790)], w) is None         # 13:10 까지 일하면 창(13:00 시작까지)을 넘김
    assert slot([(650, 700), (770, 900)], w) is None   # 사이가 70분이지만 12:00~12:50 은 50분뿐
    assert label(w) == "12:00~14:00 중 60분"
    assert label(_worker(flex=False)) == "12:00부터 60분"


# ── 검증기 ───────────────────────────────────────────────────────────────

def test_verifier_accepts_break_after_late_morning_job():
    # 11:00~13:00 가사지원(10:50 출발). 13:00~14:00 휴게면 규정 안.
    inst = _inst([_household("R1", "H1", 660, 780)])
    rep = verify(inst, [{"request_id": "R1", "worker_id": "W1", "arrive_min": 660}])
    assert rep.ok, [v.as_dict() for v in rep.violations]
    assert rep.breaks["W1"] == 780


def test_verifier_rejects_when_no_hour_left_in_window():
    inst = _inst([_household("R1", "H1", 660, 780), _household("R2", "H2", 780, 800)])
    rep = verify(inst, [{"request_id": "R1", "worker_id": "W1", "arrive_min": 660},
                        {"request_id": "R2", "worker_id": "W1", "arrive_min": 790}])
    assert BREAK_VIOLATION in rep.codes()


def test_verifier_fixed_break_still_strict():
    inst = _inst([_household("R1", "H1", 660, 780)], flex=False)
    rep = verify(inst, [{"request_id": "R1", "worker_id": "W1", "arrive_min": 660}])
    assert BREAK_VIOLATION in rep.codes()


# ── 엔진 ─────────────────────────────────────────────────────────────────

ENGINES = {
    "request_order": request_order,
    "nearest": nearest,
    "optimize": lambda inst: optimize(inst, time_limit_sec=2),
}


@pytest.mark.parametrize("name", list(ENGINES))
def test_engine_uses_flexible_break(name):
    # 11~13시 사이 시작하는 가사지원 2시간: 12시 고정이면 불가능, 12~14시 중 1시간이면 11:00~13:00 + 13:00 휴게로 가능.
    inst = _inst([_household("R1", "H1", 660, 780)])
    res = ENGINES[name](inst)
    assert verify(inst, res.assignments).ok
    assert len(res.assignments) == 1
    fixed = _inst([_household("R1", "H1", 660, 780)], flex=False)
    assert len(ENGINES[name](fixed).assignments) == 0


@pytest.mark.parametrize("name", list(ENGINES))
def test_engine_keeps_break_with_full_day(name):
    # 오전·점심·오후 일을 다 넣으려 해도 휴게 1시간은 남겨야 한다.
    reqs = [_household("R1", "H1", 550, 560), _household("R2", "H2", 680, 700), _household("R3", "H1", 810, 830),
            _household("R4", "H2", 940, 960)]
    inst = _inst(reqs)
    res = ENGINES[name](inst)
    rep = verify(inst, res.assignments)
    assert rep.ok, [v.as_dict() for v in rep.violations]
    assert "W1" not in rep.breaks or 720 <= rep.breaks["W1"] <= 780
