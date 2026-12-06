"""OR-Tools Routing 최적화 — PRD 6장 1차 엔진.

모델 구조
  - 인력 = 차량(vehicle). 각자 자기 기지(depot)에서 출발해 자기 기지로 돌아온다.
  - 요청 = 선택적 방문 노드. 미배정을 허용하되 우선순위별 페널티를 준다(PRD 6.2).
  - 노드 배치: 앞쪽 W개는 인력별 기지, 나머지는 요청. 휴게는 노드가 아니라 고정 시각 구간이다.
  - 시간 차원(분): 도착 시각 = 서비스 시작. 이동 + 서비스시간을 통행에 넣는다.
  - 근무 차원(분): 휴게시간을 빼고 이동 + 서비스만 누적해 초과근무를 막는다.

모델 근사(정직하게 남긴다)
  - 휴게는 '제자리 정지'다(휴게 장소까지의 이동은 따로 없다). 검증기는 휴게가 이동·점유와
    겹치지 않는지 본다.
  - 병원동행은 픽업~귀가를 점유시간이 고정된 단일 노드로 본다(CLAUDE.md 5절).
    점유시간이 도착 시각과 무관하게 일정하므로 시간 차원에 그대로 넣을 수 있다.
  - 미배정 사유는 솔버가 원인을 증명하지 못한다. PRD 6.5 에 따라 SOLVER_UNRESOLVED 로 남긴다.
  - '고유 인원'(같은 사람 2건 = 1명)은 목적에 직접 넣지 않았다. 배정 건수 벌점이 이를 근사한다.

v2(2026-11-11) 변경 — v1 이 근거리 기준선을 이기지 못한 원인을 고쳤다:
  - 휴게를 '장소 없는 노드'가 아니라 OR-Tools 휴게 구간(break interval)으로 둔다.
    v1 은 휴게 뒤 첫 요청의 도착을 '그 집까지 올 수 있는 최대 이동'만큼 일괄로 늦춰,
    실제로는 가능한 오후 배정을 버렸다(후처리 덧붙이기로 일부만 되찾았다).
  - 근거리 기준선의 배정을 첫 해로 넣는다(warm_start). 탐색은 이 해에서 출발해 목적값이
    줄어드는 방향으로만 움직이므로, 목적(우선순위 가중 배정 ≫ 이동) 기준으로 근거리보다 나빠지지 않는다.
  - 비용은 이동시간만 센다. v1 은 서비스시간까지 비용에 넣어 긴 요청을 덜 고르는 치우침이 있었다.
  - 우선순위별 미배정 벌점을 10배 간격으로 둔다. v1 은 2:3 비율이라 일반 2건 > 우선 1건이었다.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from ortools.constraint_solver import pywrapcp, routing_enums_pb2

BIG_M = 100_000          # 이동시간이 없는 구간. 0으로 대체하지 않는다.
TIME_LIMIT_SEC = 30      # CLAUDE.md 6절 계산 제한

STATUS_OPTIMAL = "optimal"
STATUS_FEASIBLE = "feasible"
STATUS_INFEASIBLE = "infeasible"
STATUS_TIMEOUT = "timeout"
STATUS_ERROR = "error"

SOLVER_UNRESOLVED = "SOLVER_UNRESOLVED"

PRIORITY_PENALTY_BASE = 100_000   # 일반(1) 요청을 버리는 벌점. 하루 이동시간 합(수백 분)보다 훨씬 크다.
PRIORITY_PENALTY_STEP = 10        # 우선순위가 한 단계 높으면 벌점 10배(높은 우선순위 ≫ 일반, CLAUDE.md 6절)


def map_status(raw: int) -> str:
    """OR-Tools RoutingSearchStatus 정수값 → 엔진 상태.

    버전마다 상수 위치가 달라 정수로 비교한다(9.15 기준 enum 값으로 확인).
    0 NOT_SOLVED / 1 SUCCESS / 2 PARTIAL_SUCCESS_LOCAL_OPTIMUM_NOT_REACHED / 3 FAIL /
    4 FAIL_TIMEOUT / 5 INVALID / 6 INFEASIBLE / 7 OPTIMAL

    SUCCESS(1)는 '제한시간 안에 해를 찾았다'는 뜻이지 최적 증명이 아니다 → feasible.
    INVALID(5)는 모델을 잘못 만든 것이므로 infeasible 이 아니라 error 로 둔다.
    """
    if raw == 7:
        return STATUS_OPTIMAL
    if raw in (1, 2):
        return STATUS_FEASIBLE
    if raw == 4:
        return STATUS_TIMEOUT
    if raw in (3, 6):
        return STATUS_INFEASIBLE
    return STATUS_ERROR


def plan_usable(status: str, assignments: list) -> bool:
    """이 계산 결과를 배정안으로 쓸 수 있는가(FR-24, AT-16).

    시간 초과·해 없음·오류이면서 배정이 하나도 없으면 쓰지 않는다. 그런 결과를 '미배정 0건'이나 빈 일정으로
    보이게 하거나 확정 일정을 바꾸는 데 쓰지 않는다. 시간 초과라도 해를 찾았으면(배정이 있으면) 검증을 거쳐 쓸 수 있다.
    """
    return not (status in (STATUS_TIMEOUT, STATUS_INFEASIBLE, STATUS_ERROR) and not assignments)


def drop_penalty(priority: int) -> int:
    """요청을 버릴 때의 벌점. 우선순위 2 는 일반 요청 10건을 버리는 것과 같다."""
    return PRIORITY_PENALTY_BASE * PRIORITY_PENALTY_STEP ** max(int(priority) - 1, 0)


@dataclass
class OptimizeResult:
    algorithm: str = "routing"
    status: str = STATUS_ERROR
    assignments: list[dict] = field(default_factory=list)
    unassigned: list[dict] = field(default_factory=list)
    solve_seconds: float = 0.0
    objective: float = 0.0
    warm_started: bool = False
    route_dropped: list = field(default_factory=list)   # 해의 경로에 있었으나 시각 재계산에서 불가능했던 요청
    kept_start: bool = False   # 탐색 결과가 첫 해(근거리)보다 나빠 첫 해를 그대로 돌려줬는가

    def assigned_count(self) -> int:
        return len(self.assignments)

    def unassigned_count(self) -> int:
        return len(self.unassigned)


def _span(req: dict, travel: dict) -> int | None:
    """요청 하나의 점유 길이(분). 병원동행은 이동까지 포함한다. 경로가 없으면 None."""
    if req["service_type"] != "hospital_escort":
        return int(req["service_minutes"])
    to_h = travel.get((req["home_node"], req["hospital_node"]))
    back = travel.get((req["hospital_node"], req["home_node"]))
    if to_h is None or back is None:
        return None
    return int(round(to_h)) + int(req["hospital_stay_min"]) + int(round(back))


def _escort_latest(req: dict, travel: dict) -> int:
    """예약 도착 여유를 시간창의 상한으로 접어 넣는다.

    병원 도착 = 픽업 + 이동(집→병원) 이므로,
    픽업 ≤ 예약 − 여유 − 이동(집→병원) 이어야 예약을 지킨다.
    """
    to_h = travel.get((req["home_node"], req["hospital_node"]))
    if to_h is None:
        return int(req["latest_start_min"])
    deadline = int(req["appointment_min"]) - int(req["arrival_buffer_min"]) - int(round(to_h))
    return min(int(req["latest_start_min"]), deadline)


def _quota_dict(b: dict) -> dict:
    return dict(b)


def optimize(instance: dict, time_limit_sec: int = TIME_LIMIT_SEC, seed: int = 42, repair: bool = True,
             warm_start: bool = True, locked: list[dict] | None = None) -> "OptimizeResult":
    """어르신 월 한도(planner.quota)를 먼저 적용한 뒤 _optimize 로 계산한다. 한도를 넘는 요청은 QUOTA_EXCEEDED 미배정."""
    from planner.quota import with_quota
    return with_quota(_quota_dict)(_optimize)(instance, time_limit_sec=time_limit_sec, seed=seed, repair=repair,
                                             warm_start=warm_start, locked=locked)


def _optimize(instance: dict, time_limit_sec: int = TIME_LIMIT_SEC,
             seed: int = 42, repair: bool = True, warm_start: bool = True,
             locked: list[dict] | None = None) -> OptimizeResult:
    """locked: 확정 일정 [{request_id, worker_id, arrive_min}] — 인력·도착 시각을 그대로 두고 나머지만 계산한다(FR-20).
    확정 일정은 그 인력에 반드시 들어가고(미배정 불가), 도착 시각은 한 점으로 고정한다.
    첫 해는 '확정 일정을 지키며 근거리 순서로 끼워 넣은 배정'(planner.locked)이다."""
    travel_in = instance["travel"]
    travel = ({(a, b): float(m) for (a, b), m in travel_in.items()}
              if isinstance(travel_in, dict)
              else {(r["from_node"], r["to_node"]): float(r["minutes"]) for r in travel_in})

    workers = instance["workers"]
    requests = instance["requests"]
    W, R = len(workers), len(requests)
    # 인력별 이동수단: 인력의 집 사이 이동만 수단 표(planner.travel_modes). 동행 집↔병원은 공용 표.
    from planner.travel_modes import leg_maps
    _lm = leg_maps(instance, travel)
    wlegs = [_lm[w["worker_id"]] if _lm[w["worker_id"]] is not None else travel for w in workers]
    if W == 0 or R == 0:
        return OptimizeResult(status=STATUS_INFEASIBLE,
                              unassigned=[{"request_id": r["request_id"],
                                           "reason": SOLVER_UNRESOLVED, "certainty": "unknown"}
                                          for r in requests])

    depot = lambda k: k                    # noqa: E731
    rnode = lambda i: W + i                # noqa: E731
    n_nodes = W + R

    # 확정 일정: 요청 번호 → (인력 번호, 도착 시각)
    rpos = {r["request_id"]: i for i, r in enumerate(requests)}
    wpos_all = {w["worker_id"]: k for k, w in enumerate(workers)}
    lock_of = {rpos[a["request_id"]]: (wpos_all[a["worker_id"]], int(a["arrive_min"]))
               for a in (locked or []) if a["request_id"] in rpos and a["worker_id"] in wpos_all}

    # 요청별 점유 길이와 유효 시간창 (경로가 없으면 모델에서 제외)
    # skip: 모델에서 뺀 요청. no_route: 그중 이동시간이 정말 없는 것(나머지는 시간창이 비어 있음)
    spans, windows, skip, no_route = {}, {}, set(), set()
    for i, req in enumerate(requests):
        s = _span(req, travel)
        if s is None:
            skip.add(i)
            no_route.add(i)
            continue
        lo = int(req["earliest_start_min"])
        hi = (_escort_latest(req, travel) if req["service_type"] == "hospital_escort"
              else int(req["latest_start_min"]))
        if i in lock_of:
            lo = hi = lock_of[i][1]      # 확정 시각 한 점
        # 가장 늦은 시작이 자격 인력 누구의 근무 시작보다도 이르면 맡을 수 없음이 증명된다
        # (예: 대중교통에 맞춘 픽업창이 근무 전으로 당겨진 동행). 시간창 충돌(확인됨)으로 둔다.
        need = set(req.get("required_skills") or [])
        starts = [int(w["shift_start_min"]) for w in workers if need.issubset(set(w.get("skills") or []))]
        if hi < lo or (i not in lock_of and starts and hi < min(starts)):
            skip.add(i)
            continue
        spans[i], windows[i] = s, (lo, hi)

    manager = pywrapcp.RoutingIndexManager(
        n_nodes, W, [depot(k) for k in range(W)], [depot(k) for k in range(W)])
    routing = pywrapcp.RoutingModel(manager)

    def _location(node: int) -> str:
        return workers[node]["base_node"] if node < W else requests[node - W]["home_node"]

    def _service(node: int) -> int:
        return spans.get(node - W, 0) if node >= W else 0

    def _travel(a: int, b: int, k: int) -> int:
        if a == b or b < W:
            return 0        # 기지로 돌아오는 이동은 근무에 넣지 않는다(기준선·검증기와 같은 기준)
        m = wlegs[k].get((_location(a), _location(b)))
        return BIG_M if m is None else int(round(m))

    # ── 시간 차원: cumul = 서비스 시작(도착) 시각 ─────────────────────────
    # transit 콜백은 '노드 번호'가 아니라 OR-Tools 내부 routing index 를 받는다.
    # 여기서 노드 번호로 되돌려 계산한다(섞으면 조용히 엉뚱한 이동시간이 나온다).
    # 자격은 '차량별 통행'으로 강제한다. VehicleVar 로 정의역을 자르면 '수행 안 함'이 사라져
    # 버릴 수 있어야 할 요청이 필수 노드가 되고 모델이 infeasible 이 된다.
    need_ok = [[set(req.get("required_skills") or []).issubset(set(w.get("skills") or []))
                for w in workers] for req in requests]

    def _time_transit(k: int):
        def cb(frm: int, to: int) -> int:
            a, b = manager.IndexToNode(frm), manager.IndexToNode(to)
            if b >= W and not need_ok[b - W][k]:
                return BIG_M            # 자격이 없는 요청에는 갈 수 없다
            return _service(a) + _travel(a, b, k)
        return cb

    time_ids = [routing.RegisterTransitCallback(_time_transit(k)) for k in range(W)]
    routing.AddDimensionWithVehicleTransits(time_ids, 1440, 24 * 60 * 2, False, "Time")
    time_dim = routing.GetDimensionOrDie("Time")

    for k, w in enumerate(workers):
        lo, hi = int(w["shift_start_min"]), int(w["shift_end_min"])
        time_dim.CumulVar(routing.Start(k)).SetRange(lo, hi)
        time_dim.CumulVar(routing.End(k)).SetRange(lo, hi)

    for i, (lo, hi) in windows.items():
        time_dim.CumulVar(manager.NodeToIndex(rnode(i))).SetRange(lo, hi)

    # ── 휴게: 고정 시각 구간. 서비스·이동과 겹치지 않는다 ─────────────────
    # 휴게 시각(인력별 변수, 창 안)이 정해지면 '그 구간에 일(점유·이동)을 하지 않는다'로 충분하다.
    # 구간이 대기(slack)나 근무 시작 전·종료 후에 놓이면 휴게가 보장된다. 검증기 기준과 같다.
    # 노드 i(점유 svc, 다음 노드까지 이동)마다 두 가지를 직접 제약한다:
    #   (A) 점유가 휴게와 겹치지 않음:  cumul(i) + svc ≤ 휴게 시작  또는  cumul(i) ≥ 휴게 끝
    #   (B) 이동이 휴게와 겹치지 않음. 데이터 계약상 '도착 = 서비스 시작'이고 이동은 도착 직전에 한다
    #       (검증기: 이동 구간 = [도착 − 이동, 도착]). 대기는 직전 장소에서 한다. 그래서
    #       cumul(다음) ≤ 휴게 시작 (휴게 전에 도착)  또는  cumul(다음) − 이동 ≥ 휴게 끝 (휴게 뒤 출발)
    #     OR-Tools 의 TransitVar 는 '고정 통행(점유 + 이동) + 대기'다. 그래서
    #       cumul(다음) = cumul(i) + TransitVar(i),  cumul(다음) − 이동 = cumul(i) + svc + 대기(i)
    # 11/12: 해(solution)에는 방문 순서만 정해지고 시각은 범위로 남을 수 있다. 그러면 위의 '또는' 제약이
    # 실제로 확인되지 않아, 휴게와 겹치는 경로가 받아들여졌다. 그래서 모든 시각을 최종 단계(finalizer)에서
    # 하나의 값으로 정하게 한다(아래 AddVariableMinimizedByFinalizer). 시각이 정해져야 제약이 검사된다.
    # 11/11: OR-Tools 내장 휴게(SetBreakIntervalsOfVehicle)와 (B)를 함께 쓰면, 검증을 통과한 근거리 해를
    # 첫 해로 읽지 못하는 경우가 생겼다(휴게 시각이 인력마다 다를 때, 표본에서 날짜 13%).
    # 내장 휴게를 빼고 (A)를 직접 넣어 같은 의미를 유지한다.
    solver = routing.solver()
    size = routing.Size()
    node_visit = [_service(manager.IndexToNode(ix)) if ix < size else 0 for ix in range(size)]
    has_break = [int(w["break_minutes"]) > 0 for w in workers]

    if any(has_break):
        far = -10 ** 6      # 수행하지 않는 노드(차량 −1)는 제약이 저절로 성립하도록 아주 이른 휴게로 둔다
        # 2026-12-03: 휴게 시작은 인력마다 창(break_start_min ~ break_latest_min) 안에서 고르는 변수다.
        # 창이 한 점이면 예전 고정 휴게와 같다. 최종 시각은 아래 재계산(_try_assign)이 다시 정하고 검증기가 확인한다.
        from planner.breaks import window as break_window
        b_vars = [solver.IntVar(far, far, "brk_none")]
        b_lens = [0]
        for k, (w, hb) in enumerate(zip(workers, has_break)):
            lo_b, hi_b, len_b = break_window(w)
            b_vars.append(solver.IntVar(lo_b, hi_b, f"brk{k}") if hb else solver.IntVar(far, far, f"brk{k}"))
            b_lens.append(len_b if hb else 0)
        # 2026-12-06 실험용 옵션: break_in_hospital_wait 인력은 병원 체류 구간 안에서 휴게를 쓸 수 있다(planner.breaks).
        wait_ok = [0] + [1 if w.get("break_in_hospital_wait") else 0 for w in workers]
        hole_off: dict[int, tuple[int, int]] = {}
        if any(wait_ok):
            for i in spans:
                req = requests[i]
                if req["service_type"] == "hospital_escort":
                    to_h = travel.get((req["home_node"], req["hospital_node"]))
                    if to_h is not None:
                        hole_off[i] = (int(round(to_h)), int(req["hospital_stay_min"]))
        for ix in range(size):
            if routing.IsEnd(ix):
                continue
            veh1 = routing.VehicleVar(ix) + 1
            b_s = solver.Element(b_vars, veh1)
            b_e = b_s + solver.Element(b_lens, veh1)
            cum, tr, sl = time_dim.CumulVar(ix), time_dim.TransitVar(ix), time_dim.SlackVar(ix)
            svc = node_visit[ix]
            if svc > 0:
                v_before = solver.IsLessOrEqualCstVar(cum + svc - b_s, 0)
                v_after = solver.IsGreaterOrEqualCstVar(cum - b_e, 0)
                node = manager.IndexToNode(ix)
                off = hole_off.get(node - W) if node >= W else None
                if off is not None:
                    in_a = solver.IsGreaterOrEqualCstVar(b_s - cum, off[0])
                    in_b = solver.IsLessOrEqualCstVar(b_e - cum, off[0] + off[1])
                    v_wait = solver.IsEqualCstVar(in_a + in_b + solver.Element(wait_ok, veh1), 3)
                    solver.Add(v_before + v_after + v_wait >= 1)
                else:
                    solver.Add(v_before + v_after >= 1)
            before = solver.IsLessOrEqualCstVar(cum + tr - b_s, 0)
            after = solver.IsGreaterOrEqualCstVar(cum + sl + svc - b_e, 0)
            solver.Add(before + after >= 1)
        for ix in range(size):
            routing.AddVariableMinimizedByFinalizer(time_dim.CumulVar(ix))
        for k in range(W):
            routing.AddVariableMinimizedByFinalizer(time_dim.CumulVar(routing.End(k)))
        for v in b_vars[1:]:
            routing.AddVariableMinimizedByFinalizer(v)

    # ── 같은 어르신 겹침 금지(2026-12-02, 검증기 C8) ───────────────────────
    # 한 어르신의 두 요청이 둘 다 수행되면, 하나가 끝난 뒤 다른 하나가 시작해야 한다(인력이 달라도).
    # 시간창상 겹칠 수 없는 쌍은 건너뛴다. 시각이 정해져야 '또는' 제약이 검사되므로 finalizer 로 시각을 확정한다.
    person_pairs = []
    by_ben: dict[str, list[int]] = {}
    for i in windows:
        by_ben.setdefault(requests[i]["beneficiary_id"], []).append(i)
    for idxs in by_ben.values():
        for a_i, i in enumerate(idxs):
            for j in idxs[a_i + 1:]:
                (lo_i, hi_i), (lo_j, hi_j) = windows[i], windows[j]
                if lo_j < hi_i + spans[i] and lo_i < hi_j + spans[j]:
                    person_pairs.append((i, j))
    for i, j in person_pairs:
        xi, xj = manager.NodeToIndex(rnode(i)), manager.NodeToIndex(rnode(j))
        ci, cj = time_dim.CumulVar(xi), time_dim.CumulVar(xj)
        i_first = solver.IsLessOrEqualVar(ci + spans[i], cj)
        j_first = solver.IsLessOrEqualVar(cj + spans[j], ci)
        solver.Add(i_first + j_first + (1 - routing.ActiveVar(xi)) + (1 - routing.ActiveVar(xj)) >= 1)
    if person_pairs and not any(has_break):
        for ix in range(size):
            routing.AddVariableMinimizedByFinalizer(time_dim.CumulVar(ix))
        for k in range(W):
            routing.AddVariableMinimizedByFinalizer(time_dim.CumulVar(routing.End(k)))

    # ── 근무 차원: 휴게를 빼고 이동 + 서비스만 누적(초과근무 금지) ─────────
    def _work_cb(k: int):
        def cb(frm: int, to: int) -> int:
            a, b = manager.IndexToNode(frm), manager.IndexToNode(to)
            return _service(a) + _travel(a, b, k)
        return cb

    caps = [int(w.get("max_work_minutes") or 0) or 24 * 60 for w in workers]
    # 수단이 하나뿐이면 콜백 하나를 함께 쓴다(예전과 같은 모델).
    same = all(wl is travel for wl in wlegs)
    if same:
        work_idx = routing.RegisterTransitCallback(_work_cb(0))
        routing.AddDimensionWithVehicleCapacity(work_idx, 0, caps, True, "Work")
    else:
        work_ids = [routing.RegisterTransitCallback(_work_cb(k)) for k in range(W)]
        routing.AddDimensionWithVehicleTransitAndCapacity(work_ids, 0, caps, True, "Work")

    # ── 비용: 이동시간만 ──────────────────────────────────────────────────
    def _cost_cb(k: int):
        return lambda frm, to: _travel(manager.IndexToNode(frm), manager.IndexToNode(to), k)

    if same:
        routing.SetArcCostEvaluatorOfAllVehicles(routing.RegisterTransitCallback(_cost_cb(0)))
    else:
        for k in range(W):
            routing.SetArcCostEvaluatorOfVehicle(routing.RegisterTransitCallback(_cost_cb(k)), k)

    # ── 미배정 허용(우선순위별 벌점) ───────────────────────────────────────
    for i, req in enumerate(requests):
        if i in lock_of and i not in skip:
            # 확정 일정: 그 인력에 반드시 넣는다(미배정 선택지 없음)
            routing.VehicleVar(manager.NodeToIndex(rnode(i))).SetValues([lock_of[i][0]])
            continue
        routing.AddDisjunction([manager.NodeToIndex(rnode(i))],
                               drop_penalty(req.get("priority", 1)))

    params = pywrapcp.DefaultRoutingSearchParameters()
    # 미배정을 허용하는 모델에서는 PATH_CHEAPEST_ARC 가 첫 해를 못 찾는 경우가 많아 삽입 기반을 쓴다.
    params.first_solution_strategy = (
        routing_enums_pb2.FirstSolutionStrategy.PARALLEL_CHEAPEST_INSERTION)
    params.local_search_metaheuristic = (
        routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH)
    params.time_limit.FromSeconds(int(time_limit_sec))
    params.log_search = False

    # ── 첫 해: 근거리 기준선의 배정 순서 ───────────────────────────────────
    t0 = time.time()
    assignment = None
    warm = False
    # 휴게 제약을 직접 더한 모델에서는 삽입 기반 첫 해 전략이 해를 못 찾는 경우가 많다(실측: 표본 8일 모두 실패).
    # 그래서 탐색은 항상 주어진 첫 해에서 출발한다: 근거리 배정, 그것이 없으면 '아무도 배정하지 않은 빈 일정'
    # (빈 일정은 모든 제약을 지키므로 언제나 출발점이 된다).
    if lock_of:
        warm_in = _locked_start_routes(instance, workers, requests, skip, locked or [])
    else:
        warm_in = _warm_start_routes(instance, workers, requests, skip) if warm_start else None
    warm = warm_in is not None
    routes, arrive = warm_in if warm_in is not None else ([[] for _ in workers], {})
    start_assignments = [{"request_id": requests[i]["request_id"], "worker_id": workers[k]["worker_id"],
                          "arrive_min": arrive[i]} for k, route in enumerate(routes) for i in route]
    routing.CloseModelWithParameters(params)
    index_routes = [[manager.NodeToIndex(rnode(i)) for i in route] for route in routes]
    init = routing.ReadAssignmentFromRoutes(index_routes, True)
    if init is not None:
        assignment = routing.SolveFromAssignmentWithParameters(init, params)
    if assignment is None:
        # 첫 해를 읽지 못했다(11/12 실측: 휴게 시각이 인력마다 다를 때 표본 10일 중 6일). 빈 일정에서 출발한다.
        warm = False
        empty = routing.ReadAssignmentFromRoutes([[] for _ in workers], True)
        if empty is not None:
            assignment = routing.SolveFromAssignmentWithParameters(empty, params)
    if assignment is None:
        assignment = routing.SolveWithParameters(params)
    elapsed = round(time.time() - t0, 2)

    status = map_status(int(routing.status()))
    result = OptimizeResult(status=status, solve_seconds=elapsed, warm_started=warm)

    if assignment is None:
        # 해가 없다. timeout 을 '미배정 0건'으로 보이게 하지 않는다(CLAUDE.md 6절).
        result.unassigned = [{"request_id": r["request_id"], "reason": SOLVER_UNRESOLVED,
                              "certainty": "unknown"} for r in requests]
        return result

    result.objective = float(assignment.ObjectiveValue())

    # 경로(방문 순서)만 해에서 읽고, 시각은 그 순서대로 '가장 이른 가능 도착'을 다시 계산한다.
    # (모델 시각은 finalizer 로 정해지지만, 기준선·검증기와 똑같은 계산으로 한 번 더 맞춘다.
    #  모델과 실제 계산이 어긋나 빠지는 요청은 route_dropped 에 남긴다 — 11/12 수정 후 표본 20일에서 0건.)
    # 순서가 정해지면 가장 이르게 도착하는 것이 늘 가장 낫다(시간창·휴게·근무 종료 모두 '늦을수록 불리').
    from planner.baseline import (BENEFICIARY_BUSY, _State, _legs, _occupancy, _travel_map, _try_assign, hole_of,
                                  person_clash)
    tmap = _travel_map(instance["travel"])
    lm = leg_maps(instance, tmap)
    from planner.travel_modes import worker_travels
    wtv = worker_travels(instance, tmap)       # 인력 한 명을 다루는 보조 함수(_fits_at)용
    model_routes: list[list[int]] = []
    for k in range(W):
        idx, route = routing.Start(k), []
        while not routing.IsEnd(idx):
            node = manager.IndexToNode(idx)
            # 모델에서 제외한 요청은 시간창을 걸지 않았으므로 결과에서도 버린다.
            if node >= W and (node - W) not in skip:
                route.append(node - W)
            idx = assignment.Value(routing.NextVar(idx))
        model_routes.append(route)

    def _timed(exclude: set[int]):
        """경로 순서대로 가장 이른 도착을 다시 계산. → (배정, 방문한 요청, 경로에서 빠진 요청)."""
        out, seen, dropped = [], set(), []
        for k, route in enumerate(model_routes):
            st = _State(worker=workers[k], cursor=workers[k]["base_node"],
                        free=int(workers[k]["shift_start_min"]), legs=lm[workers[k]["worker_id"]])
            for i in route:
                if i in exclude:
                    continue
                req = requests[i]
                if i in lock_of:
                    from planner.reschedule import _fits_at
                    t, why = ((lock_of[i][1], "") if _fits_at(st, req, wtv[workers[k]["worker_id"]], lock_of[i][1])
                              else (None, "LOCKED_TIME_NOT_FEASIBLE"))
                else:
                    t, why = _try_assign(st, req, tmap)
                if t is None:
                    dropped.append((req["request_id"], workers[k]["worker_id"], why))
                    continue
                leg = int(round(_legs(st, tmap)[(st.cursor, req["home_node"])]))
                end, span = _occupancy(req, tmap, t)
                st.commit(req["home_node"], int(t) - leg, end, leg + span, hole=hole_of(st, req, tmap, int(t)))
                seen.add(i)
                out.append({"request_id": req["request_id"], "worker_id": workers[k]["worker_id"],
                            "arrive_min": int(t)})
        return out, seen, dropped

    # 시각을 앞당기면 같은 어르신의 두 배정이 겹칠 수 있다(모델은 겹치지 않는 시각을 골랐더라도).
    # 겹치면 벌점이 작은(우선순위가 낮은) 쪽, 같으면 늦게 시작하는 쪽을 빼고 다시 계산한다. 확정 일정은 빼지 않는다.
    person_out: set[int] = set()
    while True:
        assigned, visited, route_dropped = _timed(person_out)
        rid_pos = {r["request_id"]: i for i, r in enumerate(requests)}
        spans_by: dict[str, list[tuple[int, int, str]]] = {}
        for a in assigned:
            req = requests[rid_pos[a["request_id"]]]
            e, _ = _occupancy(req, tmap, a["arrive_min"])
            spans_by.setdefault(req["beneficiary_id"], []).append((a["arrive_min"], int(e), a["request_id"]))
        clash = None
        for a in sorted(assigned, key=lambda x: x["arrive_min"]):
            i = rid_pos[a["request_id"]]
            if person_clash(requests[i], a["arrive_min"], tmap, spans_by):
                others = [rid_pos[r] for s_, e_, r in spans_by[requests[i]["beneficiary_id"]]
                          if r != a["request_id"] and s_ < _occupancy(requests[i], tmap, a["arrive_min"])[0]
                          and a["arrive_min"] < e_]
                cands = [x for x in [i] + others if x not in lock_of]
                if cands:
                    clash = min(cands, key=lambda x: (drop_penalty(requests[x].get("priority", 1)),
                                                      -next(b["arrive_min"] for b in assigned
                                                            if b["request_id"] == requests[x]["request_id"])))
                break
        if clash is None:
            break
        person_out.add(clash)
    result.assignments = assigned
    result.route_dropped = route_dropped

    for i, req in enumerate(requests):
        if i not in visited:
            # 경로는 있는데 가장 일찍 떠나도 예약·시간창에 못 닿으면 시간창 불일치(확인됨)
            reason = ("ROUTE_UNKNOWN" if i in no_route else "TIME_WINDOW_CONFLICT" if i in skip
                      else BENEFICIARY_BUSY if i in person_out else SOLVER_UNRESOLVED)
            certainty = "verified" if i in skip else "diagnostic" if i in person_out else "unknown"
            result.unassigned.append({"request_id": req["request_id"],
                                      "reason": reason, "certainty": certainty})

    result.assignments.sort(key=lambda a: a["request_id"])

    # ── 후처리(안전장치): 버려진 요청을 실제 이동시간으로 덧붙여 본다 ─────────
    # v2 모델은 휴게를 정확히 다루므로 보통 아무것도 더하지 않는다. 검증기를 통과할 때만 채택.
    if repair:
        dropped = [u["request_id"] for u in result.unassigned
                   if u.get("reason") == SOLVER_UNRESOLVED]
        if dropped:
            added = _repair(instance, result.assignments, dropped, travel)
            if added:
                from verifier import verify
                trial = result.assignments + added
                rep = verify(instance, trial)
                if not rep.violations:
                    result.assignments = sorted(trial, key=lambda a: a["request_id"])
                    added_ids = {a["request_id"] for a in added}
                    result.unassigned = [u for u in result.unassigned
                                         if u["request_id"] not in added_ids]

    # ── 안전장치: 첫 해(검증을 통과한 근거리 배정)보다 나쁜 결과는 돌려주지 않는다 ─────────
    # 드물게(휴게 시각이 인력마다 다를 때) 첫 해를 읽지 못해 빈 일정에서 다시 풀면, 제한시간 안에
    # 첫 해보다 못한 해가 나올 수 있다. 같은 목적(우선순위 벌점 → 이동)으로 비교해 나은 쪽을 쓴다.
    if start_assignments and _score(instance, start_assignments) < _score(instance, result.assignments):
        kept = {a["request_id"] for a in start_assignments}
        result.assignments = sorted(start_assignments, key=lambda a: a["request_id"])
        result.unassigned = [u for u in result.unassigned if u["request_id"] not in kept] + [
            {"request_id": r["request_id"], "reason": SOLVER_UNRESOLVED, "certainty": "unknown"}
            for r in requests
            if r["request_id"] not in kept
            and r["request_id"] not in {u["request_id"] for u in result.unassigned}]
        result.kept_start = True

    # ── 못 맡은 이유를 담당자가 알아볼 수 있게 (2026-12-03) ─────────────────
    # 솔버는 왜 버렸는지 말하지 못한다. 빈 일정의 자격 인력 혼자로도 안 되면 규칙상 처음부터 불가능(확인됨)이고,
    # 혼자라면 되면 다른 일정과 겹쳐 자리가 없었던 것(추정)이다. planner.diagnose 참고.
    explain_unassigned(instance, result.unassigned, tmap, wtv, result.assignments)
    return result


def explain_unassigned(instance: dict, unassigned: list[dict], tmap: dict, wtv: dict | None,
                       assignments: list[dict] | None = None) -> None:
    """미배정 목록(dict)에 reason·certainty·cause·detail 을 채운다. 사유를 이미 아는 것은 설명만 붙인다."""
    from planner.baseline import BENEFICIARY_BUSY, person_spans
    from planner.diagnose import alone_check
    by_id = {r["request_id"]: r for r in instance["requests"]}
    spans = person_spans(assignments or [], by_id, tmap)
    for u in unassigned:
        if u.get("detail"):
            continue
        req = by_id.get(u["request_id"])
        if u.get("reason") == "BENEFICIARY_BUSY":
            u["cause"], u["detail"] = "PERSON_BUSY", "같은 어르신의 다른 일정과 시간이 겹침"
            continue
        if req is None or u.get("reason") not in (SOLVER_UNRESOLVED, "TIME_WINDOW_CONFLICT"):
            continue
        try:
            d = alone_check(req, instance["workers"], tmap, wtv)
        except Exception:      # 진단은 보조 정보다. 실패하면 원래 사유(미상)를 그대로 둔다.
            continue
        if d.cause == "CAPACITY" and _blocked_by_person(req, tmap, spans):
            u.update(reason=BENEFICIARY_BUSY, certainty="diagnostic", cause="PERSON_BUSY",
                     detail="같은 어르신의 다른 일정과 시간이 겹침")
            continue
        u.update(reason=d.reason, certainty=d.certainty, cause=d.cause, detail=d.detail)


def _blocked_by_person(req: dict, tmap: dict, spans: dict) -> bool:
    """희망 시간창 어느 시각에 시작해도 같은 어르신의 이미 배정된 일정과 겹치는가."""
    from planner.baseline import _occupancy
    lo, hi = int(req["earliest_start_min"]), int(req["latest_start_min"])
    end_lo, span = _occupancy(req, tmap, lo)
    if end_lo is None:
        return False
    return any(s < lo + span and hi < e for s, e, _ in spans.get(req["beneficiary_id"], ()))


def _score(instance: dict, assignments: list[dict]) -> tuple[int, int]:
    """모델과 같은 목적: (미배정 우선순위 벌점 합, 총 이동). 작을수록 좋다. 검증 실패는 가장 나쁨."""
    from verifier import verify
    rep = verify(instance, assignments)
    if rep.violations:
        return (10 ** 18, 10 ** 9)
    done = {a["request_id"] for a in assignments}
    missed = sum(drop_penalty(r.get("priority", 1)) for r in instance["requests"]
                 if r["request_id"] not in done)
    return (missed, sum(t.travel_min for t in rep.timelines))


def _locked_start_routes(instance: dict, workers: list[dict], requests: list[dict], skip: set[int],
                         locked: list[dict]) -> tuple[list[list[int]], dict[int, int]] | None:
    """확정 일정을 지키며 근거리 순서로 끼워 넣은 배정 → 첫 해. 검증을 통과하지 못하면 None."""
    from planner.locked import plan_with_locks
    from verifier import verify

    base = plan_with_locks(instance, locked, "nearest")
    if not verify(instance, base.assignments).ok:
        return None
    pos = {r["request_id"]: i for i, r in enumerate(requests)}
    wpos = {w["worker_id"]: k for k, w in enumerate(workers)}
    routes: list[list[int]] = [[] for _ in workers]
    arrive: dict[int, int] = {}
    for a in sorted(base.assignments, key=lambda x: x["arrive_min"]):
        i = pos[a["request_id"]]
        if i not in skip:
            routes[wpos[a["worker_id"]]].append(i)
            arrive[i] = int(a["arrive_min"])
    return routes, arrive


def _warm_start_routes(instance: dict, workers: list[dict], requests: list[dict],
                       skip: set[int]) -> tuple[list[list[int]], dict[int, int]] | None:
    """근거리 기준선 배정 → (인력별 요청 순서(요청 번호 목록), 요청 번호별 도착 시각).
    검증을 통과하지 못하면 None."""
    from planner.baseline import nearest
    from verifier import verify

    base = nearest(instance)
    if not base.assignments or not verify(instance, base.assignments).ok:
        return None
    pos = {r["request_id"]: i for i, r in enumerate(requests)}
    wpos = {w["worker_id"]: k for k, w in enumerate(workers)}
    routes: list[list[int]] = [[] for _ in workers]
    arrive: dict[int, int] = {}
    for a in sorted(base.assignments, key=lambda x: x["arrive_min"]):
        i = pos[a["request_id"]]
        if i not in skip:
            routes[wpos[a["worker_id"]]].append(i)
            arrive[i] = int(a["arrive_min"])
    return routes, arrive


def _repair(instance: dict, assignments: list[dict], dropped_ids: list[str],
            travel: dict, time_limit_sec: int = 0) -> list[dict]:
    """모델이 버린 요청을 **실제 이동시간**으로 다시 끼워 넣어 본다.

    v1 에서는 휴게 근사 때문에 버려진 배정을 되찾는 데 필요했다. v2 에서는 안전장치로만 남긴다.

    안전장치:
      - 기존 배정은 건드리지 않는다. 각 인력의 마지막 위치·가용 시각 뒤에 덧붙이기만 한다.
      - 그래도 검증기를 다시 통과한 경우에만 채택한다. 실패하면 원래 결과를 그대로 둔다.

    정직하게: 이 후처리를 켠 optimize 는 'OR-Tools 결과 + 조건부 덧붙이기'다.
    """
    from planner.baseline import hole_of, _State, _legs, _occupancy, _try_assign
    from planner.travel_modes import leg_maps

    workers = {w["worker_id"]: w for w in instance["workers"]}
    reqs = {r["request_id"]: r for r in instance["requests"]}
    lm = leg_maps(instance, travel)

    states = {wid: _State(worker=w, cursor=w["base_node"], free=int(w["shift_start_min"]), legs=lm[wid])
              for wid, w in workers.items()}

    # 기존 배정을 시간순으로 재생하며 각 인력의 상태를 맞춘다
    by_worker: dict[str, list[dict]] = {}
    for a in assignments:
        by_worker.setdefault(a["worker_id"], []).append(a)
    for wid, alist in by_worker.items():
        st = states[wid]
        for a in sorted(alist, key=lambda x: x["arrive_min"]):
            req = reqs[a["request_id"]]
            leg = _legs(st, travel).get((st.cursor, req["home_node"]))
            leg = int(round(leg)) if leg is not None else 0
            end, span = _occupancy(req, travel, int(a["arrive_min"]))
            if end is None:
                continue
            st.commit(req["home_node"], int(a["arrive_min"]) - leg, end, leg + span,
                      hole=hole_of(st, req, travel, int(a["arrive_min"])))

    # 버려진 요청을 우선순위·마감 순으로 다시 시도
    cand = [reqs[r] for r in dropped_ids if r in reqs]
    cand.sort(key=lambda r: (-int(r["priority"]), int(r["latest_start_min"]), r["request_id"]))

    added = []
    for req in cand:
        best = None
        for wid, st in states.items():
            need = set(req.get("required_skills") or [])
            if not need.issubset(set(st.worker.get("skills") or [])):
                continue
            t, _ = _try_assign(st, req, travel)
            if t is None:
                continue
            if best is None or t < best[1]:
                best = (st, t)
        if best is None:
            continue

        st, t = best
        leg = _legs(st, travel).get((st.cursor, req["home_node"]))
        leg = int(round(leg)) if leg is not None else 0
        end, span = _occupancy(req, travel, t)
        if end is None:
            continue
        st.commit(req["home_node"], int(t) - leg, end, leg + span, hole=hole_of(st, req, travel, int(t)))
        added.append({"request_id": req["request_id"],
                      "worker_id": st.worker["worker_id"], "arrive_min": t})

    return added
