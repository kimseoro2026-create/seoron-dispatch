"""돌봄 이용 어르신 수 줄이기(2026-12-08, 기관 확인: 인력 1명당 어르신 3~5명, 주 15시간 시간제 기준).

`f0 generate` 를 처음부터 다시 하면 어르신 위치·ID가 모두 바뀌어 도로 이동시간 행렬(OSRM)과
병원동행 대중교통 구간(ODsay)을 전부 다시 받아야 한다. 그래서 이미 만든 어르신 중에서 골라 '이용 중'으로 둔다.

- beneficiaries.csv 에는 권역 어르신 전체(원래 인원)를 그대로 두고 in_service 열(이용 중이면 True)을 더한다.
  요청 카드 사례(fixtures/request_cards)·가져오기 예시는 다른 어르신도 쓰므로 집 위치를 찾을 수 있어야 한다
  — 화면에서는 '새로 의뢰된 어르신'으로 들어오는 셈이다. 카드 원문은 저장된 AI 결과와 묶여 있어 고치지 않는다.
- 이용 중 어르신은 행정동별 지금 인원(=고령인구 비율로 뽑은 값)에 비례해 나눈다(최대 나머지 방식), 동 안에서는 seed 로 고른다.
- 요청은 이용 중 어르신으로 같은 생성 규칙(f0.generate._requests)으로 다시 만든다. 하루 요청 수 평균은 그대로다.
  요청 ID 는 R10001 부터 — 요청 카드 사례에 적힌 예전 요청 ID(R0xxxx)와 겹쳐 엉뚱한 요청을 바꾸지 않게.
- 인력 표는 그대로 두고 주간 근무(week_slots)만 지금 규칙으로 다시 정한다.
- 바꾸기 전 파일은 data/processed/before_shrink_<원래 인원>/ 에 한 번만 복사해 둔다. 다시 실행하면 그 원본에서 고른다.

새로 생긴 (어르신, 병원) 쌍의 대중교통 구간은 아직 없다. 다음 순서로 채운다(국내 PC, 키 필요):
    python -m adapters.fetch escort --max 2000
    python -m f0 early-appts
실행: python -m f0 shrink --keep 80
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from .generate import _assign_primary_worker, _requests, week_slots_for

FILES = ("beneficiaries", "workers", "hospitals", "requests")
REQUEST_ID_START = 10001


def dong_quota(counts: pd.Series, keep: int) -> dict[str, int]:
    """행정동별 남길 인원(합 = keep). 지금 인원에 비례, 최대 나머지 방식. 동마다 최소 1명(인원이 있으면)."""
    total = int(counts.sum())
    if keep > total:
        raise ValueError(f"남길 인원({keep})이 지금 인원({total})보다 많습니다")
    exact = counts / total * keep
    base = np.floor(exact).astype(int)
    base[(base == 0) & (counts > 0)] = 1
    rest = keep - int(base.sum())
    order = (exact - np.floor(exact)).sort_values(ascending=False).index
    for d in order:
        if rest <= 0:
            break
        if base[d] < counts[d]:
            base[d] += 1
            rest -= 1
    if rest < 0:   # 최소 1명 때문에 넘친 경우: 큰 동에서 뺀다
        for d in base.sort_values(ascending=False).index:
            if rest == 0:
                break
            if base[d] > 1:
                base[d] -= 1
                rest += 1
    return {str(k): int(v) for k, v in base.items()}


def select_beneficiaries(ben: pd.DataFrame, keep: int, seed: int) -> pd.DataFrame:
    quota = dong_quota(ben.groupby("dong", sort=True).size(), keep)
    rng = np.random.default_rng([int(seed), int(keep)])
    picked = []
    for dong in sorted(quota):
        ids = sorted(ben.loc[ben["dong"] == dong, "beneficiary_id"])
        picked += list(rng.choice(ids, size=quota[dong], replace=False))
    return ben[ben["beneficiary_id"].isin(set(picked))].reset_index(drop=True)


def shrink(proc_dir: Path, sim: dict, keep: int, seed: int) -> dict:
    proc_dir = Path(proc_dir)
    # 다시 실행하면 처음 원본(before_shrink_*)에서 고른다 — 줄인 것을 또 줄이지 않는다.
    olds = sorted(proc_dir.glob("before_shrink_*/beneficiaries.csv"))
    src_ben = olds[0] if olds else proc_dir / "beneficiaries.csv"
    ben_all = pd.read_csv(src_ben, dtype={"beneficiary_id": str})
    backup = proc_dir / f"before_shrink_{len(ben_all)}"
    if not backup.exists():
        backup.mkdir()
        for name in (*FILES, "summary"):
            src = proc_dir / (f"{name}.json" if name == "summary" else f"{name}.csv")
            if src.exists():
                shutil.copy2(src, backup / src.name)
    ben = select_beneficiaries(ben_all.drop(columns=["primary_worker_id", "in_service"], errors="ignore"), keep, seed)
    workers = pd.read_csv(proc_dir / "workers.csv", dtype={"worker_id": str})
    hospitals = pd.read_csv(proc_dir / "hospitals.csv", dtype={"hospital_id": str})
    weeks = week_slots_for(list(workers["worker_id"]), seed, dict(zip(workers["worker_id"], workers["role"])))
    workers["week_slots"] = workers["worker_id"].map(weeks)
    ben["primary_worker_id"] = _assign_primary_worker(ben, workers)
    req = _requests(sim, ben, hospitals.reset_index(drop=True), np.random.default_rng([int(seed), int(keep), 1]),
                    seed=seed, id_start=REQUEST_ID_START)
    registry = ben_all.copy()
    registry["in_service"] = registry["beneficiary_id"].isin(set(ben["beneficiary_id"]))
    pw = dict(zip(ben["beneficiary_id"], ben["primary_worker_id"]))
    registry["primary_worker_id"] = [pw.get(b, p) for b, p in zip(registry["beneficiary_id"],
                                                                   registry.get("primary_worker_id", [None] * len(registry)))]
    registry.to_csv(proc_dir / "beneficiaries.csv", index=False, encoding="utf-8-sig")
    workers.to_csv(proc_dir / "workers.csv", index=False, encoding="utf-8-sig")
    req.to_csv(proc_dir / "requests.csv", index=False, encoding="utf-8-sig")
    sp = proc_dir / "summary.json"
    summary = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
    days = max(1, req["service_date"].nunique())
    summary.update({
        "shrunk_at": datetime.now().isoformat(timespec="seconds"),
        "shrink_note": (f"권역 어르신 {len(ben_all)}명 중 {keep}명을 행정동 비율대로 골라 돌봄 이용 중(in_service)으로 둠"
                        "(기관 확인 비율: 인력 1명당 어르신 3~5명). 요청은 이용 중 어르신으로 다시 생성(ID R10001부터)."),
        "beneficiaries": len(ben), "beneficiaries_registry": len(registry), "workers": len(workers),
        "service_days": int(req["service_date"].nunique()), "requests": len(req),
        "requests_per_day_avg": round(len(req) / days, 1),
        "escort_share": round(float((req["service"] == "hospital_escort").mean()), 3),
        "cancel_rate": round(float(req["cancelled_same_day"].mean()), 3),
        "discharge_share": round(float(req["discharge_case"].mean()), 3),
    })
    sp.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary
