"""부족 자원·비용 리포트 페이지 (PRD W10).

같은 요청에서 휴게 운영·인력만 바꿔 다시 계산한 실험(tools/run_shortage_report.py)의
최신 결과를 읽어 보여준다. 숫자는 모두 tools/shortage_report.build() 계산값이다.
단가가 없으면 금액은 '계산 불가'로 둔다.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import altair as alt
import pandas as pd
import streamlit as st

from simulator.report import BY_KEY, area_corr_lines, area_distance
from tools.shortage_report import ALGO_KO, CERT, NA, REASON, SERVICE, build, latest_pair, to_markdown

EXP = Path(os.environ.get("SEORON_EXP_DIR") or ROOT / "data" / "experiments")  # 테스트용 덮어쓰기
DATA = ROOT / "data" / "processed"

st.markdown(
    """
    <div style='background:#fff3cd;border:1px solid #ffc107;border-radius:6px;
         padding:8px 16px;margin-bottom:12px;font-size:0.875rem;color:#856404;'>
    ⚠️ <b>가상 데이터 기반 실험</b> — 합성 데이터 시뮬레이션으로 계산한 추정입니다. 실제 기관의 효과가 아닙니다.
    </div>
    """,
    unsafe_allow_html=True,
)
st.title("부족 자원·비용 리포트")
st.caption("같은 날·같은 요청에서 **점심 휴게 시각과 인력 수만 바꿔** 다시 배정했습니다. "
           "인력을 늘리기 전에 무엇을 바꾸면 더 많은 어르신을 제때 돌볼 수 있는지, 비용은 얼마인지 봅니다.")

try:
    d_path, _ = latest_pair(EXP)
except SystemExit as e:
    st.info(f"아직 리포트용 실험 결과가 없습니다. `python -m tools.run_shortage_report` 를 먼저 실행하세요. ({e})")
    st.stop()


@st.cache_data(show_spinner="리포트를 계산하는 중...")
def _report(name: str) -> dict:  # name 은 캐시 키(새 실험 파일이면 다시 계산)
    return build(EXP, DATA)


r = _report(d_path.name)


@st.cache_data(show_spinner="행정동별 거리를 계산하는 중...")
def _area_distance(name: str) -> dict | None:  # name 은 캐시 키
    try:
        return area_distance(pd.read_csv(latest_pair(EXP)[1]), DATA)
    except (FileNotFoundError, KeyError, ValueError):
        return None
c = r["cost"]


def won(x) -> str:
    return NA if x is None or pd.isna(x) else f"{x:,.0f}원"


with st.expander("실험 조건과 비용 가정", expanded=False):
    st.markdown(
        f"- 실험 파일: `{r['days_path'].name}` · 요청별 결과 `{r['outcomes_path'].name}`\n"
        f"- 부하율 ρ {r['rho']} · {r['n_dates']}일 × 시드 {r['seeds']} · 하드 제약 위반 합계 "
        f"**{int(r['days']['violations'].sum())}건**\n"
        f"- 시급 {won(c.get('hourly_krw'))} (가정, `config/region.yaml`) · 유급시간 가정 `{c['paid_time']}` "
        f"(근무시간에서 무급 휴게를 뺀 시간)\n"
        f"- 월급(고정급) 모델 단가: {won(c.get('monthly_salary_krw'))} · 이동 1분당 교통비: "
        f"{won(c.get('transport_krw_per_min'))}\n"
        "- 추가 인력은 기존 동행 인력의 근무시간·휴게·출발지를 그대로 복제해 다시 배정했습니다. "
        "부족한 시간을 '몇 명 부족'으로 환산하지 않습니다.\n"
        "- 근무 규정: 휴게는 12~14시 중 1시간, 8시 출근은 아직 불가(기관 확인). '휴게 12·13시 나눔'은 이 규정 안이며 "
        "유급시간이 같아 추가 인건비를 0으로 계산했습니다. '규정 밖'이라고 적힌 시나리오는 예전 실험으로, 그대로 운영할 수 없습니다.")

algo = st.radio("배정 방식", ["optimize", "nearest"], horizontal=True,
                format_func={"optimize": "AI 최적화", "nearest": "근거리(기존 방식, 참고)"}.get)
t = r["tables"].get(algo)
if t is None:
    st.warning("이 방식의 결과가 실험 파일에 없습니다.")
    st.stop()

st.subheader("1. 무엇을 바꾸면 더 많은 어르신을 돌볼 수 있나 (하루 평균)")

# 한 줄 결론: 표의 계산값에서 고른다(문장 속 숫자도 계산값).
zero = t[(t["extra_cost_per_day"].fillna(-1) == 0) & (t.index != "base") & (t["d_unique"] > 0)]
paid = t[t["cost_per_added_person"].notna() & (t["extra_cost_per_day"].fillna(0) > 0) & (t["d_unique"] > 0)]
msgs = []
if not zero.empty:
    z = zero.loc[zero["d_unique"].idxmax()]
    msgs.append(f"**{z.label}**: 추가 비용 없이 하루 **{z.d_unique:+.1f}명** 더 제때 돌봄")
if not paid.empty:
    q = paid.loc[paid["cost_per_added_person"].idxmin()]
    msgs.append(f"돈을 들인다면 **{q.label}**이 가장 효율적: 늘어난 1명당 하루 {won(q.cost_per_added_person)}")
if msgs:
    st.success("  \n".join(msgs))

show = pd.DataFrame({
    "시나리오": t["label"],
    "제때 돌봄받은 어르신(명)": t["uniq"].round(1),
    "현재 대비(명)": t["d_unique"].round(1),
    "급한 요청을 못 맡은 비율": (t["high_unmet_rate"] * 100).round(1).astype(str) + "%",
    "추가 인건비/일": t["extra_cost_per_day"].map(won),
    "늘어난 1명당 비용/일": [("추가 비용 없음" if (c == 0 and d > 0) else won(v))
                          for v, c, d in zip(t["cost_per_added_person"], t["extra_cost_per_day"].fillna(-1), t["d_unique"].fillna(0))],
})
order = list(show["시나리오"])
bar_colors = ["#8a8980" if k == "base" else ("#2a78d6" if not BY_KEY[k].add else "#1c5cab") for k in t.index]
st.altair_chart(
    alt.Chart(show.assign(_c=bar_colors)).mark_bar(cornerRadiusEnd=4).encode(
        y=alt.Y("시나리오:N", sort=order, title=None, axis=alt.Axis(labelLimit=260)),
        x=alt.X("제때 돌봄받은 어르신(명):Q"),
        color=alt.Color("_c:N", scale=None, legend=None),
        tooltip=["시나리오", "제때 돌봄받은 어르신(명)", "현재 대비(명)", "추가 인건비/일"]),
    width="stretch")
st.dataframe(show, hide_index=True, width="stretch")
st.caption("'급한 요청' = 우선순위가 높은 요청(퇴원 14일 이내 등). "
           "'늘어난 1명당 비용' = 추가 인건비 ÷ 현재 대비 늘어난 인원(늘어난 인원이 0 이하이거나 단가가 없으면 계산하지 않음).")
with st.expander("자세한 숫자 보기"):
    st.dataframe(pd.DataFrame({
        "시나리오": t["label"],
        "배정한 요청(건)": t["assigned"].round(1),
        "요청 모두 충족 인원(명)": t["fully_met"].round(1),
        "병원동행 배정/요청": t["escort"].round(1).astype(str) + " / " + t["requests_escort"].round(1).astype(str),
        "인력 이동(분)": t["travel"].round(0).astype(int),
        "인력이 일한 비율": (t["utilization"] * 100).round(1).astype(str) + "%",
        "규칙 위반": t["violations"].astype(int),
    }), hide_index=True, width="stretch")

st.subheader(f"2. 지금은 왜 못 맡는 요청이 생기나 (현재 조건, {ALGO_KO.get(r['unmet_algo'])})")
u = r["unmet"]
IDLE_EASY = {"CAPACITY": "다른 일정과 겹침 (인력이 더 있으면 가능)", "BREAK": "점심 휴게 시간과 겹침",
             "WINDOW": "희망 시간이 근무시간과 안 맞음", "NO_SKILL": "자격 맞는 인력 없음", "ROUTE": "이동경로 확인 불가"}
idle = u["idle_check"].assign(진단=lambda x: x.idle_check.map(IDLE_EASY).fillna(x.idle_check),
                              서비스=lambda x: x.service_type.map(SERVICE))
st.markdown("못 맡은 요청을 **일정이 빈 자격 인력**에게 다시 넣어 보았습니다. 그래도 안 되면 원인은 사람 수가 아닙니다.")
st.dataframe(pd.DataFrame({"진단": idle["진단"], "서비스": idle["서비스"],
                           "미배정/일": idle["unmet_per_day"].round(1),
                           "비중": (idle["share"] * 100).round(1).astype(str) + "%"}),
             hide_index=True, width="stretch")
st.caption("'다른 일정과 겹침'은 인력을 늘리면, '점심 휴게 시간과 겹침'은 휴게 시각을 나누면, "
           "'희망 시간이 근무시간과 안 맞음'은 요청 시간을 조정해야 줄어듭니다. 엔진의 사유 코드와 별개인 진단용 분류입니다.")


def _rate_table(df: pd.DataFrame, key: str, label: str, fmt=lambda v: v) -> pd.DataFrame:
    return pd.DataFrame({label: df[key].map(fmt), "요청/일": df["requests_per_day"].round(1),
                         "미배정/일": df["unmet_per_day"].round(1),
                         "미충족률": (df["unmet_rate"] * 100).round(1).astype(str) + "%"})


tabs = st.tabs(["서비스별", "우선순위별", "시간대별", "권역별", "엔진 사유"])
with tabs[0]:
    st.dataframe(_rate_table(u["service_type"], "service_type", "서비스", SERVICE.get), hide_index=True)
with tabs[1]:
    st.dataframe(_rate_table(u["priority"], "priority", "우선순위", lambda v: f"{int(v)}"), hide_index=True)
    st.caption("우선순위 2 이상 = 퇴원 14일 이내 등 먼저 돌봐야 하는 요청")
with tabs[2]:
    st.dataframe(_rate_table(u["start_hour"], "start_hour", "희망 시작", lambda v: f"{int(v)}시"), hide_index=True)
with tabs[3]:
    st.dataframe(_rate_table(u["area"], "area", "행정동"), hide_index=True)
    st.caption("가까운 곳만 배정되는지 확인하려는 표입니다. 행정동은 실제 경계, 그 안의 어르신·요청은 가상입니다.")
    ad = _area_distance(d_path.name)
    if ad is None:
        st.info("인력에서 먼 동인지 비교하려면 이동시간 행렬과 어르신·인력 파일이 필요합니다.")
    else:
        st.markdown("**인력에서 먼 동일수록 더 못 맡는가?** (현재 조건, 같은 요청·같은 인력)")
        at = ad["table"]
        show = pd.DataFrame({"행정동": at["area"], "가장 가까운 인력까지(자동차 분, 중앙값)": at["near_worker_min"].round(1),
                             "요청/일": at["requests_per_day"].round(1)})
        for algo in ad["corr"]:
            show[f"미충족률 · {ALGO_KO.get(algo, algo)}"] = (at[f"unmet_rate_{algo}"] * 100).round(1).astype(str) + "%"
        st.dataframe(show, hide_index=True)
        src = {"osrm": "OSRM 도로 경로", "estimate": "직선거리 추정(estimate)"}.get(ad["source"], ad["source"])
        st.markdown("\n".join(f"- {line}" for line in area_corr_lines(ad, ALGO_KO)))
        st.caption(f"행정동 {ad['n_areas']}곳으로 계산한 참고값입니다(원인 증명 아님). 거리: 인력 출발지 → 어르신 집, {src}. "
                   "순위 상관은 +1에 가까우면 '멀수록 많이 못 맡음', 0 근처면 관계 없음입니다. "
                   "요청이 많은 동은 같은 시간대 경쟁도 커지므로, 거리와 요청 수 가운데 하나를 같게 놓고 "
                   "다른 하나의 관계가 남는지(편상관)도 함께 봅니다.")
with tabs[4]:
    rs = u["reason"]
    st.dataframe(pd.DataFrame({"사유": rs["reason"].map(lambda v: REASON.get(v, v)),
                               "확실성": rs["certainty"].map(lambda v: CERT.get(v, v)),
                               "미배정/일": rs["unmet_per_day"].round(1),
                               "비중": (rs["share"] * 100).round(1).astype(str) + "%"}), hide_index=True)
    st.caption("최적화는 미배정 원인을 증명하지 못해 '계산 중 미해결'로 남깁니다(PRD 6.5). 원인은 위 진단 표를 보세요.")

st.subheader("3. 내려받기")
col1, col2, col3 = st.columns(3)
col1.download_button("리포트(Markdown)", to_markdown(r).encode("utf-8"), "shortage_report.md", "text/markdown")
sc = pd.concat([x.assign(algorithm=k) for k, x in r["tables"].items()]).assign(
    source=r["days_path"].name, paid_time=c["paid_time"], hourly_krw=c.get("hourly_krw"))
col2.download_button("시나리오 표(CSV)", sc.to_csv(encoding="utf-8-sig").encode("utf-8-sig"),
                     "shortage_scenarios.csv", "text/csv")
um = pd.concat([x.assign(by=k) for k, x in u.items()], ignore_index=True).assign(source=r["outcomes_path"].name)
col3.download_button("미배정 집계(CSV)", um.to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig"),
                     "shortage_unmet.csv", "text/csv")
from tools.shortage_report import to_print_html  # noqa: E402

st.download_button("인쇄용 보고서(HTML)", to_print_html(r).encode("utf-8"), "shortage_report_print.html", "text/html",
                   help="파일을 열고 브라우저 인쇄(Ctrl+P) → 'PDF로 저장'. 가정·실험 파일·출처·가상 표시가 함께 들어 있습니다.")
st.caption("모든 내려받기 파일에 실험 파일 이름과 가정이 함께 들어갑니다. 이 화면도 브라우저 인쇄로 PDF 저장할 수 있습니다.")

# ── 4. 조건을 직접 바꿔 다시 계산 (FR-42) ──────────────────────────────────
st.subheader("4. 조건을 직접 바꿔 다시 계산하기")
st.caption("같은 요청에서 인력·휴게·근무 시간만 바꿔 '현재'와 나란히 계산합니다. 추가 인력은 기존 동행 인력의 근무패턴·출발지를 "
           "복제하고, 근무 연장은 근무 끝과 하루 최대 근무를 함께 늘립니다. 부족 시간을 '몇 명 부족'으로 바꾸지 않습니다.")
from simulator.report import BREAK_12_13, Scenario, custom_compare  # noqa: E402

q1, q2, q3, q4 = st.columns(4)
c_add = q1.number_input("동행 인력 추가(명)", 0, 5, 0)
c_stag = q2.checkbox("휴게 12·13시 나눔", help="휴게 시작을 인력마다 12시·13시로 번갈아 둡니다. 규정(12~14시 중 1시간) 안, 유급시간 같음.")
c_scope = q3.selectbox("근무 연장 대상", ["없음", "동행 가능 인력", "모든 인력"])
c_ext = q4.selectbox("근무 끝 늦추기", [0, 30, 60, 90, 120], format_func=lambda m: f"+{m}분" if m else "0분",
                     disabled=c_scope == "없음")
q5, q6 = st.columns(2)
c_days = q5.number_input("날짜 수", 1, 10, 3)
c_algo = q6.selectbox("배정 방식", ["nearest", "optimize"], format_func={"nearest": "근거리(빠름)", "optimize": "AI 최적화"}.get)
st.caption("협약기관 추가 조건은 협약 자료가 없어(후속 단계) 계산하지 않습니다.")
ext = 0 if c_scope == "없음" else int(c_ext)
custom = Scenario("custom", "직접 고른 조건: " + " · ".join(
    x for x in [f"동행 +{c_add}" if c_add else "", "휴게 12·13시 나눔" if c_stag else "",
                f"{c_scope} 근무 +{ext}분" if ext else ""] if x) or "직접 고른 조건(바꾼 것 없음)",
    add=int(c_add), break_starts=BREAK_12_13 if c_stag else (), extend_end=ext, extend_scope="all" if c_scope == "모든 인력" else "escort")
if st.button("다시 계산", type="primary", disabled=not (c_add or c_stag or ext)):
    with st.spinner("같은 요청으로 다시 계산하는 중…"):
        st.session_state["custom_cmp"] = custom_compare(DATA, custom, n_days=int(c_days), algorithm=c_algo,
                                                        rho=float(r["rho"][0]) if r["rho"] else 0.9,
                                                        hourly_krw=c.get("hourly_krw"), paid_time=c["paid_time"])
cc = st.session_state.get("custom_cmp")
if cc:
    tb = cc["table"]
    st.dataframe(pd.DataFrame({
        "조건": tb["label"], "고유 인원(하루 평균)": tb["uniq"].round(2), "변화": tb["d_unique"].round(2),
        "배정(건)": tb["assigned"].round(1), "동행 배정/요청": (tb["escort"].round(1).astype(str) + " / "
                                                         + tb["requests_escort"].round(1).astype(str)),
        "고우선 미충족률": (tb["high_unmet_rate"] * 100).round(1).astype(str) + "%",
        "늘어난 유급시간(분/일)": tb["added_paid_min"], "추가 인건비/일": tb["extra_cost_per_day"].map(won),
        "늘어난 1명당/일": tb["cost_per_added_person"].map(won), "규칙 위반": tb["violations"]}),
        hide_index=True, width="stretch")
    st.caption(f"{len(cc['dates'])}일 × 시드 {cc['seeds']} · 부하율 {cc['rho']} · "
               f"{ {'nearest': '근거리', 'optimize': 'AI 최적화'}[cc['algorithm']] } 기준. 고유 인원이 늘지 않으면 1명당 비용은 "
               "'계산 불가'입니다. 근무 연장이 실제 근로 규정상 가능한지는 확인하지 않았습니다.")
    st.download_button("다시 계산한 결과(CSV)", cc["raw"].to_csv(index=False).encode("utf-8-sig"),
                       "shortage_custom.csv", "text/csv")
