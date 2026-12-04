"""이른 병원 예약 다시 만들기(2026-12-05, 사용자 결정): 대중교통으로 가도 근무 시작(9시) 이후에 출발하게 한다.

f0 generate 는 예약 시각을 '자동차로 9시에 출발해도 늦지 않게' 맞췄다. 그런데 인력은 대중교통으로 다니고,
화면·실험은 픽업창을 대중교통 시간에 맞춘다(planner.data.align_escort_pickup). 그러면 9~10시 예약의
픽업이 8시대로 당겨져 아무도 맡을 수 없는 요청이 생겼다 — 의도한 시험 요청이 아니라 가정이 겹친 결과였다.

규칙: 대중교통 기준 가장 이른 픽업 = 예약 − 대중교통 이동 − 도착 여유 − 픽업창 폭(20분).
이것이 근무 시작보다 이르면, 예약을 그만큼 뒤로(10분 단위 올림) 옮기고 자동차 기준 픽업창도 같은 규칙으로 다시 계산한다.
요청 ID·대상자·병원·체류·취소·지연은 그대로다. 대중교통 구간이 없는 요청은 바꾸지 않는다(모르는 값을 지어내지 않음).

실행: python -m f0 early-appts   (escort_travel.csv 가 있어야 한다. f0 generate 를 다시 하면 다시 실행할 것)
"""
from __future__ import annotations

import math
from pathlib import Path

import pandas as pd

PICKUP_WIDTH = 20          # planner.data.ESCORT_PICKUP_WIDTH 와 같은 값
CAR_EARLY, CAR_BUFFER = 30, 10   # f0 자동차 픽업창: 예약 − 이동 − 30 ~ 예약 − 이동 − 10 (f0/generate.py)


def shift_early_appointments(req: pd.DataFrame, transit: dict[tuple[str, str], float],
                             shift_start: int) -> tuple[pd.DataFrame, list[dict]]:
    """→ (고친 요청 표, 바뀐 요청 목록). transit = {(BENEFICIARY:id, HOSP:id): 분}."""
    out = req.copy()
    changed = []
    for i, r in out.iterrows():
        if r["service"] != "hospital_escort" or pd.isna(r["appointment_min"]) or pd.isna(r["est_travel_min"]):
            continue
        t = transit.get((f"BENEFICIARY:{r['beneficiary_id']}", f"HOSP:{r['hospital_id']}"))
        if t is None:
            continue
        appt, car = int(r["appointment_min"]), float(r["est_travel_min"])
        new_appt, tw_start, tw_end = appt, int(r["time_window_start_min"]), int(r["time_window_end_min"])
        # planner.data._implied_buffer 와 같은 도착 여유로 대중교통 픽업창을 본다. 맞을 때까지 10분씩 늦춘다.
        while math.floor(new_appt - t - max(0, new_appt - tw_end - int(round(car)))) - PICKUP_WIDTH < shift_start:
            new_appt = int(math.ceil((new_appt + 1) / 10) * 10)
            tw_start = max(shift_start, int(new_appt - car - CAR_EARLY))          # f0/generate.py 와 같은 식
            tw_end = max(tw_start, int(new_appt - car - CAR_BUFFER))
        if new_appt == appt:
            continue
        out.at[i, "appointment_min"] = new_appt
        out.at[i, "time_window_start_min"] = tw_start
        out.at[i, "time_window_end_min"] = tw_end
        changed.append({"request_id": r["request_id"], "old_appointment_min": appt, "new_appointment_min": new_appt,
                        "transit_min": t})
    return out, changed


def run(proc_dir: str | Path, shift_start: int) -> list[dict]:
    from planner.data import load_escort_travel
    proc = Path(proc_dir)
    req = pd.read_csv(proc / "requests.csv", encoding="utf-8-sig")
    et = load_escort_travel(proc)
    transit = {(a, b): float(m) for a, b, m in zip(et["from_node"], et["to_node"], et["minutes"])}
    fixed, changed = shift_early_appointments(req, transit, shift_start)
    if changed:
        fixed.to_csv(proc / "requests.csv", index=False, encoding="utf-8-sig")
    return changed
