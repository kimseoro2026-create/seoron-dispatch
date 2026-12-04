"""어르신 월 지원 한도(2026-12-05): 가사지원 32시간·병원동행 12시간/월. 남은 시간보다 큰 요청은 배정하지 않고 사유 표시."""
import pytest

from planner.baseline import nearest, request_order
from planner.optimize import optimize
from planner.quota import QUOTA_EXCEEDED, split_by_quota
from verifier import QUOTA_EXCEEDED as V_QUOTA, verify


def _inst(remaining):
    w = {"worker_id": "W1", "skills": ["household_support"], "base_node": "WB",
         "shift_start_min": 540, "shift_end_min": 1080, "break_start_min": 720, "break_minutes": 30,
         "max_work_minutes": 480}
    reqs = []
    for i, (start, pr, at) in enumerate([(540, 1, "2026-12-01T09:00"), (840, 2, "2026-12-01T10:00"),
                                         (600, 1, "2026-12-01T08:00")]):
        reqs.append({"request_id": f"R{i}", "beneficiary_id": "B1", "service_type": "household_support",
                     "service_date": "2026-12-07", "home_node": f"H{i}", "earliest_start_min": start,
                     "latest_start_min": start + 60, "service_minutes": 120, "priority": pr,
                     "priority_reason": "", "requested_at": at, "required_skills": ["household_support"]})
    nodes = ["WB", "H0", "H1", "H2"]
    travel = {(a, b): 10.0 for a in nodes for b in nodes if a != b}
    return {"workers": [w], "requests": reqs, "travel": travel,
            "quota_remaining": remaining, "quota_minutes": {"household_support": 1920, "hospital_escort": 720}}


def test_split_keeps_priority_then_earliest_request():
    inst, blocked = split_by_quota(_inst({"B1|household_support": 250}))
    # 남은 250분 → 2건(120+120)만. 우선순위 2인 R1 먼저, 그다음 먼저 신청한 R2. R0 은 한도 초과
    assert [r["request_id"] for r in inst["requests"]] == ["R1", "R2"]
    assert [(b["request_id"], b["reason"], b["certainty"]) for b in blocked] == [("R0", QUOTA_EXCEEDED, "diagnostic")]
    _, blocked = split_by_quota(_inst({"B1|household_support": 100}))
    assert {b["certainty"] for b in blocked} == {"verified"}          # 요청 하나가 남은 시간보다 김
    assert "남은 가사지원 시간 1시간 40분" in blocked[0]["detail"]


def test_no_quota_info_changes_nothing():
    inst = _inst(None)
    assert split_by_quota(inst) == (inst, [])


@pytest.mark.parametrize("method", ["request_order", "nearest", "optimize"])
def test_all_methods_respect_quota_and_verifier_agrees(method):
    inst = _inst({"B1|household_support": 250})
    run = {"request_order": request_order, "nearest": nearest,
           "optimize": lambda i: optimize(i, time_limit_sec=3)}[method]
    res = run(inst)
    un = [u if isinstance(u, dict) else u.as_dict() for u in res.unassigned]
    assert any(u["request_id"] == "R0" and u["reason"] == QUOTA_EXCEEDED for u in un)
    assert "R0" not in {a["request_id"] for a in res.assignments}
    assert verify(inst, res.assignments).violations == []


def test_verifier_catches_quota_breach():
    inst = _inst({"B1|household_support": 250})
    bad = [{"request_id": "R0", "worker_id": "W1", "arrive_min": 540},
           {"request_id": "R2", "worker_id": "W1", "arrive_min": 680},
           {"request_id": "R1", "worker_id": "W1", "arrive_min": 840}]
    codes = {v.code for v in verify(inst, bad).violations}
    assert V_QUOTA in codes


def test_verifier_break_rule():
    inst = _inst(None)
    inst["work_rules"] = {"break_after_minutes": 240, "break_minutes": 30}
    inst["workers"][0]["break_minutes"] = 0
    rep = verify(inst, [{"request_id": "R0", "worker_id": "W1", "arrive_min": 540}])
    assert "BREAK_RULE" in {v.code for v in rep.violations}


def test_store_month_usage(tmp_path):
    from store import Store
    s = Store(tmp_path / "s.db")
    assert s.month_quota_used("2026-12-07") == {}
    from store.db import _quota_cols
    inst = _inst({})
    assert _quota_cols(inst, "R0") == ("B1", "household_support", 120)
    assert _quota_cols(inst, "없음") == (None, None, None)
