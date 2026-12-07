"""오늘의 돌봄 현황 (W01) — 날짜별 요청이 지금 어느 단계인지 한눈에.

PRD FR-01(날짜·기관·서비스·우선순위 필터), FR-02(상태별 집계), FR-03(마감 임박·취소를 먼저, 우선순위 규칙 표시),
FR-04(집계 시각·자료 동기화 상태·데이터 모드). 숫자는 모두 저장소·계산 기록에서 센다(지어내지 않음).

2026-12-03 화면 정리: 기준 정보 한 줄 → 색 띠 숫자 카드 → 할 일 알림 카드(한 문장 + 단추) →
거르기 단추가 있는 짧은 요청 목록(줄을 고르면 자세히) → 30일 흐름·날씨.
"""
from __future__ import annotations

import datetime as dt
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
    "SOLVER_UNRESOLVED": "계산 중 배정 못 함", "MISSING_REQUIRED": "필수 정보 부족",
    "BENEFICIARY_BUSY": "같은 어르신의 다른 일정과 시간이 겹침",
    "QUOTA_EXCEEDED": "이달 지원 시간(가사 32시간·동행 12시간)을 다 씀",
}
# 화면에 보이는 상태 이름(저장소 값은 그대로 두고 말만 쉽게)
SHOW = {STATUS_CONFIRMED: "확정", STATUS_PROPOSED: "확정 대기", STATUS_UNASSIGNED: "배정 못 함",
        STATUS_NEEDS_REVIEW: "자료 확인 필요", STATUS_NOT_RUN: "계산 전", STATUS_CANCELLED: "취소"}
BADGE = {"확정": ("#e3f4ec", "#0f6e46"), "확정 대기": ("#fdf1dc", "#93590b"), "배정 못 함": ("#fbe7e7", "#a32d2d"),
         "자료 확인 필요": ("#fbe7e7", "#a32d2d"), "계산 전": ("#eef0f3", "#4b5262"), "취소": ("#eef0f3", "#4b5262")}
WEEK = "월화수목금토일"

store = Store()

from app._ui import alert_card, info_strip, page_css, stat_cards  # noqa: E402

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


def _go_decide(day: str) -> None:
    """배정·승인으로 가서 처리 결정이 필요한 높음 건을 맨 위에 안내한다."""
    st.session_state["goto_focus"] = "decide"
    _go_day(day)


def _set_filter(name: str) -> None:
    st.session_state["status_filter"] = name


with st.sidebar:
    st.header("보기 설정")
    date = st.selectbox("날짜", dates, index=dates.index(default_date), key="status_date")
    algorithm = st.selectbox("배정 방식", ["AI 최적화", "근거리", "신청순"],
                             help="아직 확정 안 된 요청을 어떤 방식의 계산 결과로 볼지 고릅니다. 확정은 방식과 상관없습니다.")
    service = st.selectbox("서비스", ["전체", "병원동행", "가사지원"])
    priority = st.selectbox("우선순위", ["전체", "높음", "일반"])
    st.divider()
    ref_default = now.time().replace(second=0, microsecond=0) if date == today else dt.time(9, 0)
    ref_time = st.time_input("지금 시각(판단 기준)", value=ref_default, step=600,
                             help="이 시각을 기준으로 곧 시작해야 하는 요청을 찾습니다.")
    window = st.slider("'곧 시작' 기준(분)", 30, 240, 120, step=30)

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

# ── 머리 줄 ───────────────────────────────────────────────────────────────
h1, h2 = st.columns([3, 1.2], vertical_alignment="bottom")
with h1:
    st.markdown("<div class='so-eyebrow'>01 · 오늘 운영</div>", unsafe_allow_html=True)
    st.title("오늘의 돌봄 현황")
with h2:
    _calc = run["created_at"][5:16].replace("T", " ").replace("-", "/") if run else "아직 안 함"
    st.caption(f"🟢 가상 데이터 · 배정 계산 {_calc} · 갱신 {now.strftime('%H:%M')}")
    st.button("현황 새로고침", key="refresh", width="stretch")

