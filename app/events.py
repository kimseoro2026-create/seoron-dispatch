"""취소·지연 대응 (W07) — 확정된 하루 일정에 취소·지연을 등록하면 바뀔 일정을 먼저 보여주고, 담당자가 적용한다.

PRD FR-29(실제 발생 시각·접수 시각 기록), FR-30(진행 중 보호, 비워진 시간만 다시 계산),
FR-31(영향받는 어르신·인력과 필요한 확인), FR-32(대체 요청 없음/자료 부족/경로 불명/시간 충돌 구분, 자동 파견·메시지 없음).

2026-12-09 화면 개편: 위에 탭 두 개(돌봄 요청·매칭 화면과 같은 폴더 탭, 제목·탭 줄 고정).
- 취소·지연 목록: 처리 전(확정 일정이 지금 요청·근무와 안 맞는 건)과 처리 끝(등록해 바뀐 기록). 기본 정렬 긴급순.
  처리 전 줄의 '등록하러 가기' → 등록 탭에 그 요청을 골라 둔다.
- 취소·지연 등록: ① 무슨 일 → ② 바뀔 일정 계산·확인 → ③ 적용하고 기록(요청 접수 탭과 같은 번호 단계).
  적용하면 최종 확인 + 바뀐 일정 카드 → '확인하고 목록에서 보기' → 목록의 그 건에 빨간 표시.
- 다른 화면에서 ev_goto(요청번호 목록)·ev_goto_note 를 넣고 오면 목록의 그 건으로 바로 간다.
"""
from __future__ import annotations

import datetime as dt
import html
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from planner.replan import (KIND_CANCEL, KIND_DELAY, KIND_EXTEND, KIND_KO, REFILL_REASON_KO, event_id,
                            plan_event)
from store import Store
from app._auth import actor_input  # noqa: E402
from app._combine import folder_tab_css  # noqa: E402
from app._ui import violation_frame  # noqa: E402

DATA = ROOT / "data" / "processed"
KST = ZoneInfo("Asia/Seoul")
SERVICE_KO = {"hospital_escort": "병원동행", "household_support": "가사지원"}
REASONS = ["대상자 요청", "건강 상태 변화", "병원 사정(대기·검사 길어짐)", "교통·이동", "인력 사정", "기타"]
TABS = ["취소·지연 목록", "취소·지연 등록"]
SORTS = ["긴급순", "돌봄 시작순", "접수순", "영향 큰 순"]
KIND_CHIP = {KIND_CANCEL: ("#fbeaf0", "#72243e"), KIND_DELAY: ("#faeeda", "#633806"),
             KIND_EXTEND: ("#eeedfe", "#3c3489"), "check": ("#f1efe8", "#444441")}

store = Store()
_ss = st.session_state

# ── 다른 화면·버튼에서 넘어온 값(탭 위젯을 그리기 전에 바꾼다) ─────────────────────
_goto = _ss.pop("ev_goto", None)              # 목록에서 빨갛게 보일 요청번호들
_goto_note = _ss.pop("ev_goto_note", "")
if _goto:
    _ss["ev_tab"] = TABS[0]
_tab_next = _ss.pop("ev_tab_next", None)
if _tab_next:
    _ss["ev_tab"] = _tab_next
_ss.setdefault("ev_tab", TABS[0])
_ss.setdefault("ev_sort", SORTS[0])

st.title("취소·지연 대응",
         help="확정된 일정에 취소나 지연이 생기면 여기에 등록합니다. 바뀔 일정을 먼저 보여 주고, 담당자가 '적용'을 눌러야 바뀝니다. "
              "이미 시작한 돌봄은 지키고, 비워진 시간만 다시 맞춥니다. 어르신·인력에게 알림을 보내지 않습니다(연락은 담당자가 합니다).")


def _hhmm(m) -> str:
    return "" if m is None else f"{int(m) // 60:02d}:{int(m) % 60:02d}"


def _mins(t: dt.time) -> int:
    return t.hour * 60 + t.minute


def _md(d: str) -> str:
    x = dt.date.fromisoformat(d[:10])
    return f"{x.month}/{x.day}({'월화수목금토일'[x.weekday()]})"


def _tip(text: str) -> str:
    return f"<span class='ev-tip'>?<span class='bx'>{html.escape(text)}</span></span>"


def _tip_r(text: str) -> str:
    return f"<span class='ev-tip r'>?<span class='bx'>{html.escape(text)}</span></span>"


@st.cache_data(show_spinner=False)
def _dates() -> list[str]:
    from planner.data import operating_dates
    return operating_dates(DATA)


def _instance(date: str):
    from planner.data import load_day
    return load_day(DATA, date, **store.day_inputs(date))


dates = _dates()
today = dt.datetime.now(KST).date().isoformat()
_today_pick = next((d for d in dates if d >= today), dates[-1])
if _ss.get("event_date") not in dates:
    _ss["event_date"] = _today_pick


def _shift_date(step: int) -> None:
    i = dates.index(_ss["event_date"]) + step
    _ss["event_date"] = dates[max(0, min(len(dates) - 1, i))]
    _ss.pop("ev_done", None)


def _pick_reg_date() -> None:
    """등록 칸의 달력에서 고른 날 → 화면 날짜도 그날로(목록·요청이 그날 기준으로 바뀜)."""
    d = (_ss.get("ev_reg_date") or dt.date.fromisoformat(_today_pick)).isoformat()
    _ss["event_date"] = d if d in dates else next((x for x in dates if x >= d), dates[-1])
    _ss.pop("ev_done", None)


def _to_today() -> None:
    _ss["event_date"] = _today_pick
    _ss.pop("ev_done", None)


