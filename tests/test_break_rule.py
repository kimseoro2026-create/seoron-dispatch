"""근무 규정(2026-11-22 기관 확인): 휴게는 12~14시 중 1시간, 8시 출근 불가.

기본 리포트 시나리오는 모두 규정 안이어야 하고, 예전 시나리오(11~14시 분산·일찍 출근)는 '규정 밖'으로 표시돼야 한다.
"""
from simulator.experiment import break_rule_window, break_within_rule
from simulator.report import OUT_OF_RULE, RULE_EXTRA, SCENARIOS


def _inst(n_escort=8, n_house=12):
    ws = []
    for i in range(n_escort + n_house):
        ws.append({"worker_id": f"W{i:02d}", "skills": ["hospital_escort", "household_support"] if i < n_escort
                   else ["household_support"], "base_node": "n", "shift_start_min": 540, "shift_end_min": 1080,
                   "break_start_min": 720, "break_minutes": 60})
    return {"workers": ws, "requests": [], "travel": {}}


def test_rule_window_from_config():
    assert break_rule_window() == (720, 840)


def test_break_within_rule_edges():
    assert break_within_rule({"break_start_min": 720, "break_minutes": 60}, (720, 840))
    assert break_within_rule({"break_start_min": 780, "break_minutes": 60}, (720, 840))
    assert not break_within_rule({"break_start_min": 660, "break_minutes": 60}, (720, 840))
    assert not break_within_rule({"break_start_min": 790, "break_minutes": 60}, (720, 840))


def test_report_scenarios_follow_rule():
    for sc in SCENARIOS + RULE_EXTRA:
        out = sc.apply(_inst())
        assert all(break_within_rule(w) for w in out["workers"]), sc.key
        assert all(int(w["shift_start_min"]) >= 540 for w in out["workers"]), sc.key   # 8시 출근 없음
        assert "규정 밖" not in sc.label


def test_rule_split_actually_splits():
    out = next(s for s in SCENARIOS if s.key == "brk2").apply(_inst())
    starts = {int(w["break_start_min"]) for w in out["workers"]}
    assert starts == {720, 780}


def test_old_scenarios_marked_out_of_rule():
    for sc in OUT_OF_RULE:
        assert "규정 밖" in sc.label
        out = sc.apply(_inst())
        bad = [w for w in out["workers"] if not break_within_rule(w) or int(w["shift_start_min"]) < 540]
        assert bad, sc.key


def test_escort_break_13():
    sc = next(s for s in RULE_EXTRA if s.key == "brk2_esc13")
    out = sc.apply(_inst())
    for w in out["workers"]:
        if "hospital_escort" in w["skills"]:
            assert w["break_start_min"] == 780
    assert {w["break_start_min"] for w in out["workers"] if "hospital_escort" not in w["skills"]} == {720, 780}
