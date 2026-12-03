"""오늘의 돌봄 현황 (W01) — 날짜별 요청이 지금 어느 단계인지 한눈에.

PRD FR-01(날짜·기관·서비스·우선순위 필터), FR-02(상태별 집계), FR-03(마감 임박·취소를 먼저, 우선순위 규칙 표시),
FR-04(집계 시각·자료 동기화 상태·데이터 모드). 숫자는 모두 저장소·계산 기록에서 센다(지어내지 않음).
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
}

store = Store()

st.title("오늘의 돌봄 현황")


@st.cache_data(show_spinner=False)
def _dates() -> list[str]:
    from planner.data import operating_dates
    return operating_dates(DATA)


def _hhmm(m) -> str:
    if m is None or (isinstance(m, float) and pd.isna(m)):
        return ""
    m = int(m)
    return f"{m // 60:02d}:{m % 60:02d}"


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

with st.sidebar:
    st.header("보기 설정")
    date = st.selectbox("날짜", dates, index=dates.index(default_date), key="status_date")
    st.caption("기관: 가상 기관 1곳(단일 기관 범위)")
    algorithm = st.selectbox("기준 배정안", ["AI 최적화", "근거리", "신청순"],
                             help="'제안·미배정'을 어떤 방식의 계산 결과로 볼지 고릅니다. 확정은 방식과 상관없이 승인된 것입니다.")
    service = st.selectbox("서비스", ["전체", "병원동행", "가사지원"])
    priority = st.selectbox("우선순위", ["전체", "높음", "일반"])
    statuses = st.multiselect("상태", list(ALL_STATUSES), default=list(ALL_STATUSES))
    st.divider()
    ref_default = now.time().replace(second=0, microsecond=0) if date == today else dt.time(9, 0)
    ref_time = st.time_input("기준 시각", value=ref_default, step=600,
                             help="이 시각을 기준으로 '늦어도 시작할 시각'이 가까운 요청을 '임박'으로 표시합니다.")
    window = st.slider("임박 기준(분)", 30, 240, 120, step=30)

ref_min = ref_time.hour * 60 + ref_time.minute
with st.spinner("현황을 모으는 중…"):
    status = day_status(store, DATA, date, algorithm=algorithm, ref_min=ref_min, urgent_window=window)
rows = filter_rows(status["rows"],
                   service={"병원동행": "hospital_escort", "가사지원": "household_support"}.get(service),
                   priority=None if priority == "전체" else priority, statuses=statuses)
c = summarize(rows)

# FR-04 집계 시각·동기화·데이터 모드
act = store.latest_activity()
sync = " · ".join(f"{k} {v[5:16].replace('T', ' ') if v else '없음'}" for k, v in act.items())
st.caption(f"집계 시각 {now.strftime('%Y-%m-%d %H:%M')} · 데이터: **가상**(합성 어르신·인력·요청, 병원 위치는 공공데이터) · "
           f"마지막 기록: {sync}")

run = status["run"]
if run is None:
    st.info(f"{date}은(는) 지금 자료로 '{algorithm}' 계산을 한 기록이 없습니다. 그래서 확인된 요청은 '계산 전'으로 보입니다. "
            "아래 단추를 누르면 배정·승인 화면에서 이 날짜가 계산되고, 돌아오면 여기에서 제안·못 맡은 요청이 보입니다.")
    if st.button(f"{date} 배정 계산하러 가기", key="go_calc", type="primary"):
        _go_day(date)
else:
    st.caption(f"기준 배정안: {algorithm} · 계산 실행 ID `{run['run_id']}` · 계산 시각 "
               f"{run['created_at'][:16].replace('T', ' ')}")

# 확정 일정 점검: 인력 설정·근무가 바뀐 뒤 확정과 맞지 않는 건(자동으로 바꾸지 않음)
from store.impact import confirmed_conflicts  # noqa: E402

_bad = confirmed_conflicts(store, DATA, [date])
if _bad:
    st.warning(f"확정 일정 {len(_bad)}건이 지금 인력·근무 조건과 맞지 않습니다: "
               + ", ".join(sorted({b['request_id'] or '-' for b in _bad}))
               + ". '취소·지연 대응' 또는 '배정·승인'의 확정 해제로 처리해 주세요.")

# FR-03 먼저 볼 것(카드와 아래 표가 같은 목록을 센다)
order = {"시간 지남": 0, "임박": 1}
# 못 맡은 요청은 담당자가 처리 결정을 남기면(보류 제외) 먼저 볼 것에서 뺀다.
first = [r for r in rows if (r["urgent"] and (r["status"] != STATUS_UNASSIGNED or needs_decision(r)))
         or r["status"] == STATUS_CANCELLED
         or (r["priority"] >= 2 and (r["status"] == STATUS_NEEDS_REVIEW or needs_decision(r)))]
first.sort(key=lambda r: (order.get(r["urgent"], 2), -r["priority"], r["latest_start_min"]))

# FR-02 큰 숫자 카드 (표에 보이는 행으로 센다 → 아래 표와 숫자가 같다)
from app._ui import kpi_cards  # noqa: E402

_wait = c[STATUS_NOT_RUN] + c[STATUS_NEEDS_REVIEW]
kpi_cards([
    {"tag": date, "tone": "teal", "icon": "assignment", "value": c["total"], "unit": "건", "label": "들어온 요청",
     "sub": f"계산 전·확인 필요 {_wait}건" if _wait else "모두 계산에 들어감"},
    {"tag": algorithm, "tone": "blue", "icon": "route", "value": c[STATUS_CONFIRMED] + c[STATUS_PROPOSED], "unit": "건",
     "label": "배정안 (확정 + 제안)", "sub": f"확정 {c[STATUS_CONFIRMED]}건 · 확정 대기 {c[STATUS_PROPOSED]}건"},
    {"tag": "확인 필요", "tone": "red", "icon": "person_off", "value": c[STATUS_UNASSIGNED], "unit": "건",
     "label": "못 맡은 요청", "sub": f"먼저 볼 것 {len(first)}건"},
    {"tag": "고유 인원", "tone": "gray", "icon": "volunteer_activism", "value": c["planned_people"], "unit": "명",
     "label": "돌봄받을 어르신", "sub": f"제안 포함 · 확정 {c['confirmed_people']}명"},
])

# 내일 확정 현황 — 그날 일정은 전날까지 확정한다(인력·이동 담당자가 전날 준비를 끝내도록).
if next_date:
    nd = next_day_readiness(store, DATA, next_date, algorithm=algorithm)
    with st.container(border=True):
        left, right = st.columns([4, 1], vertical_alignment="center")
        if not nd["run"]:
            tone, msg = "⚠️", (f"아직 배정 계산을 하지 않았습니다. 요청 {nd['total']}건"
                              + (f"(자료 확인 필요 {nd['review']}건)" if nd["review"] else ""))
        elif nd["proposed"] or nd["undecided"] or nd["review"]:
            parts = [f"확정 **{nd['confirmed']}건**", f"아직 확정 안 됨 **{nd['proposed']}건**"]
            if nd["unassigned"]:
                parts.append(f"못 맡은 요청 **{nd['unassigned']}건**"
                             + (f"(처리 결정 필요 {nd['undecided']}건)" if nd["undecided"] else "(모두 처리 결정함)"))
            if nd["review"]:
                parts.append(f"자료 확인 필요 {nd['review']}건")
            tone, msg = "⚠️", " · ".join(parts)
        else:
            tone, msg = "✅", (f"모두 확정했습니다. 확정 {nd['confirmed']}건, 어르신 {nd['confirmed_people']}명"
                              + (f" · 못 맡은 {nd['unassigned']}건은 처리 결정함" if nd["unassigned"] else ""))
        left.markdown(f"{tone} **내일({next_date}) 확정 현황** — {msg}")
        left.caption("원칙: 그날 일정은 전날까지 확정합니다. 그래야 인력과 이동 담당자가 전날 준비를 끝냅니다.")
        if right.button("내일 배정·승인", key="go_next", width="stretch",
                        type="primary" if tone == "⚠️" else "secondary"):
            _go_day(next_date)

with st.expander("상태별 건수 자세히"):
    cols = st.columns(3) + st.columns(3)        # 6칸 한 줄은 이름이 잘려 3칸 두 줄로
    for col, s in zip(cols, (STATUS_NEEDS_REVIEW, STATUS_NOT_RUN, STATUS_PROPOSED, STATUS_UNASSIGNED,
                             STATUS_CONFIRMED, STATUS_CANCELLED)):
        col.metric(s, f"{c[s]}건")
    p1, p2, p3 = st.columns(3)
    p1.metric("확정된 어르신(고유 인원)", f"{c['confirmed_people']}명", help="같은 어르신이 2건이어도 1명으로 셉니다.")
    p2.metric("확정 + 제안 어르신(고유 인원)", f"{c['planned_people']}명")
    p3.metric("보이는 요청", f"{c['total']}건")
    st.caption("승인 대기(협약기관·인력 수락), 진행, 완료: 해당 없음 — 협약기관 수락과 인력용 앱은 후속 단계 기능입니다.")


# 30일 흐름: 실제 조건 실험 결과 파일에서(오늘 날짜의 저장소 숫자와는 별개)
@st.cache_data(show_spinner=False)
def _trend(path_str: str) -> pd.DataFrame:
    from simulator.real_summary import daily_trend
    return daily_trend(pd.read_csv(path_str, encoding="utf-8-sig"))


from simulator.real_summary import latest_real_files  # noqa: E402

# 지금 화면 규칙(휴게 12~14시 중 1시간, 엔진이 고름) 결과를 먼저, 없으면 예전 고정 휴게(모두 12시) 결과
_real = latest_real_files(ROOT / "data" / "experiments")
_tkey = "flex" if ("flex", "0.9") in _real else "base"
_tf = _real.get((_tkey, "0.9"))
_tbreak = {"flex": "휴게 12~14시 중 1시간(배정 화면과 같음)", "base": "휴게 모두 12시(예전 조건)"}[_tkey]
if _tf is not None:
    import altair as alt

    from app._ui import is_dark

    _t = _trend(str(_tf))
    _t["방식"] = _t["algorithm"].map({"request_order": "신청순 (지금)", "optimize": "AI 최적화"})
    _t["날짜"] = pd.to_datetime(_t["service_date"])
    _t["어르신(명/일)"] = _t["unique_beneficiaries"].round(1)
    _gray, _teal = ("#7d838c", "#5dcaa5") if is_dark() else ("#9a9890", "#1d9e75")
    with st.container(border=True):
        st.markdown("**30일 동안 제때 돌봄받은 어르신 (명/일)**")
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
        st.caption(f"인력 바쁨(부하율 0.9) · {_tbreak} · 날마다 시드 {int(_t['n_seeds'].max())}개 평균 · "
                   f"자세한 비교는 '효과 요약' · 출처 파일: {_tf.name}")

# FR-03 먼저 볼 것
# 날씨(기상청 단기예보, 참고) — 저장된 실제 호출 결과만 읽는다. 화면을 열 때 외부로 호출하지 않는다.
from adapters import weather as _weather  # noqa: E402

with st.expander("날씨 예보 (기상청 단기예보, 참고)"):
    _wf = _weather.load_cache(ROOT / "data" / "raw")
    if _wf is None or _wf.empty:
        st.info("저장된 예보가 없습니다. `python -m adapters.fetch weather` 로 받으면 여기에 보입니다.")
    else:
        _key = date.replace("-", "")
        _lo, _hi = _wf["fcst_date"].min(), _wf["fcst_date"].max()
        st.caption(f"발표 {_wf['base_date'].iloc[0]} {_wf['base_time'].iloc[0]} · 격자 {_wf['nx'].iloc[0]},"
                   f"{_wf['ny'].iloc[0]}(가상 권역 중심, 동탄구) · 받은 시각 {str(_wf['fetched_at'].iloc[0])[:16].replace('T', ' ')}")
        _fresh = _weather.freshness_words(_weather.freshness(_wf))
        if _fresh:
            st.warning(_fresh)
        _day = _wf[_wf["fcst_date"] == _key]
        if _day.empty:
            st.warning(f"고른 날짜 {date}는 예보 범위({_lo}~{_hi}) 밖이라 날씨를 보여줄 수 없습니다. "
                       "가상 서비스일은 미래 날짜라 실제 예보와 맞지 않습니다. 아래는 가장 가까운 실제 예보입니다.")
            _day = _wf[_wf["fcst_date"] == _lo]
        st.dataframe(_weather.by_time(_day), width="stretch", hide_index=True)
        st.caption("값은 기상청이 보낸 그대로이고, 하늘상태·강수형태만 기상청 활용가이드의 코드표대로 말로 바꿨습니다. "
                   "날씨는 주의 표시용이며 배정 계산·일정 변경에 쓰지 않습니다.")

st.subheader("먼저 볼 것")
if not first:
    st.success("기준 시각에 급한 요청이 없습니다.")
else:
    def _why(r):
        bits = []
        if r["urgent"] == "시간 지남":
            bits.append(f"늦어도 시작할 시각({_hhmm(r['latest_start_min'])})이 지났는데 확정되지 않음")
        elif r["urgent"] == "임박":
            bits.append(f"{_hhmm(r['latest_start_min'])}까지 시작해야 함 · 아직 확정 안 됨")
        if r["status"] == STATUS_CANCELLED:
            bits.append("취소됨" + (f"({r['reason']})" if r["reason"] else ""))
        if r["priority"] >= 2 and r["status"] in (STATUS_UNASSIGNED, STATUS_NEEDS_REVIEW):
            bits.append(f"우선순위 높음({r['priority_reason']}) · {r['status']}")
        return " / ".join(bits)
    st.dataframe(pd.DataFrame([{
        "요청": r["request_id"], "대상자": r["beneficiary_id"], "서비스": SERVICE_KO[r["service_type"]],
        "희망 시작": f"{_hhmm(r['earliest_start_min'])}~{_hhmm(r['latest_start_min'])}",
        "상태": r["status"], "왜 먼저 보나": _why(r),
        "못 맡은 이유": r.get("detail") or REASON_KO.get(r["reason"], r["reason"] or ""),
        "처리 결정": r.get("decision") or ("아직 안 정함" if r["status"] == STATUS_UNASSIGNED else ""),
    } for r in first]), hide_index=True, width="stretch")
    if any(r["status"] == STATUS_UNASSIGNED for r in first):
        st.caption("'못 맡은 이유'에 '누구도 맡을 수 없음'이 있으면 근무·휴게 규칙상 어느 인력도 할 수 없는 요청입니다. "
                   "어르신·병원과 시간 조정, 다른 기관·가족 연계, 그날 근무 변경 중에서 정해 주세요. "
                   "'자리가 없음'이면 다른 요청과 바꾸거나 인력을 더 넣으면 됩니다. "
                   "정한 내용은 배정·승인 화면 '못 맡은 요청 처리 결정 남기기'에 기록하면 여기서 빠집니다.")
    if st.button(f"{date} 배정·승인에서 처리하기", key="go_first"):
        _go_day(date)
cfg = yaml.safe_load((ROOT / "config" / "region.yaml").read_text(encoding="utf-8"))
days = (cfg.get("card_intake") or {}).get("high_priority_discharge_days")
st.caption(f"우선순위 규칙: 실제 퇴원 {days}일 이내면 '높음'(2), 나머지는 '일반'(1). 배정 계산은 높은 우선순위를 먼저 채우도록 "
           "못 맡을 때 벌점을 10배로 둡니다. '임박'은 기준 시각부터 "
           f"{window}분 안에 시작해야 하는데 확정되지 않은 요청입니다.")

# 요청 목록
st.subheader(f"{date} 요청 목록")
if not rows:
    st.info("조건에 맞는 요청이 없습니다.")
else:
    st.dataframe(pd.DataFrame([{
        "요청": r["request_id"], "대상자": r["beneficiary_id"], "서비스": SERVICE_KO[r["service_type"]],
        "우선순위": "높음" if r["priority"] >= 2 else "일반",
        "희망 시작": f"{_hhmm(r['earliest_start_min'])}~{_hhmm(r['latest_start_min'])}",
        "예약": _hhmm(r["appointment_min"]), "상태": r["status"], "인력": r["worker_id"] or "",
        "도착": _hhmm(r["arrive_min"]),
        "못 맡은 이유": r.get("detail") or REASON_KO.get(r["reason"], r["reason"] or ""),
        "처리 결정": (r["decision"] + (f" — {r['decision_memo']}" if r.get("decision_memo") else ""))
                     if r.get("decision") else "",
        "임박": r["urgent"], "출처": r["source"],
    } for r in sorted(rows, key=lambda r: (ALL_STATUSES.index(r["status"]), r["latest_start_min"]))]),
        hide_index=True, width="stretch")
st.caption("'계산 전'은 요청이 바뀐 뒤 아직 다시 계산하지 않았다는 뜻입니다. 예전 계산 결과를 지금 것처럼 보여주지 않습니다. "
           "가상 요청의 '당일 취소' 표시는 아직 일어나지 않은 일이라 쓰지 않고, 담당자가 처리한 취소만 보입니다.")