# 날짜 줄: 제목 아래·탭 위(돌봄·배정 승인 화면과 같은 자리). 왼쪽 바 '보기 설정'은 없앴다(2026-12-09 사용자 요청).
with st.container(key="ev_date_row", horizontal=True, vertical_alignment="center"):
    _i = dates.index(_ss["event_date"])
    st.button("‹ 전날", key="ev_prev", on_click=_shift_date, args=(-1,), disabled=_i == 0)
    with st.container(key="ev_date_box", width=230):
        st.selectbox("날짜", dates, key="event_date", label_visibility="collapsed",
                     format_func=lambda d: f"{d} ({'월화수목금토일'[dt.date.fromisoformat(d).weekday()]})")
    st.button("다음날 ›", key="ev_next", on_click=_shift_date, args=(1,), disabled=_i == len(dates) - 1)
    st.button("오늘", key="ev_today", on_click=_to_today, disabled=_ss["event_date"] == _today_pick)
date = _ss["event_date"]

inst = _instance(date)
by_id = {r["request_id"]: r for r in inst.requests}
confirmed = store.confirmed(date)
conf_by = {c["request_id"]: c for c in confirmed}
version = store.schedule_version(date)

from app._names import elder_label, elder_names, worker_label, worker_names  # noqa: E402

_enames = elder_names(store)
_wnames = worker_names(store)
_all_req = {q["request_id"]: q for q in store.requests() if q.get("service_date") == date}

# ── 이 화면 모양: 폴더 탭(고정) · 물음표 설명 · 목록 줄 · 번호 단계 · 최종 카드 ───────────────
st.markdown(folder_tab_css("ev_tab"), unsafe_allow_html=True)
st.markdown("""<style>
[data-testid='stMainBlockContainer'] > [data-testid='stVerticalBlock'] > div:has(> div.st-key-ev_date_row)
  {position:sticky;top:117px;z-index:899;padding-top:16px;margin-top:-16px;background:#f3f5f9;gap:8px;
   box-shadow:0 0 0 100vmax #f3f5f9;clip-path:inset(-20px -100vmax 0 -100vmax);}
div.st-key-ev_date_row button {min-height:40px;padding:0 14px;background:#fff;}
div.st-key-ev_date_row button p {font-size:0.92rem;color:#1f2a44;}
[data-testid='stMainBlockContainer'] > [data-testid='stVerticalBlock'] > div.st-key-ev_tab
  {position:sticky;top:173px;z-index:898;padding-top:16px;margin-top:-16px;background:#f3f5f9;
   box-shadow:0 0 0 100vmax #f3f5f9;clip-path:inset(-20px -100vmax 0 -100vmax);}
.ev-tip {position:relative;display:inline-flex;align-items:center;justify-content:center;width:18px;height:18px;margin-left:6px;
  border-radius:50%;background:#eef0f3;color:#5b6475;font-size:0.72rem;font-weight:700;cursor:help;vertical-align:middle;}
.ev-tip .bx {display:none;position:absolute;z-index:1000;left:0;top:130%;width:300px;background:#1f2937;
  color:#fff;font-size:0.8rem;font-weight:400;line-height:1.5;padding:9px 11px;border-radius:8px;white-space:normal;}
.ev-tip:hover .bx {display:block;}
.ev-tip.r .bx {left:auto;right:0;}
.ev-kp {border:1px solid #d8dbe2;border-radius:8px;background:#fff;padding:4px 12px;display:flex;align-items:baseline;gap:8px;
  white-space:nowrap;}
.ev-kp .k {font-size:0.85rem;color:#5b6475;font-weight:600;display:flex;align-items:center;gap:4px;}
.ev-kp .v {font-size:1.15rem;font-weight:800;color:#1f2a44;line-height:1.5;}
.ev-kp .v small {font-size:0.82rem;font-weight:700;color:#5b6475;margin-left:2px;}
.ev-hd {font-size:0.82rem;color:#5b6475;font-weight:600;border-bottom:1px solid #d8dbe2;padding:4px 0 6px;}
.ev-c {font-size:0.92rem;color:#1f2937;}
.ev-chip {display:inline-block;border-radius:6px;padding:2px 8px;font-size:0.8rem;font-weight:600;white-space:nowrap;}
.ev-st0 {color:#a32d2d;font-weight:700;font-size:0.88rem;}
.ev-st1 {color:#0f6e56;font-weight:700;font-size:0.88rem;}
.ev-sub {color:#5b6475;font-size:0.78rem;}
[class*='st-key-evrow_'] {border-bottom:1px solid #eef0f3;padding:8px 6px;border-radius:0;}
[class*='st-key-evrow_'] [data-testid='stMarkdownContainer'] {margin-bottom:0 !important;}
.ev-st1, .ev-sub {line-height:1.35;}
[class*='st-key-evrow_'] button {min-height:0 !important;padding:3px 10px !important;white-space:nowrap;}
[class*='st-key-evrow_'] button p {font-size:0.82rem !important;white-space:nowrap;}
[class*='st-key-ev_go_'] button {background:#fbf1cf !important;border:1.5px solid #c9a227 !important;}
[class*='st-key-ev_go_'] button p {color:#6b5605 !important;font-weight:700;}
[class*='st-key-ev_go_'] button:hover {background:#f7e6ad !important;}
.ev-hit-tag {display:inline-block;border:1.5px solid #a32d2d;color:#a32d2d;background:#fff;border-radius:6px;
  padding:2px 10px;font-size:0.82rem;font-weight:700;margin:2px 0 6px;}
[class*='st-key-evstep'] {position:relative;margin-left:46px;width:calc(100% - 46px) !important;box-sizing:border-box;
  overflow:visible !important;border-radius:10px;border:1px solid #d8dbe2 !important;background:#fff;}
[class*='st-key-evstep']::before {position:absolute;left:-47px;top:10px;width:30px;height:30px;border-radius:50%;
  display:flex;align-items:center;justify-content:center;font-weight:700;font-size:0.9rem;box-sizing:border-box;}
[class*='st-key-evstep']::after {content:'';position:absolute;left:-33px;top:46px;bottom:-22px;border-left:2px dashed #cfd4dc;}
[class*='st-key-evstep'] [role='radiogroup'] > div {gap:8px;}
[class*='st-key-evstep'] [data-testid='stRadioOption'] {border:1px solid #d8dbe2;border-radius:999px;padding:5px 16px 5px 10px;
  margin:0 !important;background:#fff;cursor:pointer;}
[class*='st-key-evstep'] [data-testid='stRadioOption']:has(input:checked) {border-color:#1b2a55;background:#eef1f7;}
[class*='st-key-evstep'] [data-testid='stRadioOption']:has(input:checked) p {color:#1b2a55;font-weight:700;}
.ev-h {font-size:1rem;font-weight:700;color:#1f2937;margin-bottom:2px;}
[data-testid='stHorizontalBlock']:has(> [data-testid='stColumn'] .st-key-ev_final) {margin-left:46px;width:calc(100% - 46px) !important;align-items:stretch;}
div.st-key-ev_final {height:100%;border:2px solid #1b2a55;border-radius:10px;padding:16px 18px;background:#fff;}
div.st-key-ev_card {height:100%;border:1px solid #d8dbe2;border-radius:10px;padding:14px 16px;background:#fff;}
.ev-fh {font-size:1.1rem;font-weight:800;color:#1b2a55;margin-bottom:4px;}
.ev-tb {width:100%;border-collapse:collapse;font-size:0.95rem;}
.ev-tb th {width:120px;text-align:left;font-weight:600;color:#5b6475;padding:7px 8px;border-bottom:1px solid #eef0f3;background:none;vertical-align:top;}
.ev-tb td {padding:7px 8px;border-bottom:1px solid #eef0f3;color:#1f2937;font-weight:600;}
.ev-cd-h {display:flex;align-items:center;gap:8px;margin-bottom:10px;}
.ev-cd-h b {font-size:1.05rem;color:#1f2937;}
.ev-cd-h .bd {background:#fbf1cf;color:#6b5605;border:1px solid #c9a227;border-radius:6px;padding:1px 8px;font-size:0.8rem;font-weight:600;}
.ev-cd-h .id {color:#5b6475;font-size:0.85rem;}
.ev-cd {width:100%;border-collapse:collapse;font-size:0.9rem;}
.ev-cd th {background:#f6f7f9;text-align:left;font-weight:600;color:#5b6475;padding:7px 9px;border:1px solid #eef0f3;}
.ev-cd td {padding:7px 9px;border:1px solid #eef0f3;color:#1f2937;}
.ev-cd .x {color:#a32d2d;font-weight:700;} .ev-cd .y {color:#0f6e56;font-weight:700;} .ev-cd .s {color:#8a93a3;}
.ev-cd-f {font-size:0.82rem;color:#5b6475;margin-top:8px;}
.ev-card-h {font-size:1.05rem;font-weight:800;color:#1f2937;margin-bottom:6px;}
.ev-card-l {font-size:0.92rem;color:#3d4350;line-height:1.75;}
div.st-key-ev_back button {background:#1b2a55 !important;border-color:#1b2a55 !important;min-height:44px;}
div.st-key-ev_back button p {color:#fff !important;font-weight:700;font-size:1rem;}
</style>""", unsafe_allow_html=True)
st.segmented_control("보기", TABS, key="ev_tab", label_visibility="collapsed")
tab = _ss.get("ev_tab") or TABS[0]