cfg = yaml.safe_load((ROOT / "config" / "region.yaml").read_text(encoding="utf-8"))
hp_days = (cfg.get("card_intake") or {}).get("high_priority_discharge_days")
info_strip([
    ("기관", "가상 돌봄기관 1곳"),
    ("날짜", _kdate(date) + (" · 오늘" if date == today else "")),
    ("배정 방식", algorithm),
    ("우선순위 기준", f"퇴원 {hp_days}일 이내 = 높음"),
    ("근무·휴게", "오전 9~13 · 오후 13~18 · 종일 9~18, 4시간 이상 휴게 30분, 주 15시간 이하"),
])

# ── 숫자 카드(아래 목록과 같은 행으로 센다) ─────────────────────────────────
_wait = c[STATUS_NOT_RUN] + c[STATUS_NEEDS_REVIEW]
_undecided = sum(1 for r in rows if needs_decision(r))
need_hi = [r for r in rows if needs_decision(r) and r["priority"] >= 2]
stat_cards([
    {"label": "들어온 요청", "value": c["total"], "unit": "건", "tone": "blue",
     "sub": f"계산 전·자료 확인 {_wait}건" if _wait else "모두 배정 계산에 들어감"},
    {"label": "확정", "value": c[STATUS_CONFIRMED], "unit": "건", "tone": "green",
     "sub": f"확정 대기 {c[STATUS_PROPOSED]}건"},
    {"label": "배정 못 한 요청", "value": c[STATUS_UNASSIGNED], "unit": "건", "tone": "red",
     "sub": (f"처리 결정 필요 {_undecided}건" + (f" · 그중 높음 {len(need_hi)}건" if need_hi else ""))
     if _undecided else "모두 처리 결정함"},
    {"label": "돌봄받을 어르신", "value": c["planned_people"], "unit": "명", "tone": "gray",
     "sub": f"확정 {c['confirmed_people']}명 · 같은 분 2건은 1명"},
])

# ── 할 일 알림 카드 ────────────────────────────────────────────────────────
alerts = []      # (key, tone, eyebrow, title, desc, button, on_click, args, primary)
if run is None:
    alerts.append(("calc", "amber", "계산 전", f"{_kdate(date)} 배정을 아직 계산하지 않았습니다.",
                   "배정·승인 화면에서 계산하면 여기에 확정 대기·배정 못 한 요청이 보입니다.",
                   "계산하러 가기", _go_day, (date,), True))

from store.impact import confirmed_conflicts  # noqa: E402

_bad = confirmed_conflicts(store, DATA, [date])
if _bad:
    alerts.append(("conflict", "red", "확정 일정 점검", f"확정 일정 {len(_bad)}건이 지금 인력·근무 조건과 맞지 않습니다.",
                   ", ".join(sorted({b['request_id'] or '-' for b in _bad})) + " — 취소·지연 대응 또는 배정·승인에서 확정 해제",
                   None, None, (), False))

late = [r for r in first if r["urgent"] == "시간 지남" and r["status"] != STATUS_UNASSIGNED]
soon = [r for r in first if r["urgent"] == "임박" and r["status"] != STATUS_UNASSIGNED]
if late or soon:
    r0 = (late or soon)[0]
    title = (f"시작 시각이 지났는데 확정 안 된 요청이 {len(late)}건 있습니다." if late
             else f"{window}분 안에 시작해야 하는데 확정 안 된 요청이 {len(soon)}건 있습니다.")
    alerts.append(("soon", "amber", "곧 시작", title,
                   f"{r0['request_id']} · {SERVICE_KO[r0['service_type']]} · {_hhmm(r0['latest_start_min'])}까지 시작",
                   "목록 보기", _set_filter, ("확인 필요",), False))

if need_hi:
    _rest = _undecided - len(need_hi)
    alerts.append(("decide", "red", "처리 결정 필요 · 높음 먼저",
                   f"퇴원 {hp_days}일 이내 어르신 요청 {len(need_hi)}건을 배정하지 못했습니다.",
                   "못 맡은 이유를 보고 시간 조정·다른 날·외부 연계·근무 변경 중에서 정해 주세요."
                   + (f" 일반 요청 {_rest}건도 처리 결정이 남아 있습니다." if _rest else ""),
                   "처리하기", _go_decide, (date,), True))
