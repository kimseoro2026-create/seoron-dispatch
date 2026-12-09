"""돌봄 진행 — 확정된 그날 돌봄을 '진행 중 / 시작 전 / 끝남'으로 나눠 본다(2026-12-09 사용자 요청).

- 돌보미가 실제로 도착했는지 알려 주는 자료는 없다. 그래서 '진행 중'은 확정된 도착 시각과 끝나는 시각(점유 계산)을
  기준 시각과 비교해 나눈 값이다. 화면 물음표에 그렇게 밝힌다.
- 끝나는 시각은 엔진과 같은 점유 계산(planner.baseline._occupancy)에서 온다. 경로가 없으면 '경로 확인 필요'로 두고
  0분으로 바꾸지 않는다.
- 시간순은 시간표(세로 칸 = 그날 일하는 돌보미, 블록 = 맡은 어르신), 어르신순·돌보미순은 표(2026-12-09 사용자 요청).
  블록이나 표 줄을 누르면 아래 카드에 그 건이 나오고, 카드의 '취소·지연 등록'으로 등록 탭에 그 요청을 골라 둔다.
"""
from __future__ import annotations

import datetime as dt
import html
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st

from planner import work_rules as wr
from planner.replan import KIND_CANCEL, KIND_DELAY, KIND_EXTEND, KIND_KO
from store import Store
from app._combine import folder_tab_css  # noqa: E402
from app._names import elder_label, elder_names, worker_label, worker_names  # noqa: E402
from app._today import today_str  # noqa: E402

DATA = ROOT / "data" / "processed"
SERVICE_KO = {"hospital_escort": "병원동행", "household_support": "가사지원"}
TABS = ["시간순", "어르신순", "돌보미순"]

store = Store()
_ss = st.session_state


@st.cache_data(show_spinner=False)
def _dates() -> list[str]:
    from planner.data import operating_dates
    return operating_dates(DATA)


def _hhmm(m) -> str:
    return "" if m is None else f"{int(m) // 60:02d}:{int(m) % 60:02d}"


def _left(mins: int) -> str:
    h, m = divmod(max(0, int(mins)), 60)
    return (f"{h}시간 " if h else "") + (f"{m}분" if m or not h else "")


def _tip(text: str, right: bool = False) -> str:
    return (f"<span class='cp-tip{' r' if right else ''}'>?<span class='bx'>{html.escape(text)}</span></span>")


dates = _dates()
today = today_str()
_today_pick = next((d for d in dates if d >= today), dates[-1])
if _ss.get("cp_date") not in dates:
    _ss["cp_date"] = _today_pick
_ss.setdefault("cp_tab", TABS[0])
if _ss.get("cp_tab") not in TABS:
    _ss["cp_tab"] = TABS[0]


def _shift_date(step: int) -> None:
    i = dates.index(_ss["cp_date"]) + step
    _ss["cp_date"] = dates[max(0, min(len(dates) - 1, i))]


def _to_today() -> None:
    _ss["cp_date"] = _today_pick


st.title("돌봄 진행")

with st.container(key="cp_date_row", horizontal=True, vertical_alignment="center"):
    _i = dates.index(_ss["cp_date"])
    st.button("‹ 전날", key="cp_prev", on_click=_shift_date, args=(-1,), disabled=_i == 0)
    with st.container(key="cp_date_box", width=230):
        st.selectbox("날짜", dates, key="cp_date", label_visibility="collapsed",
                     format_func=lambda d: f"{d} ({'월화수목금토일'[dt.date.fromisoformat(d).weekday()]})")
    st.button("다음날 ›", key="cp_next", on_click=_shift_date, args=(1,), disabled=_i == len(dates) - 1)
    st.button("오늘", key="cp_today", on_click=_to_today, disabled=_ss["cp_date"] == _today_pick)
date = _ss["cp_date"]

# 기준 시각: 오늘이면 지금, 지난 날이면 하루 끝, 앞날이면 하루 시작
_now = dt.datetime.now(dt.timezone(dt.timedelta(hours=9)))
if date == today:
    ref = _now.hour * 60 + _now.minute
elif date < today:
    ref = 24 * 60
else:
    ref = -1