def _chip(kind: str, minutes: int | None = None) -> str:
    bg, fg = KIND_CHIP.get(kind, KIND_CHIP["check"])
    word = {KIND_CANCEL: "취소", KIND_DELAY: "시작 지연", KIND_EXTEND: "진행 중 연장"}.get(kind, "확인 필요")
    if minutes and kind in (KIND_DELAY, KIND_EXTEND):
        word += f" {minutes}분"
    return f"<span class='ev-chip' style='background:{bg};color:{fg}'>{word}</span>"


@st.cache_data(show_spinner=False)
def _base_requests(day: str) -> dict:
    """그날 원래 요청(취소로 빠진 것도 포함) — 취소한 뒤에도 어르신 이름을 찾으려고 쓴다."""
    from planner.data import load_day
    return {r["request_id"]: {k: r.get(k) for k in ("beneficiary_id", "service_type", "earliest_start_min")}
            for r in load_day(DATA, day).requests}


def _who(rid: str) -> str:
    r = next((x for x in (by_id.get(rid), _all_req.get(rid), _base_requests(date).get(rid))
              if x and x.get("beneficiary_id")), {})
    svc = SERVICE_KO.get(r.get("service_type"), "")
    name = elder_label(r["beneficiary_id"], _enames).split("(")[0] if r.get("beneficiary_id") else "-"
    return f"{name} · {svc}" if svc else name


