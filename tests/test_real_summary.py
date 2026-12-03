"""실제 조건 실험 요약(화면 '30일 동안 비교하면'용)."""
import pandas as pd

from simulator.real_summary import summarize_real


def _raw(rho, algo, uniq, viol=0):
    return [dict(algorithm=algo, service_date=f"2026-11-0{d}", seed=s, target_rho=rho, on_time_rate=0.5,
                 unique_beneficiaries=uniq + d, travel_minutes=100, utilization=0.4, solve_seconds=1.0,
                 violations=viol) for d in (1, 2) for s in (42, 43)]


def test_summary_means_and_counts(tmp_path):
    p1, p2 = tmp_path / "a.csv", tmp_path / "b.csv"
    pd.DataFrame(_raw(0.9, "optimize", 30) + _raw(0.9, "nearest", 28, viol=0)).to_csv(p1, index=False)
    pd.DataFrame(_raw(0.6, "optimize", 20, viol=1)).to_csv(p2, index=False)
    s = summarize_real([p1, p2]).set_index(["target_rho", "algorithm"])
    assert s.loc[(0.9, "optimize"), "고유인원_평균"] == 31.5
    assert s.loc[(0.9, "nearest"), "관측수"] == 4
    assert s.loc[(0.6, "optimize"), "위반_합계"] == 4
    assert {"적기배정률_평균", "총이동_평균", "활용률_평균"} <= set(s.columns)


def _day(algo, uniq, seed=42, date="2026-11-02", esc=(1, 10), travel=100):
    return dict(algorithm=algo, service_date=date, seed=seed, target_rho=0.9, unique_beneficiaries=uniq,
                violations=0, assigned_escort=esc[0], requests_escort=esc[1], travel_minutes=travel)


def test_effect_view_pairs_now_against_chosen_ai():
    from simulator.real_summary import effect_view
    base = pd.DataFrame([_day("request_order", 20), _day("nearest", 22), _day("optimize", 23),
                         _day("request_order", 30, seed=43), _day("nearest", 31, seed=43), _day("optimize", 31, seed=43)])
    brk = pd.DataFrame([_day("request_order", 21), _day("nearest", 24), _day("optimize", 26, esc=(2, 10)),
                        _day("request_order", 30, seed=43), _day("nearest", 33, seed=43), _day("optimize", 32, seed=43)])
    v = effect_view(base, brk)
    assert v["now"] == 25.0
    assert v["gain"] == 4.0                       # (26-20 + 32-30) / 2
    assert v["vs_nearest"] == 0.5 and v["vs_nearest_win"] == 1 and v["vs_nearest_lose"] == 1
    assert v["n_pairs"] == 2 and v["violations"] == 0 and v["n_runs"] == 12
    assert v["escort_assigned"] == 1.5


def test_effect_view_same_break_is_ai_vs_request_order():
    from simulator.real_summary import effect_view
    base = pd.DataFrame([_day("request_order", 20), _day("nearest", 22), _day("optimize", 23)])
    v = effect_view(base, base)
    assert v["gain"] == 3.0 and v["n_runs"] == 3


def test_latest_real_files_picks_newest_by_name(tmp_path):
    from simulator.real_summary import latest_real_files
    for n in ("lab-m2-real_base_r0.9-20261122-100000.csv", "lab-m2-real_base_r0.9-20261122-120000.csv",
              "lab-m2-real_base_r0.9-20261122-120000-assumptions.json"):
        (tmp_path / n).write_text("x")
    got = latest_real_files(tmp_path)
    assert got[("base", "0.9")].name == "lab-m2-real_base_r0.9-20261122-120000.csv"


def test_daily_trend_averages_seeds_per_date():
    from simulator.real_summary import daily_trend
    d = pd.DataFrame([_day("optimize", 30), _day("optimize", 34, seed=43), _day("request_order", 20),
                      _day("nearest", 99), _day("optimize", 10, date="2026-11-03")])
    t = daily_trend(d).set_index(["service_date", "algorithm"])
    assert t.loc[("2026-11-02", "optimize"), "unique_beneficiaries"] == 32.0
    assert t.loc[("2026-11-02", "optimize"), "n_seeds"] == 2
    assert "nearest" not in set(t.index.get_level_values(1))


def test_latest_real_files_includes_flexible_break(tmp_path):
    from simulator.real_summary import latest_real_files
    (tmp_path / "lab-m2-real_flex_r0.9-20261203-120000.csv").write_text("x")
    assert latest_real_files(tmp_path)[("flex", "0.9")].name.startswith("lab-m2-real_flex")


def test_lab_flexible_break_passes_to_experiment(monkeypatch, tmp_path):
    """LabConfig.flexible_break 가 run_experiment 까지 그대로 전달된다."""
    import simulator.experiment as ex
    from simulator.lab import LabConfig, run_lab
    seen = {}

    def fake(*a, **k):
        seen.update(k)
        return pd.DataFrame([_day("optimize", 1)])
    monkeypatch.setattr(ex, "run_experiment", fake)
    try:
        run_lab(LabConfig(n_days=1, flexible_break=True), "data/processed", out_dir=tmp_path)
    except Exception:
        pass   # 저장 단계의 열 부족은 상관없다 — 전달만 본다
    assert seen.get("flexible_break") is True


def test_effect_view_splits_rule_effect_from_ai_effect():
    """휴게 운영을 바꾼 효과와 AI 효과를 따로 낸다(합치면 휴게 효과가 AI 효과처럼 보인다)."""
    from simulator.real_summary import effect_view
    base = pd.DataFrame([_day("request_order", 20), _day("optimize", 21)])
    flex = pd.DataFrame([_day("request_order", 24), _day("optimize", 25)])
    v = effect_view(base, flex)
    assert v["gain"] == 5.0                # 합계: 휴게 모두 12시 신청순 → 고른 운영 AI
    assert v["rule_gain"] == 4.0           # 같은 신청순끼리 휴게 운영만 바꾼 효과
    assert v["ai_gain"] == 1.0             # 같은 휴게 운영에서 AI − 신청순
    assert v["same_rule_now"] == 24.0
    assert v["ai_gain_pct"] == (25 / 24 - 1) * 100