PX = 1.0                     # 시간표 1분 = 1px (1시간 = 60px)
PHASE_KO = {"go": "진행 중", "wait": "시작 전", "done": "끝남"}
# 근무 색: 인력·근무 화면 표와 같은 색(칸 머리 표시) + 블록 바탕은 같은 계열 옅은 색(2026-12-09 사용자 선택 2안)
SHIFT_CHIP = {"종일": ("#0f6e56", "#ffffff"), "단축종일": ("#5dcaa5", "#06382c"),
              "오전": ("#d9f2e8", "#085041"), "오후": ("#dbe9f8", "#0c447c")}
# 블록 바탕은 서비스 종류로 구분(2026-12-09 사용자 결정): 병원동행 옅은 파랑, 가사지원 옅은 노랑
SERVICE_BLOCK = {"hospital_escort": ("#e3eefa", "#3d6fa8"), "household_support": ("#fff3b8", "#e0b400")}

st.markdown(folder_tab_css("cp_tab"), unsafe_allow_html=True)
st.markdown("""<style>
[data-testid='stMainBlockContainer'] > [data-testid='stVerticalBlock'] > div:has(> div.st-key-cp_date_row)
  {position:sticky;top:117px;z-index:899;padding-top:16px;margin-top:-16px;background:#f3f5f9;gap:8px;
   box-shadow:0 0 0 100vmax #f3f5f9;clip-path:inset(-20px -100vmax 0 -100vmax);}
[data-testid='stMainBlockContainer'] > [data-testid='stVerticalBlock'] > div.st-key-cp_tab
  {position:sticky;top:173px;z-index:898;padding-top:16px;margin-top:-16px;background:#f3f5f9;
   box-shadow:0 0 0 100vmax #f3f5f9;clip-path:inset(-20px -100vmax 0 -100vmax);}
div.st-key-cp_date_row button {min-height:40px;padding:0 14px;background:#fff;}
div.st-key-cp_date_row button p {font-size:0.92rem;color:#1f2a44;}
.cp-ref {font-size:0.85rem;color:#5b6475;white-space:nowrap;}
.cp-tip {position:relative;display:inline-flex;align-items:center;justify-content:center;width:18px;height:18px;margin-left:6px;
  border-radius:50%;background:#eef0f3;color:#5b6475;font-size:0.72rem;font-weight:700;cursor:help;vertical-align:middle;}
.cp-tip .bx {display:none;position:absolute;z-index:1000;left:0;top:130%;width:300px;background:#1f2937;
  color:#fff;font-size:0.8rem;font-weight:400;line-height:1.5;padding:9px 11px;border-radius:8px;white-space:normal;}
.cp-tip.r .bx {left:auto;right:0;}
.cp-tip:hover .bx {display:block;}
.cp-kp {border:1px solid #d8dbe2;border-radius:8px;background:#fff;padding:4px 12px;display:flex;align-items:baseline;gap:8px;}
.cp-kp.on {border-color:#2a78d6;}
.cp-kp .k {font-size:0.85rem;color:#5b6475;font-weight:600;}
.cp-kp .v {font-size:1.15rem;font-weight:800;color:#1f2a44;line-height:1.5;}
.cp-kp.on .v {color:#0c447c;}
.cp-kp .v small {font-size:0.82rem;font-weight:700;color:#5b6475;margin-left:2px;}
div.st-key-cp_tab_body > div:has(> div.st-key-cp_kpi) {position:sticky;top:239px;z-index:897;background:#fff;
  padding:12px 0 10px;margin-top:-12px;box-shadow:0 0 0 16px #fff;clip-path:inset(-12px -16px -1px -16px);}
div.st-key-cp_kpi [data-testid='stMarkdownContainer'] {margin-bottom:0;}
.cp-sec {display:flex;align-items:center;gap:8px;font-size:0.95rem;font-weight:700;color:#3d4350;margin:14px 0 4px;}
.cp-sec .dot {width:9px;height:9px;border-radius:50%;display:inline-block;}
.cp-s {color:#8a93a3;font-size:0.85rem;}
.cp-chip {display:inline-block;border-radius:5px;padding:0 5px;font-size:0.7rem;font-weight:700;margin-top:2px;white-space:nowrap;}
div.st-key-cp_tt {border:1px solid #e3e7ee;border-radius:10px;padding:0 6px 8px;gap:0;overflow-x:auto;background:#fff;}
div.st-key-cp_tt [data-testid='stHorizontalBlock'] {gap:0;flex-wrap:nowrap;width:max-content;min-width:100%;}
div.st-key-cp_tt [data-testid='stColumn'] {flex:0 0 150px !important;width:150px !important;min-width:150px;max-width:150px;}
div.st-key-cp_tt [data-testid='stColumn']:first-child {flex:0 0 54px !important;width:54px !important;min-width:54px;}
div.st-key-cp_tt [data-testid='stColumn']:not(:first-child) {border-left:1.5px dashed #d3d8e0;}
div.st-key-cp_tt [data-testid='stColumn']:last-child {flex:1 1 0 !important;width:auto !important;min-width:0;max-width:none;}
div.st-key-cp_tt [data-testid='stMarkdownContainer'] {margin-bottom:0;}
.cp-th {text-align:center;font-weight:700;font-size:0.85rem;color:#1f2a44;padding:8px 2px 6px;border-bottom:1px solid #d8dde5;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.cp-th small {display:block;font-weight:400;color:#8a919e;font-size:0.72rem;}
.cp-th.live {color:#0c447c;}
.cp-th.cp-day {font-size:0.95rem;font-weight:800;color:#1f2a44;}
.cp-hr {position:relative;}
.cp-hr span {position:absolute;left:2px;font-size:0.8rem;font-weight:700;color:#3d4350;padding-top:2px;}
.cp-ln {position:absolute;left:0;right:0;border-top:1px solid #edf0f4;}
.cp-ln.half {border-top:1px dashed #f3f5f8;}
[class*='st-key-cpcol_'] {position:relative;gap:0;}
.cp-bg {position:absolute;inset:0;z-index:0;}
.cp-cx {position:absolute;left:6px;right:6px;box-sizing:border-box;border:1.5px dashed #b9c0cb;border-radius:0;
  background:repeating-linear-gradient(135deg,#f7f8fa 0 6px,#f1f3f6 6px 12px);padding:5px 8px;font-size:0.78rem;
  line-height:1.35;color:#8a93a3;overflow:hidden;z-index:0;}
.cp-cx.nar {right:auto;width:42px;padding:5px 4px;font-size:0.7rem;}
.cp-cx.nar .t, .cp-cx.nar .p {text-decoration:none;}
.cp-cx b {display:block;font-size:0.82rem;color:#7a8291;}
.cp-cx .t, .cp-cx .p {display:block;text-decoration:line-through;}
.cp-now {position:absolute;left:0;right:0;border-top:1.5px solid #a32d2d;z-index:3;pointer-events:none;}
.cp-hr .cp-now b {position:absolute;left:0;top:-9px;background:#a32d2d;color:#fff;font-size:0.64rem;font-weight:700;white-space:nowrap;
  border-radius:3px;padding:0 3px;line-height:16px;}
[class*='st-key-cpblk_'], [class*='st-key-cpblk_'] * {border-radius:0 !important;}
[class*='st-key-cpblk_'] .live, [class*='st-key-cpblk_'] .cp-chip {border-radius:4px !important;}
[class*='st-key-cpblk_'] {position:absolute !important;left:6px;right:6px;width:auto !important;z-index:1;gap:0;}
[class*='st-key-cpblk_'] [data-testid='stElementContainer']:has(button) {position:absolute;inset:0;z-index:2;}
[class*='st-key-cpblk_'] [data-testid='stElementContainer']:has(button) * {width:100%;height:100%;}
[class*='st-key-cpblk_'] button {opacity:0;min-height:0;cursor:pointer;}
[class*='st-key-cpblk_'] [data-testid='stElementContainer'] {height:100%;}
[class*='st-key-cpblk_'] [data-testid='stMarkdown'], [class*='st-key-cpblk_'] [data-testid='stMarkdown'] > div,
[class*='st-key-cpblk_'] [data-testid='stMarkdownContainer'] {height:100%;}
.cp-blk {height:100%;box-sizing:border-box;border-radius:0;padding:5px 8px;font-size:0.8rem;line-height:1.35;overflow:hidden;
  border:1px solid rgba(0,0,0,0.06);box-shadow:0 1px 2px rgba(0,0,0,0.05);}
.cp-blk b {display:block;font-size:0.82rem;font-weight:500;color:#3d4350;}
.cp-blk .t {display:block;font-size:0.8rem;font-weight:700;color:#1f2a44;}
.cp-blk .p {display:block;font-size:0.78rem;color:#3d4350;}
.cp-th .sh {display:inline-block;border-radius:4px;padding:0 6px;font-size:0.7rem;font-weight:700;margin-left:5px;
  vertical-align:1px;line-height:1.45;}
.cp-blk.go {box-shadow:0 0 0 2px #2a78d6 inset, 0 1px 3px rgba(0,0,0,0.08);}
.cp-blk.done {opacity:0.5;}
.cp-blk .live {display:inline-block;background:#2a78d6;color:#fff;border-radius:4px;padding:0 5px;font-size:0.68rem;
  font-weight:700;margin-left:4px;vertical-align:1px;}
.cp-blk.sel {outline:2.5px solid #1b2a55;outline-offset:1px;}
[class*='st-key-cpblk_']:hover .cp-blk {filter:brightness(0.96);}
.cp-lg {display:flex;gap:12px;font-size:0.78rem;color:#5b6475;margin-top:8px;align-items:center;}
.cp-lg i {display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:4px;vertical-align:-1px;}
.cp-lg.top {margin:0 0 6px;font-size:0.82rem;color:#3d4350;font-weight:600;}
.cp-lg i.dot {width:11px;height:11px;border-radius:50%;box-sizing:border-box;}
div.st-key-cp_card {border:1px solid #d8dbe2;border-radius:10px;background:#fff;padding:12px 16px;margin-top:10px;}
.cp-cd {width:100%;border-collapse:collapse;font-size:0.9rem;}
.cp-cd td {padding:6px 8px;border-bottom:1px solid #f0f2f5;}
.cp-cd td:first-child {color:#5b6475;width:110px;}
.cp-st {display:inline-block;border-radius:5px;padding:1px 8px;font-weight:700;font-size:0.8rem;}
.cp-st.go {background:#dbe9f8;color:#0c447c;} .cp-st.wait {background:#f1f3f6;color:#444c5a;} .cp-st.done {background:#f4f5f7;color:#8a919e;}
div.st-key-cp_ev button {background:#fbf1cf !important;border:1.5px solid #c9a227 !important;padding:0 16px !important;}
div.st-key-cp_ev button p {color:#6b5605 !important;font-weight:700;}
div.st-key-cp_ev button:hover {background:#f7e6ad !important;}
div.st-key-cp_cx_go button {min-height:0 !important;padding:3px 10px !important;}
div.st-key-cp_cx_go button p {font-size:0.82rem !important;}
</style>""", unsafe_allow_html=True)


