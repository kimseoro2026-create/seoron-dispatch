"""시연 첫 화면 준비 — 12/9 시연일 아침 운영 화면처럼 저장소를 한 번 채운다(2026-12-08).

요청은 기본 요청 파일(12/9~12/11을 시연 규모로 줄임, tools/make_demo_requests.py)을 그대로 쓰고,
저장소(SQLite)에는 아래만 넣는다. 이미 넣었으면(시연일 확정 일정이 있으면) 다시 넣지 않는다.
따로 켜는 설정은 없다. 끄려면 환경변수 SEORON_DEMO=0.
  1) 시연일 일정: 전날까지 받은 요청을 AI 최적화로 계산해 확정(전날까지 확정 원칙)
  2) 시연일 아침에 들어온 당일 요청까지 넣어 다시 계산한 기록 → 현황에 '승인 기다림'·'매칭 불가'
  3) 새 돌봄인력 신청 대기 3명(구글 시트 온라인 신청, fixtures/demo/applicants.csv)
가상 자료라는 점은 시연 영상에서 말한다.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "processed"
DEMO_DAY = "2026-12-09"
ACTOR = "복지관"
APPLICANTS = ROOT / "fixtures" / "demo" / "applicants.csv"


def enabled() -> bool:
    import os
    return os.environ.get("SEORON_DEMO", "1").strip().lower() not in ("0", "false", "no", "off")


def _instance(store, day: str, exclude: set[str] = frozenset()):
    from planner.data import load_day, worker_transit_share
    inputs = store.day_inputs(day)
    inputs["transit_share"] = worker_transit_share()       # 배정·승인 화면 기본값과 같게(같은 계산 기록으로 찾게)
    if exclude:
        inputs["exclude_ids"] = sorted(set(inputs["exclude_ids"]) | set(exclude))
    return load_day(DATA, day, travel=None, **inputs)


def _same_day_ids(day: str) -> set[str]:
    import pandas as pd
    df = pd.read_csv(DATA / "requests.csv", dtype={"request_id": str})
    df = df[df["service_date"] == day]
    return set(df.loc[df["requested_at"].astype(str).str[:10] >= day, "request_id"])


def _confirm_day(store, day: str) -> None:
    from planner.approval import ACCEPT, Decision
    from planner.optimize import optimize
    inst = _instance(store, day, exclude=_same_day_ids(day)).as_instance()
    r = optimize(inst, time_limit_sec=8)
    if not r.assignments:
        return
    store.approve(day, inst, r.assignments, [Decision(a["request_id"], ACCEPT) for a in r.assignments],
                  expected_version=store.schedule_version(day), actor=ACTOR, idempotency_key=f"demo-{day}")


def _record_today_run(store, day: str) -> None:
    """확정 일정을 잠그고 당일 요청까지 넣어 계산해 둔다(배정·승인 화면의 AI 최적화 계산과 같은 기록)."""
    from planner.optimize import optimize
    from verifier import verify
    inst = _instance(store, day).as_instance()
    locked = [{k: c[k] for k in ("request_id", "worker_id", "arrive_min")} for c in store.confirmed(day)]
    r = optimize(inst, time_limit_sec=8, locked=locked)
    rep = verify(inst, r.assignments)
    if rep.violations:
        return
    store.record_run(day, "AI 최적화", inst,
                     config={"time_limit_sec": 8, "lock_confirmed": bool(locked), "seed": 42, "search_threads": 1,
                             "stop_rule": "time_limit", "may_vary_by_machine_speed": True},
                     status=r.status, solve_seconds=r.solve_seconds,
                     metrics={"assigned": len(r.assignments), "unassigned": len(r.unassigned), "violations": 0},
                     assignments=r.assignments, unassigned=r.unassigned)


def _applicants(store) -> None:
    import pandas as pd
    from intake.applicants import parse_csv
    if not APPLICANTS.exists() or store.applicants():
        return
    dongs = sorted(pd.read_csv(DATA / "beneficiaries.csv")["dong"].unique())
    parsed = parse_csv(APPLICANTS.read_bytes(), dongs)
    ok = [r.data for r in parsed.rows if r.data]
    if ok:
        store.import_applicants(ok, actor="자동(구글 시트)", source="구글 시트 '설문지 응답 시트1'")


def ensure(store) -> None:
    """시연일 화면 준비. 실패해도 앱은 그대로 연다(시연 준비는 보조 기능)."""
    if not enabled():
        return
    try:
        if not store.confirmed(DEMO_DAY):
            _confirm_day(store, DEMO_DAY)
            _record_today_run(store, DEMO_DAY)
        _applicants(store)
    except Exception as e:                      # noqa: BLE001
        print("시연 준비 실패:", json.dumps(str(e), ensure_ascii=False))


def reset(store) -> None:
    """시연 초기화: 이 접속의 저장소 파일을 지우고 시연일 아침 화면으로 다시 채운다.

    시연 중 담당자가 한 일(확정·취소·지원자 처리·새 요청)이 모두 사라진다. 기본 자료 파일은 그대로다.
    """
    if not enabled():
        return
    from store import Store
    path = Path(store.path)
    for p in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        p.unlink(missing_ok=True)
    ensure(Store(path))
