"""병원동행 근무시간 대책 비교(2026-12-03, 업무 시나리오 빈틈 6).

병원동행 대부분이 '누가 맡아도 불가능'(근무 9~18시, 휴게 12~14시 중 1시간, 대중교통 이동)이다.
동행 가능 인력의 근무시간만 바꾸면 무엇이 달라지는지 계산한다. 8시 출근은 규정상 아직 불가라 넣지 않는다.
19·20시 퇴근은 규정 확인 전이라 '확인 필요'로 표시한다.

두 가지를 센다.
  1) 구조: 병원동행 요청마다 '빈 일정의 동행 인력 혼자로도 불가능'한지(planner.diagnose.alone_check)
  2) 실제 배정: 근거리(빠름, 30일 전체)와 AI(--ai-days 로 고른 날만) 배정 건수·고유 인원·병원동행 배정

    python -m tools.escort_shift_options                # 30일, 근거리
    python -m tools.escort_shift_options --ai-days 2026-12-03 2026-12-04
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DATA = ROOT / "data" / "processed"

# (이름, 근무 시작, 근무 끝, 적용 범위: 'half' 동행 인력 절반 / 'all' 전원, 규정 상태)
OPTIONS = [
    ("지금 (9~18시)", 540, 1080, "none", "규정 안"),
    ("동행 인력 절반 10~19시", 600, 1140, "half", "19시 퇴근 확인 필요"),
    ("동행 인력 전원 10~19시", 600, 1140, "all", "19시 퇴근 확인 필요"),
    ("동행 인력 절반 11~20시", 660, 1200, "half", "20시 퇴근 확인 필요"),
    ("동행 인력 절반 9~19시(1시간 연장)", 540, 1140, "half", "연장근무·인건비 증가"),
]


def apply_option(instance: dict, start: int, end: int, scope: str) -> dict:
    """동행 가능 인력 근무시간을 바꾼 새 instance. 휴게창(12~14시)은 그대로, 하루 최대 근무는 근무 길이 − 휴게."""
    if scope == "none":
        return instance
    esc = sorted(w["worker_id"] for w in instance["workers"] if "hospital_escort" in (w.get("skills") or []))
    pick = set(esc[::2]) if scope == "half" else set(esc)
    workers = []
    for w in instance["workers"]:
        w = dict(w)
        if w["worker_id"] in pick:
            w["shift_start_min"], w["shift_end_min"] = start, end
            w["max_work_minutes"] = end - start - int(w.get("break_minutes") or 0)
        workers.append(w)
    return dict(instance, workers=workers)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ai-days", nargs="*", default=[])
    ap.add_argument("--ai-seconds", type=int, default=8)
    ap.add_argument("--out", default=str(ROOT / "docs" / "reports" / "escort_shift_options.md"))
    a = ap.parse_args(argv)

    from planner.baseline import _travel_map, nearest
    from planner.data import load_day, service_dates, worker_transit_share
    from planner.diagnose import alone_check
    from planner.optimize import optimize
    from planner.travel_modes import worker_travels
    from verifier import verify

    dates = service_dates(DATA)
    share = worker_transit_share()
    struct = {o[0]: Counter() for o in OPTIONS}
    near = {o[0]: Counter() for o in OPTIONS}
    ai = {o[0]: Counter() for o in OPTIONS}
    n_escort = 0
    for d in dates:
        base = load_day(DATA, d, travel=None, transit_share=share).as_instance()
        esc = [r for r in base["requests"] if r["service_type"] == "hospital_escort"]
        n_escort += len(esc)
        for name, s, e, scope, _rule in OPTIONS:
            inst = apply_option(base, s, e, scope)
            tm = _travel_map(inst["travel"])
            wt = worker_travels(inst, tm)
            for r in esc:
                struct[name][alone_check(r, inst["workers"], tm, wt).cause] += 1
            for tag, store, run in (("near", near, lambda i: nearest(i)),
                                    ("ai", ai, lambda i: optimize(i, time_limit_sec=a.ai_seconds))):
                if tag == "ai" and d not in a.ai_days:
                    continue
                res = run(inst)
                if not verify(inst, res.assignments).ok:
                    raise SystemExit(f"{d} {name} {tag}: 검증 실패 — 결과를 쓰지 않는다")
                by = {r["request_id"]: r for r in inst["requests"]}
                store[name]["days"] += 1
                store[name]["assigned"] += len(res.assignments)
                store[name]["people"] += len({by[x["request_id"]]["beneficiary_id"] for x in res.assignments})
                store[name]["escort"] += sum(1 for x in res.assignments
                                             if by[x["request_id"]]["service_type"] == "hospital_escort")
        print(d, flush=True)

    causes = [("CAPACITY", "혼자라면 가능"), ("BREAK", "점심 휴게"), ("BEFORE_SHIFT", "근무 시작 전"),
              ("AFTER_SHIFT", "근무 끝 넘김"), ("WINDOW", "시간창·예약")]
    L = ["# 병원동행 근무시간 대책 비교", "",
         f"가상 데이터 {len(dates)}일, 병원동행 요청 {n_escort}건. 휴게는 12~14시 중 1시간, 인력 이동은 대중교통 기준.",
         "8시 출근은 규정상 아직 불가라 넣지 않았다. 숫자는 `python -m tools.escort_shift_options` 계산값이다.", "",
         "## 1. 구조: 빈 일정의 동행 인력 혼자로도 불가능한 병원동행", "",
         "| 대책 | 규정 | " + " | ".join(k for _, k in causes) + " | 누가 맡아도 불가능 |",
         "|---|---|" + "---|" * (len(causes) + 1)]
    for name, *_x, rule in OPTIONS:
        c = struct[name]
        imp = n_escort - c["CAPACITY"]
        L.append(f"| {name} | {rule} | " + " | ".join(str(c[k]) for k, _ in causes) + f" | **{imp}** ({imp / n_escort:.0%}) |")
    L += ["", "## 2. 실제 배정 — 근거리, 30일 하루 평균", "",
          "| 대책 | 배정 건수 | 돌봄받은 어르신 | 병원동행 배정 |", "|---|---|---|---|"]
    for name, *_x in OPTIONS:
        c = near[name]
        L.append(f"| {name} | {c['assigned'] / c['days']:.1f} | {c['people'] / c['days']:.1f} | {c['escort'] / c['days']:.2f} |")
    if a.ai_days:
        L += ["", f"## 3. 실제 배정 — AI 최적화({a.ai_seconds}초), {', '.join(a.ai_days)} 합계", "",
              "| 대책 | 배정 건수 | 돌봄받은 어르신 | 병원동행 배정 |", "|---|---|---|---|"]
        for name, *_x in OPTIONS:
            c = ai[name]
            L.append(f"| {name} | {c['assigned']} | {c['people']} | {c['escort']} |")
    L += ["", "## 읽는 법", "",
          "- '점심 휴게'는 동행이 길어 12~14시 휴게창을 통째로 덮는 경우다. 근무시간을 옮겨도 휴게창은 그대로라 줄지 않는다.",
          "  병원 체류 중 휴게는 인정한다(2026-12-07 기관 인정, config break_rule.in_hospital_wait).",
          "- '근무 시작 전'은 9시 전 픽업이다. 8시 출근이 가능해지기 전에는 늦게 출근해도 줄지 않는다.",
          "- 늦게 출근하면 오전 가사지원을 맡을 인력이 줄어 전체 어르신 수가 줄 수 있다. 2절·3절에서 함께 본다.",
          "- 19·20시 퇴근과 연장근무는 규정·인건비 확인이 먼저다."]
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text("\n".join(L) + "\n", encoding="utf-8")
    print("저장:", a.out)


if __name__ == "__main__":
    main()
