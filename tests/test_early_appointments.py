"""이른 병원 예약 다시 만들기: 대중교통으로 가도 근무 시작 뒤에 출발하게 예약만 옮긴다."""
from __future__ import annotations

import math

import pandas as pd

from f0.early_appointments import PICKUP_WIDTH, shift_early_appointments


def _row(rid, appt, car, transit_key=True):
    tw_start = max(540, int(appt - car - 30))
    return {"request_id": rid, "service": "hospital_escort", "beneficiary_id": "B1" if transit_key else "B9",
            "hospital_id": "H1", "appointment_min": float(appt), "est_travel_min": car,
            "time_window_start_min": tw_start, "time_window_end_min": max(tw_start, int(appt - car - 10))}


def _transit_earliest(r, t):
    buf = max(0, int(r["appointment_min"]) - int(r["time_window_end_min"]) - int(round(r["est_travel_min"])))
    return math.floor(int(r["appointment_min"]) - t - buf) - PICKUP_WIDTH


def test_moves_only_early_appointments_to_after_shift_start():
    df = pd.DataFrame([_row("R1", 570, 15.0), _row("R2", 700, 15.0),
                       {"request_id": "R3", "service": "household_support", "beneficiary_id": "B1", "hospital_id": None,
                        "appointment_min": None, "est_travel_min": None,
                        "time_window_start_min": 540, "time_window_end_min": 600}])
    out, changed = shift_early_appointments(df, {("BENEFICIARY:B1", "HOSP:H1"): 40.0}, 540)
    assert [c["request_id"] for c in changed] == ["R1"]
    r1 = out.iloc[0]
    assert int(r1["appointment_min"]) % 10 == 0 and r1["appointment_min"] > 570
    assert _transit_earliest(r1, 40.0) >= 540
    assert out.iloc[1].equals(df.iloc[1]) and out.iloc[2].equals(df.iloc[2])


def test_leaves_request_without_transit_leg():
    df = pd.DataFrame([_row("R1", 560, 15.0, transit_key=False)])
    out, changed = shift_early_appointments(df, {("BENEFICIARY:B1", "HOSP:H1"): 40.0}, 540)
    assert changed == [] and out.equals(df)