def _rows() -> list[dict]:
    """목록 줄: 처리 전(확정 일정이 지금 요청·근무와 안 맞음)과 처리 끝(등록해 바뀐 기록)."""
    from store.impact import confirmed_conflicts
    out = []
    cancelled = set(store.cancelled_ids(date))
    seen = set()
    for b in confirmed_conflicts(store, DATA, [date]):
        rid = b.get("request_id")
        if not rid or rid in seen:
            continue
        seen.add(rid)
        c = conf_by.get(rid) or {}
        out.append({"rid": rid, "pending": True, "kind": KIND_CANCEL if rid in cancelled else "check",
                    "minutes": None, "start": c.get("arrive_min"), "worker": c.get("worker_id"),
                    "received": None, "changes": 0, "when": None,
                    "why": "돌봄 요청에서 취소됨 · 확정 일정이 남아 있음" if rid in cancelled else b.get("message") or ""})
    evs = store.events(date)
    ev_ids = {e["request_id"] for e in evs}
    for rid in sorted(cancelled - seen - ev_ids):          # 돌봄 요청에서 취소됐는데 빈자리 확인 전
        q = _all_req.get(rid) or by_id.get(rid) or {}
        seen.add(rid)
        out.append({"rid": rid, "pending": True, "kind": KIND_CANCEL, "minutes": None,
                    "start": q.get("earliest_start_min"), "worker": None, "received": None, "changes": 0,
                    "when": None, "why": "돌봄 요청에서 취소됨 · 빈자리에 다른 요청을 넣을 수 있는지 확인"})
    for e in evs:
        ch = e["result"].get("changes", [])
        me = next((x for x in ch if x.get("request_id") == e["request_id"]), {})
        out.append({"rid": e["request_id"], "pending": False, "kind": e["kind"], "minutes": e.get("minutes"),
                    "start": me.get("arrive_before") if me else (by_id.get(e["request_id"]) or {}).get("earliest_start_min"),
                    "worker": me.get("worker_before"), "received": e.get("received_at") or "",
                    "changes": len(ch), "when": (e.get("received_at") or "")[:10], "why": e.get("reason_code") or ""})
    return out


def _sorted(rows: list[dict], how: str) -> list[dict]:
    big = 10 ** 6
    if how == "돌봄 시작순":
        return sorted(rows, key=lambda r: (r["start"] if r["start"] is not None else big, r["rid"]))
    if how == "접수순":           # 최근에 들어온 것 먼저, 아직 등록 안 한 건은 맨 위
        done = sorted((r for r in rows if not r["pending"]), key=lambda r: r["received"], reverse=True)
        return [r for r in rows if r["pending"]] + done
    if how == "영향 큰 순":
        return sorted(rows, key=lambda r: (-r["changes"], not r["pending"], r["start"] if r["start"] is not None else big))
    # 긴급순: 처리 전 먼저, 그 안에서 돌봄 시작이 가까운 순
    return sorted(rows, key=lambda r: (not r["pending"], r["start"] if r["start"] is not None else big, r["rid"]))


def _go_register(rid: str, kind: str) -> None:
    _ss["ev_tab_next"] = TABS[1]
    _ss["ev_pick"] = rid
    _ss["ev_kind_pick"] = KIND_KO[kind] if kind in KIND_KO else KIND_KO[KIND_CANCEL]
    _ss.pop(f"proposal_{date}", None)
    _ss.pop("ev_done", None)


def _go_status_list(rid: str, kind: str) -> None:
    """오늘의 현황 › 일정 목록으로: 취소는 '취소', 지연·연장은 '확정'으로 걸러 그 건을 보여 준다(2026-12-09)."""
    _ss["status_date"] = date
    _ss["status_goto_list"] = {"filter": "취소" if kind == KIND_CANCEL else "확정", "focus": rid}
    st.switch_page("status_board.py")


def _scroll_to(key: str) -> None:
    components.html("<script>(function(){const d=window.parent.document;let n=0;const t=setInterval(function(){"
                    f"const e=d.querySelector('.st-key-{key}');if(e||++n>40){{clearInterval(t);if(e){{e.scrollIntoView("
                    "{block:'start'});let p=e.parentElement;while(p&&p.scrollHeight<=p.clientHeight)p=p.parentElement;"
                    "if(p)p.scrollTop-=190;}}}},150);})();</script>", height=0)


# ── 탭 1: 취소·지연 목록 ─────────────────────────────────────────────────────
@st.cache_data(ttl=60, show_spinner=False)
def _conflict_ids(d: str, sig: tuple) -> tuple[str, ...]:
    """그날 확정 일정 중 지금 요청·근무와 안 맞는 요청번호(검증기). sig 가 바뀌면 다시 센다."""
    from store.impact import confirmed_conflicts
    return tuple(sorted({b["request_id"] for b in confirmed_conflicts(store, DATA, [d]) if b.get("request_id")}))


def _day_marks(d: str) -> list[tuple[str, str]]:
    """달력 칸의 표시: 처리 전 · 취소 · 지연·연장 건수(목록의 숫자 카드와 같은 셈)."""
    if d == date:
        rows = _ROWS_NOW or _rows()
        pend = sum(1 for r in rows if r["pending"])
        cx = sum(1 for r in rows if r["kind"] == KIND_CANCEL)
        dl = sum(1 for r in rows if r["kind"] in (KIND_DELAY, KIND_EXTEND))
    else:
        evs = store.events(d)
        ev_ids = {e["request_id"] for e in evs}
        cancelled = set(store.cancelled_ids(d))
        conf = store.confirmed(d)
        bad = set(_conflict_ids(d, tuple(sorted((c["request_id"], c["worker_id"], c.get("arrive_min")) for c in conf))
                                + tuple(sorted(cancelled)))) if conf else set()
        pend_ids = bad | (cancelled - ev_ids)
        pend = len(pend_ids)
        cx = len(pend_ids & cancelled) + sum(1 for e in evs if e["kind"] == KIND_CANCEL)
        dl = sum(1 for e in evs if e["kind"] in (KIND_DELAY, KIND_EXTEND))
    return [(f"처리 전 {pend}", "pd")] * bool(pend) + [(f"취소 {cx}", "cx")] * bool(cx) + [(f"지연 {dl}", "dl")] * bool(dl)


