"""같은 어르신의 방문 시간이 겹치면 안 된다(2026-12-02 추가).

한 어르신은 같은 시간에 두 곳에 있을 수 없다. 병원동행 중에는 집에 없고, 같은 집에 인력 두 명이
같은 시간에 가는 배정도 실행할 수 없다. 검증기·기준선 2종·AI 엔진 모두 이 규칙을 지켜야 한다.
"""
from __future__ import annotations

import pytest

from planner.baseline import BENEFICIARY_BUSY, nearest, request_order
from planner.optimize import optimize
from verifier import BENEFICIARY_OVERLAP, verify

NODES = ["B1", "B2", "H1", "H2", "HOSP"]


def _travel():
    return [{"from_node": a, "to_node": b, "minutes": 0 if a == b else 10, "source": "estimate"}
            for a in NODES for b in NODES]


def _worker(wid, base):
    return {"worker_id": wid, "skills": ["escort", "household"], "base_node": base,
            "shift_start_min": 480, "shift_end_min": 1080, "break_start_min": 960, "break_minutes": 60}


def _household(rid, ben, home, lo, hi, at="2026-12-01T09:00", pri=1):
    return {"request_id": rid, "beneficiary_id": ben, "service_type": "household_support",
            "service_date": "2026-12-02", "home_node": home, "earliest_start_min": lo,
            "latest_start_min": hi, "service_minutes": 120, "priority": pri,
            "requested_at": at, "required_skills": ["household"]}


def _escort(rid, ben, home, lo, hi, appt, at="2026-12-01T08:00"):
    return {"request_id": rid, "beneficiary_id": ben, "service_type": "hospital_escort",
            "service_date": "2026-12-02", "home_node": home, "hospital_node": "HOSP",
            "earliest_start_min": lo, "latest_start_min": hi, "service_minutes": 0,
            "appointment_min": appt, "arrival_buffer_min": 10, "hospital_stay_min": 120,
            "priority": 1, "requested_at": at, "required_skills": ["escort"]}


def _inst(requests):
    return {"workers": [_worker("W1", "B1"), _worker("W2", "B2")], "requests": requests, "travel": _travel()}


# ── 검증기 ───────────────────────────────────────────────────────────────

def test_verifier_flags_two_workers_at_same_home_same_time():
    inst = _inst([_household("R1", "X", "H1", 540, 600), _household("R2", "X", "H1", 540, 600)])
    rep = verify(inst, [{"request_id": "R1", "worker_id": "W1", "arrive_min": 540},
                        {"request_id": "R2", "worker_id": "W2", "arrive_min": 560}])
    assert BENEFICIARY_OVERLAP in rep.codes()
    assert not rep.ok


def test_verifier_flags_household_during_escort():
    # 13:00 픽업 → 병원 → 귀가(10 + 120 + 10 = 140분, 15:20까지). 그 사이 집에서 가사지원은 불가능하다.
    inst = _inst([_escort("E1", "X", "H1", 780, 800, 840), _household("R1", "X", "H1", 780, 900)])
    rep = verify(inst, [{"request_id": "E1", "worker_id": "W1", "arrive_min": 780},
                        {"request_id": "R1", "worker_id": "W2", "arrive_min": 800}])
    assert BENEFICIARY_OVERLAP in rep.codes()


def test_verifier_allows_back_to_back_and_different_people():
    inst = _inst([_household("R1", "X", "H1", 540, 600), _household("R2", "X", "H1", 540, 700),
                  _household("R3", "Y", "H2", 540, 600)])
    rep = verify(inst, [{"request_id": "R1", "worker_id": "W1", "arrive_min": 540},
                        {"request_id": "R2", "worker_id": "W1", "arrive_min": 660},   # R1 끝(660)에 바로 시작
                        {"request_id": "R3", "worker_id": "W2", "arrive_min": 540}])
    assert rep.ok, [v.as_dict() for v in rep.violations]


# ── 기준선·AI 엔진 ────────────────────────────────────────────────────────

ENGINES = {
    "request_order": lambda inst: request_order(inst),
    "nearest": lambda inst: nearest(inst),
    "optimize": lambda inst: optimize(inst, time_limit_sec=2),
}


def _reason_of(res, rid):
    for u in res.unassigned:
        d = u if isinstance(u, dict) else u.as_dict()
        if d["request_id"] == rid:
            return d["reason"]
    return None


@pytest.mark.parametrize("name", list(ENGINES))
def test_engine_does_not_double_book_same_person(name):
    # 같은 시간대 2건(중복 신청에 가깝다). 인력은 2명이라 인력만 보면 둘 다 들어간다.
    inst = _inst([_household("R1", "X", "H1", 540, 560), _household("R2", "X", "H1", 540, 560)])
    res = ENGINES[name](inst)
    assert verify(inst, res.assignments).ok
    assert len(res.assignments) == 1
    if name != "optimize":
        missed = ({"R1", "R2"} - {a["request_id"] for a in res.assignments}).pop()
        assert _reason_of(res, missed) == BENEFICIARY_BUSY


@pytest.mark.parametrize("name", list(ENGINES))
def test_engine_skips_household_during_escort(name):
    inst = _inst([_escort("E1", "X", "H1", 780, 800, 840), _household("R1", "X", "H1", 780, 800)])
    res = ENGINES[name](inst)
    assert verify(inst, res.assignments).ok
    assert len(res.assignments) == 1


@pytest.mark.parametrize("name", list(ENGINES))
def test_engine_still_serves_both_when_times_allow(name):
    # 오전 가사지원, 오후 가사지원 — 시간이 안 겹치니 둘 다 들어가야 한다.
    inst = _inst([_household("R1", "X", "H1", 540, 560), _household("R2", "X", "H1", 840, 900)])
    res = ENGINES[name](inst)
    assert verify(inst, res.assignments).ok
    assert len(res.assignments) == 2