def _pick_day(d: str) -> None:
    _ss["cp_date"] = d


def _pick(rid: str) -> None:
    _ss["cp_pick"] = rid


def _day_marks(d: str, n_now: int | None = None) -> list[tuple[str, str]]:
    """달력 칸의 표시: 확정 건수(취소로 빠진 건 뺌)와 취소 건수. 확정이 없는 오늘·앞날은 '승인 전'."""
    cancelled = set(store.cancelled_ids(d))
    n = n_now if n_now is not None else sum(1 for c in store.confirmed(d) if c["request_id"] not in cancelled)
    out = [(f"확정 {n}", "ok")] if n else ([("승인 전", "mut")] if d >= today else [])
    return out + ([(f"취소 {len(cancelled)}", "cx")] if cancelled else [])


def _go_event(rid: str, kind: str) -> None:
    _ss["event_date"] = date
    _ss["ev_tab_next"] = "취소·지연 등록"
    _ss["ev_pick"] = rid
    _ss["ev_kind_pick"] = KIND_KO[kind]
    _ss.pop(f"proposal_{date}", None)
    _ss.pop("ev_done", None)
    st.switch_page("events.py")


def _go_event_list(rids: list[str]) -> None:
    _ss["event_date"] = date
    _ss["ev_goto"] = list(rids)
    _ss["ev_goto_note"] = f"돌봄 진행에서 온 자리 · 오늘 취소 {len(rids)}건"
    st.switch_page("events.py")


