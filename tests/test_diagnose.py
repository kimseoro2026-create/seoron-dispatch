"""못 맡은 요청의 이유: 빈 일정 시험으로 '처음부터 불가능(확인됨)'과 '자리가 없음(추정)'을 가른다."""
from __future__ import annotations

import pytest

from planner.diagnose import (CAUSE_AFTER_SHIFT, CAUSE_BEFORE_SHIFT, CAUSE_BREAK, CAUSE_CAPACITY, CAUSE_NO_SKILL,
                              NO_CAPACITY, TIME_WINDOW_CONFLICT, alone_check)
from planner.optimize import optimize

NODES = ["B1", "H1", "HOSP"]


def _travel(m=60):
    return {(a, b): (0 if a == b else m) for a in NODES for b in NODES}


def _worker(wid="W1", skills=("hospital_escort", "household_support")):
    return {"worker_id": wid, "skills": list(skills), "base_node": "B1", "shift_start_min": 540,
            "shift_end_min": 1080, "break_start_min": 720, "break_latest_min": 780, "break_minutes": 60,
            "max_work_minutes": 480}


def _escort(lo, hi, appt, stay):
    return {"request_id": "E1", "beneficiary_id": "X", "service_type": "hospital_escort",
            "service_date": "2026-12-03", "home_node": "H1", "hospital_node": "HOSP",
            "earliest_start_min": lo, "latest_start_min": hi, "service_minutes": 0, "appointment_min": appt,
            "arrival_buffer_min": 0, "hospital_stay_min": stay, "priority": 1,
            "requested_at": "2026-12-01T09:00", "required_skills": ["hospital_escort"]}


def _household(rid, lo, hi):
    return {"request_id": rid, "beneficiary_id": rid, "service_type": "household_support",
            "service_date": "2026-12-03", "home_node": "H1", "earliest_start_min": lo, "latest_start_min": hi,
            "service_minutes": 120, "priority": 1, "requested_at": "2026-12-01T09:00",
            "required_skills": ["household_support"]}


@pytest.mark.parametrize("req, cause", [
    (_escort(500, 520, 600, 120), CAUSE_BEFORE_SHIFT),     # 8:20 픽업 — 9시 출근 + 이동 1시간이면 10시 도착
    (_escort(660, 680, 760, 240), CAUSE_BREAK),            # 11시 픽업, 6시간 점유 → 12~14시 창을 통째로 덮음
    (_escort(840, 860, 920, 240), CAUSE_AFTER_SHIFT),      # 14시 픽업, 6시간 점유 → 20시에 끝남
])
def test_structurally_impossible_is_verified(req, cause):
    d = alone_check(req, [_worker()], _travel())
    assert d.reason == TIME_WINDOW_CONFLICT and d.certainty == "verified" and d.cause == cause
    assert "누구도" in d.detail


def test_possible_alone_means_capacity():
    d = alone_check(_household("R1", 660, 700), [_worker()], _travel(10))
    assert d.reason == NO_CAPACITY and d.certainty == "diagnostic" and d.cause == CAUSE_CAPACITY


def test_no_skill():
    d = alone_check(_escort(660, 680, 760, 60), [_worker(skills=("household_support",))], _travel())
    assert d.cause == CAUSE_NO_SKILL and d.certainty == "verified"


def test_optimize_reports_cause_instead_of_unknown():
    travel = [{"from_node": a, "to_node": b, "minutes": m} for (a, b), m in _travel().items()]
    inst = {"workers": [_worker()], "requests": [_escort(500, 520, 600, 120)], "travel": travel}
    res = optimize(inst, time_limit_sec=1)
    assert not res.assignments
    u = res.unassigned[0]
    assert u["reason"] == TIME_WINDOW_CONFLICT and u["certainty"] == "verified"
    assert u["cause"] == CAUSE_BEFORE_SHIFT and "근무 시작" in u["detail"]