def _pick_day(d: str) -> None:
    _ss["event_date"] = d
    _ss.pop("ev_done", None)


_ROWS_NOW: list[dict] = []


def _tab_list() -> None:
    rows = _rows()
    _ROWS_NOW[:] = rows
    hit = set(_goto or [])
    n_pend = sum(1 for r in rows if r["pending"])
    n_cx = sum(1 for r in rows if r["kind"] == KIND_CANCEL)
    n_dl = sum(1 for r in rows if r["kind"] in (KIND_DELAY, KIND_EXTEND))
    n_done = sum(1 for r in rows if not r["pending"])
    kp = st.columns(4)
    for col, (k, v, tip) in zip(kp, [
            ("처리 전", n_pend, "확정 일정이 지금 요청이나 근무와 맞지 않아 담당자가 등록해야 하는 건"),
            ("취소", n_cx, "처리 전·처리 끝을 합친 취소 건수"),
            ("지연·연장", n_dl, "시작 지연과 진행 중 연장을 합친 건수"),
            ("처리 끝", n_done, "등록해서 일정이 바뀐 기록")]):
        col.markdown(f"<div class='ev-kp'><div class='k'>{k}{_tip(tip)}</div><div class='v'>{v}<small>건</small></div></div>",
                     unsafe_allow_html=True)
    st.space("small")                                     # 숫자 카드와 정렬 단추 사이를 띄운다
    s1, s2 = st.columns([3, 1], vertical_alignment="center")
    with s1:
        st.segmented_control("정렬", SORTS, key="ev_sort", label_visibility="collapsed")
    s2.markdown(f"<div style='text-align:right;font-size:0.85rem;color:#5b6475'>{_md(date)} · 확정 {len(confirmed)}건"
                + _tip_r("긴급순: 처리 전 먼저, 그 안에서 돌봄 시작이 가까운 순. 접수순: 최근에 등록한 순. "
                       "영향 큰 순: 바뀐 일정이 많은 순.") + "</div>", unsafe_allow_html=True)
    from app._calendar import month_calendar
    month_calendar("ev_cal", date, dates, today, _day_marks, _pick_day,
                   legend=[("처리 전", "pd"), ("취소", "cx"), ("지연·연장", "dl")])
    if not rows:
        st.info(f"{_md(date)}에는 처리할 취소·지연도, 등록한 기록도 없습니다. 새로 생기면 '취소·지연 등록' 탭에서 넣으세요.")
        return
    if hit:
        st.markdown(f"<span class='ev-hit-tag'>{html.escape(_goto_note or '찾아온 자리')}</span>", unsafe_allow_html=True)
    W = [1.1, 2.2, 1.6, 1.0, 1.3, 2.0, 1.5]
    hd = st.columns(W)
    for col, t in zip(hd, ["요청", "어르신 · 서비스", "종류", "돌봄 시작", "돌보미", "상태", ""]):
        col.markdown(f"<div class='ev-hd'>{t}</div>", unsafe_allow_html=True)
    first_hit = None
    for i, r in enumerate(_sorted(rows, _ss.get("ev_sort") or SORTS[0])):
        key = f"evrow_{i}"
        if r["rid"] in hit:
            st.markdown(f"<style>.st-key-{key} {{border:2px solid #a32d2d !important;border-radius:8px !important;"
                        "background:#fff5f5;}</style>", unsafe_allow_html=True)
            first_hit = first_hit or key
        with st.container(key=key):
            c = st.columns(W, vertical_alignment="center")
            c[0].markdown(f"<div class='ev-c'><b>{html.escape(r['rid'])}</b></div>", unsafe_allow_html=True)
            c[1].markdown(f"<div class='ev-c'>{html.escape(_who(r['rid']))}</div>", unsafe_allow_html=True)
            c[2].markdown(_chip(r["kind"], r["minutes"]) + (_tip(r["why"]) if r["why"] else ""), unsafe_allow_html=True)
            c[3].markdown(f"<div class='ev-c'>{_hhmm(r['start']) or '-'}</div>", unsafe_allow_html=True)
            c[4].markdown(f"<div class='ev-c'>{html.escape(worker_label(r['worker'], _wnames)) if r['worker'] else '-'}</div>",
                          unsafe_allow_html=True)
            if r["pending"]:
                c[5].markdown("<div class='ev-st0'>처리 전</div>", unsafe_allow_html=True)
                c[6].button("등록하러 가기 →", key=f"ev_go_{i}", on_click=_go_register,
                            args=(r["rid"], r["kind"] if r["kind"] in KIND_KO else KIND_CANCEL))
            else:
                c[5].markdown(f"<div class='ev-st1'>처리 완료</div><div class='ev-sub'>{_md(r['when'])} 바뀜 · 일정 {r['changes']}건</div>",
                              unsafe_allow_html=True)
                c[6].button("돌봄 목록에서 보기", key=f"ev_list_{i}", on_click=_go_status_list,
                            args=(r["rid"], r["kind"]))
    if first_hit:
        _scroll_to(first_hit)
    st.caption("같은 이벤트를 다시 적용하면 한 번만 반영됩니다. 30일 동안 취소·지연이 생기는 상황의 효과는 "
               "'돌봄·배정 승인' 아래 '취소·지연이 생겼을 때(30일 재생 실험)'에서 봅니다.")


