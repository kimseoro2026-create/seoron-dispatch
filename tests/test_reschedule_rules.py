"""취소 뒤 빈자리 채우기도 처음 배정과 같은 규칙을 지켜야 한다(2026-12-05 30일 재생 실험에서 발견).

  - 같은 어르신의 두 배정이 겹치면 안 된다(BENEFICIARY_OVERLAP)
  - 어르신 월 한도를 넘으면 안 된다(QUOTA_EXCEEDED)
"""
from __future__ import annotations

from planner.reschedule import replay
from verifier import verify


def _req(rid, ben, start, *, cancelled=False, requested_at="2026-10-30T10:00"):
    r = {"request_id": rid, "beneficiary_id": ben, "service_type": "household_support",
         "service_date": "2026-11-02", "home_node": f"HOME_{ben}",
         "earliest_start_min": start, "latest_start_min": start, "service_minutes": 60,
         "required_skills": ["household_support"], "priority": 1, "requested_at": requested_at,
         "cancelled_same_day": cancelled}
    if cancelled:
        r["cancel_notice_min_before"] = 120
    return r


def _instance(requests):
    nodes = ["BASE_W01", "BASE_W02"] + sorted({r["home_node"] for r in requests})
    return {
        "service_date": "2026-11-02",
        "workers": [{"worker_id": w, "skills": ["household_support"], "base_node": f"BASE_{w}",
                     "shift_start_min": 540, "shift_end_min": 1080,
                     "break_start_min": 780, "break_minutes": 30}
                    for w in ("W01", "W02")],
        "requests": requests,
        "travel": [{"from_node": a, "to_node": b, "minutes": 10}
                   for a in nodes for b in nodes if a != b],
    }


def test_refill_does_not_overlap_same_beneficiary():
    # R01(B01)·R02(B02)가 10시에 각자 배정, R03(B01)은 R01과 같은 시각이라 처음엔 못 맡는다.
    # R02가 취소돼 W02가 비어도 R03을 넣으면 B01이 두 곳에 동시에 있게 되므로 채우면 안 된다.
    inst = _instance([_req("R01", "B01", 600), _req("R02", "B02", 600, cancelled=True),
                      _req("R03", "B01", 600, requested_at="2026-10-31T10:00")])
    rp = replay(inst, "request_order")
    ids = {a["request_id"] for a in rp.assignments}
    assert "R03" not in ids and "R01" in ids
    assert rp.violations == []
    assert verify(rp.verified_instance, rp.assignments).ok


def test_refill_respects_month_quota():
    # R03(B03)은 이달 남은 가사지원 시간이 0이라 처음부터 빠진다. 취소로 자리가 나도 채우면 안 된다.
    inst = _instance([_req("R01", "B01", 600), _req("R02", "B02", 600, cancelled=True),
                      _req("R03", "B03", 600, requested_at="2026-10-31T10:00")])
    inst["quota_remaining"] = {"B03|household_support": 0}
    rp = replay(inst, "request_order")
    assert "R03" not in {a["request_id"] for a in rp.assignments}
    assert rp.violations == []


def test_refill_still_fills_when_rules_allow():
    # 같은 상황에서 다른 어르신·한도 충분이면 예전처럼 채운다.
    inst = _instance([_req("R01", "B01", 600), _req("R02", "B02", 600, cancelled=True),
                      _req("R03", "B03", 600, requested_at="2026-10-31T10:00")])
    inst["quota_remaining"] = {"B03|household_support": 600}
    rp = replay(inst, "request_order")
    assert "R03" in {a["request_id"] for a in rp.assignments}
    assert rp.violations == []
