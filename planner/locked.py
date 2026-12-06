"""확정 일정 잠금 — 확정된 배정(인력·도착 시각)은 그대로 두고 나머지 요청만 배정한다(PRD FR-20, 6.3-8).

기준선(신청순·근거리)은 '하루를 처음부터 차례로 채우는' 방식이라, 하루 중간에 확정 일정이 박혀 있으면 그대로 쓸 수 없다.
여기서는 같은 순서·같은 선택 규칙을 쓰되, 각 인력 일정에 '끼워 넣기'로 넣는다. 확정 일정은 시각을 바꾸지 않고,
끼워 넣은 뒤에도 모든 확정 일정이 원래 시각에 가능해야 한다.
  - 신청순: 접수 시각 순서, 가장 빨리 도착할 수 있는 인력(동률은 인력 ID).
  - 근거리: 우선순위·마감 순서, 추가 이동이 가장 적은 인력(동률은 도착·ID).
2026-12-02: 확정이 없을 때도 같은 끼워 넣기를 쓴다(baseline.request_order/nearest 가 insert_plan 을 부른다).
예전 '맨 뒤에만 붙이기'는 실제 담당자보다 불리한 대조군이었다(오전이 비어도 오후 일 뒤에만 붙임).
"""
from __future__ import annotations

from planner.baseline import (BENEFICIARY_BUSY, BaselineResult, NO_SKILL_MATCH, ROUTE_UNKNOWN, TIME_WINDOW_CONFLICT,
                              Unassigned, _State, _occupancy, hole_of, _travel_map, _try_assign, person_clash, person_spans)
from planner.reschedule import _fits_at


def _sequence(worker: dict, jobs: list[dict], by_id: dict, travel: dict, locked_ids: set[str]) -> list[dict] | None:
    """주어진 순서대로 일정을 다시 따라간다. 확정 일정은 원래 시각에 가능해야 하고, 나머지는 가장 이른 가능 시각.

    → [{request_id, worker_id, arrive_min}] 또는 불가능하면 None.
    """
    st = _State(worker=worker, cursor=worker["base_node"], free=int(worker["shift_start_min"]))
    out = []
    for j in jobs:
        req = by_id[j["request_id"]]
        if j["request_id"] in locked_ids:
            t = int(j["arrive_min"])
            if not _fits_at(st, req, travel, t):
                return None
        else:
            orig = j.get("arrive_min")
            if orig is not None and _fits_at(st, req, travel, int(orig)):
                t = int(orig)
            else:
                t, _ = _try_assign(st, req, travel)
                if t is None:
                    return None
        end, span = _occupancy(req, travel, t)
        leg = travel.get((st.cursor, req["home_node"]))
        leg = int(round(leg)) if leg is not None else 0
        st.commit(req["home_node"], int(t) - leg, end, leg + span, hole=hole_of(st, req, travel, int(t)))
        out.append({"request_id": j["request_id"], "worker_id": worker["worker_id"], "arrive_min": int(t)})
    return out


def _travel_sum(worker: dict, jobs: list[dict], by_id: dict, travel: dict) -> float:
    prev, total = worker["base_node"], 0.0
    for j in jobs:
        node = by_id[j["request_id"]]["home_node"]
        total += float(travel[(prev, node)])     # _sequence 가 구간 존재를 확인했다. 없으면 0분 대신 오류
        prev = node
    return total


def plan_with_locks(instance: dict, locked: list[dict], strategy: str) -> BaselineResult:
    from planner.baseline import _quota_item
    from planner.quota import with_quota
    return with_quota(_quota_item)(_plan_with_locks)(instance, locked, strategy)


def _plan_with_locks(instance: dict, locked: list[dict], strategy: str) -> BaselineResult:
    """strategy: 'request_order' 또는 'nearest'. 확정이 없으면 기준선 함수(끼워 넣기)와 같다."""
    return insert_plan(instance, locked, strategy)