# ── 그날 확정 돌봄 ─────────────────────────────────────────────────────
from planner.baseline import _occupancy  # noqa: E402
from planner.data import load_day  # noqa: E402

inst = load_day(DATA, date, **store.day_inputs(date))
by_id = {r["request_id"]: r for r in inst.requests}
_enames, _wnames = elder_names(store), worker_names(store)
evs = store.events(date)
delay = {}
for e in evs:
    if e["kind"] in (KIND_DELAY, KIND_EXTEND):
        delay[e["request_id"]] = delay.get(e["request_id"], 0) + int(e.get("minutes") or 0)
refilled = {c["request_id"] for e in evs for c in e["result"].get("changes", []) if c.get("kind") == "빈자리 채움"}

jobs, lost = [], []
for c in store.confirmed(date):
    r = by_id.get(c["request_id"])
    if r is None:
        lost.append(c["request_id"])
        continue
    start = int(c["arrive_min"])
    end, _ = _occupancy(r, inst.travel, start)
    if end is not None and ref >= end:
        phase = "done"
    elif ref >= start:
        phase = "go"
    else:
        phase = "wait"
    jobs.append({"rid": c["request_id"], "r": r, "worker": c["worker_id"], "start": start, "end": end,
                 "phase": phase, "name": elder_label(r["beneficiary_id"], _enames).split("(")[0]})
