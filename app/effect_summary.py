"""효과 요약 — 여러 날·여러 시드 실험 결과를 한 화면에 모은다(심사·시연용).

숫자는 모두 실험 결과 파일(data/experiments)에서 계산한다. 화면에서 수치를 만들지 않는다.
  - 실제 조건 방식 비교: lab-m2-real_{base,brk2}_r{0.6,0.9,1.1}-*.csv (simulator.real_summary)
  - 취소·지연 재생 실험: 30day-*.csv
실제 조건 실험이 없으면 예전 summary-full-*.csv(자동차 가정)를 '예전 가정'으로 표시해 보여준다.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import altair as alt
import pandas as pd
import streamlit as st

from app._ui import no_strike
from simulator.real_summary import effect_view, latest_real_files, summarize_real

EXP = ROOT / "data" / "experiments"
BUSY = {"0.6": "여유", "0.9": "바쁨", "1.1": "매우 바쁨"}
BREAK = {"base": "모두 12시 (예전 자료)", "brk2": "12·13시 나눔", "flex": "12~14시 중 30분 (지금 규칙)"}
ALGO = {"request_order": "신청순", "nearest": "근거리", "optimize": "AI 최적화"}


def _is_dark() -> bool:
    try:
        return (st.context.theme.type or "light") == "dark"
    except Exception:
        return False


DARK = _is_dark()
GRAY, LIGHT_BLUE, BLUE = ("#5f5e58", "#5598e7", "#3987e5") if DARK else ("#b4b2a9", "#86b6ef", "#2a78d6")


@st.cache_data(show_spinner=False)
def _read(path_str: str) -> pd.DataFrame:   # 파일 이름(시각 포함)이 캐시 키
    return pd.read_csv(path_str, encoding="utf-8-sig")


def _latest(pattern: str) -> Path | None:
    files = sorted(EXP.glob(pattern), key=lambda p: p.name)
    return files[-1] if files else None


st.title("효과 요약")
st.caption("같은 요청·같은 인력으로 배정 방식과 휴게 운영만 바꿔 30일을 여러 번 계산한 결과입니다. "
           "하루 결과는 날마다 다르므로, 여기 숫자는 하루 평균입니다.")

files = latest_real_files(EXP)
have = {r for (_, r) in files if ("base", r) in files}

# 2026-12-02부터 기존 방식(신청순·근거리)도 인력 일정의 빈 시간에 끼워 넣는다. 그 전에 만든 실험 파일은
# '맨 뒤에만 붙이기' 기준선으로 계산해 AI와의 차이가 실제보다 크게 나왔을 수 있다(파일 이름의 날짜로 판단).
import re as _re
_old_base = [p.name for p in files.values()
             if (_m := _re.search(r"(\d{8})-\d{6}", Path(str(p)).name)) and _m.group(1) < "20261202"]
if _old_base:
    st.warning("**아래 숫자는 예전 기준으로 계산한 것입니다.** 12월 2일에 기존 방식(신청순·근거리)도 담당자처럼 "
               "인력 일정의 빈 시간에 끼워 넣도록 고쳤습니다. 그 전에 계산한 아래 결과는 기존 방식을 실제보다 불리하게 "
               "계산해, AI와의 차이가 크게 나왔을 수 있습니다. 실험을 다시 계산하기 전까지는 참고로만 보세요.")
elif [p for p in files.values()
      if (_m := _re.search(r"(\d{8})-\d{6}", Path(str(p)).name)) and _m.group(1) < "20261205"]:
    st.warning("**아래 숫자는 예전 근무 규칙으로 계산한 것입니다.** 12월 5일부터 휴게 30분, 인력 주 15시간·요일별 시간표, "
               "어르신 월 44시간 한도를 적용했습니다. 실험을 다시 계산하기 전까지는 참고로만 보세요.")
elif [p for p in files.values()
      if (_m := _re.search(r"(\d{8})-\d{6}", Path(str(p)).name)) and _m.group(1) < "20261207"]:
    st.warning("**아래 숫자는 병원 체류 중 휴게를 인정하기 전 규칙으로 계산한 것입니다.** 12월 7일부터 병원동행의 병원 체류 중 "
               "휴게 30분을 인정합니다. 실험을 다시 계산하기 전까지는 참고로만 보세요.")
elif [p for p in files.values()
      if (_m := _re.search(r"(\d{8})-\d{6}", Path(str(p)).name)) and _m.group(1) < "20261208"]:
    st.warning("**아래 숫자는 12월 8일 기관 확인 전 조건으로 계산한 것입니다.** 이용 어르신을 인력 1명당 4명(80명)으로, "
               "인력 근무를 전일·오전·오후 근무자로 나누고(주 15시간은 휴게 제외), 종일 휴게를 1시간으로 바꿨습니다. "
               "실험을 다시 계산하기 전까지는 참고로만 보세요.")
else:
    st.caption(no_strike(
        "조건(2026-12-08 기관 확인): 인력 20명·이용 어르신 80명(1명당 4명). 전일 근무자(병원동행 가능)는 "
        "종일 09~18시(휴게 1시간) 하루 + 09~16:30 하루, 오전 근무자는 09~13시 4일, 오후 근무자는 13~18시 3일 — "
        "휴게 제외 주 15시간 이하. 4시간 이상 근무 시 휴게 30분(12~14시 안, 병원 체류 중에 쉬어도 됨). "
        "어르신 한 달 가사지원 32시간·병원동행 12시간 한도."))

if not have:
    st.warning("실제 조건 실험 결과가 없습니다. `python -m tools.run_m2_experiments real_base_r0.9 real_brk2_r0.9` 를 실행하세요.")
    old = _latest("summary-full-*.csv")
    if old is not None:
        s = _read(str(old))
        st.caption(f"예전 가정(인력·병원동행 모두 자동차) 결과 · 출처 파일: {old.name}")
        st.dataframe(s[["target_rho", "algorithm", "고유인원_평균", "총이동_평균", "위반_합계"]], hide_index=True)
    st.stop()

c1, c2 = st.columns(2)
rho = c1.segmented_control("인력이 얼마나 바쁜 날", [r for r in BUSY if r in have], default="0.9" if "0.9" in have else min(have),
                           format_func=BUSY.get, key="eff_rho",
                           help="부하율 여유 0.6 · 바쁨 0.9 · 매우 바쁨 1.1. 인력이 쓸 수 있는 시간 중 요청이 차지하는 비율입니다.") or "0.9"
brk_opts = [k for k in BREAK if (k, rho) in files]
brk = c2.segmented_control("휴게 운영", brk_opts, default=brk_opts[-1], format_func=BREAK.get, key="eff_brk",
                           help=no_strike("근무 규정(휴게 12~14시 중 30분) 안의 운영입니다. 유급시간은 같습니다. '12~14시 중 30분'은 배정 화면과 같이 엔진이 인력마다 휴게 시각을 고릅니다.")) or brk_opts[-1]

base_df = _read(str(files[("base", rho)]))
chosen_df = base_df if brk == "base" else _read(str(files[(brk, rho)]))
v = effect_view(base_df, chosen_df)

m1, m2, m3, m4 = st.columns(4)
m1.metric("지금 방식", f"{v['now']:.1f}명", help="신청순 배정, 휴게 모두 12시. 하루에 제때 돌봄받은 어르신(같은 분 2건은 1명).")
m2.metric("AI 최적화", f"{v['means']['optimize']:.1f}명",
          delta=f"{v['ai_gain']:+.1f}명 ({v['ai_gain_pct']:+.1f}%)",
          help=f"휴게 {BREAK[brk]} 운영에서. 같은 휴게 운영의 신청순({v['same_rule_now']:.1f}명)과 "
               "같은 날·같은 시드끼리 비교한 평균 차이입니다(AI 배정만의 효과).")
m3.metric("추가 인건비", "0원", help="인력 수와 근무시간은 그대로이고, 휴게 시각만 바꿉니다(유급시간 같음).")
m4.metric("규칙 위반", f"{v['violations']}건", help=f"이 화면의 계산 {v['n_runs']:,}번 모두 독립 검증기로 다시 검사했습니다.")

if brk != "base":
    st.info(f"**나눠 보기** — 지금 방식 {v['now']:.1f}명 → 휴게 운영을 '{no_strike(BREAK[brk])}'로 바꾼 효과 "
            f"**{v['rule_gain']:+.1f}명**(신청순끼리) → AI 배정 효과 **{v['ai_gain']:+.1f}명**(같은 휴게 운영끼리) "
            f"→ {v['means']['optimize']:.1f}명. 합계 {v['gain']:+.1f}명 중 휴게 운영 몫이 AI 몫보다 크면, "
            "늘어난 어르신은 주로 휴게 규칙 덕분입니다.")

rows = [{"구분": "지금 방식 (신청순 · 모두 12시)", "어르신(명/일)": v["now"], "색": "지금"}] if brk != "base" else []
for a in ("request_order", "nearest", "optimize"):
    label = f"{ALGO[a]} · 휴게 {BREAK[brk]}" if brk != "base" else (f"{ALGO[a]} (지금)" if a == "request_order" else ALGO[a])
    rows.append({"구분": label, "어르신(명/일)": v["means"][a], "색": ALGO[a]})
bars = pd.DataFrame(rows)
bars["어르신(명/일)"] = bars["어르신(명/일)"].round(1)
order = list(bars["구분"])
chart = alt.Chart(bars).mark_bar(cornerRadiusEnd=4, height=22).encode(
    y=alt.Y("구분:N", sort=order, title=None, axis=alt.Axis(labelLimit=260)),
    x=alt.X("어르신(명/일):Q", title="제때 돌봄받은 어르신 (명/일)"),
    color=alt.Color("색:N", scale=alt.Scale(domain=["지금", "신청순", "근거리", "AI 최적화"],
                                           range=[GRAY, GRAY, LIGHT_BLUE, BLUE]), legend=None),
    tooltip=["구분", "어르신(명/일)"],
).properties(height=46 * len(bars))
text = chart.mark_text(align="left", dx=4).encode(text="어르신(명/일):Q", color=alt.value("#888888"))
st.altair_chart(chart + text, width="stretch")

st.caption(f"AI 최적화 − 근거리: 하루 {v['vs_nearest']:+.2f}명 · 같은 날·같은 시드 {v['n_pairs']}번 비교 중 "
           f"더 많이 돌본 날 {v['vs_nearest_win']}, 적게 돌본 날 {v['vs_nearest_lose']} · "
           f"인력 이동(분/일) 지금 {v['travel_now']:.0f} → AI {v['travel']['optimize']:.0f}")
st.caption("조건: 인력 모두 대중교통(보정 모형 estimate), 병원동행 대중교통, 픽업창은 대중교통 시간 기준, 9시 출근 · "
           "출처 파일: " + ", ".join(sorted({files[('base', rho)].name, files[(brk, rho)].name})))

with st.expander("부하율·휴게별 전체 표"):
    tbl = []
    for (k, r), f in sorted(files.items(), key=lambda x: (x[0][1], x[0][0])):
        s = summarize_real([f])
        for _, row in s.iterrows():
            tbl.append({"인력 바쁨": f"{BUSY[r]} ({r})", "휴게": BREAK[k], "방식": ALGO.get(row["algorithm"], row["algorithm"]),
                        "어르신(명/일)": round(row["고유인원_평균"], 1), "인력 이동(분/일)": round(row["총이동_평균"]),
                        "계산(날×시드)": int(row["관측수"]), "위반": int(row["위반_합계"])})
    st.dataframe(pd.DataFrame(tbl), hide_index=True, width="stretch")


# ── 취소·지연 재생 실험 ───────────────────────────────────────────────────
st.divider()
st.subheader("취소·지연이 생겼을 때")
REPLAY_KR = {"request_order_replay": "신청순 + 재배정", "nearest_replay": "근거리 + 재배정"}
rp = _latest("30day-*.csv")
raw = _read(str(rp)) if rp else None
raw = raw[raw["algorithm"].isin(REPLAY_KR)] if raw is not None else None
if raw is None or raw.empty:
    st.info("아직 취소·지연 재생 실험 결과가 없습니다. `python -m tools.run_replay30` 을 실행하세요.")
else:
    num = raw.copy()
    for c in ("cancelled_with_assignment", "refilled", "delays", "delay_kept", "delay_lost", "wasted_travel_min"):
        num[c] = pd.to_numeric(num.get(c), errors="coerce")
    g = num.groupby("algorithm")
    rt = pd.DataFrame({
        "방식": [REPLAY_KR[a] for a in g.groups],
        "배정 있던 취소": g["cancelled_with_assignment"].sum().values,
        "빈자리 다시 채움": g["refilled"].sum().values,
        "지연 통보": g["delays"].sum().values,
        "그날 안에 지킴": g["delay_kept"].sum().values,
        "지연으로 놓침": g["delay_lost"].sum().values,
        "위반": g["violations"].sum().values,
    })
    st.dataframe(rt.set_index("방식"), width="stretch")
    days = num.groupby(["service_date", "seed"]).ngroups
    st.caption(f"전체 기간 합계({days}일·회) · 취소·지연은 통보가 온 시각에만 반영합니다(미래 정보를 쓰지 않음) · 출처 파일: {rp.name}")
    st.caption("신청순은 처음에 빈틈을 많이 남겨 취소로 빈자리를 더 많이 다시 채웁니다. 근거리는 처음부터 빈틈이 적어 다시 채울 자리가 적습니다.")


# ── 한계 ──────────────────────────────────────────────────────────────────
st.divider()
st.subheader("이 결과의 한계")
st.markdown(
    f"- **병원동행은 하루 {v['escort_requests']:.1f}건 중 {v['escort_assigned']:.1f}건만 배정됩니다**(AI 최적화, 위 조건). "
    "2.5\\~4시간 걸리는 동행이 12\\~14시 휴게와 겹치고, 8시대 픽업은 9시 출근이라 맡을 수 없습니다. "
    "늘리려면 동행 날 휴게·출근 시각·동행 전담 운영을 기관이 정해야 합니다.\n"
    "- 어르신·요청·시간창·서비스 시간은 가상입니다. 인력의 대중교통 이동은 보정 모형(estimate)입니다.\n"
    "- AI 최적화는 근거리 해를 10초 동안 개선하는 방식이며, 최적임을 증명하지 않습니다.\n"
    "- 인력을 늘렸을 때의 효과와 비용은 '부족 자원·비용'에서 따로 봅니다."
)