elif _undecided:
    alerts.append(("decide", "gray", "처리 결정", f"배정 못 한 요청 {_undecided}건의 처리 방법이 아직 없습니다.",
                   "우선순위 일반 요청입니다. 배정·승인 화면에서 처리 결정을 남길 수 있습니다.",
                   "처리하기", _go_decide, (date,), False))

if c[STATUS_PROPOSED]:
    alerts.append(("approve", "blue", "확정 대기", f"배정안 {c[STATUS_PROPOSED]}건이 담당자 확정을 기다립니다.",
                   "확정 전에 인력 일정과 이유를 확인하고 승인해 주세요.", "배정안 보기", _go_day, (date,), False))

cancelled = [r for r in rows if r["status"] == STATUS_CANCELLED]
if cancelled:
    alerts.append(("cancel", "gray", "취소", f"오늘 취소된 요청이 {len(cancelled)}건 있습니다.",
                   "빈자리에 다른 요청을 넣을 수 있는지 취소·지연 대응에서 확인하세요.",
                   "목록 보기", _set_filter, ("취소",), False))

if next_date:
    nd = next_day_readiness(store, DATA, next_date, algorithm=algorithm)
    if not nd["run"]:
        alerts.append(("next", "amber", "내일 확정", f"내일 {_short(next_date)} 배정을 아직 계산하지 않았습니다.",
                       f"요청 {nd['total']}건" + (f" · 자료 확인 필요 {nd['review']}건" if nd["review"] else "")
                       + " · 원칙: 그날 일정은 전날까지 확정합니다.", "내일 확정", _go_day, (next_date,), True))
    elif nd["proposed"] or nd["undecided"] or nd["review"]:
        bits = [f"확정 {nd['confirmed']}건", f"확정 대기 {nd['proposed']}건"]
        if nd["unassigned"]:
            bits.append(f"배정 못 함 {nd['unassigned']}건"
                        + (f"(처리 결정 필요 {nd['undecided']}건)" if nd["undecided"] else "(모두 처리 결정함)"))
        if nd["review"]:
            bits.append(f"자료 확인 필요 {nd['review']}건")
        alerts.append(("next", "amber", "내일 확정", f"내일 {_short(next_date)} 일정 확정이 끝나지 않았습니다.",
                       " · ".join(bits), "내일 확정", _go_day, (next_date,), True))
    else:
        alerts.append(("next", "green", "내일 확정", f"내일 {_short(next_date)} 일정을 모두 확정했습니다.",
                       f"확정 {nd['confirmed']}건 · 어르신 {nd['confirmed_people']}명"
                       + (f" · 배정 못 한 {nd['unassigned']}건은 처리 결정함" if nd["unassigned"] else ""),
                       "내일 확정", _go_day, (next_date,), False))

if not alerts:
    st.success("지금 처리할 일이 없습니다.")
for i in range(0, len(alerts), 2):
    cols = st.columns(2)
    for col, a in zip(cols, alerts[i:i + 2]):
        with col:
            alert_card(*a)

