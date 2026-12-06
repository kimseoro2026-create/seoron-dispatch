"""병원 체류 중 휴게(2026-12-06 실험 → 12-07 기관 인정). 인력에 break_in_hospital_wait=True 일 때만
병원 체류 구간(병원 도착 ~ +hospital_stay_min) 안의 휴게를 인정한다. load_day 가 config 를 보고 표시를 붙인다."""
from __future__ import annotations

import pytest

from planner.baseline import nearest, request_order
from planner.breaks import slot, wait_hole
from planner.optimize import optimize
from verifier import BREAK_VIOLATION, verify

NODES = ["B1", "H1", "HOSP"]


def _travel():
    return [{"from_node": a, "to_node": b, "minutes": 0 if a == b else 30, "source": "estimate"}
            for a in NODES for b in NODES]


def _worker(wait: bool):
    w = {"worker_id": "W1", "skills": ["hospital_escort"], "base_node": "B1",
         "shift_start_min": 540, "shift_end_min": 1080, "break_start_min": 720, "break_latest_min": 810,
         "break_minutes": 30}
    if wait:
        w["break_in_hospital_wait"] = True
    return w


def _escort(stay=240, pickup=600):
    # 10:00 픽업 → 10:30 병원 도착(예약 10:50, 여유 10) → 체류 → 귀가. 점유가 12~14시를 모두 덮는다.
    return {"request_id": "R1", "beneficiary_id": "P1", "service_type": "hospital_escort",
            "service_date": "2026-12-06", "home_node": "H1", "hospital_node": "HOSP",
            "earliest_start_min": pickup, "latest_start_min": pickup, "service_minutes": 0,
            "appointment_min": pickup + 50, "arrival_buffer_min": 10, "hospital_stay_min": stay,
            "priority": 1, "requested_at": "2026-12-01T09:00", "required_skills": ["hospital_escort"]}


def _inst(wait: bool, stay=240):
    return {"workers": [_worker(wait)], "requests": [_escort(stay)], "travel": _travel()}


ASSIGN = [{"request_id": "R1", "worker_id": "W1", "arrive_min": 600}]


def test_wait_hole_only_when_option_on():
    tr = {(a, b): 30.0 for a in NODES for b in NODES}
    assert wait_hole(_escort(), tr, 600, _worker(False)) is None
    assert wait_hole(_escort(), tr, 600, _worker(True)) == (630, 870)
    w = _worker(True)
    assert slot([(570, 900)], w) is None
    assert slot([(570, 900)], w, [(630, 870)]) == 720


def test_verifier_default_rejects_break_inside_hospital_stay():
    rep = verify(_inst(False), ASSIGN)
    assert any(v.code == BREAK_VIOLATION for v in rep.violations)


def test_verifier_accepts_break_inside_hospital_stay_when_on():
    rep = verify(_inst(True), ASSIGN)
    assert rep.ok, [v.as_dict() for v in rep.violations]
    assert 630 <= rep.breaks["W1"] and rep.breaks["W1"] + 30 <= 870


def test_verifier_still_rejects_when_stay_misses_break_window():
    # 옵션이 있어도 휴게는 체류 구간 안에 통째로 들어가야 한다. 귀가 이동과 겹치면 위반.
    inst = _inst(True, stay=240)
    inst["requests"][0]["hospital_stay_min"] = 120          # 체류 10:30~12:30, 귀가 12:30~13:00
    inst["workers"][0]["break_latest_min"] = 720             # 휴게 12:00 고정 → 12:00~12:30 은 체류 안 → 허용
    assert verify(inst, ASSIGN).ok
    inst["workers"][0]["break_start_min"] = inst["workers"][0]["break_latest_min"] = 740   # 12:20~12:50 은 귀가와 겹침
    rep = verify(inst, ASSIGN)
    assert any(v.code == BREAK_VIOLATION for v in rep.violations)


@pytest.mark.parametrize("algo", ["request_order", "nearest", "optimize"])
def test_engines_assign_only_with_option(algo):
    run = {"request_order": request_order, "nearest": nearest,
           "optimize": lambda i: optimize(i, time_limit_sec=3)}[algo]
    off, on = run(_inst(False)), run(_inst(True))
    assert off.assignments == []
    assert [a["request_id"] for a in on.assignments] == ["R1"]
    assert verify(_inst(True), on.assignments).ok


def test_load_day_marks_workers_from_config():
    from planner.data import hospital_wait_break, load_day, service_dates
    assert hospital_wait_break() is True          # config simulation.break_rule.in_hospital_wait
    day = load_day("data/processed", service_dates("data/processed")[0])
    assert day.workers and all(w.get("break_in_hospital_wait") for w in day.workers)
