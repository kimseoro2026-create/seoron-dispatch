"""취소·재배정 — 하루 중 취소가 닿았을 때 빈 슬롯을 다시 채우는 재생 엔진.

PRD 12장이 요구하는 두 가지를 구조로 지킨다.

  1. 취소·지연은 **이벤트 접수 시점에 공개**한다. 아직 통보되지 않은 취소를 미리 알고
     배정을 피하면 그것은 반칙이다. 통보 시각 이전에는 그 요청을 '아직 살아 있는 요청'으로 본다.
  2. 계획 시점과 실행 시점을 분리한다. 초기 배정은 서비스일 시작에 확정된 정보로 하고,
     이후 취소가 닿을 때마다 그 시점까지 알려진 것만으로 재배정한다.

동작 순서
  1. 초기 배정 — 전체 요청을 기준선 방식(신청순/근거리)으로 배정. 취소는 아직 모른다.
  2. 취소 이벤트를 통보 시각 순으로 정렬.
  3. 한 건씩 처리:
     - 배정돼 있던 요청이면 인력 일정에서 뺀다.
     - **남은 일정을 처음부터 다시 따라가며 확인한다(_retime).**
       일정 하나가 빠지면 앞뒤 경로가 바뀐다(A→B→C 가 A→C 로). A→C 가 B→C 보다 길면
       C 의 출발이 앞당겨져 휴게와 겹칠 수 있다. 원래 도착이 여전히 가능하면 그대로 두고,
       아니면 가장 이른 가능 시각으로 재조정하고, 그래도 안 되면 밀려난 것으로 기록한다.
       조용히 위반을 남기지 않는다.
     - 통보 시각 기준으로 아직 취소되지 않은 미배정 요청 중에서 빈자리 후보를 찾는다.
       후보를 넣은 뒤에도 같은 방식으로 다시 확인하고, 다른 일정이 밀려나면 넣지 않는다.
  4. 결과를 검증기로 다시 확인한다. 위반이 있으면 그 결과는 배정안이 아니다.

정직하게 남기는 한계
  - 취소 통보가 출발 이후에 닿으면 이동 낭비가 생긴다. 계산해 기록만 하고 막지는 못한다.
    낭비 이후 실제 위치(가던 중)는 모델링하지 않고, 출발 전 위치에서 바로 다음으로 간다고 본다.
  - 재배정은 탐욕적이다. 들어갈 수 있는 첫 자리를 찾으면 넣는다. 최적 재배정이 아니다.
  - retime 은 남은 일정의 도착 시각을 바꾼다. 실제 운영에서는 대상자 변경 통보가 필요하다.
    몇 건이 바뀌었는지 기록한다.

refill=False — '취소만 반영하고 채우지는 않는' 모드
  취소를 무시하는 기준선(신청순·근거리)과 재배정 행을 나란히 놓으면 비교가 공정하지 않다.
  취소를 무시하는 쪽은 **취소된 요청도 배정된 것으로 세기** 때문이다. 실제로는 서비스를
  받지 못한 사람이 지표에 들어간다.
  refill=False 는 취소 이벤트를 똑같이 처리하되 빈자리를 채우지 않는다. 그러면
  "취소 반영 후 남은 배정"만 세므로 재배정 행과 같은 저울에 올릴 수 있다.

지연(delay) 이벤트
  대상자가 늦어져 서비스 시작이 뒤로 밀리는 경우다. 취소와 같은 이벤트 줄에 통보 시각 순으로
  섞여 들어간다. 지연은 '시작이 늦어짐'이므로 **서비스 길이와 병원 예약 시각은 그대로** 두고
  시간창(earliest/latest)만 뒤로 민다.
  - 밀린 창에도 맞으면 그 인력의 남은 일정을 _retime 으로 다시 맞춘다. 새 시작 시각을 기록한다.
  - 맞출 수 없으면(병원 예약이 고정인 동행, 근무시간 초과, 휴게 겹침) 0분으로 때우지 않고
    밀려난 것으로 기록하고 사유를 DELAYED_LATE 로 남긴다.
  - 검증은 **지연이 반영된 시간창**으로 한다. 원래 창으로 검증하면 정상적으로 늦춰진 배정이
    '시간창 위반'으로 잘못 잡힌다. 검증기 자체는 손대지 않는다(독립성 유지).
  refill=False 에서도 지연은 반영한다. 지연은 '빈자리 채우기'가 아니라 '일정 변경'이기 때문이다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from planner.baseline import hole_of, _State, _occupancy, _travel_map, _try_assign

# 재배정 결과 분류
REFILLED = "refilled"            # 빈 슬롯을 다른 요청으로 채웠다
LEFT_EMPTY = "left_empty"        # 채우지 못했다(후보 없음·시간 안 맞음)
NOT_ASSIGNED = "not_assigned"    # 처음부터 배정이 없었으므로 비울 슬롯도 없었다

# ── 내부 도구 ──────────────────────────────────────────────────────────────

def _avg(values: list[int]) -> float:
    """빈 리스트면 0.0, 아니면 평균."""
    return round(sum(values) / len(values), 1) if values else 0.0


# 미배정 사유
CANCELLED = "CANCELLED"
DISPLACED = "DISPLACED"          # 다른 취소의 여파로 남은 일정에서 밀려났다
DELAYED_LATE = "DELAYED_LATE"    # 지연으로 미뤄졌는데 늦춘 시각에도 맞출 수 없다
UNASSIGNED = "UNASSIGNED"


@dataclass
class Cancellation:
    """취소 통보 한 건."""
    request_id: str
    notice_min: int              # 통보 시각(서비스일 자정 기준 분)
    service_start_min: int       # 원래 서비스 시작 예정 시각


@dataclass
class Delay:
    """지연 통보 한 건. 대상자가 늦어져 서비스 시작이 뒤로 밀린다."""
    request_id: str
    notice_min: int              # 통보 시각(서비스일 자정 기준 분)
    service_start_min: int       # 원래 서비스 시작 예정 시각
    delay_minutes: int           # 얼마나 늦어지는가


@dataclass
class DelayOutcome:
    request_id: str
    notice_min: int
    delay_minutes: int
    service_start_min: int       # 원래 서비스 시작 예정 시각 (지연 전)
    had_assignment: bool
    worker_id: str | None
    kept: bool                   # 늦춘 시각에도 일정을 지켰는가
    new_start_min: int | None    # 지켰다면 새 시작 시각
    already_departed: bool
    retimed: list[str] = field(default_factory=list)
    displaced: list[str] = field(default_factory=list)
    refilled_by: str | None = None   # 밀려난 경우 빈자리를 채운 요청
    moved_to_worker: str | None = None  # 늦춘 뒤 다른 인력으로 옮겨 지켰으면 그 인력

    def as_dict(self) -> dict:
        return {
            "요청": self.request_id,
            "통보(분)": self.notice_min,
            "지연(분)": self.delay_minutes,
            "배정 있었나": self.had_assignment,
            "인력": self.worker_id or "-",
            "지켰나": self.kept,
            "새 시작(분)": self.new_start_min if self.new_start_min is not None else "-",
            "이미 출발": self.already_departed,
            "시각 변경": ", ".join(self.retimed) or "-",
            "밀려남": ", ".join(self.displaced) or "-",
            "채운 요청": self.refilled_by or "-",
            "이동 인력": self.moved_to_worker or "-",
        }


@dataclass
class CancellationOutcome:
    request_id: str
    notice_min: int
    service_start_min: int
    had_assignment: bool
    worker_id: str | None
    already_departed: bool       # 통보 시점에 인력이 이미 이동을 시작했는가
    wasted_travel_min: int       # 낭비된 이동시간
    outcome: str                 # REFILLED / LEFT_EMPTY / NOT_ASSIGNED
    refilled_by: str | None = None
    retimed: list[str] = field(default_factory=list)     # 이 취소로 도착 시각이 바뀐 요청
    displaced: list[str] = field(default_factory=list)   # 이 취소로 밀려난 요청

    def as_dict(self) -> dict:
        return {
            "요청": self.request_id,
            "통보(분)": self.notice_min,
            "서비스 시작(분)": self.service_start_min,
            "배정 있었나": self.had_assignment,
            "인력": self.worker_id or "-",
            "이미 출발": self.already_departed,
            "낭비 이동(분)": self.wasted_travel_min,
            "결과": {REFILLED: "채움", LEFT_EMPTY: "빈 슬롯", NOT_ASSIGNED: "원래 미배정"}[self.outcome],
            "채운 요청": self.refilled_by or "-",
            "시각 변경": ", ".join(self.retimed) or "-",
            "밀려남": ", ".join(self.displaced) or "-",
        }


@dataclass
class ReplayResult:
    algorithm: str
    service_date: str = ""
    initial_assignments: list[dict] = field(default_factory=list)
    assignments: list[dict] = field(default_factory=list)
    unassigned: list[dict] = field(default_factory=list)
    cancellations: list[CancellationOutcome] = field(default_factory=list)
    delays: list[DelayOutcome] = field(default_factory=list)
    violations: list[dict] = field(default_factory=list)
    refill_strategy: str = ""
    # 지연이 반영된 검증 instance. run_day 가 outer verify 에 쓴다.
    # None 이면 지연 없이 종료된 것이므로 원본 instance 를 쓴다.
    verified_instance: dict | None = None

    @property
    def ok(self) -> bool:
        return not self.violations

    def summary(self) -> dict:
        return {
            "algorithm": self.algorithm,
            "service_date": self.service_date,
            "initial_assigned": len(self.initial_assignments),
            "final_assigned": len(self.assignments),
            "final_unassigned": len(self.unassigned),
            "cancellations": len(self.cancellations),
            "cancelled_with_assignment": sum(1 for c in self.cancellations if c.had_assignment),
            "refilled": sum(1 for c in self.cancellations if c.outcome == REFILLED),
            "left_empty": sum(1 for c in self.cancellations if c.outcome == LEFT_EMPTY),
            "wasted_travel_min": sum(c.wasted_travel_min for c in self.cancellations),
            "retimed": (sum(len(c.retimed) for c in self.cancellations)
                        + sum(len(d.retimed) for d in self.delays)),
            "displaced": (sum(len(c.displaced) for c in self.cancellations)
                          + sum(len(d.displaced) for d in self.delays)),
            "delays": len(self.delays),
            "delay_kept": sum(1 for d in self.delays if d.kept),
            "delay_lost": sum(1 for d in self.delays if d.had_assignment and not d.kept),
            # 다른 인력으로 넘겨 지킨 건수 (Task 1 핵심)
            "delay_moved": sum(1 for d in self.delays if d.moved_to_worker is not None),
            # 지연 폭(분) — '몇 건'이 아니라 '얼마나 늦게 시작했나'.
            # 지켜진 지연만 센다. 시작이 앞당겨진 경우는 0으로 둔다(늦지 않았으므로).
            "delay_late_avg": _avg(self._late_minutes()),
            "delay_late_max": max(self._late_minutes(), default=0),
            "violations": len(self.violations),
        }

    def _late_minutes(self) -> list[int]:
        """지연이 지켜진 요청마다 실제로 몇 분 늦게 시작했는지."""
        out: list[int] = []
        for d in self.delays:
            if not d.had_assignment or not d.kept or d.new_start_min is None:
                continue
            out.append(max(0, int(d.new_start_min) - int(d.service_start_min)))
        return out


# ── 초기 배정 ─────────────────────────────────────────────────────────────

def _initial(instance: dict, algorithm: str) -> list[dict]:
    from planner.baseline import nearest, request_order
    if algorithm == "request_order":
        return request_order(instance).assignments
    if algorithm == "nearest":
        return nearest(instance).assignments
    raise ValueError(f"재생은 기준선 방식만 지원한다: {algorithm}")


# ── 취소 이벤트 ───────────────────────────────────────────────────────────

def collect_cancellations(instance: dict, assignments: list[dict]) -> list[Cancellation]:
    """취소 통보 목록. 배정된 요청은 실제 도착 시각, 미배정 요청은 시간창 시작 기준.

    통보 시각 = 서비스 시작 − 통보 여유. 이 시각이 되어야만 우리가 취소를 안다.
    """
    by_id = {r["request_id"]: r for r in instance["requests"]}
    start_of = {a["request_id"]: int(a["arrive_min"]) for a in assignments}

    out: list[Cancellation] = []
    for rid, req in by_id.items():
        if not req.get("cancelled_same_day"):
            continue
        notice_before = req.get("cancel_notice_min_before")
        if notice_before is None:
            continue
        start = start_of.get(rid, int(req["earliest_start_min"]))
        out.append(Cancellation(request_id=rid,
                                notice_min=start - int(notice_before),
                                service_start_min=start))
    out.sort(key=lambda c: (c.notice_min, c.request_id))
    return out


def collect_delays(instance: dict, assignments: list[dict]) -> list[Delay]:
    """지연 통보 목록. 통보 시각 = 원래 서비스 시작 − 통보 여유."""
    by_id = {r["request_id"]: r for r in instance["requests"]}
    start_of = {a["request_id"]: int(a["arrive_min"]) for a in assignments}

    out: list[Delay] = []
    for rid, req in by_id.items():
        if not req.get("delayed_same_day"):
            continue
        minutes = req.get("delay_minutes")
        notice_before = req.get("delay_notice_min_before")
        if minutes is None or notice_before is None:
            continue
        start = start_of.get(rid, int(req["earliest_start_min"]))
        out.append(Delay(request_id=rid,
                         notice_min=start - int(notice_before),
                         service_start_min=start,
                         delay_minutes=int(minutes)))
    out.sort(key=lambda d: (d.notice_min, d.request_id))
    return out


# ── 지연 반영 ─────────────────────────────────────────────────────────────

def _eff_requests(by_id: dict, shift: dict[str, int]) -> dict:
    """지연이 반영된 요청 사전. 시간창을 뒤로 민 사본을 만든다.

    지연은 '시작이 늦어진다'이므로 서비스 길이와 예약 시각은 그대로 두고
    시간창(earliest/latest)만 민다. 병원 예약이 고정인 동행은 이 때문에
    맞출 수 없게 될 수 있고, 그때는 정직하게 밀려난 것으로 기록한다.
    """
    if not shift:
        return by_id
    out = dict(by_id)
    for rid, minutes in shift.items():
        if not minutes:
            continue
        req = dict(out[rid])
        req["earliest_start_min"] = int(req["earliest_start_min"]) + int(minutes)
        req["latest_start_min"] = int(req["latest_start_min"]) + int(minutes)
        out[rid] = req
    return out


def _shifted_instance(instance: dict, shift: dict[str, int]) -> dict:
    """검증기도 같은 시간창을 보도록 지연을 반영한 instance 사본."""
    if not shift:
        return instance
    reqs = []
    for r in instance["requests"]:
        minutes = int(shift.get(r["request_id"], 0))
        if minutes:
            r = {**r,
                 "earliest_start_min": int(r["earliest_start_min"]) + minutes,
                 "latest_start_min": int(r["latest_start_min"]) + minutes}
        reqs.append(r)
    return {**instance, "requests": reqs}


# ── 일정 재확인 ───────────────────────────────────────────────────────────

def _fits_at(st: _State, req: dict, travel: dict, t: int) -> bool:
    """이 인력 상태에서 요청을 정확히 도착 t 로 수행할 수 있는가.

    검증기와 같은 규칙으로 본다: 출발 = 도착 − 이동, 이동·서비스 구간이 휴게와 겹치지 않음,
    시간창·근무시간·근무상한·예약 도착.
    """
    w = st.worker
    leg = travel.get((st.cursor, req["home_node"]))
    if leg is None:
        return False
    leg = int(round(leg))
    depart = t - leg
    shift_start, shift_end = int(w["shift_start_min"]), int(w["shift_end_min"])
    cap = int(w.get("max_work_minutes") or 0)

    if depart < st.free or depart < shift_start:
        return False
    if not (int(req["earliest_start_min"]) <= t <= int(req["latest_start_min"])):
        return False

    end, span = _occupancy(req, travel, t)
    if end is None or end > shift_end:
        return False
    from planner.breaks import slot as break_slot
    hole = hole_of(st, req, travel, t)
    if int(w.get("break_minutes") or 0) > 0 and break_slot(st.busy + [(depart, end)], w,
                                                       st.holes + ([hole] if hole else [])) is None:
        return False                        # 이 일을 넣으면 휴게창 안에 빈 1시간이 안 남는다
    if cap and st.work_min + leg + span > cap:
        return False

    if req["service_type"] == "hospital_escort":
        to_h = travel.get((req["home_node"], req["hospital_node"]))
        if to_h is None:
            return False
        deadline = int(req["appointment_min"]) - int(req["arrival_buffer_min"])
        if t + int(round(to_h)) > deadline:
            return False
    return True


def _retime(worker: dict, jobs: list[dict], travel: dict, by_id: dict
            ) -> tuple[list[dict], list[str], list[str]]:
    """한 인력의 일정을 처음부터 다시 따라가며 실행 가능하게 맞춘다.

    → (유지된 일정, 도착 시각이 바뀐 요청, 밀려난 요청)
    """
    st = _State(worker=worker, cursor=worker["base_node"], free=int(worker["shift_start_min"]))
    kept: list[dict] = []
    retimed: list[str] = []
    displaced: list[str] = []

    for job in sorted(jobs, key=lambda j: (int(j["arrive_min"]), j["request_id"])):
        req = by_id[job["request_id"]]
        orig = int(job["arrive_min"])

        if _fits_at(st, req, travel, orig):
            t = orig
        else:
            t, _reason = _try_assign(st, req, travel)
            if t is None:
                displaced.append(job["request_id"])
                continue
            if t != orig:
                retimed.append(job["request_id"])

        end, span = _occupancy(req, travel, t)
        leg = travel.get((st.cursor, req["home_node"]))
        leg = int(round(leg)) if leg is not None else 0
        st.commit(req["home_node"], int(t) - leg, end, leg + span, hole=hole_of(st, req, travel, int(t)))
        kept.append({"request_id": job["request_id"], "worker_id": worker["worker_id"],
                     "arrive_min": int(t), "end_min": int(end)})
    return kept, retimed, displaced


def _jobs_of(worker_id: str, assignments: list[dict]) -> list[dict]:
    return sorted((a for a in assignments if a["worker_id"] == worker_id),
                  key=lambda a: (int(a["arrive_min"]), a["request_id"]))


# ── 빈자리 채우기 ─────────────────────────────────────────────────────────

def _attempt_insert(worker: dict, jobs: list[dict], candidate: dict, travel: dict,
                    by_id: dict) -> tuple[list[dict], list[str], list[str]] | None:
    """후보를 일정에 끼워 넣어 본다. 밀려나는 일정이 생기면 None(넣지 않는다).

    → (새 일정, 시각 변경된 요청, 밀려난 요청). 넣을 수 없으면 None.
    """
    trial = [{"request_id": j["request_id"], "worker_id": worker["worker_id"],
              "arrive_min": int(j["arrive_min"])} for j in jobs]

    # 기존 일정 사이의 각 지점에 후보를 넣어 보고, 넣을 수 있는 자리를 찾는다
    for pos in range(len(trial) + 1):
        if pos == 0:
            st = _State(worker=worker, cursor=worker["base_node"],
                        free=int(worker["shift_start_min"]))
        else:
            prev = by_id[trial[pos - 1]["request_id"]]
            end, _span = _occupancy(prev, travel, int(trial[pos - 1]["arrive_min"]))
            if end is None:
                continue
            st = _State(worker=worker, cursor=prev["home_node"], free=int(end))

        t, _reason = _try_assign(st, candidate, travel)
        if t is None:
            continue

        merged = (trial[:pos]
                  + [{"request_id": candidate["request_id"],
                      "worker_id": worker["worker_id"], "arrive_min": int(t)}]
                  + trial[pos:])
        kept, retimed, displaced = _retime(worker, merged, travel, by_id)
        # 후보가 밀려나거나 다른 일정이 밀려나면 이 자리는 쓰지 않는다
        if displaced:
            continue
        if not any(k["request_id"] == candidate["request_id"] for k in kept):
            continue
        return kept, retimed, displaced
    return None


def _candidate_order(candidates: list[dict], strategy: str) -> list[dict]:
    if strategy == "request_order":
        return sorted(candidates, key=lambda r: (r["requested_at"], r["request_id"]))
    if strategy == "nearest":
        return sorted(candidates, key=lambda r: (int(r["latest_start_min"]), r["request_id"]))
    raise ValueError(f"알 수 없는 재배정 전략: {strategy}")


# ── 재생 ─────────────────────────────────────────────────────────────────

def replay(instance: dict, algorithm: str = "request_order",
           refill_strategy: str = "request_order", refill: bool = True) -> ReplayResult:
    """하루를 재생한다. 초기 배정 → 취소 통보 순 처리 → (refill 이면) 재배정.

    refill=False 면 취소만 반영하고 빈자리를 채우지 않는다. 취소를 무시하는 기준선과
    같은 저울로 비교하기 위한 모드다(모듈 독스트링 참조).
    """
    from verifier import verify

    if refill and refill_strategy not in ("request_order", "nearest"):
        raise ValueError(f"알 수 없는 재배정 전략: {refill_strategy}")

    travel = _travel_map(instance["travel"])
    by_id = {r["request_id"]: r for r in instance["requests"]}
    workers = {w["worker_id"]: w for w in instance["workers"]}
    # 인력별 이동수단: 인력 한 명을 다루는 보조 함수에는 그 인력용 조회를 넘긴다(planner.travel_modes).
    from planner.travel_modes import worker_travels
    wt = worker_travels(instance, travel)

    initial = _initial(instance, algorithm)
    result = ReplayResult(algorithm=algorithm,
                          service_date=str(instance.get("service_date", "")),
                          initial_assignments=[dict(a) for a in initial],
                          refill_strategy=refill_strategy)

    assignments = [dict(a) for a in initial]
    for a in assignments:
        end, _span = _occupancy(by_id[a["request_id"]], travel, int(a["arrive_min"]))
        a["end_min"] = int(end) if end is not None else int(a["arrive_min"])

    # 밀려난 요청은 이후 후보에서 제외한다(이미 다른 여파로 빠졌다)
    displaced_ids: set[str] = set()
    cancelled_so_far: set[str] = set()
    late_ids: set[str] = set()
    # 요청별 누적 지연(분). 시간창을 이만큼 뒤로 민다.
    shift: dict[str, int] = {}

    # 처음 배정과 같은 규칙: 같은 어르신의 두 배정이 겹치면 안 되고(BENEFICIARY_OVERLAP),
    # 어르신 월 한도를 넘으면 안 된다(QUOTA_EXCEEDED). 빈자리 채우기·지연 옮기기·다시 맞추기 모두 이 검사를 거친다.
    from planner.quota import key as quota_key
    from planner.work_rules import quota_minutes, request_quota_minutes
    quota_rem = instance.get("quota_remaining")
    quota_full = quota_minutes() if quota_rem is not None else {}

    def _span(req: dict, t: int) -> tuple[int, int]:
        end, _ = _occupancy(req, travel, int(t))
        return int(t), int(end) if end is not None else int(t)

    def clashing(new_jobs: list[dict], wid: str, eff: dict) -> set[str]:
        """new_jobs(인력 wid 의 새 일정) 중 다른 인력이 맡은 같은 어르신 배정과 시간이 겹치는 요청."""
        spans: dict[str, list[tuple[int, int]]] = {}
        for a in assignments:
            if a["worker_id"] != wid:
                req = eff[a["request_id"]]
                spans.setdefault(req["beneficiary_id"], []).append(_span(req, a["arrive_min"]))
        out = set()
        for j in new_jobs:
            req = eff[j["request_id"]]
            s, e = _span(req, j["arrive_min"])
            if any(s2 < e and s < e2 for s2, e2 in spans.get(req["beneficiary_id"], ())):
                out.add(j["request_id"])
        return out

    def quota_ok(cand: dict) -> bool:
        """cand 를 더 배정해도 그 어르신의 이달 남은 한도 안인가. 한도 정보가 없으면 항상 통과."""
        if quota_rem is None or cand["service_type"] not in quota_full:
            return True
        k = quota_key(cand["beneficiary_id"], cand["service_type"])
        used = sum(request_quota_minutes(by_id[a["request_id"]]) for a in assignments
                   if a["request_id"] != cand["request_id"]
                   and quota_key(by_id[a["request_id"]]["beneficiary_id"],
                                 by_id[a["request_id"]]["service_type"]) == k)
        return used + request_quota_minutes(cand) <= int(quota_rem.get(k, quota_full[cand["service_type"]]))

    def retime_safe(wid: str, jobs: list[dict], eff: dict) -> tuple[list[dict], list[str], list[str]]:
        """_retime 후 같은 어르신 겹침이 생긴 일정은 밀려난 것으로 뺀다(빼고 다시 맞춤을 반복)."""
        jobs = list(jobs)
        dropped: list[str] = []
        while True:
            kept, retimed, displaced = _retime(workers[wid], jobs, wt[wid], eff)
            bad = clashing(kept, wid, eff)
            if not bad:
                return kept, retimed, displaced + dropped
            dropped += sorted(bad)
            jobs = [j for j in jobs if j["request_id"] not in bad]

    def refill_slot(worker_id: str, exclude: set[str]) -> str | None:
        """미배정 후보를 빈자리에 채운다. 해방된 인력을 먼저, 안 되면 다른 인력을 시도한다.
        채웠으면 그 요청 ID를 반환한다."""
        assigned_ids = {a["request_id"] for a in assignments}
        eff = _eff_requests(by_id, shift)
        candidates = [
            req for rid, req in eff.items()
            if rid not in assigned_ids
            and rid not in cancelled_so_far
            and rid not in displaced_ids
            and rid not in late_ids
            and rid not in exclude
        ]
        # 해방된 인력 먼저, 나머지는 ID 오름차순으로 시도 (결정론적)
        other_wids = sorted(wid for wid in workers if wid != worker_id)
        attempt_order = [worker_id] + other_wids

        for cand in _candidate_order(candidates, refill_strategy):
            if not quota_ok(cand):
                continue
            need = set(cand.get("required_skills") or [])
            for wid in attempt_order:
                if not need.issubset(set(workers[wid].get("skills") or [])):
                    continue
                trial = _attempt_insert(workers[wid],
                                        _jobs_of(wid, assignments),
                                        cand, wt[wid], eff)
                if trial is None or clashing(trial[0], wid, eff):
                    continue
                kept_jobs, _more, _none = trial
                assignments[:] = ([x for x in assignments
                                   if x["worker_id"] != wid] + kept_jobs)
                return cand["request_id"]
        return None

    # 취소와 지연을 통보 시각 순으로 한 줄로 세운다. 같은 시각이면 취소를 먼저 본다.
    events: list[tuple[int, int, str, object]] = (
        [(c.notice_min, 0, c.request_id, c) for c in collect_cancellations(instance, assignments)]
        + [(d.notice_min, 1, d.request_id, d) for d in collect_delays(instance, assignments)]
    )
    events.sort(key=lambda e: (e[0], e[1], e[2]))

    for _notice, kind, _rid, ev in events:
        if kind == 1:
            # ── 지연: 시간창을 밀고, 그 인력의 남은 일정을 다시 맞춘다 ──
            d = ev
            idx = next((i for i, a in enumerate(assignments)
                        if a["request_id"] == d.request_id), None)
            had = idx is not None
            worker_id = assignments[idx]["worker_id"] if had else None
            already_departed = False
            r_retimed: list[str] = []
            r_displaced: list[str] = []
            kept_ok = False
            new_start: int | None = None

            shift[d.request_id] = int(shift.get(d.request_id, 0)) + int(d.delay_minutes)

            if had:
                a = assignments[idx]
                jobs = _jobs_of(worker_id, assignments)
                pos = next(i for i, j in enumerate(jobs) if j["request_id"] == d.request_id)
                prev_node = (workers[worker_id]["base_node"] if pos == 0
                             else by_id[jobs[pos - 1]["request_id"]]["home_node"])
                leg = wt[worker_id].get((prev_node, by_id[d.request_id]["home_node"]))
                depart = (int(a["arrive_min"]) - int(round(leg))
                          if leg is not None else int(a["arrive_min"]))
                already_departed = d.notice_min >= depart

                eff = _eff_requests(by_id, shift)
                kept_jobs, r_retimed, r_displaced = retime_safe(worker_id, jobs, eff)
                assignments[:] = ([x for x in assignments
                                   if x["worker_id"] != worker_id] + kept_jobs)
                displaced_ids.update(r_displaced)
                mine = next((k for k in kept_jobs if k["request_id"] == d.request_id), None)
                kept_ok = mine is not None
                new_start = int(mine["arrive_min"]) if mine else None
                if not kept_ok:
                    late_ids.add(d.request_id)

            # 원래 인력에서 지연 후 일정을 맞추지 못하면 다른 인력에게 넘길 수 있는지 시도한다
            moved_wid: str | None = None
            if had and not kept_ok and refill:
                eff_move = _eff_requests(by_id, shift)
                need = set(by_id[d.request_id].get("required_skills") or [])
                for alt_wid in sorted(w for w in workers if w != worker_id):
                    if not need.issubset(set(workers[alt_wid].get("skills") or [])):
                        continue
                    trial = _attempt_insert(workers[alt_wid],
                                            _jobs_of(alt_wid, assignments),
                                            eff_move[d.request_id], wt[alt_wid], eff_move)
                    if trial is None or clashing(trial[0], alt_wid, eff_move):
                        continue
                    kept_alt, _r2, _d2 = trial
                    assignments[:] = ([x for x in assignments if x["worker_id"] != alt_wid]
                                       + kept_alt)
                    moved_mine = next(k for k in kept_alt if k["request_id"] == d.request_id)
                    new_start = int(moved_mine["arrive_min"])
                    kept_ok = True
                    late_ids.discard(d.request_id)
                    moved_wid = alt_wid
                    break

            dout = DelayOutcome(
                request_id=d.request_id, notice_min=d.notice_min,
                delay_minutes=d.delay_minutes, service_start_min=int(d.service_start_min),
                had_assignment=had,
                worker_id=worker_id, kept=kept_ok, new_start_min=new_start,
                already_departed=already_departed,
                retimed=r_retimed, displaced=r_displaced,
                moved_to_worker=moved_wid,
            )
            if had and worker_id and refill and not kept_ok:
                dout.refilled_by = refill_slot(worker_id, {d.request_id})
            result.delays.append(dout)
            continue

        # ── 취소 ──
        ev_c = ev
        cancelled_so_far.add(ev_c.request_id)

        idx = next((i for i, a in enumerate(assignments)
                    if a["request_id"] == ev_c.request_id), None)
        had = idx is not None
        worker_id = assignments[idx]["worker_id"] if had else None

        already_departed = False
        wasted = 0
        retimed: list[str] = []
        displaced: list[str] = []

        if had:
            a = assignments[idx]
            req = by_id[ev_c.request_id]
            jobs = _jobs_of(worker_id, assignments)
            pos = next(i for i, j in enumerate(jobs) if j["request_id"] == ev_c.request_id)
            prev_node = (workers[worker_id]["base_node"] if pos == 0
                         else by_id[jobs[pos - 1]["request_id"]]["home_node"])
            leg = wt[worker_id].get((prev_node, req["home_node"]))
            depart = (int(a["arrive_min"]) - int(round(leg))
                      if leg is not None else int(a["arrive_min"]))
            already_departed = ev_c.notice_min >= depart
            if already_departed:
                wasted = int(round(leg)) if leg is not None else 0

            assignments = [x for x in assignments if x["request_id"] != ev_c.request_id]

            # 남은 일정을 다시 확인한다 — 앞뒤 경로가 바뀌었을 수 있다
            eff = _eff_requests(by_id, shift)
            kept, retimed, displaced = retime_safe(worker_id, _jobs_of(worker_id, assignments), eff)
            assignments = [x for x in assignments if x["worker_id"] != worker_id] + kept
            displaced_ids.update(displaced)

        outcome = CancellationOutcome(
            request_id=ev_c.request_id, notice_min=ev_c.notice_min,
            service_start_min=ev_c.service_start_min,
            had_assignment=had, worker_id=worker_id,
            already_departed=already_departed, wasted_travel_min=wasted,
            outcome=NOT_ASSIGNED if not had else LEFT_EMPTY,
            retimed=retimed, displaced=displaced,
        )

        if had and worker_id and refill:
            filled = refill_slot(worker_id, set())
            if filled:
                outcome.outcome = REFILLED
                outcome.refilled_by = filled

        result.cancellations.append(outcome)

    # 지연이 반영된 시간창으로 검증한다. 지연을 반영하지 않은 원래 창으로 보면
    # 정상적으로 늦춰진 배정이 '시간창 위반'으로 잘못 잡힌다.
    assigned_ids = {a["request_id"] for a in assignments}
    result.assignments = sorted(
        ({"request_id": a["request_id"], "worker_id": a["worker_id"],
          "arrive_min": int(a["arrive_min"])} for a in assignments),
        key=lambda a: a["request_id"],
    )
    result.unassigned = [
        {"request_id": rid,
         "reason": (CANCELLED if rid in cancelled_so_far
                    else DELAYED_LATE if rid in late_ids
                    else DISPLACED if rid in displaced_ids
                    else UNASSIGNED),
         "certainty": "verified"}
        for rid in by_id if rid not in assigned_ids
    ]

    shifted = _shifted_instance(instance, shift)
    rep = verify(shifted, result.assignments)
    result.violations = [v.as_dict() for v in rep.violations]
    # run_day 가 바깥에서 다시 verify 할 때도 같은 시간창을 보도록 남긴다.
    result.verified_instance = shifted
    return result
