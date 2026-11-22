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