# ── 요청 목록 ─────────────────────────────────────────────────────────────
with st.container(border=True, key="req_list"):
    st.markdown(f"<div class='so-eyebrow'>{_kdate(date)} 요청</div>", unsafe_allow_html=True)
    _title = st.empty()
    counts = {"전체": len(rows), "확인 필요": len(first)}
    for stt in (STATUS_CONFIRMED, STATUS_PROPOSED, STATUS_UNASSIGNED, STATUS_NEEDS_REVIEW, STATUS_NOT_RUN,
                STATUS_CANCELLED):
        counts[SHOW[stt]] = c[stt]
    opts = [k for k, v in counts.items() if v or k in ("전체", "확인 필요")]
    if st.session_state.get("status_filter") not in opts:
        st.session_state["status_filter"] = "전체"
    pick = st.pills("보기", opts, key="status_filter", format_func=lambda k: f"{k} {counts[k]}",
                    label_visibility="collapsed") or "전체"
    if pick == "전체":
        shown = rows
    elif pick == "확인 필요":
        shown = first
    else:
        shown = [r for r in rows if SHOW[r["status"]] == pick]
    # 거른 목록도 '높음 · 처리 결정 필요'를 먼저, 그다음 우선순위·희망 시작 순(배정·승인 표와 같은 순서)
    if pick not in ("전체", "확인 필요"):
        shown = sorted(shown, key=lambda r: (not (r["priority"] >= 2 and needs_decision(r)), -r["priority"],
                                             r["latest_start_min"], r["request_id"]))
    _title.subheader(f"요청 {len(rows)}건" if pick == "전체" else f"{pick} {len(shown)}건 (전체 요청 {len(rows)}건)")

    def _note(r) -> str:
        if r["status"] == STATUS_UNASSIGNED:
            return (r["decision"] + (f" — {r['decision_memo']}" if r.get("decision_memo") else "")) if r.get("decision") \
                else "처리 결정 필요"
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
        ordered = sorted(shown, key=lambda r: (r["request_id"] not in first_ids, ALL_STATUSES.index(r["status"]),
                                               r["latest_start_min"])) if pick == "전체" else shown
        df = pd.DataFrame([{
            "요청": r["request_id"], "대상자": r["beneficiary_id"],
            "서비스": SERVICE_KO[r["service_type"]] + (" · 높음" if r["priority"] >= 2 else ""),
            "희망 시작": f"{_hhmm(r['earliest_start_min'])}~{_hhmm(r['latest_start_min'])}",
            "인력": (f"{r['worker_id']} · {_hhmm(r['arrive_min'])} 도착" if r["worker_id"] else "—"),
            "상태": SHOW[r["status"]], "비고": _note(r),
        } for r in ordered])

        def _badge(v):
            bg, fg = BADGE.get(v, ("#eef0f3", "#4b5262"))
            return f"background-color:{bg};color:{fg};font-weight:600"

        ev = st.dataframe(df.style.map(_badge, subset=["상태"]), hide_index=True, width="stretch",
                          on_select="rerun", selection_mode="single-row", key=f"req_table_{pick}",
                          height=min(38 + 35 * len(df), 460))
        picked = ev.selection.rows if ev and getattr(ev, "selection", None) else []
        sel_row = ordered[picked[0]] if picked else None
        st.caption("줄을 누르면 아래에 자세한 내용이 나옵니다. '높음'은 퇴원 "
                   f"{hp_days}일 이내 어르신입니다.")

    if sel_row is not None:
        r = sel_row
        with st.container(border=True):
            st.markdown(f"**{r['request_id']} · {r['beneficiary_id']} · {SERVICE_KO[r['service_type']]}** — "
                        f"{SHOW[r['status']]}")
            d1, d2, d3 = st.columns(3)
            d1.markdown(f"**희망 시작**  \n{_hhmm(r['earliest_start_min'])}~{_hhmm(r['latest_start_min'])}"
                        + (f"  \n병원 예약 {_hhmm(r['appointment_min'])}" if r["appointment_min"] is not None
                           and not pd.isna(r["appointment_min"]) else ""))
            d2.markdown(f"**우선순위**  \n{'높음' if r['priority'] >= 2 else '일반'}"
                        + (f" ({r['priority_reason']})" if r.get("priority_reason") else ""))
            d3.markdown(f"**인력**  \n{r['worker_id'] + ' · ' + _hhmm(r['arrive_min']) + ' 도착' if r['worker_id'] else '없음'}")
            if r["status"] == STATUS_UNASSIGNED:
                st.markdown(f"**못 맡은 이유:** {r.get('detail') or REASON_KO.get(r['reason'], r['reason'] or '')}")
                st.markdown(f"**처리 결정:** {r.get('decision') or '아직 안 정함'}"
                            + (f" — {r['decision_memo']}" if r.get("decision_memo") else ""))
                st.caption("'누구도 맡을 수 없음'이면 근무·휴게 규칙상 어느 인력도 할 수 없는 요청입니다. "
                           "시간 조정, 다른 날, 다른 기관·가족 연계, 그날 근무 변경 중에서 정해 주세요.")
            if r["status"] != STATUS_CONFIRMED:
                st.button(f"{date} 배정·승인에서 처리하기", key="go_detail",
                          on_click=_go_decide if r["status"] == STATUS_UNASSIGNED else _go_day, args=(date,))

