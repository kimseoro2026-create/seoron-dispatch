"""가상 구 생성기 (F0).

입력: 병원 표, 행정동별 65세 이상 인구 표, 행정동 경계
출력: beneficiaries, workers, hospitals, requests 표
같은 seed와 같은 입력이면 항상 같은 결과가 나온다.

이름은 CLAUDE.md 5절 데이터 계약을 따른다:
대상자 beneficiary, 인력 worker, 서비스 hospital_escort / household_support.
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from .geo import estimated_drive_minutes, haversine_km, random_points_in

ESCORT = "hospital_escort"
HOMECARE = "household_support"


@dataclass
class World:
    beneficiaries: pd.DataFrame
    workers: pd.DataFrame
    hospitals: pd.DataFrame
    requests: pd.DataFrame


def _hm(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def _beneficiaries(sim, boundaries, population, rng) -> pd.DataFrame:
    pop = population[population["dong"].isin(boundaries.keys())].copy()
    if pop.empty:
        raise ValueError("인구 표의 행정동명이 경계 파일의 행정동명과 하나도 맞지 않습니다")
    weights = pop["age_65_plus"] / pop["age_65_plus"].sum()
    counts = rng.multinomial(sim["beneficiaries"], weights.to_numpy())
    mob = sim["mobility_mix"]
    rows, k = [], 1
    for dong, n in zip(pop["dong"], counts):
        for lat, lon in random_points_in(boundaries[dong], int(n), rng):
            mobility = rng.choice(list(mob.keys()), p=list(mob.values()))
            joint_ok = bool(mobility == "independent" and rng.random() < sim["joint_consent_rate"])
            rows.append({"beneficiary_id": f"B{k:04d}", "dong": dong, "lat": lat, "lon": lon,
                         "mobility": mobility, "joint_escort_ok": joint_ok})
            k += 1
    return pd.DataFrame(rows)


def _workers(sim, boundaries, rng) -> pd.DataFrame:
    union = None
    for g in boundaries.values():
        union = g if union is None else union.union(g)
    shift = sim["shift"]
    rows, k = [], 1
    for role, n in sim["workers"].items():
        for lat, lon in random_points_in(union, n, rng):
            skills = f"{ESCORT},{HOMECARE}" if role == ESCORT else HOMECARE
            rows.append({"worker_id": f"W{k:02d}", "role": role, "skills": skills,
                         "home_lat": lat, "home_lon": lon,
                         "shift_start_min": _hm(shift["start"]), "shift_end_min": _hm(shift["end"]),
                         "break_start_min": _hm(shift["break_start"]), "break_minutes": shift["break_minutes"],
                         "max_work_minutes": shift["max_work_minutes"]})
            k += 1
    return pd.DataFrame(rows)


# 가상 인력의 주간 근무 유형. 2026-12-08 기관 확인으로 바꿈(예전: 오전·오후·종일 섞은 5가지, 휴게 포함 15시간).
# 주 15시간은 휴게 제외로 센다.
#   전일 근무자: 종일(09~18, 휴게 1시간, 8시간) 하루 + 단축종일(09~16:30, 휴게 30분, 7시간) 하루 = 15시간.
#   오전 근무자: 오전(09~13) 4일 = 14시간. 오후 근무자: 오후(13~18) 3일 = 13시간 30분.
#   병원동행 자격 인력은 주로 전일 근무자(기관 확인). 가사 전담 인력은 오전·오후 근무자를 번갈아 둔다(나눔 비율은 가정).
ESCORT_WEEK = {"종일": 1, "단축종일": 1}
HOMECARE_WEEKS = [{"오전": 4}, {"오후": 3}]


def week_pattern(i: int, role: str | None) -> dict[str, int]:
    """i번째 인력의 주간 근무 유형 {시간표: 일수}."""
    if role == ESCORT:
        return ESCORT_WEEK
    return HOMECARE_WEEKS[i % len(HOMECARE_WEEKS)]


def week_slots_for(worker_ids: list[str], seed: int, roles: dict[str, str] | None = None) -> dict[str, str]:
    """인력마다 주간 근무(workers.csv 의 week_slots 형식 '0:종일|2:오전')를 정한다.

    요청 생성과 난수를 쓰지 않는다 — 근무 유형을 바꿔도 요청이 그대로다. seed 는 예전 호출과 맞추려고 받는다.
    유형은 역할(roles)로 고르고(가사 전담은 순서대로 번갈아), 요일은 같은 유형끼리 돌아가며 나눠
    평일마다 일하는 인력이 고르게 있게 한다(2026-12-08, 담당자가 요일을 비우지 않게 배치한다는 가정).
    예전에는 요일을 인력마다 무작위로 섞어, 동행 인력이 한 명도 없는 요일이 생겼다."""
    from planner.work_rules import check_week, format_week_slots, week_minutes
    out = {}
    k_home = 0
    group_index: dict[str, int] = {}
    for wid in worker_ids:
        role = (roles or {}).get(wid)
        pattern = week_pattern(k_home, role)
        if role != ESCORT:
            k_home += 1
        key = str(sorted(pattern.items()))
        g = group_index.get(key, 0)
        group_index[key] = g + 1
        n = sum(pattern.values())
        days = [(g * n + t) % 5 for t in range(n)]
        if g % 2:
            days.reverse()      # 전일 근무자: 종일·단축종일 요일도 번갈아
        week = {}
        for name, cnt in pattern.items():
            for _ in range(cnt):
                week[int(days.pop(0))] = name
        check_week(week_minutes(week), wid)
        out[wid] = format_week_slots(week)
    return out


def _assign_primary_worker(beneficiaries: pd.DataFrame, workers: pd.DataFrame) -> pd.Series:
    """담당 연속성용 주 담당자: 가장 가까운 가사 인력, 1인당 상한을 두어 고르게."""
    hc = workers[workers["skills"].str.contains(HOMECARE)]
    cap = math.ceil(len(beneficiaries) / len(hc))
    load = {s: 0 for s in hc["worker_id"]}
    out = {}
    for _, c in beneficiaries.iterrows():
        dists = sorted(((haversine_km(c.lat, c.lon, s.home_lat, s.home_lon), s.worker_id)
                        for s in hc.itertuples()))
        for _, sid in dists:
            if load[sid] < cap:
                out[c.beneficiary_id] = sid
                load[sid] += 1
                break
    return beneficiaries["beneficiary_id"].map(out)


def _service_days(sim) -> list[date]:
    start = datetime.strptime(sim["start_date"], "%Y-%m-%d").date()
    days, d = [], start
    while len(days) < sim["days"]:
        if not sim.get("weekdays_only") or d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days


def _pick_hospital(beneficiary, hospitals, sim, rng) -> pd.Series:
    w_cls = hospitals["class_name"].map(sim["hospital_class_weights"]).fillna(0.5).to_numpy()
    dist = np.array([haversine_km(beneficiary.lat, beneficiary.lon, h.lat, h.lon) for h in hospitals.itertuples()])
    w = w_cls * np.exp(-dist / sim["hospital_distance_decay_km"])
    return hospitals.iloc[rng.choice(len(hospitals), p=w / w.sum())]


def _appointment_minute(sim, rng) -> int:
    lo, hi = sim["appointment_hours"]
    if rng.random() < sim["morning_weight"]:
        hour = rng.integers(lo, 12)
    else:
        hour = rng.integers(12, hi)
    return int(hour * 60 + rng.integers(0, 6) * 10)


def _event_rng(seed: int, request_id: str) -> np.random.Generator:
    """요청 하나에 딸린 독립 난수원.

    당일 이벤트(취소·지연)는 본 흐름(rng)에서 뽑지 않는다. draw 를 하나라도 끼워 넣으면
    그 뒤의 모든 추출이 한 칸씩 밀려 인력·요청·병원 배정이 전부 달라진다. 그러면
    '지연이 있는 데이터'와 '없는 데이터'가 지연 말고도 다른 점투성이가 되어 비교가 안 된다.
    대신 seed 와 request_id 로 결정되는 별도 난수원을 쓴다 — 같은 seed 면 늘 같은 값이다.
    """
    digest = hashlib.blake2b(f"{seed}:{request_id}".encode("utf-8"), digest_size=8).digest()
    return np.random.default_rng(int.from_bytes(digest, "big"))


def _requests(sim, beneficiaries, hospitals, rng, seed: int = 0, id_start: int = 1) -> pd.DataFrame:
    shift_start, shift_end = _hm(sim["shift"]["start"]), _hm(sim["shift"]["end"])
    rows, k = [], int(id_start)
    for day in _service_days(sim):
        n = int(rng.poisson(sim["requests_per_day_mean"]))
        for _ in range(n):
            c = beneficiaries.iloc[rng.integers(len(beneficiaries))]
            kind = ESCORT if rng.random() < sim["service_mix"][ESCORT] else HOMECARE
            base = {"request_id": f"R{k:05d}", "service_date": day.isoformat(), "beneficiary_id": c.beneficiary_id,
                    "service": kind, "hospital_id": None, "appointment_min": None,
                    "hospital_stay_min": None, "est_travel_min": None}
            if kind == ESCORT:
                h = _pick_hospital(c, hospitals, sim, rng)
                appt = _appointment_minute(sim, rng)
                stay = int(rng.integers(sim["escort_hospital_stay_minutes"][0],
                                        sim["escort_hospital_stay_minutes"][1] + 1) // 10 * 10)
                travel = estimated_drive_minutes(c.lat, c.lon, h.lat, h.lon)
                # 근무 시작에 출발해도 늦지 않도록 예약 시각을 10분 단위로 올린다
                earliest = shift_start + travel + 10
                if appt < earliest:
                    appt = int(math.ceil(earliest / 10) * 10)
                # 픽업 시간창: 예약 시각에 맞춰 도착하도록, 여유 10~30분
                tw_start = max(shift_start, int(appt - travel - 30))
                tw_end = max(tw_start, int(appt - travel - 10))
                duration = int(round(stay + 2 * travel))
                base.update(hospital_id=h.hospital_id, appointment_min=appt, hospital_stay_min=stay,
                            est_travel_min=travel)
            else:
                pref = int(rng.integers(shift_start // 60, (shift_end - sim["homecare_minutes"]) // 60 + 1) * 60)
                duration = sim["homecare_minutes"]
                tw_start = max(shift_start, pref - 60)
                tw_end = min(shift_end - duration, pref + 60)
            discharge = rng.random() < sim["discharge_case_rate"]
            cancelled = rng.random() < sim["same_day_cancel_rate"]
            # 당일 이벤트(지연)는 본 흐름 밖의 난수원에서 뽑는다 — 위 _event_rng 주석 참고.
            erng = _event_rng(seed, base["request_id"])
            # 지연은 취소와 동시에 일어나지 않는다. 취소된 요청은 시작하지 않으므로
            # '늦게 시작한다'가 의미를 갖지 않는다.
            delayed = (not cancelled) and erng.random() < sim.get("same_day_delay_rate", 0.0)
            lead_days = int(rng.integers(1, 8))
            requested_at = datetime.combine(day, datetime.min.time()) - timedelta(
                days=lead_days, minutes=-int(rng.integers(9 * 60, 18 * 60)))
            rows.append({**base,
                         "time_window_start_min": tw_start, "time_window_end_min": tw_end,
                         "service_duration_min": duration,
                         "discharge_case": bool(discharge),
                         "days_since_discharge": int(rng.integers(0, 15)) if discharge else None,
                         "priority": 2 if discharge else 1,
                         "requested_at": requested_at.isoformat(timespec="minutes"),
                         "cancelled_same_day": bool(cancelled),
                         "cancel_notice_min_before": (
                             int(rng.integers(sim["cancel_notice_min_range"][0],
                                              sim["cancel_notice_min_range"][1] + 1))
                             if cancelled else None),
                         # 당일 지연 — 통보 시각과 지연 폭. 계획 단계에서는 쓰지 않는다.
                         "delayed_same_day": bool(delayed),
                         "delay_minutes": (int(erng.integers(sim["delay_minutes_range"][0],
                                                             sim["delay_minutes_range"][1] + 1))
                                           if delayed else None),
                         "delay_notice_min_before": (int(erng.integers(15, 61))
                                                     if delayed else None)})
            k += 1
    return pd.DataFrame(rows)


def generate_world(sim: dict, hospitals: pd.DataFrame, population: pd.DataFrame,
                   boundaries: dict, seed: int) -> World:
    if hospitals.empty:
        raise ValueError("병원 표가 비어 있습니다")
    rng = np.random.default_rng(seed)
    beneficiaries = _beneficiaries(sim, boundaries, population, rng)
    workers = _workers(sim, boundaries, rng)
    weeks = week_slots_for(list(workers["worker_id"]), seed, dict(zip(workers["worker_id"], workers["role"])))
    workers["week_slots"] = workers["worker_id"].map(weeks)
    beneficiaries["primary_worker_id"] = _assign_primary_worker(beneficiaries, workers)
    requests = _requests(sim, beneficiaries, hospitals.reset_index(drop=True), rng, seed=seed)
    return World(beneficiaries=beneficiaries, workers=workers,
                 hospitals=hospitals.reset_index(drop=True), requests=requests)