jobs.sort(key=lambda j: (j["start"], j["rid"]))
# 취소된 배정: 원래 자리에 흐린 점선 칸으로 남긴다(확정 건수에는 넣지 않음)
_cx_req = {x["request_id"]: x["payload"] for x in store.requests(status="cancelled") if x["service_date"] == date}
cx_jobs = []
for c in store.cancelled_assignments(date):
    p_ = _cx_req.get(c["request_id"])
    if p_ is None or c["request_id"] in {j["rid"] for j in jobs}:
        continue
    st_ = int(c["arrive_min"])
    cx_jobs.append({"rid": c["request_id"], "worker": c["worker_id"], "start": st_,
                    "end": st_ + int(p_.get("service_minutes") or 60), "svc": p_.get("service_type"),
                    "name": elder_label(p_["beneficiary_id"], _enames).split("(")[0]})
n = {p: sum(1 for j in jobs if j["phase"] == p) for p in ("go", "wait", "done")}
by_rid = {j["rid"]: j for j in jobs}
_slot_by = {v: k for k, v in wr.slots().items()}
shift_of = {w["worker_id"]: _slot_by.get((w["shift_start_min"], w["shift_end_min"]),
                                         f"{_hhmm(w['shift_start_min'])}~{_hhmm(w['shift_end_min'])}")
            for w in inst.workers}

st.segmented_control("보기", TABS, key="cp_tab", label_visibility="collapsed")
tab = _ss.get("cp_tab") or TABS[0]


def _chips(j: dict) -> str:
    out = ""
    if delay.get(j["rid"]):
        out += f"<span class='cp-chip' style='background:#faeeda;color:#633806'>{delay[j['rid']]}분 늦어짐</span> "
    if j["rid"] in refilled:
        out += "<span class='cp-chip' style='background:#e3f4ec;color:#0f6e46'>빈 시간에 넣음</span>"
    return out


def _when(j: dict) -> str:
    return f"{_hhmm(j['start'])}~{_hhmm(j['end']) if j['end'] is not None else '경로 확인 필요'}"


def _now_txt(j: dict) -> str:
    if j["end"] is None:
        return "경로 확인 필요"
    if j["phase"] == "go":
        return f"진행 중 · {_left(j['end'] - ref)} 남음"
    if j["phase"] == "wait":
        return f"시작 전 · {_left(j['start'] - ref)} 뒤" if ref >= 0 else "시작 전"
    return f"끝남 · {_hhmm(j['end'])}"


