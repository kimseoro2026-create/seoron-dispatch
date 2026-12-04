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


RHOS = ("0.6", "0.9", "1.1")
BREAKS = ("base", "brk2", "flex")   # 휴게 모두 12시 / 12·13시 나눔 / 12~14시 중 30분(엔진이 고름, 지금 화면 규칙)


def latest_real_files(exp_dir: Path) -> dict[tuple[str, str], Path]:
    """(휴게, 부하율) → 가장 최근 실제 조건 실험 파일. 파일 이름의 시각으로 고른다(배포 서버의 수정 시각은 믿지 않는다)."""
    out = {}
    for k in BREAKS:
        for r in RHOS:
            files = sorted(Path(exp_dir).glob(f"lab-m2-real_{k}_r{r}-*[0-9].csv"), key=lambda p: p.name)
            if files:
                out[(k, r)] = files[-1]
    return out


def daily_trend(d: pd.DataFrame, algos=("request_order", "optimize")) -> pd.DataFrame:
    """날짜별 고유 인원 평균(시드 평균). 열: service_date, algorithm, unique_beneficiaries, n_seeds."""
    d = d[d["algorithm"].isin(algos)]
    g = d.groupby(["service_date", "algorithm"])["unique_beneficiaries"]
    return pd.DataFrame({"unique_beneficiaries": g.mean(), "n_seeds": g.size()}).reset_index()


def _by_day(d: pd.DataFrame, algo: str) -> pd.Series:
    return d[d["algorithm"] == algo].set_index(["service_date", "seed"])["unique_beneficiaries"]


def effect_view(base: pd.DataFrame, chosen: pd.DataFrame) -> dict:
    """효과 요약 화면의 숫자. base = 휴게 모두 12시(지금 운영), chosen = 고른 휴게 운영. 같은 부하율이어야 한다.

    '지금 방식'은 base 의 신청순이다. 더 돌본 어르신은 같은 날·같은 시드끼리 (chosen 최적화 − base 신청순)의 평균(gain).
    gain = rule_gain(휴게 운영만 바꾼 효과, 신청순끼리) + ai_gain(같은 휴게 운영에서 AI − 신청순).
    """
    now = _by_day(base, "request_order")
    ai = _by_day(chosen, "optimize")
    diff = (ai - now).dropna()
    same_now = _by_day(chosen, "request_order")
    ai_diff = (ai - same_now).dropna()          # 같은 휴게 운영에서 AI − 신청순 (AI 효과)
    rule_diff = (same_now - now).dropna()       # 같은 신청순에서 휴게 운영만 바꾼 효과
    near = _by_day(chosen, "nearest")
    vs_near = (ai - near).dropna()
    opt = chosen[chosen["algorithm"] == "optimize"]
    means = chosen.groupby("algorithm")["unique_beneficiaries"].mean().to_dict()
    both = base if chosen is base else pd.concat([base, chosen])   # 같은 운영을 고르면 한 번만 센다
    return {
        "now": float(now.mean()),
        "means": {k: float(v) for k, v in means.items()},
        "gain": float(diff.mean()),
        "gain_pct": float(ai.mean() / now.mean() - 1) * 100 if now.mean() else float("nan"),
        "same_rule_now": float(same_now.mean()),
        "ai_gain": float(ai_diff.mean()),
        "ai_gain_pct": float(ai.mean() / same_now.mean() - 1) * 100 if same_now.mean() else float("nan"),
        "rule_gain": float(rule_diff.mean()),
        "vs_nearest": float(vs_near.mean()),
        "vs_nearest_win": int((vs_near > 0).sum()),
        "vs_nearest_lose": int((vs_near < 0).sum()),
        "n_pairs": int(len(diff)),
        "violations": int(both["violations"].sum()),
        "n_runs": int(len(both)),
        "escort_assigned": float(opt["assigned_escort"].mean()) if "assigned_escort" in opt else float("nan"),
        "escort_requests": float(opt["requests_escort"].mean()) if "requests_escort" in opt else float("nan"),
        "travel": chosen.groupby("algorithm")["travel_minutes"].mean().to_dict(),
        "travel_now": float(base[base["algorithm"] == "request_order"]["travel_minutes"].mean()),
    }
