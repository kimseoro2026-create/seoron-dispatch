"""실험실 휴게 시각 가정(break_starts) — 근무 규정 안 시나리오를 시드 10개 실험으로 돌리기 위한 옵션."""
from simulator.lab import LabConfig, _is_default, apply_assumptions


def _inst():
    ws = [dict(worker_id=f"W{i:02d}", shift_start_min=540, shift_end_min=1080, break_start_min=720, break_minutes=60)
          for i in range(1, 5)]
    return {"service_date": "2026-11-02", "workers": ws, "requests": [], "travel": {}}


def test_default_keeps_instance():
    inst = _inst()
    assert _is_default(LabConfig())
    assert apply_assumptions(inst, LabConfig(), 1) is inst


def test_break_starts_alternate_by_worker_id():
    inst = _inst()
    out = apply_assumptions(inst, LabConfig(break_starts=[720, 780]), 1)
    assert [w["break_start_min"] for w in out["workers"]] == [720, 780, 720, 780]
    assert [w["break_start_min"] for w in inst["workers"]] == [720] * 4  # 원본은 그대로
    assert not _is_default(LabConfig(break_starts=[720, 780]))


def test_real_jobs_follow_break_rule():
    from simulator.experiment import break_within_rule
    from tools.run_m2_experiments import JOBS
    for name in ("real_base_r0.9", "real_brk2_r0.9"):
        spec = JOBS[name]
        assert spec["transit_share"] == 1.0 and spec["escort_mode"] == "transit"
        out = apply_assumptions(_inst(), LabConfig(**{k: v for k, v in spec.items()}), 1)
        assert all(break_within_rule(w) for w in out["workers"])