def _timetable(sel: str | None) -> None:
    """세로 칸 = 그날 일하는 돌보미, 블록 = 맡은 어르신(누르면 아래 카드)."""
    lo = min(j["start"] for j in jobs + cx_jobs) // 60 * 60
    hi = -(-max((j["end"] if j["end"] is not None else j["start"] + 60) for j in jobs + cx_jobs) // 60) * 60
    H = int((hi - lo) * PX)
    wids = sorted({j["worker"] for j in jobs + cx_jobs},
                  key=lambda w: min(j["start"] for j in jobs + cx_jobs if j["worker"] == w))
    now = (f"<div class='cp-now' style='top:{int((ref - lo) * PX)}px'></div>" if date == today and lo <= ref <= hi else "")
    with st.container(key="cp_tt"):
        W = [0.45] + [1] * len(wids) + [1]                 # 맨 끝 빈 칸: 남는 가로 공간까지 줄만 그림
        hc = st.columns(W)
        _d = dt.date.fromisoformat(date)                     # 왼쪽 위 빈 칸에 날짜
        hc[0].markdown(f"<div class='cp-th cp-day'>{_d.month}/{_d.day}<small>({'월화수목금토일'[_d.weekday()]})</small></div>",
                       unsafe_allow_html=True)
        for col, w in zip(hc[1:], wids):
            mine = [j for j in jobs if j["worker"] == w]
            live = any(j["phase"] == "go" for j in mine)
            sh = shift_of.get(w, "")
            bg, fg = SHIFT_CHIP.get(sh, ("#eef0f3", "#5b6475"))
            col.markdown(f"<div class='cp-th{' live' if live else ''}'>{html.escape(worker_label(w, _wnames).split('(')[0])} 돌보미"
                         f"<small>{html.escape(w)} · {len(mine)}건"
                         f"<span class='sh' style='background:{bg};color:{fg}'>{html.escape(sh)}</span></small></div>",
                         unsafe_allow_html=True)
        hc[-1].markdown("<div class='cp-th'>&nbsp;<small>&nbsp;</small></div>",
                        unsafe_allow_html=True)
        bc = st.columns(W)
        lines = "".join(f"<div class='cp-ln' style='top:{int((h - lo) * PX)}px'></div>" for h in range(lo, hi + 1, 60))
        lines += "".join(f"<div class='cp-ln half' style='top:{int((h - lo) * PX)}px'></div>" for h in range(lo + 30, hi, 60))
        hours = "".join(f"<span style='top:{int((h - lo) * PX)}px'>{h // 60:02d}:00</span>" for h in range(lo, hi, 60))
        now_lb = now.replace("></div>", f"><b>지금 {_hhmm(ref)}</b></div>") if now else ""
        bc[0].markdown(f"<div class='cp-hr' style='height:{H}px'>{lines}{hours}{now_lb}</div>", unsafe_allow_html=True)
        css = []
        bc[-1].markdown(f"<div class='cp-hr' style='height:{H}px'><div class='cp-bg'>{lines}</div>{now}</div>",
                        unsafe_allow_html=True)
        for col, w in zip(bc[1:], wids):
            css.append(f"div.st-key-cpcol_{w} {{height:{H}px;}}")
            with col:
                with st.container(key=f"cpcol_{w}"):
                    def _ov(c, js=jobs):                  # 취소 자리와 겹치는 확정 건(빈 시간에 넣은 건 등)
                        return [j for j in js if j["worker"] == c["worker"]
                                and j["start"] < c["end"] and (j["end"] or j["start"] + 60) > c["start"]]
                    cx_html = ""
                    for c in [x for x in cx_jobs if x["worker"] == w]:
                        ov = _ov(c)
                        for j in ov:                           # 겹치면 확정 건을 오른쪽으로 비켜 둔다
                            css.append(f"div.st-key-cpblk_{j['rid']} {{left:52px !important;}}")
                        body = (f"<b>취소</b><span class='p'>{html.escape(c['name'])}</span><span class='p'>어르신</span>"
                                f"<span class='t'>{_hhmm(c['start'])}</span>" if ov else
                                f"<b>취소</b><span class='t'>{_hhmm(c['start'])}~{_hhmm(c['end'])}</span>"
                                f"<span class='p'>{html.escape(c['name'])} 어르신 · {SERVICE_KO.get(c['svc'], '')}</span>")
                        cx_html += (f"<div class='cp-cx{' nar' if ov else ''}' style='top:{int((c['start'] - lo) * PX)}px;"
                                    f"height:{max(22, int((c['end'] - c['start']) * PX) - 2)}px' "
                                    f"title='{html.escape(c['name'])} 어르신 · {_hhmm(c['start'])}~{_hhmm(c['end'])} 취소'>"
                                    f"{body}</div>")
                    st.markdown(f"<div class='cp-bg'>{lines}</div>{cx_html}{now}", unsafe_allow_html=True)
                    for j in [x for x in jobs if x["worker"] == w]:
                        end = j["end"] if j["end"] is not None else j["start"] + 60
                        css.append(f"div.st-key-cpblk_{j['rid']} {{top:{int((j['start'] - lo) * PX)}px;"
                                   f"height:{max(22, int((end - j['start']) * PX) - 2)}px;}}")
                        with st.container(key=f"cpblk_{j['rid']}"):
                            bbg, _ = SERVICE_BLOCK.get(j["r"]["service_type"], ("#f1f3f6", "#444c5a"))
                            st.markdown(f"<div class='cp-blk {j['phase']}{' sel' if j['rid'] == sel else ''}' "
                                        f"style='background:{bbg}'>"
                                        f"<b>{SERVICE_KO[j['r']['service_type']]}"
                                        f"{'<span class=live>진행 중</span>' if j['phase'] == 'go' else ''}</b>"
                                        f"<span class='t'>{_when(j)}</span>"
                                        f"<span class='p'>{html.escape(j['name'])} 어르신</span>{_chips(j)}</div>",
                                        unsafe_allow_html=True)
                            st.button(f"{j['name']} 자세히", key=f"cp_b_{j['rid']}", on_click=_pick, args=(j["rid"],))
        st.markdown("<style>" + "".join(css) + "</style>", unsafe_allow_html=True)
    st.markdown("<div class='cp-lg'>" + "".join(
        f"<span><i class='dot' style='background:{SERVICE_BLOCK[k][0]};border:1.5px solid {SERVICE_BLOCK[k][1]}'></i>"
        f"{SERVICE_KO[k]}</span>" for k in SERVICE_BLOCK) +
                "<span><i style='background:#fff;box-shadow:0 0 0 2px #2a78d6 inset'></i>진행 중</span>"
                "<span><i style='background:#c5cad3;opacity:.6'></i>끝남(흐리게)</span>"
                + ("<span><i style='background:#f4f5f8;border:1.5px dashed #b9c0cb;box-sizing:border-box'></i>취소</span>"
                   if cx_jobs else "")
                + ("<span><i style='background:#a32d2d;height:2px'></i>지금</span>" if now else "") + "</div>",
                unsafe_allow_html=True)


def _table_pick(rows: list[dict], rids: list[str], key: str) -> None:
    import pandas as pd
    ev = st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", on_select="rerun",
                      selection_mode="single-row", key=key)
    picked = (ev.selection.rows if ev is not None and hasattr(ev, "selection") else []) or []
    if picked and _ss.get(f"{key}_last") != rids[picked[0]]:
        _ss["cp_pick"] = _ss[f"{key}_last"] = rids[picked[0]]


