"""못 맡은 요청의 이유를 '빈 일정 시험'으로 가린다(2026-12-03).

엔진(특히 AI)은 왜 버렸는지 증명하지 못한다(PRD 6.5 SOLVER_UNRESOLVED). 그런데 상당수는
'하루 일정이 텅 빈 자격 인력이 혼자 맡아도 안 되는' 요청이다. 이것은 누구의 선택 문제가 아니라
근무시간·휴게·시간창 규칙 때문에 처음부터 불가능하다는 것이 계산으로 확인된다(verified).

  - 빈 일정 자격 인력 중 누구라도 맡을 수 있다 → 다른 일정과 시간이 겹쳐 자리가 없었다(NO_CAPACITY, 추정)
  - 아무도 못 맡는다 → 규칙을 하나씩 풀어 보며 어떤 규칙에 막혔는지 찾는다(확인됨)
      휴게를 빼면 된다 → 점심 휴게와 겹침
      근무 끝을 늘리면 된다 → 근무 끝을 넘김
      근무 시작을 당기면 된다 → 근무 시작 전 출발 필요
      그래도 안 된다 → 시간창·병원 예약 시각에 맞출 수 없음
규칙을 실제로 바꾸자는 뜻이 아니다. 어느 규칙에 걸렸는지 담당자에게 보여주기 위한 진단이다.
"""
from __future__ import annotations

from dataclasses import dataclass

# 사유 코드(PRD 6.5)
NO_SKILL_MATCH = "NO_SKILL_MATCH"
ROUTE_UNKNOWN = "ROUTE_UNKNOWN"
TIME_WINDOW_CONFLICT = "TIME_WINDOW_CONFLICT"
NO_CAPACITY = "NO_CAPACITY"

# 세부 원인(화면 설명용)
CAUSE_CAPACITY = "CAPACITY"
CAUSE_BREAK = "BREAK"
CAUSE_AFTER_SHIFT = "AFTER_SHIFT"
CAUSE_BEFORE_SHIFT = "BEFORE_SHIFT"
CAUSE_WINDOW = "WINDOW"
CAUSE_NO_SKILL = "NO_SKILL"
CAUSE_ROUTE = "ROUTE"


@dataclass(frozen=True)
class Diagnosis:
    reason: str       # PRD 6.5 코드
    certainty: str    # verified / diagnostic
    cause: str        # 세부 원인
    detail: str       # 담당자용 쉬운 설명


def _hm(m: int) -> str:
    return f"{int(m) // 60:02d}:{int(m) % 60:02d}"


def alone_check(req: dict, workers: list[dict], travel: dict, worker_travel: dict | None = None) -> Diagnosis:
    """req 를 '빈 일정의 자격 인력' 각각에게 혼자 맡겨 본다. travel: 공용 표, worker_travel: 인력별 이동 표."""
    from planner.baseline import _State, _try_assign
    from planner.breaks import label as break_label

    need = set(req.get("required_skills") or [])
    skilled = [w for w in workers if need.issubset(set(w.get("skills") or []))]
    if not skilled:
        return Diagnosis(NO_SKILL_MATCH, "verified", CAUSE_NO_SKILL, f"필요 자격({', '.join(sorted(need))})을 가진 인력이 없음")

    def fits(w: dict):
        legs = (worker_travel or {}).get(w["worker_id"])
        st = _State(worker=w, cursor=w["base_node"], free=int(w["shift_start_min"]),
                    legs=legs if legs is not travel else None)
        return _try_assign(st, req, travel)

    tried = [fits(w) for w in skilled]
    if any(t is not None for t, _ in tried):
        return Diagnosis(NO_CAPACITY, "diagnostic", CAUSE_CAPACITY,
                         "맡을 수 있는 인력이 모두 다른 일정과 시간이 겹침 (인력이 더 있으면 가능)")
    if all(r == ROUTE_UNKNOWN for _, r in tried):
        return Diagnosis(ROUTE_UNKNOWN, "verified", CAUSE_ROUTE, "이동시간을 확인할 수 없음 (0분으로 대신하지 않음)")

    w0 = skilled[0]
    no_break = lambda w: dict(w, break_minutes=0)  # noqa: E731
    if any(fits(no_break(w))[0] is not None for w in skilled):
        return Diagnosis(TIME_WINDOW_CONFLICT, "verified", CAUSE_BREAK,
                         f"점심 휴게({break_label(w0)})와 겹쳐 누구도 맡을 수 없음")
    late = lambda w: dict(no_break(w), shift_end_min=24 * 60, max_work_minutes=0)  # noqa: E731
    if any(fits(late(w))[0] is not None for w in skilled):
        return Diagnosis(TIME_WINDOW_CONFLICT, "verified", CAUSE_AFTER_SHIFT,
                         f"끝나는 시각이 근무 끝({_hm(w0['shift_end_min'])})을 넘겨 누구도 맡을 수 없음")
    early = lambda w: dict(late(w), shift_start_min=0)  # noqa: E731
    if any(fits(early(w))[0] is not None for w in skilled):
        return Diagnosis(TIME_WINDOW_CONFLICT, "verified", CAUSE_BEFORE_SHIFT,
                         f"근무 시작({_hm(w0['shift_start_min'])}) 전에 출발해야 해서 누구도 맡을 수 없음")
    return Diagnosis(TIME_WINDOW_CONFLICT, "verified", CAUSE_WINDOW,
                     "희망 시간·병원 예약 시각에 맞춰 갈 수 있는 인력이 없음")
