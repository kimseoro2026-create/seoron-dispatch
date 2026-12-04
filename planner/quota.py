"""어르신 월 지원 한도를 배정 입력에 적용한다(2026-12-05, 사용자 확정: 남은 시간보다 큰 요청은 배정하지 않고 사유 표시).

instance["quota_remaining"] = {"대상자|서비스": 남은 분} (load_day 가 채움). 키가 없으면 한도 전체.
세 방식(신청순·근거리·AI)이 같은 규칙으로 먼저 거른다:
  대상자·서비스마다 우선순위 높은 순 → 신청 시각 순으로, 합계가 남은 시간을 넘지 않는 요청만 계산에 넣는다.
  나머지는 QUOTA_EXCEEDED(월 지원 시간 부족)로 미배정. 합계가 남은 시간 안이면 어떤 배정도 한도를 넘지 않는다.
요청 하나가 남은 시간보다 크면 확인됨(verified), 다른 요청과 합쳐 넘으면 진단(diagnostic)이다.
"""
from __future__ import annotations

QUOTA_EXCEEDED = "QUOTA_EXCEEDED"
SERVICE_KO = {"household_support": "가사지원", "hospital_escort": "병원동행"}


def key(beneficiary_id: str, service_type: str) -> str:
    return f"{beneficiary_id}|{service_type}"


def _hours(m: int) -> str:
    return f"{m // 60}시간" + (f" {m % 60}분" if m % 60 else "")


def split_by_quota(instance: dict, keep_ids: set[str] | None = None) -> tuple[dict, list[dict]]:
    """→ (한도 안 요청만 남긴 instance, 한도 때문에 뺀 요청의 미배정 항목). 한도 정보가 없으면 그대로.

    keep_ids: 이미 확정된 요청 — 빼지 않고 한도에서 먼저 센다."""
    keep_ids = keep_ids or set()
    remaining = instance.get("quota_remaining")
    if remaining is None:
        return instance, []
    from planner.work_rules import quota_minutes, request_quota_minutes
    full = quota_minutes()
    groups: dict[str, list[dict]] = {}
    for r in instance["requests"]:
        if r["service_type"] in full:
            groups.setdefault(key(r["beneficiary_id"], r["service_type"]), []).append(r)
    blocked: list[dict] = []
    out_ids: set[str] = set()
    for k, reqs in groups.items():
        svc = k.split("|", 1)[1]
        rem = int(remaining.get(k, full[svc]))
        used = 0
        for r in sorted(reqs, key=lambda q: (q["request_id"] not in keep_ids, -int(q.get("priority", 1)),
                                             str(q.get("requested_at", "")), q["request_id"])):
            m = request_quota_minutes(r)
            if used + m <= rem or r["request_id"] in keep_ids:
                used += m
                continue
            out_ids.add(r["request_id"])
            alone = m > rem
            blocked.append({
                "request_id": r["request_id"], "reason": QUOTA_EXCEEDED,
                "certainty": "verified" if alone else "diagnostic",
                "cause": "QUOTA",
                "detail": (f"이달 남은 {SERVICE_KO.get(svc, svc)} 시간 {_hours(rem)}"
                           + (f"보다 요청({_hours(m)})이 깁니다" if alone else
                              f" 중 {_hours(used)}을 먼저 온 요청에 썼고, 이 요청({_hours(m)})까지는 넘습니다")),
            })
    if not out_ids:
        return instance, []
    kept = dict(instance)
    kept["requests"] = [r for r in instance["requests"] if r["request_id"] not in out_ids]
    return kept, blocked


def used_in_assignments(instance: dict, assignments: list[dict]) -> dict[str, int]:
    """배정에 쓰인 한도 시간 {"대상자|서비스": 분}."""
    from planner.work_rules import request_quota_minutes
    by_id = {r["request_id"]: r for r in instance["requests"]}
    out: dict[str, int] = {}
    for a in assignments:
        r = by_id.get(a["request_id"])
        if r is not None:
            k = key(r["beneficiary_id"], r["service_type"])
            out[k] = out.get(k, 0) + request_quota_minutes(r)
    return out


def with_quota(as_item):
    """배정 함수 감싸기: 한도를 넘는 요청을 먼저 빼고 계산한 뒤, 뺀 요청을 미배정으로 붙인다.

    as_item: 미배정 dict → 그 함수 결과의 미배정 항목 형식. 확정 일정(locked)은 한도 계산에서 먼저 센다."""
    from functools import wraps

    def deco(fn):
        @wraps(fn)
        def wrapper(instance, *args, **kwargs):
            locked = kwargs.get("locked")
            if locked is None and len(args) >= 1 and isinstance(args[0], list):
                locked = args[0]
            inst2, blocked = split_by_quota(instance, keep_ids={a["request_id"] for a in (locked or [])})
            res = fn(inst2, *args, **kwargs)
            if blocked:
                res.unassigned = list(res.unassigned) + [as_item(b) for b in blocked]
            return res
        return wrapper
    return deco