def _card(j: dict) -> None:
    r = j["r"]
    from app._contact import contact_popover
    with st.container(key="cp_card"):
        a, b = st.columns([3, 1.2], vertical_alignment="center")
        a.markdown(f"<div style='font-weight:800;font-size:1.05rem;color:#1f2a44'>{html.escape(j['name'])} 어르신 · "
                   f"{SERVICE_KO[r['service_type']]} <span class='cp-st {j['phase']}'>{PHASE_KO[j['phase']]}</span>"
                   f"<span class='cp-s' style='font-weight:400'> {html.escape(j['rid'])}</span></div>",
                   unsafe_allow_html=True)
        if j["phase"] != "done":
            with b:
                with st.container(key="cp_ev", horizontal=True, horizontal_alignment="right"):
                    st.button("취소·지연 등록", key=f"cp_ev_{j['rid']}", on_click=_go_event, width="content",
                              args=(j["rid"], KIND_EXTEND if j["phase"] == "go" else KIND_DELAY))
        hosp = (f"{_hhmm(r['appointment_min'])} 예약" if r["service_type"] == "hospital_escort"
                and r.get("appointment_min") is not None else "")
        rows = [("어르신", elder_label(r["beneficiary_id"], _enames)), ("돌보미", worker_label(j["worker"], _wnames)),
                ("시간", _when(j)), ("지금", _now_txt(j))] + ([("병원", hosp)] if hosp else [])
        st.markdown("<table class='cp-cd'>" + "".join(f"<tr><td>{k}</td><td>{html.escape(v)}</td></tr>" for k, v in rows)
                    + "</table>" + (f"<div style='margin-top:6px'>{_chips(j)}</div>" if _chips(j) else ""),
                    unsafe_allow_html=True)
        with st.container(horizontal=True, vertical_alignment="center", key="cp_ct"):
            contact_popover(f"{j['name']} 어르신", "elder", r["beneficiary_id"], elder_label(r["beneficiary_id"], _enames),
                            key=f"cp_ct_e_{j['rid']}", request=r)
            contact_popover(f"{worker_label(j['worker'], _wnames).split('(')[0]} 돌보미", "worker", j["worker"],
                            worker_label(j["worker"], _wnames), key=f"cp_ct_w_{j['rid']}")


