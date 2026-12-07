"""하드 제약 검증기 — 엔진과 독립.

중요: 이 패키지는 `planner`(배정 엔진)를 import하지 않는다.
엔진이 스스로 만든 가정을 그대로 답습하면 검증이 아니라 자기 확인이 되기 때문이다.
입력은 순수 dict(또는 dataclass)이고, 여기서 다시 계산한 값만 신뢰한다.

검사 범위는 PRD 6.3 하드 제약이다.
  C1 요청당 최대 1명 배정
  C2 인력 일정 겹침 없음(이동 포함)
  C3 필요 자격 충족
  C4 시간창·예약 도착(도착 여유 포함)
  C5 근무시간 안
  C6 휴게 보장 — 휴게창(break_start_min ~ break_latest_min, 없으면 고정) 안에 이동·서비스가 없는 연속
     break_minutes 분이 있어야 한다(2026-12-03부터 창 안 어디든 1번). 엔진이 고른 시각을 믿지 않고 여기서 다시 찾는다.
     실험용 옵션: 인력에 break_in_hospital_wait=True 이면 병원 체류(병원 도착 ~ +hospital_stay_min) 안의 휴게도 인정.
  C7 초과근무 기본 금지
  C8 같은 어르신의 방문 시간 겹침 없음(2026-12-02 추가). 병원동행은 픽업~귀가, 가사지원은 서비스 시간 동안
     어르신이 그 일에 묶인다. 한 사람이 같은 시간에 두 곳에 있을 수 없고, 같은 집에 두 인력이 동시에 가는 배정도
     실행할 수 없다.
  C9 어르신 월 지원 한도(2026-12-05 추가). instance 에 quota_remaining({"대상자|서비스": 남은 분})과
     quota_minutes({서비스: 월 한도 분})가 있으면, 배정된 요청의 서비스 시간 합이 남은 시간 이하여야 한다.
  C10 휴게 규정(2026-12-05 추가). instance 에 work_rules({break_after_minutes, break_minutes})가 있으면,
     근무가 break_after_minutes 이상인 인력은 휴게가 break_minutes 이상이어야 한다.
     long_break_after_minutes·long_break_minutes 가 있으면 그 이상 근무는 long_break_minutes 이상(2026-12-08).

원칙: 확실하지 않은 것을 0분이나 빈 값으로 대체하지 않는다.
이동시간이 없으면 ROUTE_UNKNOWN 위반으로 기록하고 계산을 멈춘다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

# ── 위반 코드 ─────────────────────────────────────────────────────────────
ONE_WORKER_PER_REQUEST = "ONE_WORKER_PER_REQUEST"
UNKNOWN_REQUEST = "UNKNOWN_REQUEST"
UNKNOWN_WORKER = "UNKNOWN_WORKER"
NO_SKILL_MATCH = "NO_SKILL_MATCH"
TIME_WINDOW_CONFLICT = "TIME_WINDOW_CONFLICT"
APPOINTMENT_ARRIVAL = "APPOINTMENT_ARRIVAL"
ROUTE_UNKNOWN = "ROUTE_UNKNOWN"
SHIFT_VIOLATION = "SHIFT_VIOLATION"
BREAK_VIOLATION = "BREAK_VIOLATION"
OVERLAP = "OVERLAP"
OVERTIME = "OVERTIME"
MISSING_REQUIRED = "MISSING_REQUIRED"
DATA_INCONSISTENT = "DATA_INCONSISTENT"
BENEFICIARY_OVERLAP = "BENEFICIARY_OVERLAP"
QUOTA_EXCEEDED = "QUOTA_EXCEEDED"
BREAK_RULE = "BREAK_RULE"

# PRD 6.3 의 항목 번호와 검사 코드를 잇는다. 보고서에 그대로 쓴다.
CONSTRAINT_OF = {
    ONE_WORKER_PER_REQUEST: "6.3-1",
    UNKNOWN_REQUEST: "6.3-1",
    UNKNOWN_WORKER: "6.3-1",
    OVERLAP: "6.3-2",
    NO_SKILL_MATCH: "6.3-3",
    TIME_WINDOW_CONFLICT: "6.3-4",
    APPOINTMENT_ARRIVAL: "6.3-4",
    ROUTE_UNKNOWN: "6.3-4",
    SHIFT_VIOLATION: "6.3-5",
    OVERTIME: "6.3-5",
    BREAK_VIOLATION: "6.3-2",
    MISSING_REQUIRED: "6.3-7",
    DATA_INCONSISTENT: "6.3-7",
    BENEFICIARY_OVERLAP: "6.3-2",
    QUOTA_EXCEEDED: "6.3-9",
    BREAK_RULE: "6.3-2",
}


@dataclass(frozen=True)
class Violation:
    code: str
    request_id: str | None
    worker_id: str | None
    detail: str

    @property
    def constraint(self) -> str:
        return CONSTRAINT_OF.get(self.code, "?")

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "constraint": self.constraint,
            "request_id": self.request_id,
            "worker_id": self.worker_id,
            "detail": self.detail,
        }


@dataclass
class TimelineEntry:
    """한 요청을 인력이 수행하는 구간. 모두 서비스일 자정 기준 분."""
    request_id: str
    worker_id: str
    depart_min: int
    arrive_min: int
    end_min: int
    travel_min: int
    hospital_arrive_min: int | None
    service_type: str


@dataclass
class Report:
    violations: list[Violation] = field(default_factory=list)
    timelines: list[TimelineEntry] = field(default_factory=list)
    unassigned: list[str] = field(default_factory=list)
    work_minutes: dict[str, int] = field(default_factory=dict)
    breaks: dict[str, int] = field(default_factory=dict)   # 인력별로 찾은 가장 이른 휴게 시작(분)

    @property
    def ok(self) -> bool:
        return not self.violations

    def codes(self) -> set[str]:
        return {v.code for v in self.violations}

    def summary(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "violation_count": len(self.violations),
            "violations": [v.as_dict() for v in self.violations],
            "unassigned": sorted(self.unassigned),
            "work_minutes": dict(sorted(self.work_minutes.items())),
        }


class _Travel:
    """방향별 이동시간. 없는 구간은 None을 돌려주고 0으로 대체하지 않는다.

    행 목록(list)과 {(from, to): 분} 딕셔너리를 모두 받는다.
    """

    def __init__(self, rows):
        self._m: dict[tuple[str, str], float] = {}
        if isinstance(rows, dict):
            self._m = {(a, b): float(m) for (a, b), m in rows.items()}
        else:
            for r in rows:
                self._m[(r["from_node"], r["to_node"])] = float(r["minutes"])

    def minutes(self, a: str, b: str) -> float | None:
        if a == b:
            return 0.0
        return self._m.get((a, b))


def _require(item: dict, keys: list[str], who: str, out: list[Violation]) -> bool:
    missing = [k for k in keys if item.get(k) is None]
    if missing:
        out.append(Violation(MISSING_REQUIRED, item.get("request_id"), None,
                             f"{who} 필수값 누락: {', '.join(missing)}"))
        return False
    return True


def _service_model(req: dict, travel: _Travel, arrive: int
                   ) -> tuple[int, int, int | None, str | None]:
    """도착 시각 기준 → (점유 끝, 점유 길이, 병원 도착, 오류 코드).

    병원동행은 '집 픽업 → 병원 → 집 귀가'를 하나의 노드로 본다(CLAUDE.md 5절).
    점유시간 = 이동(집→병원) + 병원 체류 + 이동(병원→집).
    """
    if req["service_type"] != "hospital_escort":
        svc = int(req["service_minutes"])
        return arrive + svc, svc, None, None

    to_h = travel.minutes(req["home_node"], req["hospital_node"])
    back = travel.minutes(req["hospital_node"], req["home_node"])
    if to_h is None or back is None:
        return arrive, 0, None, ROUTE_UNKNOWN

    stay = int(req["hospital_stay_min"])
    hospital_arrive = arrive + int(round(to_h))
    end = hospital_arrive + stay + int(round(back))
    return end, int(round(to_h)) + stay + int(round(back)), hospital_arrive, None



def _cut_holes(busy: list[tuple[int, int, str]], holes: list[tuple[int, int]]) -> list[tuple[int, int, str]]:
    """휴게 판단용: 일 구간에서 휴게를 쓸 수 있는 병원 체류 구간을 뺀다(엔진과 따로 계산)."""
    out = list(busy)
    for hs, he in holes:
        nxt = []
        for s, e, r in out:
            if he <= s or e <= hs:
                nxt.append((s, e, r))
                continue
            if s < hs:
                nxt.append((s, hs, r))
            if he < e:
                nxt.append((he, e, r))
        out = nxt
    return out

def verify(instance: dict, assignments: Iterable[dict]) -> Report:
    """배정안을 하드 제약으로 검증한다. 엔진 출력이든 기준선 출력이든 같은 함수로 본다.

    instance: {workers, requests, travel, (nodes)}
    assignments: [{request_id, worker_id, arrive_min}]
    """
    rep = Report()

    workers = {w["worker_id"]: w for w in instance["workers"]}
    requests = {r["request_id"]: r for r in instance["requests"]}
    travel = _Travel(instance["travel"])
    # 인력별 이동수단(docs/travel_modes_plan.md 5단계): 인력의 집 사이 이동만 수단 표로 계산한다.
    mode_tables = {m: _Travel(rows) for m, rows in (instance.get("worker_travel") or {}).items()}

    # ── 입력 자체의 일관성 (PRD 6.3-7: 확인되지 않은 값 임의 보완 금지) ──
    # 필수값이 빠진 요청은 여기서 기록하고, 배정 루프에서는 계산하지 않고 건너뛴다.
    invalid_requests: set[str] = set()
    for req in requests.values():
        if not _require(req, ["request_id", "beneficiary_id", "service_type", "service_date",
                              "home_node", "earliest_start_min", "latest_start_min",
                              "service_minutes", "required_skills"],
                        "요청", rep.violations):
            invalid_requests.add(req["request_id"])
            continue
        if int(req["earliest_start_min"]) > int(req["latest_start_min"]):
            rep.violations.append(Violation(
                DATA_INCONSISTENT, req["request_id"], None,
                f"시간창 역전: earliest {req['earliest_start_min']} > latest {req['latest_start_min']}"))
        if req["service_type"] == "hospital_escort" and not _require(
                req, ["hospital_node", "appointment_min", "arrival_buffer_min", "hospital_stay_min"],
                "병원동행 요청", rep.violations):
            invalid_requests.add(req["request_id"])

    for w in workers.values():
        _require(w, ["worker_id", "skills", "base_node", "shift_start_min",
                     "shift_end_min", "break_start_min", "break_minutes"], "인력", rep.violations)

    # ── C1: 요청당 최대 1명 ───────────────────────────────────────────────
    assigned_to: dict[str, str] = {}
    rows_by_worker: dict[str, list[tuple[int, dict]]] = {}
    for a in assignments:
        rid, wid = a.get("request_id"), a.get("worker_id")
        if rid not in requests:
            rep.violations.append(Violation(UNKNOWN_REQUEST, rid, wid,
                                            "배정에 요청에 없는 request_id"))
            continue
        if rid in invalid_requests:
            # 필수값이 빠진 요청은 시간축 계산을 할 수 없다. 위반은 이미 기록됐으므로 건너뛴다.
            continue
        if wid not in workers:
            rep.violations.append(Violation(UNKNOWN_WORKER, rid, wid,
                                            "배정에 인력 목록에 없는 worker_id"))
            continue
        if rid in assigned_to:
            rep.violations.append(Violation(
                ONE_WORKER_PER_REQUEST, rid, wid,
                f"이미 {assigned_to[rid]}에게 배정된 요청을 중복 배정"))
            continue
        if a.get("arrive_min") is None:
            rep.violations.append(Violation(MISSING_REQUIRED, rid, wid, "도착 시각(arrive_min) 누락"))
            continue
        assigned_to[rid] = wid
        rows_by_worker.setdefault(wid, []).append((int(a["arrive_min"]), requests[rid]))

    rep.unassigned = sorted(set(requests) - set(assigned_to))

    # ── 인력별 시간축 검사 (C2·C3·C4·C5·C6·C7) ────────────────────────────
    for wid, items in rows_by_worker.items():
        w = workers[wid]
        base = w["base_node"]
        mode = w.get("travel_mode") or "car"
        if mode == "car":
            legs = travel
        elif mode in mode_tables:
            legs = mode_tables[mode]      # 이 표에 없는 구간은 자동차 시간으로 메우지 않는다
        else:
            # 수단 표가 없다. 자동차 시간으로 대신 계산하지 않는다.
            rep.violations.append(Violation(
                DATA_INCONSISTENT, None, wid, f"이동수단 '{mode}' 의 이동시간 표가 입력에 없음"))
            continue
        shift_start, shift_end = int(w["shift_start_min"]), int(w["shift_end_min"])
        brk_lo = int(w["break_start_min"])
        brk_hi = int(w["break_latest_min"]) if w.get("break_latest_min") is not None else brk_lo
        brk_len = int(w["break_minutes"])
        if brk_hi < brk_lo:
            rep.violations.append(Violation(
                DATA_INCONSISTENT, None, wid, f"휴게창 역전: 가장 이른 {brk_lo} > 가장 늦은 {brk_hi}"))
            continue
        cap = int(w.get("max_work_minutes") or 0)

        items.sort(key=lambda t: t[0])
        cursor = base              # 인력이 마지막으로 있던 노드
        cursor_free = shift_start  # 그 노드에서 다음 일을 시작할 수 있는 시각
        work_min = 0
        busy: list[tuple[int, int, str]] = []   # (시작, 끝, 설명) — 겹침 판정용
        holes: list[tuple[int, int]] = []       # 휴게를 쓸 수 있는 병원 체류 구간(옵션 break_in_hospital_wait)

        for arrive, req in items:
            rid = req["request_id"]

            # C3 자격
            need = set(req.get("required_skills") or [])
            have = set(w.get("skills") or [])
            if not need.issubset(have):
                rep.violations.append(Violation(
                    NO_SKILL_MATCH, rid, wid,
                    f"필요 자격 {sorted(need)} 중 부족: {sorted(need - have)}"))

            # 이동: 직전 위치 → 이번 요청 집
            leg = legs.minutes(cursor, req["home_node"])
            if leg is None:
                rep.violations.append(Violation(
                    ROUTE_UNKNOWN, rid, wid,
                    f"이동시간 없음: {cursor} → {req['home_node']} (0분으로 대체하지 않음)"))
                break   # 이후 구간은 계산할 수 없다. 추정으로 채우지 않는다.
            leg = int(round(leg))
            depart = arrive - leg

            # C5 출발이 근무 시작 전이면 위반. 도착이 근무 시작 전이어도 위반.
            if depart < shift_start or arrive < shift_start:
                rep.violations.append(Violation(
                    SHIFT_VIOLATION, rid, wid,
                    f"출발 {depart}·도착 {arrive} 이 근무시작 {shift_start} 이전"))

            # 직전 일과 겹치는지 (이동 포함)
            if depart < cursor_free:
                rep.violations.append(Violation(
                    OVERLAP, rid, wid,
                    f"출발 {depart} 이 직전 구간 종료 {cursor_free} 이전 (이동 포함 겹침)"))

            end, span, hospital_arrive, err = _service_model(req, travel, arrive)
            if err == ROUTE_UNKNOWN:
                rep.violations.append(Violation(
                    ROUTE_UNKNOWN, rid, wid,
                    f"병원동행 이동시간 없음: {req['home_node']} ↔ {req['hospital_node']}"))
                break

            # C4 시간창 (픽업 도착 기준) · 예약 도착
            lo, hi = int(req["earliest_start_min"]), int(req["latest_start_min"])
            if not (lo <= arrive <= hi):
                rep.violations.append(Violation(
                    TIME_WINDOW_CONFLICT, rid, wid,
                    f"도착 {arrive} 이 시간창 {lo}~{hi} 밖"))
            if req["service_type"] == "hospital_escort" and hospital_arrive is not None:
                deadline = int(req["appointment_min"]) - int(req["arrival_buffer_min"])
                if hospital_arrive > deadline:
                    rep.violations.append(Violation(
                        APPOINTMENT_ARRIVAL, rid, wid,
                        f"병원 도착 {hospital_arrive} 이 예약 {req['appointment_min']} "
                        f"- 여유 {req['arrival_buffer_min']} = {deadline} 이후"))

            # C5 근무 종료
            if end > shift_end:
                rep.violations.append(Violation(
                    SHIFT_VIOLATION, rid, wid,
                    f"점유 종료 {end} 이 근무종료 {shift_end} 이후"))

            busy.append((depart, end, rid))
            if w.get("break_in_hospital_wait") and req["service_type"] == "hospital_escort"                     and hospital_arrive is not None:
                holes.append((hospital_arrive, hospital_arrive + int(req["hospital_stay_min"])))
            work_min += leg + span
            cursor, cursor_free = req["home_node"], end
            rep.timelines.append(TimelineEntry(
                request_id=rid, worker_id=wid, depart_min=depart, arrive_min=arrive,
                end_min=end, travel_min=leg, hospital_arrive_min=hospital_arrive,
                service_type=req["service_type"]))

        # 같은 인력 안에서 시간 구간이 서로 겹치는지 한 번 더 확인
        busy.sort()
        for (s1, e1, r1), (s2, e2, r2) in zip(busy, busy[1:]):
            if s2 < e1:
                rep.violations.append(Violation(
                    OVERLAP, r2, wid, f"{r1} 구간 {s1}~{e1} 과 {r2} 구간 시작 {s2} 가 겹침"))

        # C6 휴게: 휴게창 안에서 일(이동·서비스)이 없는 연속 brk_len 분을 찾는다. 대기는 휴게가 될 수 있다.
        # 실험용 옵션(2026-12-06): break_in_hospital_wait 인력은 병원 체류 구간도 휴게 자리로 본다.
        if brk_len > 0:
            work = _cut_holes(busy, holes)
            cands = [brk_lo] + [e for _, e, _ in work if brk_lo < e <= brk_hi]
            found = None
            for b in sorted(set(cands)):     # 근무 밖 휴게도 일과 겹치지 않으면 지켜진 것(예전 고정 휴게와 같은 의미)
                if all(not (s < b + brk_len and b < e) for s, e, _ in work):
                    found = b
                    break
            if found is None:
                hit = [r for s, e, r in busy if s < brk_hi + brk_len and brk_lo < e]
                rep.violations.append(Violation(
                    BREAK_VIOLATION, hit[0] if hit else None, wid,
                    f"휴게 {brk_len}분을 {brk_lo}~{brk_hi + brk_len} 안에 넣을 빈 시간이 없음"
                    + (f" (겹치는 일: {', '.join(hit)})" if hit else "")))
            else:
                rep.breaks[wid] = found

        # C7 초과근무
        if cap and work_min > cap:
            rep.violations.append(Violation(
                OVERTIME, None, wid, f"근무 {work_min}분 이 상한 {cap}분 초과"))
        rep.work_minutes[wid] = work_min

    # ── C8 같은 어르신의 방문 시간 겹침 ──────────────────────────────────
    # 어르신이 묶이는 구간: 도착(픽업)~점유 끝. 인력 이동은 어르신과 무관하므로 넣지 않는다.
    by_person: dict[str, list[tuple[int, int, str]]] = {}
    for t in rep.timelines:
        by_person.setdefault(requests[t.request_id]["beneficiary_id"], []).append(
            (t.arrive_min, t.end_min, t.request_id))
    for ben, spans in by_person.items():
        spans.sort()
        for i, (s1, e1, r1) in enumerate(spans):
            for s2, e2, r2 in spans[i + 1:]:
                if s2 >= e1:
                    break
                rep.violations.append(Violation(
                    BENEFICIARY_OVERLAP, r2, None,
                    f"어르신 {ben}: {r1} 구간 {s1}~{e1} 과 {r2} 구간 {s2}~{e2} 가 겹침"))

    # ── C9 어르신 월 지원 한도 ───────────────────────────────────────────
    remaining = instance.get("quota_remaining")
    full = instance.get("quota_minutes") or {}
    if remaining is not None:
        used: dict[str, int] = {}
        for t in rep.timelines:
            req = requests[t.request_id]
            if req["service_type"] not in full:
                continue
            k = f"{req['beneficiary_id']}|{req['service_type']}"
            used[k] = used.get(k, 0) + int(req.get("service_minutes") or 0)
        for k, m in sorted(used.items()):
            cap = int(remaining.get(k, full[k.split("|", 1)[1]]))
            if m > cap:
                rep.violations.append(Violation(
                    QUOTA_EXCEEDED, None, None, f"어르신·서비스 {k}: 배정 {m}분이 이달 남은 {cap}분을 넘음"))

    # ── C10 휴게 규정 ────────────────────────────────────────────────────
    rules = instance.get("work_rules")
    if rules:
        after, base_need = int(rules.get("break_after_minutes", 240)), int(rules.get("break_minutes", 30))
        # 긴 근무(종일 09~18)는 휴게를 더 길게(2026-12-08 기관 확인). 값이 없으면 예전 규칙만 본다.
        long_after = rules.get("long_break_after_minutes")
        long_need = int(rules.get("long_break_minutes") or base_need)
        busy = {t.worker_id for t in rep.timelines}
        for wid in sorted(busy):
            w = workers[wid]
            length = int(w["shift_end_min"]) - int(w["shift_start_min"])
            need = long_need if long_after is not None and length >= int(long_after) else base_need
            if length >= after and int(w.get("break_minutes") or 0) < need:
                rep.violations.append(Violation(
                    BREAK_RULE, None, wid, f"근무 {length}분인데 휴게 {w.get('break_minutes') or 0}분(규정 {need}분 이상)"))

    rep.timelines.sort(key=lambda t: t.request_id)
    return rep


def load_instance(path: str) -> dict:
    import json
    with open(path, encoding="utf-8") as f:
        return json.load(f)
