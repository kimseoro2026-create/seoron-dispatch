"""오늘의 돌봄 현황 (W01) — 날짜별 요청이 지금 어느 단계인지 한눈에.

PRD FR-01(날짜·기관·서비스·우선순위 필터), FR-02(상태별 집계), FR-03(마감 임박·취소를 먼저, 우선순위 규칙 표시),
FR-04(집계 시각·자료 동기화 상태·데이터 모드). 숫자는 모두 저장소·계산 기록에서 센다(지어내지 않음).

2026-12-03 화면 정리: 기준 정보 한 줄 → 색 띠 숫자 카드 → 할 일 알림 카드(한 문장 + 단추) →
거르기 단추가 있는 짧은 요청 목록(줄을 고르면 자세히) → 날씨. (30일 흐름 차트는 2026-12-09 사용자 요청으로 뺌)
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
import yaml

from store import Store
from store.status import (ALL_STATUSES, STATUS_CANCELLED, STATUS_CONFIRMED, STATUS_NEEDS_REVIEW,
                          STATUS_NOT_RUN, STATUS_PROPOSED, STATUS_UNASSIGNED, day_status, filter_rows,
                          needs_decision, next_day_readiness, summarize)

DATA = ROOT / "data" / "processed"
KST = ZoneInfo("Asia/Seoul")
SERVICE_KO = {"hospital_escort": "병원동행", "household_support": "가사지원"}
REASON_KO = {
    "TIME_WINDOW_CONFLICT": "시간이 맞는 인력 없음", "NO_CAPACITY": "인력 일정이 꽉 참",
    "NO_SKILL_MATCH": "자격 맞는 인력 없음", "ROUTE_UNKNOWN": "이동경로 확인 불가",
    "SOLVER_UNRESOLVED": "매칭 중 맡을 사람을 정하지 못함", "MISSING_REQUIRED": "필수 정보 부족",
    "BENEFICIARY_BUSY": "같은 어르신의 다른 일정과 시간이 겹침",
    "QUOTA_EXCEEDED": "이달 지원 시간(가사 32시간·동행 12시간)을 다 씀",
}
# 화면에 보이는 상태 이름(저장소 값은 그대로 두고 말만 쉽게)
SHOW = {STATUS_CONFIRMED: "확정", STATUS_PROPOSED: "승인 기다림", STATUS_UNASSIGNED: "매칭 불가",
        STATUS_NEEDS_REVIEW: "자료 확인 필요", STATUS_NOT_RUN: "매칭 기다림", STATUS_CANCELLED: "취소"}
BADGE = {"확정": ("#e3f4ec", "#0f6e46"), "승인 기다림": ("#e6f1fb", "#0c447c"), "매칭 불가": ("#fbe7e7", "#a32d2d"),
         "자료 확인 필요": ("#fdf1dc", "#93590b"), "매칭 기다림": ("#eef0f3", "#4b5262"), "취소": ("#eef0f3", "#4b5262")}
WEEK = "월화수목금토일"

store = Store()
from app._names import elder_label, elder_names, worker_label, worker_names  # noqa: E402

_enames = elder_names(store)
_wnames = worker_names(store)

from app._ui import BAR, page_css  # noqa: E402

page_css()


@st.cache_data(show_spinner=False)
def _dates() -> list[str]:
    from planner.data import operating_dates
    return operating_dates(DATA)


def _hhmm(m) -> str:
    if m is None or (isinstance(m, float) and pd.isna(m)):
        return ""
    m = int(m)
    return f"{m // 60:02d}:{m % 60:02d}"


def _short(day: str) -> str:
    d = dt.date.fromisoformat(day)
    return f"{d.month}월 {d.day}일({WEEK[d.weekday()]})"


def _kdate(day: str) -> str:
    d = dt.date.fromisoformat(day)
    return f"{d.year}년 {d.month}월 {d.day}일 ({WEEK[d.weekday()]})"


now = dt.datetime.now(KST)
dates = _dates()
from app._today import today_str  # noqa: E402

today = today_str()
default_date = next((d for d in dates if d >= today), dates[-1])
next_date = next((d for d in dates if d > today), None)     # '전날까지 확정' 원칙: 다음 운영일


def _go_day(day: str) -> None:
    """배정·승인 화면으로 가며 그 날짜를 미리 고른다."""
    st.session_state["goto_date"] = day
    st.switch_page("day_compare.py")


def _go_focus(day: str, focus: str, note: str = "") -> None:
    """돌봄·배정 승인의 딱 그 자리로 간다(focus: approve=승인 표, release=확정 해제). note 는 도착 자리에 빨갛게 적는 글."""
    st.session_state["goto_focus"] = focus
    st.session_state["goto_note"] = note
    _go_day(day)


def _go_decide(day: str) -> None:
    """배정·승인으로 가서 처리 결정이 필요한 높음 건을 맨 위에 안내한다."""
    st.session_state["goto_focus"] = "decide"
    _go_day(day)


def _pick_cal(days: list[str]) -> None:
    """달력에서 고른 날로 간다. 운영일이 아니면 그다음 운영일(없으면 마지막 운영일)."""
    v = st.session_state.get("status_cal")
    if v is None:
        return
    iso = v.isoformat()
    st.session_state["status_date"] = next((d for d in days if d >= iso), days[-1])


def _set_filter(name: str) -> None:
    st.session_state["status_filter"] = name


def _go_page(page: str) -> None:
    st.switch_page(page)


def _go_events(day: str, rids: list[str], note: str) -> None:
    """취소·지연 대응 › 목록으로 가서 그 건들을 빨간 테두리로 보여 준다(2026-12-09 사용자 요청)."""
    st.session_state["event_date"] = day
    st.session_state["ev_goto"] = list(rids)
    st.session_state["ev_goto_note"] = note
    st.switch_page("events.py")


def _go_requests(goto: dict) -> None:
    """돌봄 요청 › 요청 목록으로 가며 보기(자료 확인 필요·자동 접수)를 미리 고른다."""
    st.session_state["req_list_goto"] = goto
    st.switch_page("request_intake.py")


# ── 보기 선택값(왼쪽 사이드바 대신 쓰는 자리에서 고른다) ───────────────────────────────
# 날짜는 큰 날짜 옆 '날짜 바꾸기', 서비스·우선순위·기준 시각은 일정 목록 위.
# 위젯은 아래에서 그리지만 값은 여기서 먼저 읽는다(같은 key 의 session_state).
_ss = st.session_state
if _ss.get("status_date") not in dates:
    _ss["status_date"] = default_date
_ss.setdefault("status_service", "전체")
_ss.setdefault("status_priority", "전체")
_ss.setdefault("status_window", 120)
date = _ss["status_date"]
# 날짜를 바꾸면 기준 시각을 그날 기본값으로. 다른 화면에 다녀오면 Streamlit 이 위젯 값을 지우므로 그때도 다시 넣는다.
if _ss.get("_status_ref_for") != date or "status_ref_time" not in _ss:
    _ss["status_ref_time"] = now.time().replace(second=0, microsecond=0) if date == today else dt.time(9, 0)
    _ss["_status_ref_for"] = date
algorithm = "AI 최적화"     # 첫 페이지는 늘 AI 매칭안으로 본다(방식 비교·선택은 배정·승인 화면)
service = _ss["status_service"]
priority = _ss["status_priority"]
ref_time = _ss["status_ref_time"]
window = _ss["status_window"]

ref_min = ref_time.hour * 60 + ref_time.minute
with st.spinner("현황을 모으는 중…"):
    status = day_status(store, DATA, date, algorithm=algorithm, ref_min=ref_min, urgent_window=window)
rows = filter_rows(status["rows"],
                   service={"병원동행": "hospital_escort", "가사지원": "household_support"}.get(service),
                   priority=None if priority == "전체" else priority, statuses=list(ALL_STATUSES))
c = summarize(rows)
run = status["run"]

# 확인 필요(먼저 볼 것): 곧 시작·시작 시각 지남인데 미확정, 취소, 우선순위 높음인데 처리 결정 필요·자료 확인 필요.
# 못 맡은 요청은 담당자가 처리 결정을 남기면(보류 제외) 빠진다.
order = {"시간 지남": 0, "임박": 1}
first = [r for r in rows if (r["urgent"] and (r["status"] != STATUS_UNASSIGNED or needs_decision(r)))
         or r["status"] == STATUS_CANCELLED
         or (r["priority"] >= 2 and (r["status"] == STATUS_NEEDS_REVIEW or needs_decision(r)))]
first.sort(key=lambda r: (order.get(r["urgent"], 2), -r["priority"], r["latest_start_min"]))
first_ids = {r["request_id"] for r in first}

# ── 이 화면 전용 모양: 날씨 카드·오늘 기준 카드·숫자 카드·마우스 올리면 뜨는 설명 ─────────────
st.markdown("""<style>
[data-testid="stMainBlockContainer"] h1 {color:#1b2a55;}
.so-tip {position:relative;display:inline-flex;align-items:center;justify-content:center;width:18px;height:18px;
  margin-left:6px;border-radius:50%;background:#eef0f3;color:#5b6475;font-size:0.72rem;font-weight:700;
  cursor:help;vertical-align:middle;}
.so-tip .bx {visibility:hidden;opacity:0;position:absolute;z-index:1000;left:0;top:130%;width:280px;
  background:#1f2937;color:#fff;font-size:0.8rem;font-weight:400;line-height:1.5;padding:9px 11px;border-radius:8px;
  transition:opacity .12s;text-align:left;white-space:normal;box-shadow:0 4px 14px rgba(0,0,0,.18);}
.so-tip:hover .bx {visibility:visible;opacity:1;}
[data-testid="stVerticalBlockBorderWrapper"], [data-testid="stVerticalBlock"] {overflow:visible !important;}
[data-testid="stVerticalBlock"].st-key-missed_scroll {overflow-y:auto !important;}
[data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] .st-key-wx_box) {align-items:stretch !important;}
[data-testid="stColumn"]:has(.st-key-wx_box) > [data-testid="stVerticalBlock"] {height:100%;}
.st-key-wx_box {height:100%;}
[data-testid="stLayoutWrapper"]:has(> .st-key-wx_box) {flex-grow:1;}
.st-key-wx_box [data-testid='stElementContainer']:has(.so-wx) div:has(.so-wx) {height:100%;}
.st-key-wx_box {justify-content:flex-start;gap:0.6rem !important;}
.st-key-wx_box > [data-testid='stLayoutWrapper'] {flex-grow:0 !important;height:auto !important;}
.st-key-wx_box [data-testid='stElementContainer']:has(.so-wx) {flex-grow:1;}
.st-key-wx_box [data-testid='stMarkdownContainer']:has(.so-wx), .st-key-wx_box [data-testid='stMarkdown']:has(.so-wx) {height:100%;}
/* 2026-12-08: Streamlit 기본 markdown 아래 여백(-1rem) 때문에 강수·일출·일몰 칸이 날씨 상자 테두리 밖으로 16px 넘쳤다 */
.st-key-wx_box [data-testid='stMarkdownContainer']:has(.so-wx) {margin-bottom:0 !important;}
.st-key-wx_toggle button {padding:0 6px;min-height:2.2rem;font-size:0.8rem;}
.st-key-today_card {gap:0.8rem !important;padding-top:18px !important;padding-bottom:18px !important;}
.st-key-today_card [data-testid="stVerticalBlock"] {gap:0.4rem;}
.so-prog .bar {margin:10px 0 8px !important;}
.so-rule {display:inline-flex;align-items:center;gap:12px;background:#f3f5fa;border-radius:8px;padding:8px 14px 8px 10px;margin:10px 0 4px;}
.so-rule .rk {display:inline-flex;align-items:center;font-size:0.78rem;font-weight:700;color:#fff;background:#1b2a55;
  border-radius:6px;padding:3px 9px;white-space:nowrap;}
.so-rule .rk .so-tip {background:rgba(255,255,255,.25);color:#fff;}
.so-rule .rl {display:flex;flex-direction:row;flex-wrap:wrap;column-gap:18px;row-gap:2px;white-space:nowrap;font-size:0.82rem;color:#4b5262;line-height:1.6;}
.so-rule .rl b {color:#1f2937;font-weight:700;}
.st-key-detail_pop button {border:1.5px solid #1b2a55 !important;}
.st-key-detail_pop button p, .st-key-detail_pop button span, .st-key-detail_pop button svg {color:#1b2a55 !important;fill:#1b2a55 !important;font-weight:700 !important;}
.st-key-today_card [data-testid='stPopover'] button, .st-key-refresh button {padding:0 8px !important;}
.so-lastrun {font-size:0.76rem;color:#6b7280;white-space:nowrap;text-align:center;margin-top:-10px;line-height:1.1;}
.st-key-today_card [data-testid='stPopover'] button p, .st-key-refresh button p {font-size:0.85rem !important;white-space:nowrap;}
.so-bigdate {font-size:1.85rem;font-weight:800;color:#1f2937;}
.so-pill {display:inline-block;margin-left:8px;vertical-align:8px;white-space:nowrap;font-size:0.75rem;font-weight:700;color:#0c447c;
  background:#e6f1fb;padding:2px 10px;border-radius:999px;}
.so-prog .hd {display:flex;justify-content:space-between;align-items:baseline;font-size:1.15rem;color:#1f2937;margin-top:4px;}
.so-prog .hd b {font-weight:700;} .so-prog .hd b.ok {color:#0f6e46;}
.so-prog .pc {font-size:0.85rem;color:#5b6475;}
.so-prog .bar {display:flex;height:12px;border-radius:999px;overflow:hidden;background:#eef0f3;margin:6px 0 4px;}
.so-prog .lg {display:flex;flex-wrap:wrap;gap:4px 14px;font-size:0.78rem;color:#5b6475;}
.so-prog .lg i {display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:4px;vertical-align:-1px;}
.so-chips {display:flex;flex-wrap:wrap;gap:8px;}
.so-chips > span {background:#f2f4f7;border-radius:8px;padding:5px 10px;font-size:0.82rem;color:#5b6475;}
.so-chips b {color:#1f2937;font-weight:700;margin-left:4px;}
.so-miss-h {font-size:0.92rem;font-weight:700;color:#a32d2d;}
[class*='st-key-missed_row_'] {padding:2px 0 4px;}
[class*='st-key-missed_row_']:not([class*='_end']) {border-bottom:1px solid #eceff3;}
.so-miss {font-size:0.88rem;color:#1f2937;}
.so-miss b {font-weight:700;}
.st-key-alert_red_missed [data-testid='stButton'] {display:flex;justify-content:flex-end;}
.st-key-alert_red_missed [data-testid='stButton'] button {min-height:0;padding:2px 10px;line-height:1.3;}
.st-key-alert_red_missed [data-testid='stButton'] button p {font-size:0.82rem;}
.so-ch {display:inline-block;font-size:0.8rem;}
.so-dbadge {display:inline-block;font-size:0.72rem;font-weight:700;color:#a32d2d;background:#fbe7e7;border-radius:6px;padding:1px 7px;margin-right:8px;vertical-align:1px;white-space:nowrap;}
.so-sec {font-size:1.1rem;font-weight:800;color:#1b2a55;margin:14px 0 4px;}
.so-todo {padding-bottom:14px;}
.so-todo .k {font-size:0.88rem;font-weight:600;color:#3d4350;}
.so-todo .v {font-size:2.4rem;font-weight:900;line-height:1.1;margin:2px 0;}
.so-todo .v small {font-size:1.5rem;font-weight:700;margin-left:3px;color:#5b6475;}
.so-todo .ok {font-size:1.1rem;font-weight:800;color:#0f6e46;margin:4px 0 2px;}
.so-todo .s {font-size:0.8rem;color:#5b6475;}
.so-step {display:flex;align-items:center;gap:4px;font-size:0.72rem;color:#9aa1ad;margin-bottom:4px;}
.so-step span {padding:1px 8px;border-radius:999px;background:#f1f3f6;}
.so-step span.on {background:#1b2a55;color:#fff;font-weight:700;}
.so-step span.done {color:#0f6e46;}
[class*='st-key-todo_on_'] {border-top:5px solid #d64545 !important;}
.st-key-todo_flow {border-top:5px solid #1b2a55 !important;}
.st-key-todo_on_events {border-top-color:#d98a1c !important;}
.so-flow {display:grid;grid-template-columns:2fr 1fr 1fr;column-gap:1rem;padding-bottom:18px;align-items:center;font-size:0.8rem;color:#9aa1ad;}
.so-flow > div {display:flex;align-items:center;gap:8px;}
.so-flow .n {padding:2px 10px;border-radius:999px;background:#fff;border:1.5px solid #1b2a55;color:#1b2a55;white-space:nowrap;font-weight:700;}
.so-flow .n.on {background:#1b2a55;color:#fff;}
.so-flow .n.done {background:#e3f4ec;color:#0f6e46;border-color:#0f6e46;}
.so-flow .ln {flex:1;border-top:2px dashed #c9ced8;position:relative;margin-right:6px;}
.so-flow .ln::after {content:'';position:absolute;right:-2px;top:-6px;width:9px;height:9px;border-top:2px solid #9aa1ad;border-right:2px solid #9aa1ad;transform:rotate(45deg);}
.st-key-sub_calc, .st-key-sub_decide {background:#fdf2f2;border-radius:10px;padding:10px 12px;}
.st-key-sub_match {background:#fff;border:1px solid #d8dbe2;border-left:4px solid #f09595;border-radius:10px;padding:10px 12px;gap:0;flex-wrap:nowrap !important;}
.st-key-sub_match > div {flex:1 1 0;min-width:0;}
.st-key-sub_match .so-todo {padding-bottom:0;}
.st-key-subrow_decide {border-left:1px solid #e6e8ee;padding-left:12px;}
.st-key-subrow_calc {padding-right:12px;}
[class*='st-key-subrow_'] {height:100%;justify-content:flex-start;}
[class*='st-key-subrow_'] > div:has([data-testid='stButton']) {margin-top:auto;}
.st-key-sub_match {align-items:stretch !important;}
.st-key-sub_match > [data-testid='stLayoutWrapper'] {align-self:stretch;display:flex;flex-direction:column;}
.st-key-sub_match > [data-testid='stLayoutWrapper'] > [class*='st-key-subrow_'] {flex:1 1 auto;}
.st-key-subrow_calc .so-todo .ok {font-size:1rem;margin:2px 0 8px;}
.st-key-subrow_calc [data-testid='stMarkdownContainer']:has(.ok) {margin-bottom:0 !important;}
[class*='st-key-subrow_'][class$='_v'] {flex-wrap:nowrap;gap:8px;}
[class*='st-key-subrow_'][class$='_v'] [data-testid='stButton'] {margin-left:auto;}
.st-key-sub_approve {background:#fff;border:1px solid #d8dbe2;border-left:4px solid #2a78d6;border-radius:10px;padding:10px 12px;}
.st-key-sub_confirmed {background:#fff;border:1px solid #d8dbe2;border-left:4px solid #1d9e75;border-radius:10px;padding:10px 12px;}
[class*='st-key-btn_']:not(.st-key-btn_apply) button[data-testid='stBaseButton-primary'] {background:#fff !important;border:1px solid #1f2a44 !important;color:#1f2a44 !important;}
[class*='st-key-btn_']:not(.st-key-btn_apply) button[data-testid='stBaseButton-primary'] p {color:#1f2a44 !important;font-weight:600;}
[class*='st-key-btn_']:not(.st-key-btn_apply) button[data-testid='stBaseButton-primary']:hover {background:#eef1f6 !important;}
[class*='st-key-alert_'][class*='_next'] .so-al-eb {font-size:1rem;}
[class*='st-key-alert_'][class*='_next'] .so-al-t {font-size:1.18rem;}
.st-key-sub_events .so-todo {padding-bottom:0;}
.st-key-sub_events .so-tip {background:#fff;border:1.5px solid #e0b92e;color:#6b5605;}
.st-key-sub_events .so-todo .v2 b {font-size:1.6rem;color:#6b5605;}
.st-key-todo_flow button, .st-key-todo_side button, .st-key-todo_flow [class*='st-key-btn_'] button[data-testid='stBaseButton-primary'], .st-key-todo_side [class*='st-key-btn_'] button[data-testid='stBaseButton-primary'] {padding:0 8px !important;min-height:2rem;}
.st-key-sub_match, .st-key-sub_approve, .st-key-sub_confirmed, .st-key-sub_events {padding:10px 8px !important;}
.st-key-todo_flow button p, .st-key-todo_side button p {white-space:nowrap;font-size:0.8rem !important;}
.st-key-live_card {border:2px solid #1d9e75 !important;background:#fff;}
.st-key-apply_card {border:2px solid #7f77dd !important;background:#fff;}
.st-key-live_card .pl-top, .st-key-apply_card .pl-top {position:sticky;top:0;z-index:2;background:#fff;padding-bottom:2px;}   /* 제목은 고정, 아래 목록만 넘어감 */
.st-key-live_card .pl-h {font-size:1rem;font-weight:700;color:#04342c;}
.st-key-live_card .pl-n {font-size:0.85rem;color:#0f6e56;margin:2px 0 4px;}
.st-key-live_card .pl-n b {color:#04342c;}
.st-key-live_card .it {background:#f4fbf8;border-left:3px solid #1d9e75;padding:6px 10px;margin-top:6px;}
.st-key-live_card .tm {font-size:0.78rem;color:#0f6e56;}
.st-key-live_card .nm {font-size:0.9rem;font-weight:700;color:#04342c;}
.st-key-apply_card .pl-h {font-size:1rem;font-weight:700;color:#26215c;}
.st-key-apply_card .pl-n {font-size:0.85rem;color:#534ab7;margin:2px 0 4px;}
.st-key-apply_card .pl-n b {color:#26215c;}
.st-key-apply_card .it {background:#f6f5fe;border-left:3px solid #7f77dd;padding:6px 10px;margin-top:6px;}
.st-key-apply_card .tm {font-size:0.78rem;color:#534ab7;}
.st-key-apply_card .nm {font-size:0.9rem;font-weight:700;color:#26215c;}
.st-key-live_card .dd, .st-key-apply_card .dd {font-size:0.78rem;color:#5f5e5a;}
.st-key-live_card [data-testid='stMarkdownContainer'], .st-key-apply_card [data-testid='stMarkdownContainer'] {padding-bottom:4px;}
[data-testid='stColumn']:has(.st-key-live_wrap) {position:relative;align-self:stretch;}
[data-testid='stColumn']:has(.st-key-live_wrap) > [data-testid='stVerticalBlock'] {position:absolute;inset:0;}
[data-testid='stColumn']:has(.st-key-live_wrap) > [data-testid='stVerticalBlock'] > div:has(.st-key-live_wrap) {height:100%;}
.st-key-live_wrap {height:100%;}
.st-key-live_wrap > [data-testid='stLayoutWrapper'] {height:100%;flex:1 1 auto;}
.st-key-live_wrap [data-testid='stHorizontalBlock'] {height:100%;}
.st-key-live_wrap [data-testid='stColumn'] {position:static !important;align-self:stretch;height:100%;}
.st-key-live_wrap [data-testid='stColumn'] > [data-testid='stVerticalBlock'] {position:static !important;height:100%;}
.st-key-live_wrap [data-testid='stColumn'] > [data-testid='stVerticalBlock'] > div {height:100%;}
.st-key-live_card, .st-key-apply_card {height:100%;flex-wrap:nowrap !important;}
.st-key-live_card [data-testid='stElementContainer']:has(.pl-h), .st-key-apply_card [data-testid='stElementContainer']:has(.pl-h) {flex:1 1 0;min-height:0;overflow-y:auto;}
.st-key-apply_card .st-key-apply_more button p {color:#534ab7 !important;font-weight:700;}
.st-key-live_card .st-key-live_more button p {color:#0f6e56 !important;font-weight:700;}
[data-testid="stColumn"]:has(> [data-testid="stVerticalBlock"] > [class*="st-key-sub_"]) > [data-testid="stVerticalBlock"] {height:100%;}
[class*="st-key-sub_"] {height:100%;justify-content:space-between;}
[data-testid="stColumn"]:has([class*="st-key-sub_"]) > [data-testid="stVerticalBlock"] {height:100%;}
[data-testid="stLayoutWrapper"]:has(> [class*="st-key-sub_"]) {flex-grow:1;}
[data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] > [data-testid="stVerticalBlock"] [class*="st-key-sub_"]) {align-items:stretch !important;}
.st-key-todo_on_recv, .st-key-todo_off_recv {border-top:5px solid #1b2a55 !important;}
.so-rv {font-size:0.78rem;font-weight:700;color:#a32d2d;}
.st-key-todo_side {border-top:5px solid #6b7a99 !important;}
.so-side-h {display:inline-block;font-size:0.78rem;font-weight:700;color:#4b5873;border:1.5px solid #8a96b0;border-radius:999px;padding:1px 10px;margin-bottom:2px;}
.st-key-sub_recv {background:#e3e9f3;border-radius:10px;padding:10px 12px;}
.st-key-sub_events {background:#fff;border:1px solid #d8dbe2;border-left:4px solid #efc93a;border-radius:10px;padding:10px 12px;}
.so-todo .v2 {display:flex;gap:12px;white-space:nowrap;font-size:1rem;color:#5b6475;margin:2px 0;}
.so-todo .v2 b {font-size:2.4rem;font-weight:900;line-height:1.1;color:#d98a1c;margin:0 2px;}
[class*='st-key-btn_'] button p {white-space:nowrap;}
.st-key-todo_flow [class*='st-key-btn_'] button[data-testid='stBaseButton-primary'],
.st-key-todo_side [class*='st-key-btn_'] button[data-testid='stBaseButton-primary'] {width:80px;height:30px;min-height:30px !important;
  padding:0 4px !important;background:#f2f4f7 !important;justify-content:center;}   /* 할 일 버튼: 같은 크기·같은 글씨, 연한 회색 */
.st-key-todo_flow [class*='st-key-btn_'] button[data-testid='stBaseButton-primary']:hover,
.st-key-todo_side [class*='st-key-btn_'] button[data-testid='stBaseButton-primary']:hover {background:#e6e9ef !important;}
.st-key-todo_flow [class*='st-key-btn_'] button p, .st-key-todo_side [class*='st-key-btn_'] button p {font-size:0.76rem !important;}
.st-key-todo_flow [class*='st-key-btn_'], .st-key-todo_side [class*='st-key-btn_'] {width:100%;}
.so-flow .n, .so-flow .n.on, .so-flow .n.done {background:#1b2a55 !important;color:#fff !important;border-color:#1b2a55 !important;}   /* 단계 배지는 모두 남색 */
.st-key-live_card .it .tm, .st-key-apply_card .it .tm {color:#6b7383 !important;}   /* 목록은 검정·회색(제목과 그 아래 한 줄만 색) */
.st-key-live_card .it .nm, .st-key-apply_card .it .nm {color:#1f2937 !important;}
.st-key-live_card .it .dd, .st-key-apply_card .it .dd {color:#6b7383 !important;}
div.st-key-live_card .st-key-live_more button p, div.st-key-apply_card .st-key-apply_more button p {color:#1f2937 !important;}
.st-key-todo_flow .so-todo .v, .st-key-todo_side .so-todo .v2 b {color:#1f2a44 !important;}   /* 숫자는 모두 남색 */
.st-key-todo_flow .so-todo .ok, .st-key-todo_side .so-todo .ok {color:#1f2937 !important;}   /* 상태 글자는 검정 */
.so-flow.so-flow1 {grid-template-columns:1fr;}
.so-rids {font-size:0.8rem;color:#5b6475;margin-top:2px;}
.so-rid {display:inline-block;background:#f1f3f6;border-radius:6px;padding:0 6px;margin:2px 4px 0 0;color:#1f2937;}
.st-key-go_day_top button, .st-key-go_pick button {background:#1f2a44 !important;border-color:#1f2a44 !important;}
.st-key-go_day_top button p, .st-key-go_pick button p {color:#fff !important;font-weight:600;}
.st-key-go_day_top button:hover, .st-key-go_pick button:hover {background:#2c3a5c !important;}
.st-key-todo_all {border:1px solid #d8dbe2 !important;border-top:3px solid #1b2a55 !important;background:#fff;padding:14px 16px !important;gap:8px !important;}
.st-key-todo_all .so-todo .k, .st-key-todo_all .so-todo .ok {white-space:nowrap;}
.st-key-go_day_top button p, .st-key-btn_next button p {white-space:nowrap;}
.st-key-todo_all .st-key-todo_flow, .st-key-todo_all .st-key-todo_side {border:none !important;border-radius:0 !important;padding:0 !important;box-shadow:none !important;}   /* 큰 상자 안의 중간 테두리는 없앰 */
.st-key-so_pick {background:#fff !important;border:1px solid #d8dbe2 !important;border-radius:0 10px 10px 0 !important;}
[data-testid='stHorizontalBlock']:has(> [data-testid='stColumn'] .st-key-todo_side) {align-items:stretch !important;}
[data-testid='stColumn']:has(> [data-testid='stVerticalBlock'] > div > .st-key-todo_side) > [data-testid='stVerticalBlock'] {height:100%;}
[data-testid='stLayoutWrapper']:has(> .st-key-todo_side), [data-testid='stLayoutWrapper']:has(> .st-key-todo_flow) {height:100%;}
.st-key-todo_side, .st-key-todo_flow {height:100%;}
.st-key-todo_side > [data-testid='stLayoutWrapper']:has(.st-key-sub_events) {flex-grow:1;}
.so-dbadge.so-dbadge {color:#5b6475 !important;background:#f2f4f7 !important;}
.so-pill.so-pill {color:#1f2a44 !important;background:#fff !important;border:1px solid #1f2a44;}
div.st-key-wx_box {background:#fff !important;border-color:#d8dbe2 !important;}
div.st-key-wx_box .so-wx .side + .side {border-left-color:#e6e8ee !important;}
div.st-key-wx_box .so-wx .hd {border-top-color:#eef0f3 !important;}
div.st-key-wx_box .so-wx .pill {border-color:#d8dbe2 !important;}
div.st-key-wx_box [data-baseweb='select'] > div, div.st-key-wx_toggle button {border-color:#d8dbe2 !important;}
div.so-wx .tile {background:#fff !important;border:1px solid #e6e8ee;box-shadow:none !important;}
div.so-wx .tile.yellow .v, div.so-wx .tile.violet .v {color:#1f2937 !important;}
.st-key-live_card, .st-key-apply_card {border:1px solid #d8dbe2 !important;border-radius:0 0 10px 10px !important;}
.st-key-live_card {border-top:3px solid #1d9e75 !important;}
.st-key-apply_card {border-top:3px solid #7f77dd !important;}
.st-key-live_card .it, .st-key-apply_card .it {background:none !important;border-left:none !important;border-top:1px solid #eceff3;padding:6px 2px !important;margin-top:0 !important;}
[data-testid="stHorizontalBlock"]:has([class*='st-key-todo_']) {align-items:stretch !important;}
[data-testid="stColumn"]:has([class*='st-key-todo_']) > [data-testid="stVerticalBlock"] {height:100%;}
[data-testid="stLayoutWrapper"]:has(> [class*='st-key-todo_']) {flex-grow:1;}
[class*='st-key-todo_'] {height:100%;justify-content:space-between;}
[class*='st-key-todo_'] {padding:10px 14px !important;gap:6px !important;}
.st-key-btn_approve button, .st-key-btn_decide button, .st-key-btn_calc button, .st-key-btn_next button, .st-key-btn_events button, .st-key-btn_recv button
  {min-height:0 !important;padding:3px 14px !important;font-size:0.82rem !important;}
.st-key-btn_approve button p, .st-key-btn_decide button p, .st-key-btn_calc button p, .st-key-btn_next button p, .st-key-btn_events button p, .st-key-btn_recv button p
  {font-size:0.82rem !important;}
[data-testid="stColumn"]:has(> [data-testid="stVerticalBlock"] > .st-key-btn_next) {display:flex;justify-content:flex-end;}
/* 2026-12-08 할 일 카드 단추 → 카드 아래쪽 글자 링크(테두리·바탕 없음) */
div.st-key-todo_flow div[class*='st-key-btn_'], div.st-key-todo_side div[class*='st-key-btn_'] {width:auto !important;margin-top:auto;}
div.st-key-todo_flow div[class*='st-key-btn_'] button[data-testid='stBaseButton-primary'],
div.st-key-todo_side div[class*='st-key-btn_'] button[data-testid='stBaseButton-primary']
  {width:auto !important;height:auto;min-height:0 !important;border:none !important;background:none !important;
   padding:2px 0 !important;justify-content:flex-start !important;gap:4px;box-shadow:none !important;}
div.st-key-todo_flow div[class*='st-key-btn_'] button[data-testid='stBaseButton-primary']::after,
div.st-key-todo_side div[class*='st-key-btn_'] button[data-testid='stBaseButton-primary']::after {content:'→';font-size:0.85rem;color:#1f2a44;}
div.st-key-todo_flow div[class*='st-key-btn_'] button[data-testid='stBaseButton-primary']:hover p,
div.st-key-todo_side div[class*='st-key-btn_'] button[data-testid='stBaseButton-primary']:hover p {text-decoration:underline;}
div.st-key-todo_flow div[class*='st-key-btn_'] button p, div.st-key-todo_side div[class*='st-key-btn_'] button p {font-size:0.85rem !important;font-weight:600;color:#1f2a44 !important;}
div.st-key-alert_amber_next div.st-key-btn_next button[data-testid='stBaseButton-primary'] {background:#1f2a44 !important;border-color:#1f2a44 !important;padding:6px 16px !important;}
div.st-key-alert_amber_next div.st-key-btn_next button[data-testid='stBaseButton-primary'] p {color:#fff !important;}
div.st-key-alert_amber_next div.st-key-btn_next button[data-testid='stBaseButton-primary']:hover {background:#2c3a5c !important;}
/* 2026-12-08 카드 줄 맞춤: 모든 할 일 카드는 이름(1줄) / 값(같은 높이) / 단추(같은 높이) 세 줄 */
.st-key-todo_all .so-todo {padding-bottom:0 !important;}
.st-key-todo_all .so-todo .k {height:22px;display:flex;align-items:center;}
.st-key-todo_all .so-todo .vv {height:52px;display:flex;align-items:center;}
.st-key-todo_all .so-todo .vv .v, .st-key-todo_all .so-todo .vv .v2 b {line-height:1 !important;margin:0 !important;}
.st-key-todo_all .so-todo .vv .v2 {margin:0 !important;align-items:baseline;}
.st-key-todo_all .so-todo .vv .ok {font-size:1.1rem !important;margin:0 !important;line-height:1;}
.st-key-todo_all .so-act-gap {height:30px;}
.st-key-todo_all [class*='st-key-btn_'] button {height:30px;min-height:30px !important;}
[class*='st-key-alrow_'] {flex-wrap:nowrap !important;gap:14px !important;}
[class*='st-key-alrow_'] > div:first-child {flex:0 0 auto !important;width:auto !important;}
[class*='st-key-alrow_'] > div:nth-child(2) {flex:1 1 0 !important;min-width:24px;width:auto !important;}
[class*='st-key-alrow_'] > div:last-child {flex:0 0 auto !important;width:auto !important;}
.so-al-dots {border-top:2px dotted #d3d7df;width:100%;height:0;}
/* 단계 배지: 흰 바탕 · 남색 글자 · 남색 테두리, 글자는 위아래·좌우 여백이 같게(높이 28px, 좌우 12px) */
.so-step {display:flex;align-items:center;height:28px;}
.so-step .ln {flex:1;border-top:1.5px solid #d3d7df;position:relative;margin:0 -6px 0 8px;}   /* 다 안: 가는 실선 + 끝에 작은 점(2026-12-09) */
.so-step .ln::after {content:'';position:absolute;right:0;top:-3.75px;width:6px;height:6px;border-radius:50%;background:#9aa1ad;}
.so-step .n, .so-flow .n, .so-flow .n.on, .so-flow .n.done {display:inline-flex !important;align-items:center;justify-content:center;
  height:28px;padding:2px 12px 0 !important;line-height:1 !important;box-sizing:border-box;border-radius:999px;white-space:nowrap;
  background:#fff !important;color:#1f2a44 !important;border:1.5px solid #1f2a44 !important;font-size:0.8rem;font-weight:700;}
.st-key-todo_side .so-flow {padding-bottom:0 !important;height:28px;}
.st-key-todo_side .so-flow .n {background:#fbf1cf !important;color:#6b5605 !important;border-color:#c9a227 !important;}   /* 취소·지연: 옅은 노랑 바탕 + 진한 노랑 테두리 */
.st-key-todo_side .so-flow > div {align-items:center;}
[data-testid='stMarkdownContainer']:has(> .so-step), [data-testid='stMarkdownContainer']:has(> .so-flow) {margin-bottom:0 !important;}
.so-step {margin-bottom:-4px !important;}   /* 칸 사이 기본 16px 과 더해 배지-카드 간격 12px */
.st-key-todo_side .so-flow {margin-bottom:6px !important;}   /* 이 칸은 기본 간격이 6px 이라 더해 12px */
[class*='st-key-alrow_'] [data-testid='stMarkdownContainer']:has(.so-al-dots) {margin:0 !important;}
div.st-key-live_card .it {padding:10px 2px !important;line-height:1.55;}   /* 실시간 요청 목록: 세로로 여유 있게 */
.st-key-today_card {background:#fff;}
.st-key-wx_box {background:linear-gradient(180deg,#dff4ee 0%,#f0faf7 100%) !important;border-color:#c6e8dd !important;}
.st-key-wx_box .so-wx .side + .side {border-left-color:#c2e3d8;}
.st-key-wx_box .so-wx .hd {border-top-color:#d3ece4;}
.st-key-wx_box .so-wx .pill {background:#fff;border-color:#c2e3d8;}
.st-key-wx_box [data-baseweb='select'] > div, .st-key-wx_toggle button {background:#fff !important;border-color:#c2e3d8 !important;}
.st-key-wx_box .so-wx .tile {box-shadow:0 0 0 1px rgba(255,255,255,.6) inset;}
.so-wx {text-align:center;padding:0;display:flex;flex-direction:column;justify-content:space-between;gap:10px;height:100%;}
.so-wx .two {display:grid;grid-template-columns:1fr 1fr;flex-grow:1;}
.so-wx .side {display:flex;flex-direction:column;align-items:center;justify-content:space-evenly;gap:6px;padding:0 6px;}
.so-wx .side + .side {border-left:1px solid #e6e8ee;}
.so-wx .pill {font-size:0.95rem;font-weight:700;color:#1f2937;border:1px solid #d8dbe2;border-radius:999px;padding:1px 10px;margin-bottom:2px;}
.so-wx .lh {font-size:0.98rem;color:#6b6f76;} .so-wx .lh b {color:#111;font-weight:800;}
.so-wx .tl {display:flex;gap:40px;font-size:0.88rem;color:#6b6f76;margin-top:4px;}
.so-wx .tt {font-size:2.9rem;font-weight:800;color:#111;line-height:1.1;letter-spacing:-0.02em;}
.so-wx .tt i {font-style:normal;font-weight:400;color:#9aa1ad;font-size:1.3rem;margin:0 2px;}
.so-wx .hd {display:flex;align-items:center;gap:5px;font-size:0.95rem;width:100%;justify-content:center;border-top:1px solid #f0f1f4;padding-top:3px;}
.so-wx .hd .nm {color:#6b6f76;} .so-wx .hd .wd {font-weight:700;color:#111;} .so-wx .hd .pp {color:#2f8cf0;font-weight:700;margin-left:2px;}
.so-wx .hero {display:flex;align-items:center;justify-content:center;gap:6px;}
.so-wx .t {font-size:3.3rem;font-weight:800;color:#111;letter-spacing:-0.02em;line-height:1;}
.so-wx .t sup {font-size:1.4rem;font-weight:700;top:-1rem;}
.so-wx .w {font-size:1.2rem;font-weight:700;color:#111;margin-top:2px;}
.so-wx .when {font-size:0.72rem;color:#8a8f98;font-weight:400;}
.so-wx .meta {font-size:0.88rem;color:#6b6f76;margin:4px 0 6px;line-height:1.5;}
.so-wx .meta span {white-space:nowrap;}
.so-wx .meta span {display:inline-block;margin:0 4px;}
.so-wx .meta b {color:#222;font-weight:700;}
.so-wx .tiles {display:grid;grid-template-columns:repeat(3,1fr);gap:4px;text-align:center;}
.so-wx .tile {border-radius:8px;padding:6px 2px;}
.so-wx .tile .k {font-size:0.78rem;color:#333;}
.so-wx .tile .v {font-size:1.05rem;font-weight:800;}
.so-wx .tile.blue {background:#e8f3fd;} .so-wx .tile.blue .v {color:#2f8cf0;}
.so-wx .tile.yellow {background:#fff7d6;} .so-wx .tile.yellow .v {color:#f5a00f;}
.so-wx .tile.violet {background:#f1ecfd;} .so-wx .tile.violet .v {color:#7a5ce0;}
.so-hr {overflow-x:auto;border-top:1px solid #e6e9ef;margin-top:6px;}
.so-hr table {border-collapse:collapse;font-size:0.8rem;white-space:nowrap;}
.so-hr th, .so-hr td {padding:4px 8px;text-align:center;border:none;}
.so-hr th {font-weight:600;color:#3d4350;}
.so-hr td.k, .so-hr th.k {text-align:left;color:#6b7383;font-weight:500;position:sticky;left:0;background:#fff;}
.so-hr .ic {font-size:1.25rem;}
.so-hr .tmp {font-weight:700;color:#1f2937;}
.so-hr .pop {color:#2a78d6;}
.so-hr .nd {border-left:2px solid #b9a6f0;}
.so-hr .nd-b {display:inline-block;background:#7c5ce0;color:#fff;border-radius:999px;padding:0 7px;font-size:0.7rem;}
</style>""", unsafe_allow_html=True)


def _tip(text: str) -> str:
    """마우스를 올리면 뜨는 짧은 설명(물음표 동그라미)."""
    return f"<span class='so-tip'>?<span class='bx'>{html.escape(text)}</span></span>"


# ── 날씨(기상청 단기예보, 참고) ─────────────────────────────────────────────────
# 2026-12-07: 오른쪽 위 작은 날씨 카드 + 동네 고르기 + 펼치면 시간대별 표.
# 값은 기상청이 보낸 그대로(하늘상태·강수형태만 코드표대로 말로). 미세먼지·일출·체감온도는 단기예보에 없어 보여주지 않는다.
# 다른 격자의 동네는 그 격자 예보를 따로 받아야 한다. 받지 못했으면 다른 동네 예보로 대신하지 않고 '없음'으로 둔다.
import datetime as _dt  # noqa: E402
import math  # noqa: E402
import os as _os  # noqa: E402

from adapters import weather as _weather  # noqa: E402

_RAW = ROOT / "data" / "raw"
_live_ok = _os.environ.get("SEORON_NO_LIVE_API") != "1"


@st.cache_data(show_spinner=False)
def _dongs() -> dict[str, tuple[float, float]]:
    """가상 권역 행정동별 어르신 좌표 평균(실제 행정동 경계 안)."""
    b = pd.read_csv(DATA / "beneficiaries.csv", encoding="utf-8-sig")
    g = b.groupby("dong")[["lat", "lon"]].mean()
    return {str(d): (float(r["lat"]), float(r["lon"])) for d, r in g.iterrows()}


def _wx_dir(grid: tuple[int, int], main: tuple[int, int]) -> Path:
    return _RAW if grid == main else _RAW / "weather_grid" / f"{grid[0]}_{grid[1]}"


def _wx_refresh(lat: float, lon: float, grid, main) -> tuple[pd.DataFrame | None, str | None]:
    if grid == main:
        return _weather.refresh(_RAW, DATA)
    try:
        import dotenv
        dotenv.load_dotenv(ROOT / ".env")
        from f0.apiclient import PlatformClient
        df = _weather.fetch_forecast(PlatformClient(), lat, lon)
    except Exception as e:      # noqa: BLE001 — 실패는 설명만, 저장된 예보는 그대로
        return None, _weather.refresh_error_words(e)
    d = _wx_dir(grid, main)
    d.mkdir(parents=True, exist_ok=True)
    _weather.save_cache(df, d)
    return df, None


def _num(v) -> str:
    try:
        return f"{float(v):g}"
    except (TypeError, ValueError):
        return str(v)


def _pcp(v: str) -> str:
    v = str(v or "")
    if v in ("", "강수없음"):
        return "–"
    if "미만" in v:
        return "~1"
    return v.replace("mm", "")


def _hourly(wf: pd.DataFrame) -> pd.DataFrame:
    """예보 시각별 한 줄(코드 그대로)."""
    t = wf.pivot_table(index=["fcst_date", "fcst_time"], columns="category", values="value", aggfunc="first")
    t = t.reset_index()
    t["at"] = pd.to_datetime(t["fcst_date"] + t["fcst_time"], format="%Y%m%d%H%M")
    return t.sort_values("at").reset_index(drop=True)



def _word(row) -> str:
    pty = str(row.get("PTY", "0"))
    if pty != "0" and pty in _weather.VALUE_KO["PTY"]:
        return _weather.VALUE_KO["PTY"][pty]
    return _weather.VALUE_KO["SKY"].get(str(row.get("SKY", "")), "")


def _minmax(wf: pd.DataFrame, day: _dt.date) -> str:
    v = _weather.day_view(wf, day)
    lo = v.loc[v["category"] == "TMN", "value"]
    hi = v.loc[v["category"] == "TMX", "value"]
    if lo.empty and hi.empty:
        return "최저·최고 예보 없음"
    return f"최저 {_num(lo.iloc[0]) + '°' if not lo.empty else '–'} / 최고 {_num(hi.iloc[0]) + '°' if not hi.empty else '–'}"


def _lohi(wf: pd.DataFrame, day: _dt.date) -> tuple[str, str]:
    """기상청이 보낸 그날 최저(TMN)·최고(TMX). 없으면 '–'(시간별 값으로 지어내지 않음)."""
    v = _weather.day_view(wf, day)
    lo = v.loc[v["category"] == "TMN", "value"]
    hi = v.loc[v["category"] == "TMX", "value"]
    return (_num(lo.iloc[0]) + "°" if not lo.empty else "–", _num(hi.iloc[0]) + "°" if not hi.empty else "–")


def _half_day(h: pd.DataFrame, day: _dt.date, start: int, end: int, rep_hour: int):
    """오전(6~11시)·오후(12~17시) 한 줄: 대표 시각 하늘 + 그사이 비·눈이 있으면 '한때 ○', 강수확률은 가장 높은 값."""
    part = h[(h["at"].dt.date == day) & (h["at"].dt.hour >= start) & (h["at"].dt.hour <= end)]
    if part.empty:
        return None
    near = part.iloc[(part["at"].dt.hour - rep_hour).abs().argsort().iloc[0]]
    word = _word(near)
    wet = part[part.get("PTY", pd.Series("0", index=part.index)).astype(str) != "0"]
    if not wet.empty and str(near.get("PTY", "0")) == "0":
        word = f"{word}, 한때 {_word(wet.iloc[0])}"
    pops = pd.to_numeric(part.get("POP"), errors="coerce").dropna()
    return near, word, (f"{int(pops.max())}%" if not pops.empty else "–")


def _svg(kind: str, size: int = 96) -> str:
    """네이버 날씨처럼 그린 아이콘(구름은 회색 그라데이션, 비는 파란 줄, 해는 노란 원)."""
    cloud = ("<path d='M30 66 Q14 66 14 52 Q14 38 29 38 Q32 22 50 22 Q66 22 71 36 Q86 34 88 50 Q90 66 72 66 Z' "
             "fill='url(#cg)'/>")
    defs = ("<defs><linearGradient id='cg' x1='0' y1='0' x2='0' y2='1'><stop offset='0' stop-color='#f4f5f7'/>"
            "<stop offset='1' stop-color='#b8bcc4'/></linearGradient>"
            "<radialGradient id='sg'><stop offset='0' stop-color='#ffd84d'/><stop offset='1' stop-color='#ffb300'/>"
            "</radialGradient></defs>")
    sun = "<circle cx='{x}' cy='{y}' r='{r}' fill='url(#sg)'/>"
    rain = "".join(f"<rect x='{x}' y='{y}' width='3.2' height='{h}' rx='1.6' fill='#5aa0f0'/>"
                   for x, y, h in ((34, 72, 16), (43, 74, 22), (52, 72, 14), (61, 74, 20), (70, 72, 12)))
    snow = "".join(f"<circle cx='{x}' cy='{y}' r='3.4' fill='#9cc6f5'/>"
                   for x, y in ((36, 78), (50, 84), (64, 78), (43, 92), (57, 92)))
    body = {
        "sun": sun.format(x=50, y=50, r=26),
        "moon": "<path d='M60 22 A28 28 0 1 0 78 64 A22 22 0 1 1 60 22 Z' fill='#ffd84d'/>",
        "partly": sun.format(x=64, y=36, r=18) + cloud,
        "cloud": cloud,
        "rain": cloud + rain,
        "snow": cloud + snow,
        "sleet": cloud + rain[:len(rain) // 2] + snow,
        "shower": sun.format(x=66, y=32, r=15) + cloud + rain,
    }[kind]
    return (f"<svg width='{size}' height='{size}' viewBox='0 0 100 100' xmlns='http://www.w3.org/2000/svg'>"
            f"{defs}{body}</svg>")


def _kind(row) -> str:
    pty = str(row.get("PTY", "0"))
    if pty in ("1", "5"):
        return "rain"
    if pty in ("2", "6"):
        return "sleet"
    if pty in ("3", "7"):
        return "snow"
    if pty == "4":
        return "shower"
    sky = str(row.get("SKY", ""))
    if sky == "1":
        return "sun" if 6 <= row["at"].hour < 18 else "moon"
    return {"3": "partly", "4": "cloud"}.get(sky, "cloud")


# ── 예보 값으로 계산하는 것(지어내지 않음): 풍향 말, 체감온도, 일출·일몰 ─────────────────────
_DIR16 = ["북", "북북동", "북동", "동북동", "동", "동남동", "남동", "남남동",
          "남", "남남서", "남서", "서남서", "서", "서북서", "북서", "북북서"]


def _wind_word(vec) -> str:
    try:
        return _DIR16[int((float(vec) + 11.25) // 22.5) % 16] + "풍"
    except (TypeError, ValueError):
        return "바람"


def _feels(tmp, wsd, reh, month: int) -> float | None:
    """기상청 체감온도 식. 겨울(10~4월): 기온·풍속, 여름(5~9월): 기온·습도(Stull 습구온도). 값이 없으면 None."""
    try:
        t, v, rh = float(tmp), float(wsd), float(reh)
    except (TypeError, ValueError):
        return None
    if 5 <= month <= 9:
        tw = (t * math.atan(0.151977 * (rh + 8.313659) ** 0.5) + math.atan(t + rh) - math.atan(rh - 1.67633)
              + 0.00391838 * rh ** 1.5 * math.atan(0.023101 * rh) - 4.686035)
        return -0.2442 + 0.55399 * tw + 0.45535 * t - 0.0022 * tw ** 2 + 0.00278 * tw * t + 3.0
    vk = v * 3.6
    if t > 10 or vk < 4.8:
        return t
    return 13.12 + 0.6215 * t - 11.37 * vk ** 0.16 + 0.3965 * vk ** 0.16 * t


def _sun_times(lat: float, lon: float, day: _dt.date) -> tuple[str, str]:
    """일출·일몰 시각(KST) — NOAA 일출 계산식(태양 고도 -0.833°). 계산값이며 1~2분 차이가 날 수 있다."""
    def calc(rise: bool) -> str:
        n = day.timetuple().tm_yday
        lng_h = lon / 15
        t = n + ((6 if rise else 18) - lng_h) / 24
        m = 0.9856 * t - 3.289
        L = (m + 1.916 * math.sin(math.radians(m)) + 0.020 * math.sin(math.radians(2 * m)) + 282.634) % 360
        ra = math.degrees(math.atan(0.91764 * math.tan(math.radians(L)))) % 360
        ra = (ra + (math.floor(L / 90) * 90 - math.floor(ra / 90) * 90)) / 15
        sin_d = 0.39782 * math.sin(math.radians(L))
        cos_d = math.cos(math.asin(sin_d))
        cos_h = ((math.cos(math.radians(90.833)) - sin_d * math.sin(math.radians(lat)))
                 / (cos_d * math.cos(math.radians(lat))))
        if not -1 <= cos_h <= 1:
            return "–"
        h = (360 - math.degrees(math.acos(cos_h))) if rise else math.degrees(math.acos(cos_h))
        ut = (h / 15 + ra - 0.06571 * t - 6.622 - lng_h) % 24
        local = (ut + 9) % 24
        hh, mm = int(local), int(round((local - int(local)) * 60))
        if mm == 60:
            hh, mm = hh + 1, 0
        return f"{hh:02d}:{mm:02d}"
    return calc(True), calc(False)


def _strip(h: pd.DataFrame) -> str:
    """네이버 날씨처럼 가로로 넘겨 보는 시간대별 표."""
    if h.empty:
        return ""
    heads, ics, tmps, pops, pcps, rehs, wsds = [], [], [], [], [], [], []
    first_day = h["at"].iloc[0].date()
    for _, r in h.iterrows():
        nd = r["at"].hour == 0 and r["at"].date() != first_day
        cls = " class='nd'" if nd else ""
        lab = (f"<span class='nd-b'>{r['at'].month}/{r['at'].day}</span>" if nd else f"{r['at'].hour}시")
        heads.append(f"<th{cls}>{lab}</th>")
        ics.append(f"<td{cls}>{_svg(_kind(r), 30)}</td>")
        tmps.append(f"<td{cls}><span class='tmp'>{_num(r.get('TMP', ''))}°</span></td>")
        pops.append(f"<td{cls}><span class='pop'>{_num(r.get('POP', ''))}%</span></td>")
        pcps.append(f"<td{cls}>{html.escape(_pcp(r.get('PCP', '')))}</td>")
        rehs.append(f"<td{cls}>{_num(r.get('REH', ''))}</td>")
        wsds.append(f"<td{cls}>{_num(r.get('WSD', ''))}</td>")
    rows = [("", heads), ("", ics), ("기온", tmps), ("강수확률", pops), ("강수량 mm", pcps),
            ("습도 %", rehs), ("바람 m/s", wsds)]
    body = "".join(f"<tr><td class='k'>{k}</td>{''.join(c)}</tr>" for k, c in rows)
    return f"<div class='so-hr'><table>{body}</table></div>"


# 날씨 상태를 먼저 정해 두고, 작은 카드(오른쪽 위)와 펼친 자세히(전체 너비)에서 같이 쓴다.
_dongs_map = _dongs()
_dnames = sorted(_dongs_map)
_main_grid = _weather.latlon_to_grid(*_weather.region_center(DATA))
_ddefault = next((n for n in _dnames if _weather.latlon_to_grid(*_dongs_map[n]) == _main_grid), _dnames[0])
_now_kst = _dt.datetime.now(_weather.KST)
_wx_today = _now_kst.date()
_wx_tomorrow = _wx_today + _dt.timedelta(days=1)
_now_floor = pd.Timestamp(_now_kst.replace(minute=0, second=0, microsecond=0, tzinfo=None))


def _wx_load(dong: str):
    lat, lon = _dongs_map[dong]
    grid = _weather.latlon_to_grid(lat, lon)
    return lat, lon, grid, _weather.load_cache(_wx_dir(grid, _main_grid))


def _wx_do_refresh(dong: str) -> None:
    lat, lon, grid, _ = _wx_load(dong)
    st.session_state.setdefault("weather_auto_tried", set()).add(grid)
    with st.spinner("기상청 예보를 받는 중…"):
        _, err = _wx_refresh(lat, lon, grid, _main_grid)
    res = dict(st.session_state.get("weather_result") or {})
    res[grid] = (err is None, err, _dt.datetime.now(_weather.KST).strftime("%H:%M"))
    st.session_state["weather_result"] = res


def _toggle_wx() -> None:
    st.session_state["wx_open"] = not st.session_state.get("wx_open", False)


def weather_card(compact: bool = False) -> str:
    """오른쪽 위 작은 날씨 카드. 고른 동네 이름을 돌려준다.
    compact: 왼쪽에 '놓치고 있는 일'이 없어 짧아질 때, 아래 칸(강수·일출·일몰)을 빼고 강수만 한 줄로 넣어 높이를 맞춘다."""
    with st.container(border=True, key="wx_box"):
        _sel, _tog = st.columns([1.5, 1], vertical_alignment="center", gap="small")
        is_open = st.session_state.get("wx_open", False)
        _tog.button("접기 ▴" if is_open else "시간대별 ▾", key="wx_toggle", on_click=_toggle_wx, width="stretch",
                    help="시간대별 기온·강수·습도·바람을 화면 전체 너비로 펼쳐 봅니다.")
        dong = _sel.selectbox("동네", _dnames, index=_dnames.index(_ddefault), key="wx_dong",
                              label_visibility="collapsed",
                            help="동네를 고르면 그 동네가 속한 기상청 예보 칸(약 5km)의 예보를 보여줍니다.")
        lat, lon, grid, wf = _wx_load(dong)
        if (_live_ok and _weather.needs_refresh(wf)
                and grid not in st.session_state.get("weather_auto_tried", set())):
            _wx_do_refresh(dong)
            lat, lon, grid, wf = _wx_load(dong)
        h = _hourly(wf) if wf is not None and not wf.empty else pd.DataFrame()
        if h.empty:
            st.caption(f"{dong}(예보 칸 {grid[0]},{grid[1]}) 예보를 아직 받지 못했습니다.")
        else:
            ahead = h[h["at"] >= _now_floor]
            cur = (ahead if not ahead.empty else h).iloc[0]
            feels = _feels(cur.get("TMP"), cur.get("WSD"), cur.get("REH"), cur["at"].month)
            pcp = _pcp(cur.get("PCP", ""))
            rise, sset = _sun_times(lat, lon, cur["at"].date())
            lo, hi = _lohi(wf, _wx_today)
            tlo, thi = _lohi(wf, _wx_tomorrow)
            rows = ""
            for name, a, b, rh in (("오전", 6, 11, 9), ("오후", 12, 17, 15)):
                hd = _half_day(h, _wx_tomorrow, a, b, rh)
                if hd:
                    rows += (f"<div class='hd'><span class='nm'>{name}</span>{_svg(_kind(hd[0]), 28)}"
                             f"<span class='wd'>{html.escape(hd[1])}</span><span class='pp'>강수 {hd[2]}</span></div>")
            st.markdown(
                "<div class='so-wx'><div class='two'>"
                # 왼쪽: 현재
                f"<div class='side'><div class='pill'>현재 {cur['at'].month:02d}.{cur['at'].day:02d}</div>"
                f"<div class='hero'>{_svg(_kind(cur), 66)}<span class='t'>{_num(cur.get('TMP', ''))}<sup>°</sup></span></div>"
                f"<div class='w'>{html.escape(_word(cur))} <span class='when'>{cur['at'].hour}시 예보</span></div>"
                f"<div class='lh'>최저 <b>{lo}</b> · 최고 <b>{hi}</b></div>"
                "<div class='meta'>"
                + (f"<span>체감 <b>{feels:.1f}°</b></span>" if feels is not None else "")
                + f"<span>습도 <b>{_num(cur.get('REH', ''))}%</b></span>"
                f"<span>{_wind_word(cur.get('VEC'))} <b>{_num(cur.get('WSD', ''))}m/s</b></span>"
                + (f"<span>강수 <b>{_num(cur.get('POP', ''))}%</b></span>" if compact else "") + "</div></div>"
                # 오른쪽: 내일
                f"<div class='side'><div class='pill'>내일 {_wx_tomorrow.month:02d}.{_wx_tomorrow.day:02d}</div>"
                f"<div class='tl'><span>최저</span><span>최고</span></div>"
                f"<div class='tt'>{tlo} <i>/</i> {thi}</div>"
                + (rows or "<div class='when'>내일 시간별 예보 없음</div>") + "</div>"
                + ("</div></div>" if compact else "</div><div class='tiles'>"
                f"<div class='tile blue'><div class='k'>지금 강수</div><div class='v'>{html.escape(pcp)}{'' if pcp == '–' else 'mm'} · {_num(cur.get('POP', ''))}%</div></div>"
                f"<div class='tile yellow'><div class='k'>일출</div><div class='v'>{rise}</div></div>"
                f"<div class='tile violet'><div class='k'>일몰</div><div class='v'>{sset}</div></div>"
                "</div></div>"),
                unsafe_allow_html=True)
    return dong


def weather_detail(dong: str) -> None:
    """펼친 시간대별 날씨 — 화면 전체 너비."""
    lat, lon, grid, wf = _wx_load(dong)
    with st.container(border=True, key="wx_detail"):
        a, b = st.columns([3, 1], vertical_alignment="center")
        a.markdown(f"**{dong} 시간대별 날씨** · 기상청 단기예보")
        if b.button("기상청에서 지금 새로 받기", key="weather_refresh", disabled=not _live_ok, width="stretch",
                    help="기상청 단기예보 API를 지금 한 번 부릅니다. 실패하면 저장된 예보를 그대로 둡니다."):
            _wx_do_refresh(dong)
            lat, lon, grid, wf = _wx_load(dong)
        res = (st.session_state.get("weather_result") or {}).get(grid)
        if res:
            ok, err, at = res
            if ok:
                st.success(f"{at}에 기상청에서 방금 받은 예보입니다.")
            else:
                st.warning(f"{at} 새로 받기 실패: {err}" + (" 아래는 저장해 둔 예보입니다." if wf is not None else ""))
        if wf is None or wf.empty:
            st.info(f"{dong}이 속한 예보 칸({grid[0]},{grid[1]})의 예보가 저장돼 있지 않습니다. "
                    "다른 동네 예보로 대신 보여주지 않습니다.")
            return
        h = _hourly(wf)
        st.markdown(f"**오늘 ({_wx_today.month}/{_wx_today.day})** {_minmax(wf, _wx_today)} &nbsp;·&nbsp; "
                    f"**내일 ({_wx_tomorrow.month}/{_wx_tomorrow.day})** {_minmax(wf, _wx_tomorrow)}")
        soon_h = h[(h["at"] >= _now_floor) & (h["at"].dt.date <= _wx_tomorrow)]
        if soon_h.empty:
            st.caption("오늘·내일 예보가 저장돼 있지 않습니다.")
        else:
            st.markdown(_strip(soon_h), unsafe_allow_html=True)
        sel = _dt.date.fromisoformat(date)
        if sel not in (_wx_today, _wx_tomorrow):
            sv = h[h["at"].dt.date == sel]
            if sv.empty:
                st.caption(f"고른 날짜 {date}의 예보는 없습니다(예보는 발표일부터 약 사흘 뒤까지만 나옵니다).")
            else:
                st.markdown(f"**고른 날짜 ({sel.month}/{sel.day})** {_minmax(wf, sel)}")
                st.markdown(_strip(sv), unsafe_allow_html=True)
        fresh = _weather.freshness_words(_weather.freshness(wf))
        if fresh:
            st.warning(fresh)
        st.caption(f"기상청 단기예보 · 발표 {wf['base_date'].iloc[0]} {wf['base_time'].iloc[0]} · 예보 칸 "
                   f"{wf['nx'].iloc[0]},{wf['ny'].iloc[0]} · 받은 시각 "
                   f"{str(wf['fetched_at'].iloc[0])[:16].replace('T', ' ')}. 기온·강수·습도·바람은 기상청이 보낸 값 그대로입니다. "
                   "체감온도는 기상청 체감온도 식으로, 일출·일몰은 위치·날짜로 계산한 값입니다(1~2분 차이 날 수 있음). "
                   "미세먼지는 단기예보에 없어 보여주지 않습니다. 날씨는 참고용이며 배정 계산에 쓰지 않습니다.")


def _scroll_to(key: str) -> None:
    """그 칸으로 화면을 옮긴다(그려진 뒤에 찾도록 잠깐 기다렸다가)."""
    import streamlit.components.v1 as components
    components.html("<script>(function(){const d=window.parent.document;let n=0;const t=setInterval(function(){"
                    f"const el=d.querySelector('.st-key-{key}');n++;"
                    "if(el){el.scrollIntoView({behavior:'smooth',block:'center'});clearInterval(t);}"
                    "if(n>40)clearInterval(t);},100);})();</script>", height=0)


MISSED_SHOW = 3          # '놓치고 있는 일'에 한 번에 보이는 줄 수
MISSED_ROW_PX = 40       # 한 줄 높이(작은 단추 포함, 줄 사이 띄움까지)


def _auto_scroll(key: str) -> None:
    """key 칸을 천천히 아래로 흘리고, 끝에 닿으면 잠깐 쉬었다 처음으로. 마우스를 올리면 멈춘다.
    Streamlit 화면 안에서 스크립트를 돌릴 수 없어, 같은 주소의 작은 틀(iframe)에서 바깥 화면을 움직인다."""
    import streamlit.components.v1 as components
    components.html(f"""<script>
(function() {{
  const doc = window.parent.document;
  function box() {{
    const k = doc.querySelector('.st-key-{key}');
    if (!k) return null;
    let el = k;
    while (el && el !== doc.body && el.scrollHeight <= el.clientHeight + 1) el = el.parentElement;
    if (el === doc.body) {{
      el = Array.from(k.querySelectorAll('*')).find(e => e.scrollHeight > e.clientHeight + 1) || null;
    }}
    return el;
  }}
  const w = window.parent;
  if (w.__soTicker) w.clearInterval(w.__soTicker);
  let paused = false, wait = 40, bound = null, pos = 0;
  w.__soTicker = w.setInterval(function() {{
    const el = box();
    if (!el) return;
    if (bound !== el) {{
      bound = el;
      el.addEventListener('mouseenter', () => paused = true);
      el.addEventListener('mouseleave', () => paused = false);
    }}
    if (paused) return;
    if (wait > 0) {{ wait--; return; }}
    if (Math.abs(el.scrollTop - pos) > 3) pos = el.scrollTop;      // 손으로 스크롤했으면 거기서 이어서
    if (el.scrollTop + el.clientHeight >= el.scrollHeight - 1) {{ el.scrollTop = 0; pos = 0; wait = 40; return; }}
    pos += 1;
    el.scrollTop = pos;
  }}, 50);
}})();
</script>""", height=0)


# ── 머리 줄: 왼쪽(3/4) 제목·날짜 카드·놓치고 있는 일 · 오른쪽(1/4) 작은 날씨 카드 ─────────────────
cfg = yaml.safe_load((ROOT / "config" / "region.yaml").read_text(encoding="utf-8"))
hp_days = (cfg.get("card_intake") or {}).get("high_priority_discharge_days")
_undecided = sum(1 for r in rows if needs_decision(r))
need_hi = [r for r in rows if needs_decision(r) and r["priority"] >= 2]

from store.impact import confirmed_conflicts  # noqa: E402

_bad = confirmed_conflicts(store, DATA, [date])
late = [r for r in first if r["urgent"] == "시간 지남" and r["status"] != STATUS_UNASSIGNED]
soon = [r for r in first if r["urgent"] == "임박" and r["status"] != STATUS_UNASSIGNED]
cancelled = [r for r in rows if r["status"] == STATUS_CANCELLED]

def _rid_list(ids: list[str], show: int = 5) -> str:
    """요청번호 R… 다섯 개까지, 나머지는 '외 N건'."""
    if not ids:
        return ""
    more = f"<span class='so-rid'>외 {len(ids) - show}건</span>" if len(ids) > show else ""
    return ("<div class='so-rids'>요청번호 " + "".join(f"<span class='so-rid'>{html.escape(x)}</span>" for x in ids[:show])
            + more + "</div>")


# 긴급 확인: 있을 때만 한 줄씩. 단추를 누르면 그 일을 하는 곳으로 바로 간다.
missed = []      # (아이콘, 문장, 단추, on_click, args)
if late or soon:
    r0 = (late or soon)[0]
    _lt = late or soon
    _lt_words = (f"시작 시각이 지났는데 확정 안 된 요청 {len(late)}건" if late
                 else f"{window}분 안에 시작하는데 확정 안 된 요청 {len(soon)}건")
    missed.append(("", f"<b>{_lt_words}</b>" + _rid_list([r_["request_id"] for r_ in _lt]),
                   "확인하기", _go_focus, (date, "approve", f"긴급 확인에서 온 자리 · {_lt_words}")))
if _bad:
    _bad_ids = sorted({b["request_id"] for b in _bad if b["request_id"]})
    missed.append(("", f"확정 일정이 지금 돌보미 근무와 안 맞음 <b>{len(_bad_ids) or len(_bad)}건</b>"
                       + _rid_list(_bad_ids),
                   "확인하기", _go_focus, (date, "release",
                                         f"긴급 확인에서 온 자리 · 근무와 안 맞는 확정 일정 {len(_bad_ids) or len(_bad)}건")))
if c[STATUS_NEEDS_REVIEW]:
    missed.append(("", f"요청 정보가 빠졌거나 틀려 매칭에 못 넣은 요청 <b>{c[STATUS_NEEDS_REVIEW]}건</b>",
                   "돌봄 요청으로", _go_requests, ({"view": "자료 확인 필요"},)))
if cancelled:
    missed.append(("", f"취소된 요청 <b>{len(cancelled)}건</b> · 빈자리에 다른 요청을 넣을 수 있는지 확인",
                   "취소·지연 대응", _go_events, (date, [r["request_id"] for r in cancelled],
                                                 f"긴급 확인에서 온 자리 · 취소된 요청 {len(cancelled)}건")))


def _missed_block() -> None:
    _mday = f"{dt.date.fromisoformat(date).month}/{dt.date.fromisoformat(date).day}({WEEK[dt.date.fromisoformat(date).weekday()]})"
    if missed:
        with st.container(border=True, key="alert_red_missed"):
            st.markdown(f"<div class='so-miss-h'>긴급 확인 {len(missed)}건"
                        + "</div>",
                       unsafe_allow_html=True)
            # 3건까지는 그대로, 더 많으면 3줄 높이 칸 안에서 천천히 흐르고 직접 스크롤도 된다
            box = (st.container(height=MISSED_ROW_PX * MISSED_SHOW, border=False, key="missed_scroll")
                   if len(missed) > MISSED_SHOW else st.container())
            with box:
                for i, (ic, text, btn, fn, args) in enumerate(missed):
                    with st.container(key=f"missed_row_{i}" + ("_end" if i == len(missed) - 1 else "")):      # 줄마다 옅은 구분선(글자와 단추가 같은 줄로 보이게)
                        a, b = st.columns([4, 1.2], vertical_alignment="center")
                        a.markdown(f"<div class='so-miss'><span class='so-dbadge'>{_mday}</span>{text}</div>",
                                   unsafe_allow_html=True)
                        b.button(btn, key=f"missed_{i}", on_click=fn, args=args)
            if len(missed) > MISSED_SHOW:
                _auto_scroll("missed_scroll")
    # 놓친 일이 없으면 아무것도 그리지 않는다(2026-12-08 사용자 요청)


st.title("오늘의 돌봄 현황")
# 왼쪽: 날짜 카드 + 놓치고 있는 일, 오른쪽: 날씨 카드(왼쪽 두 칸 높이에 맞춘다)
h1, h2 = st.columns([2.5, 1.4], vertical_alignment="top")
# 긴급 확인이 없거나 적어 왼쪽이 오른쪽(날씨)보다 짧아도 빈칸이 생기지 않게, '오늘 할 일'은 같은 왼쪽 칸에 바로 이어 붙인다
# (오른쪽 칸은 날씨 아래에 실시간 카드). 시간대별 날씨를 펼치면 그 표가 전체 너비라 예전처럼 두 줄로 나눈다(2026-12-09).
_stack = not st.session_state.get("wx_open", False)
if not missed and not _stack:
    # 놓친 일이 없으면 날짜 카드를 오른쪽 날씨 카드 높이까지 늘려, 그 아래 빈자리 없이 '오늘 할 일'이 바로 이어지게 한다.
    st.markdown("<style>[data-testid='stColumn']:has(.st-key-today_card) > [data-testid='stVerticalBlock'] {height:100%;}"
                "[data-testid='stColumn']:has(.st-key-today_card) > [data-testid='stVerticalBlock'] > div:has(.st-key-today_card)"
                " {height:100%;} .st-key-today_card {height:100%;justify-content:space-between;}</style>",
                unsafe_allow_html=True)
with h1:
    with st.container(border=True, key="today_card"):
        d1, d2, d3 = st.columns([3.0, 1.25, 1.3], vertical_alignment="center")
        d1.markdown(f"<div style='white-space:nowrap'><span class='so-bigdate'>{html.escape(_kdate(date))}</span>"
                    + ("<span class='so-pill'>오늘</span>" if date == today else "") + "</div>", unsafe_allow_html=True)
        with d2.popover("날짜 바꾸기", width="stretch"):
            # 달력으로도 고른다(2026-12-07). 운영일이 아닌 날(주말 등)을 고르면 그다음 운영일로 간다.
            _ss["status_cal"] = dt.date.fromisoformat(date)
            st.date_input("달력에서 고르기", key="status_cal", min_value=dt.date.fromisoformat(dates[0]),
                          max_value=dt.date.fromisoformat(dates[-1]), format="YYYY-MM-DD",
                          on_change=_pick_cal, args=(dates,))
            st.button("↩ 오늘로 돌아가기" if default_date == today else f"↩ 가장 가까운 운영일({_short(default_date)})로",
                      key="date_today", width="stretch", disabled=date == default_date,
                      on_click=lambda: st.session_state.update(status_date=default_date))
        with d3:
            _calc = ((run["created_at"][11:16] if run["created_at"][:10] == today      # 오늘 매칭했으면 시각만
                      else run["created_at"][5:16].replace("T", " ").replace("-", "/")) if run else "아직 안 함")
            st.button("↻ 새로고침", key="refresh", width="stretch", help="화면을 다시 불러와 최신 숫자를 보여 줍니다.")
            # 단추를 누르면 무엇이 되는지와 마지막 매칭 시각을 나눠 보여 준다(2026-12-07 A안: 단추 바로 아래 작게)
            st.markdown(f"<div class='so-lastrun'>마지막 매칭 {_calc}</div>", unsafe_allow_html=True)

        # 진행 막대: 전체 일정 중 얼마나 확정됐나(숫자는 모두 아래 목록과 같은 행에서 센다)
        _tot = c["total"]
        # 아래 '할 일' 순서(매칭 → 배정 승인 → 확정)대로: 자료 확인 필요·매칭 기다림·매칭 불가·승인 기다림·확정·취소
        _segs = [(STATUS_NEEDS_REVIEW, "#d98a1c"), (STATUS_NOT_RUN, "#b4b8c0"), (STATUS_UNASSIGNED, "#f09595"),
                 (STATUS_PROPOSED, "#2a78d6"), (STATUS_CONFIRMED, "#1d9e75"), (STATUS_CANCELLED, "#dde0e5")]
        _pct = round(100 * c[STATUS_CONFIRMED] / _tot) if _tot else 0
        _bar = "".join(f"<div style='width:{100 * c[s] / _tot:.2f}%;background:{col}'></div>"
                       for s, col in _segs if _tot and c[s])
        _leg = "".join(f"<span><i style='background:{col}'></i>{SHOW[s]} {c[s]}</span>" for s, col in _segs if c[s])
        st.markdown(
            f"<div class='so-prog'><div class='hd'><span>돌봄 일정 <b>{_tot}건</b> 중 "
            f"<b class='ok'>{c[STATUS_CONFIRMED]}건 돌봄 배정 확정</b></span><span class='pc'>{_pct}%</span></div>"
            f"<div class='bar'>{_bar}</div><div class='lg'>{_leg}</div></div>", unsafe_allow_html=True)
        _chips, _more = st.columns([3.3, 1.6], vertical_alignment="center")   # 규칙 바로 옆에 돌봄·배정하러 가기
        # 늘 기억할 규칙 두 가지: 왼쪽 '규칙' 표시는 위아래 가운데, 두 줄은 시작점을 맞춘다
        _chips.markdown(
            "<div class='so-rule'><span class='rk'>규칙"
            + _tip(f"먼저 챙길 분: 퇴원한 지 {hp_days}일이 안 된 어르신 요청은 '높음'으로 보고 먼저 매칭함. "
                   "돌보미 근무: 오전조 9~13시, 오후조 13~18시, 종일 9~18시. 4시간 이상 일하면 30분 쉼. "
                   "한 사람이 일주일에 15시간을 넘지 않음") + "</span>"
            "<div class='rl'>"
            f"<div>· 먼저 챙길 분: <b>퇴원 {hp_days}일 안 된 어르신</b></div>"
            "<div>· 돌보미 근무: <b>9~18시, 4시간마다 30분 휴게</b></div></div></div>",
            unsafe_allow_html=True)
        _more.button("돌봄·배정하러 가기", key="go_day_top", type="primary", width="stretch",
                     on_click=_go_day, args=(date,))
    _missed_block()

with h2:
    _wx_dong = weather_card(compact=not missed)
if st.session_state.get("wx_open", False):
    weather_detail(_wx_dong)

# ── 오늘 할 일: 담당자가 손대야 하는 것만 큰 숫자로. 없으면 '✓ 모두 완료' ─────────────────────────
def _sub(key: str, tone: str, label: str, n: int, words: str, done: str, button: str,
         on_click=None, args: tuple = ()) -> None:
    """매칭·승인 박스 안의 한 칸. 카드에는 이름·숫자·단추만, 풀어 쓴 설명은 이름 옆 물음표에."""
    head = f"<div class='k'>{html.escape(label)}{_tip(words) if words else ''}</div>"
    with st.container(key=f"sub_{key}"):
        _val = (f"<div class='v' style='color:{BAR[tone]}'>{n}<small>건</small></div>" if n
                else f"<div class='ok'>✓ {html.escape(done)}</div>")
        st.markdown(f"<div class='so-todo'>{head}<div class='vv'>{_val}</div></div>", unsafe_allow_html=True)
        _act(button if n else None, key, on_click, args)


def _step(label: str, arrow: bool = False) -> None:
    """카드 위 단계 배지(흰 바탕 · 남색 글자 · 남색 테두리). arrow 면 칸 오른쪽 끝(다음 배지 앞)까지 점선 화살표."""
    st.markdown(f"<div class='so-step'><span class='n'>{html.escape(label)}</span>"
                + ("<span class='ln'></span>" if arrow else "") + "</div>", unsafe_allow_html=True)


def _act(button: str | None, key: str, on_click=None, args: tuple = ()) -> None:
    """카드 맨 아래 줄. 단추가 없는 카드도 같은 높이를 비워 두어 이름·숫자 줄이 옆 카드와 맞게 한다."""
    if button:
        st.button(button, key=f"btn_{key}", on_click=on_click, args=args, type="primary")
    else:
        st.markdown("<div class='so-act-gap'></div>", unsafe_allow_html=True)


def _sub_row(key: str, tone: str, label: str, n: int, words: str, button: str, on_click=None, args: tuple = ()) -> None:
    """한 카드에 두 가지를 넣을 때의 한 줄: 이름(물음표) / 숫자 + 단추."""
    with st.container(key=f"subrow_{key}"):
        _val = (f"<div class='v' style='color:{BAR[tone]}'>{n}<small>건</small></div>" if n
                else "<div class='ok'>✓ 모두 완료</div>")
        st.markdown(f"<div class='so-todo'><div class='k'>{html.escape(label)}{_tip(words) if words else ''}</div>"
                    f"<div class='vv'>{_val}</div></div>", unsafe_allow_html=True)
        _act(button if n else None, key, on_click, args)   # 단추는 옆 칸 단추와 같은 줄


from planner.replan import KIND_DELAY, KIND_EXTEND  # noqa: E402


from app._received import CH_AUTO, CH_MANUAL, is_online, received_on  # noqa: E402


def _received_on(day: str) -> list[dict]:
    return received_on(store, DATA, day)


def _live_card() -> None:
    """오른쪽 칸(날씨 아래): 연계 복지관에서 자동으로 넘어온 오늘 요청. 최근 5건, 더 있으면 '모두 보기'."""
    from app._received import item_html
    rows = [r for r in _received_on(today) if r["channel"] == CH_AUTO]
    with st.container(border=True, key="live_card"):
        st.markdown(f"<div class='pl-top'><div class='pl-h'>연계 복지관 실시간 배정 요청</div>"
                    + (f"<div class='pl-n'>오늘 자동 접수 <b>{len(rows)}건</b></div></div>"
                       + "<div class='pl-list'>" + "".join(item_html(r, _enames) for r in reversed(rows)) + "</div>" if rows
                       else "<div class='pl-n'>오늘 자동 접수 없음</div></div>"), unsafe_allow_html=True)
        st.button("돌봄 요청에서 모두 보기 →", key="live_more", type="tertiary", width="stretch",
                  on_click=_go_requests, args=({"route": "자동"},))


def _apply_card() -> None:
    """오른쪽 칸 반쪽(실시간 배정 요청 옆): 아직 처리하지 않은 돌봄인력 신청. 처리는 '지원자 리스트'에서."""
    from app._received import applicant_html
    wait = sorted(store.applicants("대기"), key=lambda a: str(a.get("submitted_at") or a.get("created_at") or ""))
    on = sum(1 for a in wait if is_online(a))
    with st.container(border=True, key="apply_card"):
        st.markdown("<div class='pl-top'><div class='pl-h'>새 돌봄인력 신청</div>"
                    + (f"<div class='pl-n'>처리 안 한 신청 <b>{len(wait)}건</b>" + (f" · 그중 온라인 {on}건" if on else "")
                       + "</div></div><div class='pl-list'>" + "".join(applicant_html(a) for a in reversed(wait)) + "</div>"
                       if wait else "<div class='pl-n'>처리 안 한 신청 없음</div></div>"), unsafe_allow_html=True)
        st.button("지원자 리스트에서 모두 보기 →", key="apply_more", type="tertiary", width="stretch",
                  on_click=_go_page, args=("applicants.py",))


def _toggle_req() -> None:
    st.session_state["req_open"] = not st.session_state.get("req_open", False)


def _received_table(recv: list[dict]) -> None:
    """펼친 표: 그 요청이 지금 어느 단계인지는 돌봄하는 날 현황에서 그대로 가져온다."""
    now_status = {}
    for d in sorted({r["service_date"] for r in recv if not r["store_status"] or r["store_status"] == "ready"}):
        if d in dates:
            for row in day_status(store, DATA, d, algorithm=algorithm)["rows"]:
                now_status[row["request_id"]] = SHOW[row["status"]]
    review = {"draft": SHOW[STATUS_NEEDS_REVIEW], "needs_review": SHOW[STATUS_NEEDS_REVIEW],
              "cancelled": SHOW[STATUS_CANCELLED]}
    with st.container(border=True, key="recv_table"):
        st.markdown(f"**{_short(date)}에 들어온 돌봄 요청 {len(recv)}건**")
        n_auto = sum(1 for r in recv if r["channel"] == CH_AUTO)
        opts = {f"전체 {len(recv)}": None, f"{CH_AUTO} {n_auto}": CH_AUTO, f"{CH_MANUAL} {len(recv) - n_auto}": CH_MANUAL}
        pick = st.pills("접수 경로", list(opts), default=list(opts)[0], key="recv_ch", label_visibility="collapsed")
        want = opts.get(pick)
        recv = [r for r in recv if want is None or r["channel"] == want]
        if not recv:
            st.info("이 경로로 들어온 요청이 없습니다.")
            return
        st.dataframe(pd.DataFrame([{
            "접수시간": r["requested_at"][11:16],
            "접수 경로": r["channel"],
            "요청": r["request_id"], "어르신": elder_label(r["beneficiary_id"], _enames),
            "서비스": SERVICE_KO.get(r["service_type"], r["service_type"]) + (" · 높음" if r["priority"] >= 2 else ""),
            "돌봄하는 날": _short(r["service_date"]) + (f" {_hhmm(r['start_min'])}~" if _hhmm(r["start_min"]) else ""),
            "지금 상태": review.get(r["store_status"]) or now_status.get(r["request_id"], "-"),
        } for r in recv]), hide_index=True, width="stretch", height=min(36 * (len(recv) + 1) + 4, 320))

# ── 내일 매칭 준비: 그날 일정은 전날까지 정한다 ─────────────────────────────────────────
def _alert(key: str, tone: str, eyebrow: str, title: str, tip: str, button: str | None = None,
           on_click=None, args: tuple = (), primary: bool = False) -> None:
    with st.container(border=True, key=f"alert_{tone}_{key}"):
        # 글은 왼쪽, 단추는 오른쪽 끝. 그 사이 빈자리는 옅은 회색 점선으로 이어 준다(2026-12-08 사용자 요청).
        with st.container(key=f"alrow_{key}", horizontal=True, vertical_alignment="center"):
            st.markdown(f"<div class='so-al-eb'>{html.escape(eyebrow)}</div>"
                        f"<div class='so-al-t'>{html.escape(title)}{_tip(tip) if tip else ''}</div>",
                        unsafe_allow_html=True)
            if button:
                st.markdown("<div class='so-al-dots'></div>", unsafe_allow_html=True)
                st.button(button, key=f"btn_{key}", on_click=on_click, args=args,
                          type="primary" if primary else "secondary")


# 2026-12-07 배치: 왼쪽(날짜 카드와 같은 폭)에 오늘 할 일·내일 매칭 준비, 오른쪽(날씨 아래)에 실시간 자동 접수
L2, R2 = (h1, h2) if _stack else st.columns([2.5, 1.4], vertical_alignment="top")
with L2:
    st.markdown("<div class='so-sec'>오늘 할 일</div>" if date == today
                else f"<div class='so-sec'>{_short(date)} 할 일</div>", unsafe_allow_html=True)
    _nr, _u, _p = c[STATUS_NOT_RUN], c[STATUS_UNASSIGNED], c[STATUS_PROPOSED]
    _at = "매칭" if (_nr or _undecided) else ("승인" if _p else "")      # 지금 어느 단계에 와 있나
    _m = "on" if _at == "매칭" else "done"
    _a = "on" if _at == "승인" else ("done" if not _at else "")
    _dec_words = ((f"매칭 불가 {_u}건 중 처리 방법을 안 정한 것"
                   + (f" · 그중 높음 {len(need_hi)}건('높음'은 퇴원 {hp_days}일 이내 어르신)" if need_hi else "")
                   + ". 요청마다 시간 바꾸기·다른 날·다른 기관이나 가족 연결·근무 바꾸기 중 정하고 센터·보호자에게 알려야 함.")
                  if _undecided else (f"매칭 불가 {_u}건 모두 처리 방법 정함." if _u else "매칭 불가 요청 없음."))
    _recv = _received_on(date)
    _todo_all = st.container(border=True, key="todo_all")     # 오늘 할 일 + 내일 매칭 승인 건을 한 상자에
    _todo_all.__enter__()
    t_flow, t_side = st.columns([3.5, 1])     # 앞: 매칭 → 배정 승인, 뒤: 함께 챙길 것(돌봄 요청·취소·지연)
    with t_flow:
        with st.container(border=True, key="todo_flow"):
            # 단계 배지는 각 카드 바로 위에 넣어 카드와 왼쪽 시작점이 같게 한다. 점선 화살표는 다음 배지 앞까지.
            cm, ca, cf = st.columns([2, 1, 1])     # 매칭 칸은 넓게(기다림 | 불가 가로로)
            with cm:
                _step(f"① 자동 매칭{' ✓' if _m == 'done' else ''}", arrow=True)
                _calc_words = (f"{_kdate(date)} 매칭을 아직 하지 않았습니다." if run is None
                               else "요청이 바뀐 뒤 아직 다시 매칭하지 않았습니다.")
                with st.container(key="sub_match", horizontal=True):     # 매칭 기다림 | 매칭 불가 가로로(없는 칸은 '모두 완료')
                    _sub_row("calc", "amber", "매칭 기다림", _nr, _calc_words, "매칭하기", _go_day, (date,))
                    _sub_row("decide", "red", "매칭 불가", _undecided, _dec_words, "처리하기", _go_decide, (date,))
            with ca:
                _step(f"② 배정 승인{' ✓' if _a == 'done' else ''}", arrow=True)
                _sub("approve", "blue", "승인 기다림", _p,
                     "매칭안이 나왔고 담당자가 배정 승인만 하면 됨." if _p else "승인할 매칭안 없음.",
                     "모두 완료", "배정 승인하기", _go_day, (date,))
            with cf:     # 담당자가 승인해 확정된 일정(돌보미가 실제로 나가는 일정)
                _step("③ 확정")
                _sub("confirmed", "green", "확정", c[STATUS_CONFIRMED],
                     f"담당자가 배정 승인해 확정된 {_kdate(date)} 돌봄 일정. 돌보미가 이 일정대로 나감.",
                     "아직 없음", "확정 목록 보기", _set_filter, (SHOW[STATUS_CONFIRMED],))
    with t_side:
        with st.container(border=True, key="todo_side"):
            if True:   # 취소·지연
                _evs = store.events(date)
                _cx = c[STATUS_CANCELLED]
                _dl = sum(1 for e in _evs if e["kind"] in (KIND_DELAY, KIND_EXTEND))
                st.markdown("<div class='so-flow so-flow1'><div><span class='n'>취소·지연</span>"
                            + _tip(f"{_kdate(date)} 일정 중 취소된 요청 {_cx}건, 시작이 늦어지거나 길어졌다고 등록한 일 {_dl}건. "
                                   "빈자리에 다른 요청을 넣거나 뒤 일정을 다시 맞춤.") + "</div></div>", unsafe_allow_html=True)
                with st.container(key="sub_events"):     # 다른 카드와 같은 세 줄: 이름 / 숫자 / 단추
                    _ev_val = (f"<div class='v2'><span>취소<b>{_cx}</b></span><span>지연<b>{_dl}</b>건</span></div>"
                               if _cx + _dl else "<div class='ok'>✓ 없음</div>")
                    st.markdown(f"<div class='so-todo'><div class='k'>취소·지연</div><div class='vv'>{_ev_val}</div></div>",
                                unsafe_allow_html=True)
                    _ev_ids = [r["request_id"] for r in cancelled] + [e["request_id"] for e in _evs
                                                                      if e["kind"] in (KIND_DELAY, KIND_EXTEND)]
                    _act("대응하기" if _cx + _dl else None, "events", _go_events,
                         (date, _ev_ids, f"오늘 할 일에서 온 자리 · 취소 {_cx}건 · 지연 {_dl}건"))

    if next_date:
        nd = next_day_readiness(store, DATA, next_date, algorithm=algorithm)
        _nd_rule = "그날 일정은 전날까지 정해야 함. "
        _nd_go = (next_date, "approve", f"내일 {_short(next_date)} 승인할 매칭")
        if not nd["run"]:
            _alert("next", "amber", "내일 매칭 승인 건", f"내일 {_short(next_date)} 매칭을 아직 하지 않았습니다.",
                   _nd_rule + f"내일 요청 {nd['total']}건" + (f", 그중 자료 확인 필요 {nd['review']}건" if nd["review"] else ""),
                   "내일 매칭 승인하러 가기", _go_focus, _nd_go, True)
        elif nd["proposed"] or nd["undecided"] or nd["review"]:
            bits = [f"확정 {nd['confirmed']}건", f"승인 기다림 {nd['proposed']}건"]
            if nd["unassigned"]:
                bits.append(f"매칭 불가 {nd['unassigned']}건"
                            + (f"(처리 방법 정할 것 {nd['undecided']}건)" if nd["undecided"] else "(모두 처리 방법 정함)"))
            if nd["review"]:
                bits.append(f"자료 확인 필요 {nd['review']}건")
            _alert("next", "amber", "내일 매칭 승인 건",
                   f"내일 {_short(next_date)} 승인 기다림 {nd['proposed']}건" if nd["proposed"]
                   else f"내일 {_short(next_date)} 일정이 아직 다 정해지지 않았습니다.",
                   _nd_rule + " · ".join(bits), "내일 매칭 승인하러 가기", _go_focus, _nd_go, True)
        # 내일 일정을 모두 확정했으면 아무것도 그리지 않는다(2026-12-09 사용자 요청)
    _todo_all.__exit__(None, None, None)
with R2:
    with st.container(key="live_wrap"):      # 실시간 배정 요청 | 새 돌봄인력 신청, 반씩
        _lc, _ac = st.columns(2, gap="small")
        with _lc:
            _live_card()
        with _ac:
            _apply_card()

# ── 일정 목록: 거르기(상태·서비스·우선순위)와 기준 시각은 목록 바로 위 ─────────────────────────
with st.container(border=True, key="req_list"):
    _title = st.empty()
    counts = {"전체": len(rows)}
    for stt in (STATUS_NOT_RUN, STATUS_PROPOSED, STATUS_UNASSIGNED, STATUS_CONFIRMED, STATUS_CANCELLED,
                STATUS_NEEDS_REVIEW):
        counts[SHOW[stt]] = c[stt]
    # 일 흐름 순서로 늘 같은 자리에 둔다(자리가 안 바뀌게). '자료 확인 필요'만 건수가 있을 때 붙인다
    opts = [k for k, v in counts.items() if k != SHOW[STATUS_NEEDS_REVIEW] or v]
    _zero = [i + 1 for i, k in enumerate(opts) if counts[k] == 0]
    if _zero:      # 0건 단추는 흐리게
        st.markdown("<style>" + ", ".join(f".st-key-status_filter button:nth-of-type({i})" for i in _zero)
                    + " {opacity:.45;}</style>", unsafe_allow_html=True)
    # 취소·지연 대응 › '돌봄 목록에서 보기'로 오면 그 상태로 걸러 그 건을 맨 위에 빨갛게 보여 준다(2026-12-09)
    _gl = st.session_state.pop("status_goto_list", None)
    _focus_rid = None
    if _gl:
        if _gl.get("filter") in opts:
            st.session_state["status_filter"] = _gl["filter"]
        _focus_rid = _gl.get("focus")
    if st.session_state.get("status_filter") not in opts:
        st.session_state["status_filter"] = "전체"
    f1, f2, f3, f4 = st.columns([4, 1.1, 1.1, 1.1], vertical_alignment="bottom")
    with f1:
        pick = st.pills("상태", opts, key="status_filter", format_func=lambda k: f"{k} {counts[k]}",
                        label_visibility="collapsed") or "전체"
    f2.selectbox("서비스", ["전체", "병원동행", "가사지원"], key="status_service")
    f3.selectbox("우선순위", ["전체", "높음", "일반"], key="status_priority",
                 help=f"'높음'은 퇴원 {hp_days}일 이내 어르신입니다.")
    with f4.popover("기준 시각", width="stretch"):
        st.time_input("지금 시각(판단 기준)", key="status_ref_time", step=600,
                      help="이 시각을 기준으로 곧 시작해야 하는 요청을 찾습니다. 평소에는 바꿀 필요 없습니다.")
        st.slider("'곧 시작' 기준(분)", 30, 240, step=30, key="status_window")
    if pick == "전체":
        shown = rows
    else:
        shown = [r for r in rows if SHOW[r["status"]] == pick]
    # 거른 목록도 '높음 · 처리 결정 필요'를 먼저, 그다음 우선순위·희망 시작 순(배정·승인 표와 같은 순서)
    if pick != "전체":
        shown = sorted(shown, key=lambda r: (not (r["priority"] >= 2 and needs_decision(r)), -r["priority"],
                                             r["latest_start_min"], r["request_id"]))
    _day = "오늘" if date == today else _short(date)
    _title.subheader(f"{_day} 일정 목록 {len(rows)}건" if pick == "전체"
                     else f"{pick} {len(shown)}건 (전체 요청 {len(rows)}건)")

    def _note(r) -> str:
        if r["status"] == STATUS_UNASSIGNED:
            return (r["decision"] + (f" — {r['decision_memo']}" if r.get("decision_memo") else "")) if r.get("decision") \
                else "처리 방법 정해야 함"
        if r["status"] == STATUS_CANCELLED:
            return "취소" + (f"({r['reason']})" if r["reason"] else "")
        if r["urgent"] == "시간 지남":
            return "시작 시각 지남 · 미확정"
        if r["urgent"] == "임박":
            return "곧 시작 · 미확정"
        return ""

    if not shown:
        st.info("조건에 맞는 요청이 없습니다.")
        sel_row = None
    else:
        # 전체 보기도 먼저 처리할 건(확인 필요)을 위에, 그 안에서 우선순위 높음 → 상태 → 시작 마감 순
        ordered = sorted(shown, key=lambda r: (r["request_id"] not in first_ids, -r["priority"],
                                               ALL_STATUSES.index(r["status"]), r["latest_start_min"])) \
            if pick == "전체" else shown
        if _focus_rid and any(r["request_id"] == _focus_rid for r in ordered):
            ordered = sorted(ordered, key=lambda r: r["request_id"] != _focus_rid)
            st.markdown(f"<span style='display:inline-block;border:1.5px solid #a32d2d;color:#a32d2d;border-radius:6px;"
                        f"padding:2px 10px;font-size:0.82rem;font-weight:700;margin-bottom:4px'>취소·지연 대응에서 온 자리 · "
                        f"{html.escape(_focus_rid)}</span>", unsafe_allow_html=True)
            _scroll_to("req_list")
        else:
            _focus_rid = None
        df = pd.DataFrame([{
            "요청": r["request_id"], "어르신": elder_label(r["beneficiary_id"], _enames),
            "서비스": SERVICE_KO[r["service_type"]] + (" · 높음" if r["priority"] >= 2 else ""),
            "희망 시작": f"{_hhmm(r['earliest_start_min'])}~{_hhmm(r['latest_start_min'])}",
            "돌보미": (f"{worker_label(r['worker_id'], _wnames)} · {_hhmm(r['arrive_min'])} 도착" if r["worker_id"] else "—"),
            "상태": SHOW[r["status"]], "비고": _note(r),
        } for r in ordered])

        def _badge(v):
            bg, fg = BADGE.get(v, ("#eef0f3", "#4b5262"))
            return f"background-color:{bg};color:{fg};font-weight:600"

        def _hit(row):
            on = _focus_rid and row["요청"] == _focus_rid
            return ["background-color:#fff5f5;color:#a32d2d;font-weight:700" if on else "" for _ in row]

        ev = st.dataframe(df.style.apply(_hit, axis=1).map(_badge, subset=["상태"]), hide_index=True, width="stretch",
                          on_select="rerun", selection_mode="single-row", key=f"req_table_{pick}",
                          height=min(38 + 35 * len(df), 460))
        picked = ev.selection.rows if ev and getattr(ev, "selection", None) else []
        sel_row = ordered[picked[0]] if picked else (ordered[0] if _focus_rid else None)
        st.caption("체크박스를 누르면 아래에 자세한 내용이 나옵니다. '높음'은 퇴원 "
                   f"{hp_days}일 이내 어르신입니다.")

    if sel_row is not None:
        r = sel_row
        _band = {STATUS_UNASSIGNED: "#f09595", STATUS_PROPOSED: "#2a78d6", STATUS_CONFIRMED: "#1d9e75",
                 STATUS_CANCELLED: "#efc93a", STATUS_NOT_RUN: "#b4b8c0", STATUS_NEEDS_REVIEW: "#d98a1c"}
        _late_ids = {e["request_id"] for e in store.events(date) if e["kind"] in (KIND_DELAY, KIND_EXTEND)}
        _col = "#efc93a" if r["request_id"] in _late_ids else _band.get(r["status"], "#b4b8c0")
        st.markdown(f"<style>.st-key-so_pick {{border-left:6px solid {_col} !important;}}</style>", unsafe_allow_html=True)
        if _ss.get("so_pick_seen") != r["request_id"]:          # 새로 고른 때만 그 카드로 화면을 옮긴다
            _ss["so_pick_seen"] = r["request_id"]
            _scroll_to("so_pick")
        with st.container(border=True, key="so_pick"):
            st.markdown(f"**{r['request_id']} · {elder_label(r['beneficiary_id'], _enames)} · {SERVICE_KO[r['service_type']]}** — "
                        f"{SHOW[r['status']]}")
            d1, d2, d3 = st.columns(3)
            d1.markdown(f"**희망 시작**  \n{_hhmm(r['earliest_start_min'])}~{_hhmm(r['latest_start_min'])}"
                        + (f"  \n병원 예약 {_hhmm(r['appointment_min'])}" if r["appointment_min"] is not None
                           and not pd.isna(r["appointment_min"]) else ""))
            d2.markdown(f"**우선순위**  \n{'높음' if r['priority'] >= 2 else '일반'}"
                        + (f" ({r['priority_reason']})" if r.get("priority_reason") else ""))
            d3.markdown(f"**돌보미**  \n{worker_label(r['worker_id'], _wnames) + ' · ' + _hhmm(r['arrive_min']) + ' 도착' if r['worker_id'] else '없음'}")
            if r["status"] == STATUS_UNASSIGNED:
                st.markdown(f"**매칭 불가 이유:** {r.get('detail') or REASON_KO.get(r['reason'], r['reason'] or '')}")
                st.markdown(f"**처리 방법:** {r.get('decision') or '아직 안 정함'}"
                            + (f" — {r['decision_memo']}" if r.get("decision_memo") else ""))
                st.caption("'누구도 맡을 수 없음'이면 근무·휴게 규칙상 어느 돌보미도 할 수 없는 요청입니다. "
                           "시간 바꾸기, 다른 날, 다른 기관·가족 연결, 그날 근무 바꾸기 중에서 정해 주세요.")
            if r["status"] != STATUS_CONFIRMED:
                st.button(f"{date} 돌봄·배정 승인에서 처리하기", key="go_pick", type="primary",
                          on_click=_go_decide if r["status"] == STATUS_UNASSIGNED else _go_day, args=(date,))