# ── 탭 2: 취소·지연 등록 ─────────────────────────────────────────────────────
def _step(i: int, title: str, tip: str = ""):
    box = st.container(border=True, key=f"evstep{i}")
    box.markdown(f"<div class='ev-h'>{html.escape(title)}{_tip(tip) if tip else ''}</div>", unsafe_allow_html=True)
    return box


def _back_to_list(rid: str, note: str) -> None:
    _ss["ev_goto"] = [rid]
    _ss["ev_goto_note"] = note
    _ss["ev_tab_next"] = TABS[0]
    _ss.pop("ev_done", None)


def _final(done: dict) -> None:
    """적용한 뒤: 왼쪽 최종 확인 · 오른쪽 바뀐 일정 카드 · '확인하고 목록에서 보기'."""
    ev, changes = done["ev"], done["changes"]
    fin, card = st.columns([1, 1.6], gap="medium")
    with card, st.container(key="ev_card"):
        # 요청 카드와 같은 표 모양: 항목 · 전 · 후 (2026-12-09 사용자 요청)
        def _slot(w, m):
            return f"{worker_label(w, _wnames)} {_hhmm(m)}" if w else ""

        def _nm(c):
            return elder_label(c["beneficiary_id"], _enames).split("(")[0]

        trs = [("어르신", f"<b>{html.escape(_who(done['rid']))}</b>", "<span class='s'>같음</span>")]
        for c in sorted(changes, key=lambda c: c["request_id"] != done["rid"]):
            b, a = _slot(c["worker_before"], c["arrive_before"]), _slot(c["worker_after"], c["arrive_after"])
            if c["request_id"] == done["rid"]:
                label, pre = "돌보미 · 시각", ""
            elif not c["worker_before"]:
                label, pre = "빈 시간에 넣은 요청", f"{c['request_id']} {_nm(c)} · "
            else:
                label, pre = "함께 바뀐 일정", f"{c['request_id']} {_nm(c)} · "
            if not a:
                after = f"<span class='x'>빠짐({html.escape(c['kind'])})</span>"
            elif not b:
                after = f"<span class='y'>{html.escape(pre + a)}</span>"
            else:
                after = f"<span class='y'>{html.escape(pre + a)}</span> <span class='s'>({html.escape(c['kind'])})</span>"
            trs.append((label, html.escape(pre + b) if b else "<span class='s'>-</span>", after))
        if not changes:
            trs.append(("돌보미 · 시각", "<span class='s'>바뀐 일정 없음</span>", "<span class='s'>같음</span>"))
        if ev["minutes"]:
            trs.append(("늦어진 시간", f"{ev['minutes']}분", ""))
        body = "".join(f"<tr><td>{html.escape(k)}</td><td>{b_}</td><td>{a_}</td></tr>" for k, b_, a_ in trs)
        body += (f"<tr><td>사유</td><td colspan='2'>{html.escape(ev['reason_code'])}</td></tr>"
                 f"<tr><td>발생 · 접수</td><td colspan='2'>{_hhmm(ev['occurred_min'])} · {_hhmm(ev['received_min'])}</td></tr>")
        people = sorted({_nm(c) for c in changes})
        staff = sorted({worker_label(w, _wnames).split("(")[0] for c in changes
                        for w in (c["worker_before"], c["worker_after"]) if w})
        foot = f"처리자 {html.escape(done['actor'])}"
        if changes:
            foot += (f" · 연락할 곳: 어르신 {len(people)}명({html.escape(', '.join(people))}), "
                     f"돌보미 {len(staff)}명({html.escape(', '.join(staff) or '-')})")
        st.markdown(f"<div class='ev-cd-h'><b>바뀐 일정 카드 · {html.escape(KIND_KO[ev['kind']])}</b>"
                    f"<span class='bd'>{_md(date)} 바뀜</span><span class='id'>{html.escape(done['rid'])}</span></div>"
                    f"<table class='ev-cd'><tr><th style='width:24%'>항목</th><th>전</th><th>후</th></tr>{body}</table>"
                    f"<div class='ev-cd-f'>{foot}</div>", unsafe_allow_html=True)
    with fin, st.container(key="ev_final"):
        st.markdown("<div class='ev-fh'>최종 확인</div>", unsafe_allow_html=True)
        rows_ = [("종류", KIND_KO[ev["kind"]] + (f" {ev['minutes']}분" if ev["minutes"] else "")),
                 ("요청", f"{done['rid']} · {_who(done['rid'])}"),
                 ("발생 · 접수", f"{_hhmm(ev['occurred_min'])} · {_hhmm(ev['received_min'])}"),
                 ("사유", ev["reason_code"]), ("바뀐 일정", f"{len(changes)}건"), ("처리자", done["actor"])]
        st.markdown("<table class='ev-tb'>" + "".join(f"<tr><th>{html.escape(a)}</th><td>{html.escape(str(b))}</td></tr>"
                                                     for a, b in rows_) + "</table>", unsafe_allow_html=True)
        st.button("확인하고 목록에서 보기", key="ev_back", type="primary", width="stretch", on_click=_back_to_list,
                  args=(done["rid"], f"방금 등록한 건 · {done['rid']} {KIND_KO[ev['kind']]}"))