with st.expander("상태별 건수 자세히"):
    cols = st.columns(3) + st.columns(3)
    for col, s_ in zip(cols, (STATUS_NEEDS_REVIEW, STATUS_NOT_RUN, STATUS_PROPOSED, STATUS_UNASSIGNED,
                              STATUS_CONFIRMED, STATUS_CANCELLED)):
        col.metric(SHOW[s_], f"{c[s_]}건")
    act = store.latest_activity()
    st.caption("마지막 기록: " + " · ".join(f"{k} {v[5:16].replace('T', ' ') if v else '없음'}" for k, v in act.items())
               + (f" · 계산 번호 {run['run_id']}" if run else ""))
    st.caption("'계산 전'은 요청이 바뀐 뒤 아직 다시 계산하지 않았다는 뜻입니다. 예전 계산 결과를 지금 것처럼 보여주지 않습니다. "
               "가상 요청의 '당일 취소' 표시는 아직 일어나지 않은 일이라 쓰지 않고, 담당자가 처리한 취소만 보입니다. "
               "협약기관 수락·진행·완료 단계는 후속 기능입니다.")


# ── 30일 흐름: 실험 결과 파일에서(오늘 날짜의 저장소 숫자와는 별개) ───────────
@st.cache_data(show_spinner=False)
def _trend(path_str: str) -> pd.DataFrame:
    from simulator.real_summary import daily_trend
    return daily_trend(pd.read_csv(path_str, encoding="utf-8-sig"))


from simulator.real_summary import latest_real_files  # noqa: E402

# 지금 화면 규칙(휴게 12~14시 중 30분, 엔진이 고름) 결과를 먼저, 없으면 예전 고정 휴게(모두 12시) 결과
_real = latest_real_files(ROOT / "data" / "experiments")
_tkey = "flex" if ("flex", "0.9") in _real else "base"
_tf = _real.get((_tkey, "0.9"))
_tbreak = {"flex": "휴게 12~14시 중 30분(배정 화면과 같음)", "base": "휴게 모두 12시(예전 조건)"}[_tkey]
if _tf is not None:
    import altair as alt

    _t = _trend(str(_tf))
    _t["방식"] = _t["algorithm"].map({"request_order": "신청순 (지금)", "optimize": "AI 최적화"})
    _t["날짜"] = pd.to_datetime(_t["service_date"])
    _t["어르신(명/일)"] = _t["unique_beneficiaries"].round(1)
    _gray, _teal = "#9a9890", "#1d9e75"
    with st.container(border=True):
        st.markdown("**30일 동안 하루에 제때 돌봄받은 어르신 (명)**")
        _x = alt.X("날짜:T", title=None, axis=alt.Axis(format="%m/%d", labelAngle=0))
        _y = alt.Y("어르신(명/일):Q", title=None, stack=None, scale=alt.Scale(zero=False))
        _tip = ["날짜:T", "방식:N", "어르신(명/일):Q"]
        _ai = _t[_t["algorithm"] == "optimize"]
        _area = alt.Chart(_ai).mark_area(color=_teal, opacity=0.18).encode(x=_x, y=_y)
        _lines = alt.Chart(_t).mark_line(strokeWidth=2).encode(
            x=_x, y=_y, tooltip=_tip,
            color=alt.Color("방식:N", scale=alt.Scale(domain=["AI 최적화", "신청순 (지금)"], range=[_teal, _gray]),
                            legend=alt.Legend(orient="top", title=None)))
        st.altair_chart((_area + _lines).properties(height=200), width="stretch")
        st.caption(f"바쁜 날(요청이 인력 근무시간의 90%) · {_tbreak} · 날마다 요청 조합 {int(_t['n_seeds'].max())}가지 평균 · "
                   "자세한 비교는 '효과 요약'", help=f"자료 파일: {_tf.name}")

