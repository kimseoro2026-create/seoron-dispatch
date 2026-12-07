"""오후 근무(13~18시) 시작 시각을 앞당긴 시간표 실험(2026-12-07).

시간대별로 요청은 오전 10~13시에 몰리고 일손은 오후에 많다. 근무 길이·요청·인력 수는 그대로 두고
오후 근무자 일부의 시작 시각만 미리 바꿔(배정 전 고정) 세 방식을 30일 × 시드 10개로 계산한다.
비교 기준은 같은 조건의 real_flex_r0.9(유연 휴게) 실험이다. 휴게는 12~14시 창 중 근무와 겹치는 곳 30분.

    python -m tools.run_shift_start_options pm_half_10    # 오후 근무자 절반(번호 짝수) 10~15시
    python -m tools.run_shift_start_options pm_half_11    # 절반 11~16시
    python -m tools.run_shift_start_options pm_all_11     # 전원 11~16시

'시작 시각을 엔진이 그날 요청에 맞춰 고르는' 실험은 엔진·검증기 작업이 필요해 아직 하지 않았다.
"""
from __future__ import annotations

import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PM_START, PM_END = 780, 1080
BREAK_LO, BREAK_HI = 720, 840
VARIANTS = {"pm_half_10": ("half", 600), "pm_half_11": ("half", 660), "pm_all_11": ("all", 660)}


def shift_pm(instance: dict, scope: str, new_start: int) -> dict:
    """오후 근무자(13~18시)의 시작 시각을 new_start 로 옮긴 새 instance. 길이·휴게 길이는 그대로."""
    ws = []
    for w in instance["workers"]:
        s, e = int(w["shift_start_min"]), int(w["shift_end_min"])
        num = int(re.sub(r"\D", "", w["worker_id"]) or 0)
        if s == PM_START and e == PM_END and (scope == "all" or num % 2 == 0):
            ne = new_start + (e - s)
            w = dict(w, shift_start_min=new_start, shift_end_min=ne)
            b = int(w.get("break_minutes") or 0)
            if b:
                lo, hi = max(BREAK_LO, new_start), min(BREAK_HI, ne)
                w["break_start_min"], w["break_latest_min"] = lo, hi - b
        ws.append(w)
    return dict(instance, workers=ws)


def main(argv: list[str]) -> None:
    from simulator.experiment import run_experiment
    name = argv[0]
    scope, start = VARIANTS[name]
    df = run_experiment(ROOT / "data" / "processed", load_factors=[0.9], seeds=list(range(42, 52)),
                        time_limit_sec=10, transform=lambda i: shift_pm(i, scope, start),
                        escort="transit", select_escort="car", transit_share=1.0, flexible_break=True)
    out = ROOT / "data" / "experiments" / f"shiftstart-{name}-{datetime.now():%Y%m%d}.csv"
    df.to_csv(out, index=False, encoding="utf-8-sig")
    print("저장", out.name, "행", len(df), "위반", int(df["violations"].sum()))


if __name__ == "__main__":
    main(sys.argv[1:])
