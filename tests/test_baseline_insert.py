"""기존 방식(신청순·근거리)도 인력 일정의 빈 시간에 끼워 넣는다(2026-12-02 사용자 지적).

예전에는 인력 일정의 맨 뒤에만 붙였다. 오후 3시 요청이 먼저 들어오면 그 인력의 오전이 비어 있어도
오전 요청을 줄 수 없었다. 실제 담당자는 달력을 보고 오전 빈칸에 넣으므로, 비교 대상이 실제보다 불리했다.
"""
from __future__ import annotations

from planner.baseline import nearest, request_order
from verifier import verify


def _inst():
    nodes = ["N_W01", "N_A", "N_B"]
    travel = [{"from_node": a, "to_node": b, "minutes": 10, "source": "estimate"}
              for a in nodes for b in nodes if a != b]
    worker = {"worker_id": "W01", "skills": ["household_support"], "base_node": "N_W01",
              "shift_start_min": 540, "shift_end_min": 1080, "break_start_min": 720, "break_minutes": 60,
              "max_work_minutes": 480}

    def req(rid, node, lo, hi, at):
        return {"request_id": rid, "beneficiary_id": "B" + rid, "service_type": "household_support",
                "service_date": "2026-11-02", "home_node": node, "earliest_start_min": lo,
                "latest_start_min": hi, "service_minutes": 60, "priority": 1, "priority_reason": "",
                "requested_at": at, "required_skills": ["household_support"]}

    # 오후 3시 요청(RA)이 먼저 접수되고, 오전 10시~1시 요청(RB)이 나중에 접수된다.
    return {"service_date": "2026-11-02", "travel": travel, "workers": [worker],
            "requests": [req("RA", "N_A", 900, 960, "2026-10-30T09:00"),
                         req("RB", "N_B", 600, 780, "2026-10-30T10:00")]}


def test_request_order_fills_morning_gap():
    inst = _inst()
    r = request_order(inst)
    got = {a["request_id"]: a["arrive_min"] for a in r.assignments}
    assert set(got) == {"RA", "RB"}, r.unassigned
    assert got["RB"] < got["RA"]                 # 오전 빈칸에 들어갔다
    assert got["RA"] == 900                      # 먼저 준 일의 시각은 그대로
    assert verify(inst, r.assignments).ok


def test_nearest_fills_gap_too():
    inst = _inst()
    inst["requests"][0]["priority"] = 2           # 급한 오후 요청을 먼저 처리해도
    r = nearest(inst)
    assert {a["request_id"] for a in r.assignments} == {"RA", "RB"}
    assert verify(inst, r.assignments).ok


def test_old_append_only_kept_for_reference():
    """예전 방식(맨 뒤에만 붙이기)은 비교 기록용으로 남긴다: 이 사례에서 오전 요청을 못 맡는다."""
    r = request_order(_inst(), insert=False)
    assert [u.request_id for u in r.unassigned] == ["RB"]