# 날씨(기상청 단기예보, 참고). 2026-12-07: 실제 오늘·내일 예보를 늘 보여 API 동작을 확인할 수 있게 했다.
# 저장된 예보가 지났으면 화면을 연 사람마다 한 번 기상청에서 새로 받고, '지금 새로 받기' 단추도 둔다.
# 실패하면 저장된 예보를 그대로 두고 실패 이유를 보여 준다(해외 서버는 플랫폼 방화벽에 막힘).
import datetime as _dt  # noqa: E402
import os as _os  # noqa: E402

from adapters import weather as _weather  # noqa: E402

with st.expander("날씨 예보 (기상청 단기예보 · 실제 오늘·내일)", expanded=True):
    _raw, _proc = ROOT / "data" / "raw", ROOT / "data" / "processed"
    _wf = _weather.load_cache(_raw)
    _live_ok = _os.environ.get("SEORON_NO_LIVE_API") != "1"
    _auto = _live_ok and _weather.needs_refresh(_wf) and not st.session_state.get("weather_auto_tried")
    _clicked = st.button("기상청에서 지금 새로 받기", key="weather_refresh", disabled=not _live_ok,
                         help="기상청 단기예보 API를 지금 한 번 부릅니다. 실패하면 저장된 예보를 그대로 둡니다.")
    if _auto or _clicked:
        st.session_state["weather_auto_tried"] = True
        with st.spinner("기상청 단기예보 API를 부르는 중…"):
            _new, _err = _weather.refresh(_raw, _proc)
        st.session_state["weather_result"] = (_err is None, _err, _dt.datetime.now(_weather.KST).strftime("%H:%M"))
        if _new is not None:
            _wf = _new
    _res = st.session_state.get("weather_result")
    if _res:
        _ok, _err, _at = _res
        if _ok:
            st.success(f"{_at}에 기상청 단기예보 API에서 방금 받은 예보입니다(실시간 호출 성공).")
        else:
            st.warning(f"{_at} 새로 받기 실패: {_err} 아래는 저장해 둔 예보입니다.")
    if _wf is None or _wf.empty:
        st.info("저장된 예보가 없습니다.")
    else:
        st.caption(f"발표 {_wf['base_date'].iloc[0]} {_wf['base_time'].iloc[0]} · 격자 {_wf['nx'].iloc[0]},"
                   f"{_wf['ny'].iloc[0]}(가상 권역 중심, 동탄구) · 받은 시각 {str(_wf['fetched_at'].iloc[0])[:16].replace('T', ' ')}")
        _fresh = _weather.freshness_words(_weather.freshness(_wf))
        if _fresh:
            st.warning(_fresh)
        _today = _dt.datetime.now(_weather.KST).date()
        for _lbl, _d in (("오늘", _today), ("내일", _today + _dt.timedelta(days=1))):
            st.markdown(f"**{_lbl} ({_d.month}/{_d.day})**")
            _v = _weather.day_view(_wf, _d)
            if _v.empty:
                st.caption(f"{_lbl} 예보가 저장돼 있지 않습니다.")
            else:
                st.dataframe(_weather.by_time(_v), width="stretch", hide_index=True)
        _sel = _dt.date.fromisoformat(date)
        if _sel not in (_today, _today + _dt.timedelta(days=1)):
            _v = _weather.day_view(_wf, _sel)
            if _v.empty:
                st.caption(f"고른 날짜 {date}의 예보는 없습니다(예보는 발표일부터 약 사흘 뒤까지만 나옵니다).")
            else:
                st.markdown(f"**고른 날짜 ({_sel.month}/{_sel.day})**")
                st.dataframe(_weather.by_time(_v), width="stretch", hide_index=True)
        st.caption("값은 기상청이 보낸 그대로이고, 하늘상태·강수형태만 기상청 활용가이드의 코드표대로 말로 바꿨습니다. "
                   "날씨는 주의 표시용이며 배정 계산·일정 변경에 쓰지 않습니다.")

st.caption(f"우선순위 규칙: 실제 퇴원 {hp_days}일 이내면 '높음', 나머지는 '일반'. 배정 계산은 높음을 먼저 채웁니다"
           f"(못 맡을 때 벌점 10배). '곧 시작'은 지금 시각부터 {window}분 안에 시작해야 하는데 확정되지 않은 요청입니다.")