def _tab_register() -> None:
    done = _ss.get("ev_done")
    if not confirmed:
        st.info("이 날짜에 확정된 일정이 없습니다. '돌봄·배정 승인'에서 승인한 뒤 사용하세요. "
                "확정되지 않은 요청의 취소는 지금도 등록할 수 있습니다.")
    with _step(1, "무슨 일이 생겼나요", "시작 지연: 아직 시작 전인데 늦어짐 · 진행 중 연장: 이미 시작한 동행·서비스가 길어짐(병원 대기 등)"):
        # 날짜: 처음엔 오늘(위 날짜 줄과 같은 값). 다른 날로 등록하려면 작은 달력에서 고른다(2026-12-09 사용자 요청).
        _cur = dt.date.fromisoformat(date)
        if _ss.get("ev_reg_date") != _cur:
            _ss["ev_reg_date"] = _cur
        st.date_input("날짜", key="ev_reg_date", min_value=dt.date.fromisoformat(dates[0]),
                      max_value=dt.date.fromisoformat(dates[-1]), format="YYYY-MM-DD", width=200,
                      on_change=_pick_reg_date)
        kinds = [KIND_KO[KIND_CANCEL], KIND_KO[KIND_DELAY], KIND_KO[KIND_EXTEND]]
        if _ss.get("ev_kind_pick") not in kinds:
            _ss["ev_kind_pick"] = kinds[0]
        kind_label = st.radio("종류", kinds, horizontal=True, key="ev_kind_pick")
        kind = {v: k for k, v in KIND_KO.items()}[kind_label]

        def _label(rid: str) -> str:
            r = by_id[rid]
            c = conf_by.get(rid)
            tail = f"확정 {worker_label(c['worker_id'], _wnames)} {_hhmm(c['arrive_min'])}" if c else "확정 안 됨"
            return f"{rid} · {elder_label(r['beneficiary_id'], _enames)} · {SERVICE_KO[r['service_type']]} · {tail}"

        options = sorted(conf_by) if kind == KIND_EXTEND else sorted(by_id, key=lambda x: (x not in conf_by, x))
        options = [o for o in options if o in by_id]
        if not options:
            st.info("고를 수 있는 요청이 없습니다.")
            return
        # 요청 찾기: 어르신·돌보미 이름이나 요청 번호를 쓰면 아래 목록이 그 건만 남고 첫 건이 골라진다(2026-12-09 사용자 요청)
        q1, q2 = st.columns([1, 2.4], vertical_alignment="bottom")
        qtext = q1.text_input("요청 찾기", key="ev_pick_q", placeholder="어르신·돌보미 이름, 요청 번호").strip()
        shown = [o for o in options if qtext in _label(o)] if qtext else options
        if not shown:
            q2.warning(f"'{qtext}'에 맞는 요청이 없습니다.")
            return
        if _ss.get("ev_pick") not in shown:
            _ss["ev_pick"] = shown[0]
        with q2:
            rid = st.selectbox(f"요청 ({len(shown)}건)" if qtext else "요청", shown, format_func=_label, key="ev_pick")
        c1, c2, c3 = st.columns(3)
        occurred = c1.time_input("실제 발생 시각", value=dt.time(9, 30), step=300)
        received = c2.time_input("접수 시각", value=dt.time(9, 30), step=300,
                                 help="담당자가 알게 된 시각. 이 시각 이후로만 일정을 바꿉니다.")
        minutes = c3.number_input("늦어지는 시간(분)", min_value=0, max_value=480, value=30, step=5,
                                  disabled=kind == KIND_CANCEL)
        reason = st.selectbox("사유", REASONS)
        refill = st.checkbox("빈 시간에 넣을 다른 요청 찾기", value=True,
                             help="취소나 지연으로 빈 시간에 들어갈 수 있는 요청을 한 건 찾아 보여 줍니다. "
                                  "'적용'을 누르기 전에는 확정되지 않습니다.")
        ev = {"kind": kind, "request_id": rid, "occurred_min": _mins(occurred), "received_min": _mins(received),
              "minutes": 0 if kind == KIND_CANCEL else int(minutes), "reason_code": reason}
        eid = event_id(date, ev)
        prop_key = f"proposal_{date}"
        # 취소이고 다른 요청을 찾지 않으면 그 일정 한 건만 빠지므로 계산 단추 없이 바로 ③ 적용으로 간다.
        # 저장 전 확인(엔진·검증)은 뒤에서 그대로 거친다(2026-12-09 사용자 요청).
        quick = kind == KIND_CANCEL and not refill
        _cur = _ss.get(prop_key)
        if quick:
            if not _cur or _cur["eid"] != eid or _cur.get("refill") != refill:
                p = plan_event(inst.as_instance(), confirmed, ev, refill=False)
                _ss[prop_key] = {"eid": eid, "ev": ev, "version": version, "proposal": p, "refill": False, "quick": True}
        elif st.button("다른 요청 찾기" if kind == KIND_CANCEL else "바뀔 일정 계산", type="primary"):
            p = plan_event(inst.as_instance(), confirmed, ev, refill=refill)
            _ss[prop_key] = {"eid": eid, "ev": ev, "version": version, "proposal": p, "refill": refill}
            _ss.pop("ev_done", None)
            done = None
        elif _cur and _cur.get("quick"):        # 빠른 취소에서 다른 종류·찾기로 바꾸면 예전 결과는 버린다
            _ss.pop(prop_key, None)

    saved = _ss.get(prop_key)
    if saved and (saved["eid"] != eid or saved.get("refill", refill) != refill):
        _ss.pop(prop_key, None)       # 계산한 뒤 위 내용을 바꾸면 예전 결과는 조용히 지운다(경고 문구 대신, 2026-12-09)
        saved = None
    if kind == KIND_CANCEL:      # 취소일 때 2단계 제목(2026-12-09 사용자 요청)
        _t2 = ("빈 시간에 넣을 요청 확인", "취소로 빈 시간에 들어갈 수 있는 요청과 연락할 어르신·돌보미를 보여 줍니다. 아직 아무것도 바뀌지 않았습니다.")             if refill else ("취소 확인", "이 일정 한 건만 빠지고 다른 일정은 그대로입니다. 아직 아무것도 바뀌지 않았습니다.")
    else:
        _t2 = ("바뀔 일정 계산·확인", "바뀌는 일정과 연락할 어르신·돌보미를 먼저 보여 줍니다. 아직 아무것도 바뀌지 않았습니다.")
    with _step(2, *_t2):
        if saved and saved.get("quick") and saved["proposal"].ok:
            st.caption("취소는 이 일정 한 건만 빠지고 다른 일정은 그대로라 따로 계산하지 않습니다. 아래에서 바로 적용하세요.")
        elif not saved:
            st.caption("위에서 '" + ("다른 요청 찾기" if kind == KIND_CANCEL else "바뀔 일정 계산") + "'을 누르면 여기에 나옵니다.")
        else:
            p = saved["proposal"]
            if not p.ok:
                st.error(p.message)
            elif p.changes:
                st.success(f"바뀌는 일정 {len(p.changes)}건 · '이대로 적용'을 눌러야 실제로 바뀝니다.")
            else:
                st.success("다른 일정은 그대로입니다. '이대로 적용'을 눌러야 기록됩니다.")
            for n in p.notes:
                st.warning(n)
            if p.changes:
                st.dataframe(pd.DataFrame([{
                    "요청": c["request_id"], "대상자": elder_label(c["beneficiary_id"], _enames), "바뀜": c["kind"],
                    "전": f"{worker_label(c['worker_before'], _wnames)} {_hhmm(c['arrive_before'])}" if c["worker_before"] else "-",
                    "후": f"{worker_label(c['worker_after'], _wnames)} {_hhmm(c['arrive_after'])}" if c["worker_after"] else "-",
                } for c in p.changes]), hide_index=True, width="stretch")
                people = sorted({elder_label(c["beneficiary_id"], _enames) for c in p.changes})
                staff = sorted({worker_label(w, _wnames) for c in p.changes for w in (c["worker_before"], c["worker_after"]) if w})
                st.markdown(f"**담당자가 연락·확인할 곳**: 어르신 {len(people)}명({', '.join(people)}), "
                            f"인력 {len(staff)}명({', '.join(staff) or '-'}). 앱은 알림을 보내지 않습니다.")
            if p.refill_reason:
                drafts = [q for q in store.requests() if q["service_date"] == date and q["status"] in ("draft", "needs_review")]
                msg = f"빈자리를 채우지 못했습니다: {REFILL_REASON_KO[p.refill_reason]}."
                if drafts:
                    msg += f" 자료 확인 전인 요청이 {len(drafts)}건 있습니다(자료 부족 — '돌봄 요청·접수'에서 확인하면 후보가 됩니다)."
                st.info(msg)
            if p.violations:
                st.dataframe(violation_frame(p.violations), hide_index=True, width="stretch")

    with _step(3, "적용하고 기록", "'이대로 적용'을 누르면 일정이 바뀌고 기록이 남습니다. 같은 이벤트를 다시 적용해도 한 번만 반영됩니다."):
        if not (saved and saved["proposal"].ok):
            st.caption("바뀔 일정을 확인한 뒤 적용할 수 있습니다.")
        else:
            p = saved["proposal"]
            a1, a2, a3 = st.columns([1, 1, 2])
            actor = actor_input("처리자", where=a3, key="event_actor", placeholder="담당자 이름")
            if a1.button("이대로 적용", type="primary", disabled=saved["eid"] != eid):
                if not actor.strip():
                    st.error("처리자를 입력해 주세요.")
                else:
                    orig = {r["request_id"]: r for r in inst.requests}
                    res = store.apply_event(date, saved["ev"], p, original_requests=orig,
                                            expected_version=saved["version"], actor=actor.strip())
                    _ss["event_msg"] = (res["status"], res["message"])
                    if res["status"] == "applied":
                        _ss["ev_done"] = {"rid": saved["ev"]["request_id"], "ev": saved["ev"], "actor": actor.strip(),
                                          "changes": [dict(c) for c in p.changes]}
                    _ss.pop(prop_key, None)
                    st.rerun()
            if a2.button("적용 안 함"):
                _ss.pop(prop_key, None)
                st.rerun()
        if _ss.get("event_msg"):
            status, msg = _ss.pop("event_msg")
            (st.success if status == "applied" else st.warning)(msg)

    # 단계 번호: 지금 할 차례는 남색, 끝난 단계는 ✓
    s2 = "done" if done or (saved and saved["proposal"].ok) else ("on" if saved else "off")
    states = ["done" if (saved or done) else "on", s2, "done" if done else ("on" if saved and saved["proposal"].ok else "off")]
    css = []
    for i, s in enumerate(states, 1):
        mark = "✓" if s == "done" else str(i)
        look = {"done": "background:#fff;color:#1b2a55;border:2px solid #1b2a55;",
                "on": "background:#1b2a55;color:#fff;border:2px solid #1b2a55;",
                "off": "background:#eef0f3;color:#8a93a3;border:2px solid #eef0f3;"}[s]
        css.append(f".st-key-evstep{i}::before {{content:'{mark}';{look}}}")
        css.append(f".st-key-evstep{i}::after {{border-left-color:{'#1b2a55' if s == 'done' else '#cfd4dc'};}}"
                   if i < len(states) else f".st-key-evstep{i}::after {{display:none;}}")
    st.markdown("<style>" + "\n".join(css) + "</style>", unsafe_allow_html=True)

    if done:
        _final(done)


if tab == TABS[0]:
    with st.container(border=True, key="ev_tab_body"):
        _tab_list()
else:
    with st.container(border=True, key="ev_tab_body"):
        _tab_register()
