"""휴게 시각 고르기 — 휴게는 정해진 창 안 어디든 1번(2026-12-03).

근무 규정(2026-11-22 사용자 확인): 휴게는 12~14시 중 1시간. 인력 dict 에
  break_start_min   휴게를 시작할 수 있는 가장 이른 시각
  break_latest_min  가장 늦은 시각(없으면 break_start_min 과 같다 = 예전처럼 고정)
  break_minutes     휴게 길이
휴게 중에는 이동도 서비스도 하지 않는다. 대기(다음 일을 기다리며 쉬는 시간)는 그 자체로 휴게가 될 수 있다.
병원 체류 중 휴게(2026-12-07 기관 인정): 인력 dict 에 break_in_hospital_wait=True 이면 병원 체류 구간
(병원 도착 ~ 도착 + hospital_stay_min) 안에서 휴게를 쓸 수 있다. 집↔병원 이동 중에는 안 된다.
planner.data.load_day 가 config simulation.break_rule.in_hospital_wait 를 보고 모든 인력에 붙인다.
"""
from __future__ import annotations

from typing import Iterable


def window(worker: dict) -> tuple[int, int, int]:
    """(가장 이른 시작, 가장 늦은 시작, 길이)."""
    lo = int(worker["break_start_min"])
    hi = int(worker.get("break_latest_min", lo) if worker.get("break_latest_min") is not None else lo)
    return lo, hi, int(worker.get("break_minutes") or 0)


def wait_hole(req: dict, travel: dict, arrive: int, worker: dict) -> tuple[int, int] | None:
    """휴게를 쓸 수 있는 병원 체류 구간 (병원 도착, 체류 끝). 옵션이 꺼져 있거나 동행이 아니면 None."""
    if not worker.get("break_in_hospital_wait") or req.get("service_type") != "hospital_escort":
        return None
    to_h = travel.get((req["home_node"], req["hospital_node"]))
    if to_h is None:
        return None
    a = int(arrive) + int(round(to_h))
    return a, a + int(req["hospital_stay_min"])


def _cut(segs: list[tuple[int, int]], holes: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """일하는 구간에서 휴게 가능한 구멍(병원 체류)을 뺀다."""
    for hs, he in holes:
        nxt = []
        for s, e in segs:
            if he <= s or e <= hs:
                nxt.append((s, e))
                continue
            if s < hs:
                nxt.append((s, hs))
            if he < e:
                nxt.append((he, e))
        segs = nxt
    return segs


def slot(busy: Iterable[tuple[int, int]], worker: dict,
         holes: Iterable[tuple[int, int]] = ()) -> int | None:
    """일하는 구간(busy: [(시작, 끝)], 이동 포함)과 겹치지 않는 가장 이른 휴게 시작. 없으면 None.
    휴게가 0분이면 언제나 가능하므로 휴게창 시작을 돌려준다.
    holes: busy 안에서 휴게를 쓸 수 있는 구간(병원 체류, wait_hole). 휴게 판단에만 쓴다."""
    lo, hi, dur = window(worker)
    if dur <= 0:
        return lo
    busy = _cut([(int(s), int(e)) for s, e in busy], holes)
    # 근무시간 경계는 보지 않는다(예전 고정 휴게와 같은 의미: 근무 밖 휴게는 일과 겹치지 않으면 지켜진 것).
    # 유연 휴게창은 apply_break_window 가 근무시간 안일 때만 만든다.
    segs = sorted((int(s), int(e)) for s, e in busy if e > s)
    for b in [lo] + [e for _, e in segs if lo < e <= hi]:
        if all(not (s < b + dur and b < e) for s, e in segs):
            return b
    return None


def label(worker: dict) -> str:
    """화면용: '12:00부터 60분' 또는 '12:00~14:00 중 60분'."""
    lo, hi, dur = window(worker)
    hm = lambda m: f"{m // 60:02d}:{m % 60:02d}"  # noqa: E731
    if hi == lo:
        return f"{hm(lo)}부터 {dur}분"
    return f"{hm(lo)}~{hm(hi + dur)} 중 {dur}분"


def setting_label(break_start: int, break_minutes: int, shift_start: int, shift_end: int) -> str:
    """인력 설정(휴게 시작·길이)이 계산에서 어떻게 쓰이는지 화면용 말로.

    계산과 같은 판단(planner.data.apply_break_window)을 쓴다: 규정 창(12~14시) 안이면 '12:00~14:00 중 60분'
    (엔진이 비는 시각을 고름), 창 밖이면 '15:00부터 60분'(고정, 개별 계약)."""
    from planner.data import apply_break_window, break_rule
    if int(break_minutes) <= 0:
        return "휴게 없음(반일 근무)"
    w = {"break_start_min": int(break_start), "break_minutes": int(break_minutes),
         "shift_start_min": int(shift_start), "shift_end_min": int(shift_end)}
    if break_rule()[2]:
        w = apply_break_window([w])[0]
    return label(w)