with st.container(border=True, key="cp_tab_body"):
    _kpi = st.container(key="cp_kpi")                      # 숫자 카드까지 위에 고정
    k1, k2, k3, k4, k5 = _kpi.columns([1, 1, 1, 1, 1.5], vertical_alignment="center")
    for col, (lab, v, on) in zip((k1, k2, k3, k4), [("확정", len(jobs), False), ("진행 중", n["go"], True),
                                                     ("시작 전", n["wait"], False), ("끝남", n["done"], False)]):
        col.markdown(f"<div class='cp-kp{' on' if on else ''}'><div class='k'>{lab}</div>"
                     f"<div class='v'>{v}<small>건</small></div></div>", unsafe_allow_html=True)
    _ref_txt = _hhmm(ref) if 0 <= ref < 24 * 60 else ("하루 끝" if ref >= 24 * 60 else "하루 시작 전")
    k5.markdown(f"<div class='cp-ref' style='text-align:right'>기준 시각 {_ref_txt}"
                + _tip("돌보미 도착을 알려 주는 자료가 아직 없습니다. 확정된 도착 시각과 끝나는 시각(이동·병원 머무는 시간 포함)을 "
                       "기준 시각과 비교해 '진행 중·시작 전·끝남'으로 나눈 값입니다. 오늘은 지금 시각, 지난 날은 하루 끝, "
                       "앞날은 하루 시작 전이 기준입니다.", right=True) + "</div>", unsafe_allow_html=True)
    st.space("small")

    if not jobs:
        st.info(f"{date}에 확정된 돌봄이 없습니다. '돌봄·배정 승인'에서 승인하면 여기에 보입니다.")
    if lost:
        st.warning(f"확정 일정 {len(lost)}건은 지금 요청 목록에 없어 보여 주지 못했습니다({', '.join(lost)}). "
                   "'취소·지연 대응'에서 확인하세요.")

    if jobs:
        # 처음 고른 건: 진행 중 → 시작 전 → 첫 건
        if _ss.get("cp_pick") not in by_rid:
            _ss["cp_pick"] = next((j["rid"] for p in ("go", "wait") for j in jobs if j["phase"] == p), jobs[0]["rid"])
        if tab == TABS[0]:
            _timetable(_ss["cp_pick"])
        elif tab == TABS[1]:
            el = sorted(jobs, key=lambda j: (j["name"], j["start"]))
            _table_pick([{"☏ 어르신": f"{j['name']} 어르신", "서비스": SERVICE_KO[j["r"]["service_type"]],
                          "돌보미": f"{worker_label(j['worker'], _wnames).split('(')[0]} 돌보미", "시간": _when(j),
                          "상태": _now_txt(j)} for j in el],
                        [j["rid"] for j in el], f"cp_el_tbl|{date}")
        else:
            ws = sorted({j["worker"] for j in jobs}, key=lambda w: worker_label(w, _wnames))
            rows, rids = [], []
            for w in ws:
                mine = [j for j in jobs if j["worker"] == w]
                cur = (next((j for j in mine if j["phase"] == "go"), None)
                       or next((j for j in mine if j["phase"] == "wait"), None))
                rows.append({"☏ 돌보미": f"{worker_label(w, _wnames).split('(')[0]} 돌보미 ({w})", "건수": len(mine),
                             "오늘 차례": " → ".join(f"{j['name']} 어르신" for j in mine),
                             "지금": (f"진행 중 · {cur['name']} 어르신" if cur and cur["phase"] == "go" else
                                    f"다음 {_hhmm(cur['start'])} · {cur['name']} 어르신" if cur else "모두 끝남")})
                rids.append((cur or mine[-1])["rid"])
            _table_pick(rows, rids, f"cp_wk_tbl|{date}")
        _card(by_rid[_ss["cp_pick"]])

    cx = [rid for rid in store.cancelled_ids(date)]
    if cx:
        a, b = st.columns([4, 1.3], vertical_alignment="center")
        base = {r["request_id"]: r for r in load_day(DATA, date).requests}      # 취소로 빠진 요청도 이름을 찾는다
        names = ", ".join(elder_label(base[x]["beneficiary_id"], _enames).split("(")[0] if x in base else x for x in cx[:3])
        a.markdown(f"<div class='cp-sec'><span class='dot' style='background:#efc93a'></span>오늘 취소 {len(cx)}건"
                   f"<span class='cp-s' style='font-weight:400'>· {html.escape(names)}{' 외' if len(cx) > 3 else ''}</span></div>",
                   unsafe_allow_html=True)
        with b:
            st.button("취소·지연 목록에서 보기", key="cp_cx_go", on_click=_go_event_list, args=(cx,), width="stretch")

# 달력: 화면 맨 아래(고정은 탭 제목까지). 날짜를 누르면 그날로 바뀐다(2026-12-09 사용자 요청)
from app._calendar import month_calendar  # noqa: E402
st.space("small")
month_calendar("cp_cal", date, dates, today, lambda d: _day_marks(d, len(jobs) if d == date else None), _pick_day,
               legend=[("확정", "ok"), ("취소", "cx")])
