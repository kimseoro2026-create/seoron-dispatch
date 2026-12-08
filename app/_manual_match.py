"""돌봄 매칭 화면의 직접 매칭·돌보미 바꾸기 후보(2026-12-08 사용자 요청).

담당자가 돌보미를 직접 고를 때도 규칙(근무시간·휴게·자격·시간창·병원 예약·어르신 겹침·월 한도)을 지켜야 한다.
그래서 고를 수 있는 돌보미는 검증기(verifier)로 미리 시험해 통과한 사람만 보여 준다.
엔진(planner)은 쓰지 않는다. 확정할 때는 저장소 승인(Store.approve)이 그날 전체를 다시 검사한다.
"""
from __future__ import annotations

from verifier import verify

STEP_MIN = 5          # 도착 시각을 5분 간격으로 시험한다


def _bad(instance: dict, assignments: list[dict]) -> int:
    return len(verify(instance, assignments).violations) if assignments else 0


def candidates(instance: dict, plan: list[dict], request_id: str, *, prefer: int | None = None) -> list[dict]:
    """request_id 를 맡을 수 있는 돌보미와 가장 이른 도착 시각.

    plan: 이 요청을 뺀 나머지 일정(확정 + 아직 승인 안 한 매칭안 + 직접 매칭). 그 일정을 그대로 두고 끼워 넣어 본다.
    prefer: 먼저 시험할 도착 시각(돌보미 바꾸기에서 지금 매칭안의 시각).
    반환: [{worker_id, arrive_min}] 도착 시각 순. 맡을 사람이 없으면 빈 목록(지어내지 않는다).
    """
    req = next((r for r in instance["requests"] if r["request_id"] == request_id), None)
    if req is None:
        return []
    need = set(req.get("required_skills") or [])
    others = [a for a in plan if a["request_id"] != request_id]
    by_id = {r["request_id"]: r for r in instance["requests"]}
    same_person = [a for a in others if by_id.get(a["request_id"], {}).get("beneficiary_id") == req["beneficiary_id"]]
    out = []
    for w in instance["workers"]:
        if not need <= set(w.get("skills") or []):
            continue
        wid = w["worker_id"]
        mine = [a for a in others if a["worker_id"] == wid]
        mine += [a for a in same_person if a not in mine]
        base = _bad(instance, mine)           # 다른 요청 때문에 이미 있는 문제는 이 시험에서 탓하지 않는다
        lo, hi = int(req["earliest_start_min"]), int(req["latest_start_min"])
        times = sorted(set(range(lo, hi + 1, STEP_MIN)) | {hi})
        if prefer is not None and lo <= int(prefer) <= hi:
            times = [int(prefer)] + [t for t in times if t != int(prefer)]
        for arrive in times:
            trial = mine + [{"request_id": request_id, "worker_id": wid, "arrive_min": arrive}]
            if _bad(instance, trial) <= base:
                out.append({"worker_id": wid, "arrive_min": arrive})
                break
    return sorted(out, key=lambda c: (c["arrive_min"], c["worker_id"]))


def lock_conflicts(instance: dict, confirmed: list[dict]) -> list[dict]:
    """확정 일정만 검사한 위반(규칙이 바뀌어 예전 확정이 지금 규칙과 안 맞을 때)."""
    locked = [{k: c[k] for k in ("request_id", "worker_id", "arrive_min")} for c in confirmed]
    return [v.as_dict() for v in verify(instance, locked).violations] if locked else []
