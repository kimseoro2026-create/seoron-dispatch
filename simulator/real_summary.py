"""실제 조건 실험(lab-m2-real_*) 원본을 화면용 요약 표로 만든다.

열 이름은 예전 summary-full-*.csv 와 같게 맞춰, 화면(app/day_compare.py)이 같은 코드로 그린다.
숫자는 실험 원본에서만 계산한다.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd


def summarize_real(paths: list[Path]) -> pd.DataFrame:
    """부하율 × 방식별 하루 평균. 위반은 합계, 관측수는 날짜×시드 수."""
    raw = pd.concat([pd.read_csv(p, encoding="utf-8-sig") for p in paths], ignore_index=True)
    g = raw.groupby(["target_rho", "algorithm"])
    out = pd.DataFrame({
        "적기배정률_평균": g["on_time_rate"].mean(),
        "고유인원_평균": g["unique_beneficiaries"].mean(),
        "총이동_평균": g["travel_minutes"].mean(),
        "활용률_평균": g["utilization"].mean(),
        "계산시간_평균": g["solve_seconds"].mean(),
        "위반_합계": g["violations"].sum(),
        "관측수": g.size(),
    }).reset_index()
    return out