def _unassigned_reason(req: dict, instance: dict, travel: dict) -> Unassigned:
    """끼워 넣을 자리가 없을 때 사유. 빈 일정에서도 안 되면 시간창 충돌, 빈 일정에서는 되면 가용시간 부족(추정)."""
    from planner.baseline import NO_CAPACITY, _states
    need = set(req.get("required_skills") or [])
    fresh = [s for s in _states(instance, travel) if need.issubset(set(s.worker.get("skills") or []))]
    if not fresh:
        return Unassigned(req["request_id"], NO_SKILL_MATCH, "verified", f"필요 자격 {sorted(need)} 보유 인력 없음")
    reasons = {_try_assign(s, req, travel)[1] for s in fresh}
    if reasons == {ROUTE_UNKNOWN}:
        return Unassigned(req["request_id"], ROUTE_UNKNOWN, "verified",
                          f"{req['home_node']} 로 가는 이동시간이 모든 후보에게 없음")
    if "" not in reasons and reasons <= {TIME_WINDOW_CONFLICT, ROUTE_UNKNOWN}:
        return Unassigned(req["request_id"], TIME_WINDOW_CONFLICT, "diagnostic",
                          "자격 있는 모든 후보가 빈 일정에서도 시간창·예약 도착을 지킬 수 없음")
    return Unassigned(req["request_id"], NO_CAPACITY, "diagnostic",
                      "자격은 있으나 이미 맡은 일정 사이에 넣을 자리가 없음(근무·휴게·상한)")


def insert_plan(instance: dict, locked: list[dict], strategy: str) -> BaselineResult:
    """기준선 공통: 정해진 순서로 한 건씩, 각 인력 일정의 빈 시간에 끼워 넣는다(되돌리지 않음).
    확정 일정(locked)은 시각을 바꾸지 않는다. 먼저 준 일은 같은 인력·같은 순서를 지키고, 가능하면 시각도 그대로 둔다."""
    travel = _travel_map(instance["travel"])
    by_id = {r["request_id"]: r for r in instance["requests"]}
    workers = {w["worker_id"]: w for w in instance["workers"]}
    from planner.travel_modes import worker_travels
    wt = worker_travels(instance, travel)      # 인력별 이동수단(인력 이동만 수단 표)
    locked = [{"request_id": a["request_id"], "worker_id": a["worker_id"], "arrive_min": int(a["arrive_min"])}
              for a in locked if a["request_id"] in by_id]
    locked_ids = {a["request_id"] for a in locked}
    sched: dict[str, list[dict]] = {wid: sorted((a for a in locked if a["worker_id"] == wid),
                                                key=lambda a: a["arrive_min"]) for wid in workers}

    if strategy == "request_order":
        order = sorted(instance["requests"], key=lambda r: (r["requested_at"], r["request_id"]))
    elif strategy == "nearest":
        order = sorted(instance["requests"],
                       key=lambda r: (-int(r["priority"]), int(r["latest_start_min"]), r["request_id"]))
    else:
        raise ValueError(f"알 수 없는 방식: {strategy}")

    result = BaselineResult(algorithm=strategy + ("+locked" if locked else ""))
    for req in order:
        rid = req["request_id"]
        if rid in locked_ids:
            continue
        need = set(req.get("required_skills") or [])
        best = None   # (key, wid, new_jobs, arrive)
        skilled = False
        busy = False   # 인력 일정에는 들어가지만 같은 어르신의 다른 배정과 겹쳐 뺀 자리가 있었는가
        for wid in sorted(workers):
            w = workers[wid]
            if not need.issubset(set(w.get("skills") or [])):
                continue
            skilled = True
            jobs = sched[wid]
            before = _travel_sum(w, jobs, by_id, wt[wid])
            # 다른 인력에게 이미 잡힌 어르신별 구간. 이 인력의 일은 끼워 넣으며 시각이 바뀔 수 있어 seq 로 다시 본다.
            others = person_spans((a for v, js in sched.items() if v != wid for a in js), by_id, travel)
            for pos in range(len(jobs) + 1):
                trial = jobs[:pos] + [{"request_id": rid, "arrive_min": None}] + jobs[pos:]
                seq = _sequence(w, trial, by_id, wt[wid], locked_ids)
                if seq is None:
                    continue
                if any(person_clash(by_id[a["request_id"]], a["arrive_min"], travel, others) for a in seq):
                    busy = True
                    continue
                arrive = next(a["arrive_min"] for a in seq if a["request_id"] == rid)
                if strategy == "request_order":
                    key = (arrive, wid)
                else:
                    key = (round(_travel_sum(w, seq, by_id, wt[wid]) - before, 3), arrive, wid)
                if best is None or key < best[0]:
                    best = (key, wid, seq, arrive)
                break     # 이 인력에서는 가장 앞쪽 가능한 자리 하나만 본다(기준선의 '가장 이른 자리')
        if best is None:
            result.unassigned.append(
                Unassigned(rid, BENEFICIARY_BUSY, "diagnostic", "같은 어르신의 다른 배정과 시간이 겹침")
                if busy else _unassigned_reason(req, instance, travel))
            continue
        _, wid, seq, _arrive = best
        sched[wid] = seq
    result.assignments = sorted((a for jobs in sched.values() for a in jobs), key=lambda a: a["request_id"])
    from planner.baseline import explain
    return explain(result, instance, travel)
