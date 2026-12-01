"""새 요청 넣기 — 전화로 받은 요청을 빈칸 양식에 바로 채운다(AI 없이).

- 어르신·병원은 등록 목록에서 고른다. 목록에 없는 값을 지어내지 않는다.
- 빠진 칸은 그 자리에서 알려 주고, 다 채워야 '배정에 넣기'가 된다.
- 저장은 요청 카드와 같은 길(card_to_request → store.save_card_review)을 쓴다.
  그래서 '배정·승인'·검증기·취소 흐름이 메모로 들어온 요청과 똑같이 적용된다.
- 우선순위는 담당자가 넣은 실제 퇴원일에 정해진 규칙(config/region.yaml)을 적용한다. AI가 판단하지 않는다.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

from intake.to_request import CARD_PREFIX, _config, card_to_request
from store import Store

DATA = ROOT / "data" / "processed"
FORM_PREFIX = "양식-"
SERVICE_KO = {"hospital_escort": "병원동행", "household_support": "가사지원"}
MOBILITY_KO = {"independent": "자립 보행", "walker": "보행기 사용", "wheelchair": "휠체어 사용"}

if not globals().get("EMBEDDED"):
    st.title("새 요청 넣기")


@st.cache_data
def _beneficiaries() -> pd.DataFrame:
    return pd.read_csv(DATA / "beneficiaries.csv", dtype={"beneficiary_id": str})


@st.cache_data
def _hospitals() -> pd.DataFrame:
    return pd.read_csv(DATA / "hospitals.csv", dtype={"hospital_id": str})


@st.cache_data
def _base_requests() -> pd.DataFrame:
    return pd.read_csv(DATA / "requests.csv", usecols=["request_id", "service_date", "beneficiary_id", "service"],
                       dtype={"beneficiary_id": str})


def _hhmm(t: dt.time | None) -> str | None:
    return None if t is None else t.strftime("%H:%M")


base = _base_requests()
d_min, d_max = dt.date.fromisoformat(base["service_date"].min()), dt.date.fromisoformat(base["service_date"].max())
ben = _beneficiaries()
hos = _hospitals()
cfg = _config()

st.caption("전화로 받은 요청을 칸에 바로 채웁니다. 모든 칸을 채우고 **배정에 넣기**를 누르면 "
           "그날 배정 계산에 들어갑니다. 메모가 있으면 위쪽 ‘상담 메모 붙여넣기’를 쓰세요.")

n = st.session_state.setdefault("rf_n", 0)        # 저장 뒤 칸을 비우려고 위젯 키에 붙이는 번호
k = lambda name: f"rf_{name}_{n}"                  # noqa: E731

# ── ① 누구에게 ────────────────────────────────────────────────────────────
st.markdown("#### ① 누구에게")
ben_label = {r.beneficiary_id: f"{r.beneficiary_id} · {r.dong} · {MOBILITY_KO.get(r.mobility, r.mobility)}"
             for r in ben.itertuples()}
bid = st.selectbox("어르신", list(ben_label), index=None, format_func=ben_label.get, key=k("ben"),
                   placeholder="번호나 동 이름을 눌러 찾으세요 (예: B0033, 동탄3동)")

# ── ② 무엇을 ──────────────────────────────────────────────────────────────
st.markdown("#### ② 무엇을")
svc_ko = st.radio("서비스", list(SERVICE_KO.values()), index=None, horizontal=True, key=k("svc"))
service = {v: kk for kk, v in SERVICE_KO.items()}.get(svc_ko)

# ── ③ 언제 ────────────────────────────────────────────────────────────────
st.markdown("#### ③ 언제")
c1, c2, c3 = st.columns(3)
day = c1.date_input("서비스 날짜", value=None, min_value=d_min, max_value=d_max, key=k("day"), format="YYYY-MM-DD",
                    help=f"가상 실험 기간({d_min}~{d_max}) 안에서 고릅니다.")
escort = service == "hospital_escort"
t_lo = c2.time_input("댁에서 나설 수 있는 시각" if escort else "시작할 수 있는 시각", value=None, step=600,
                     key=k("lo"), help="이 시각부터 도와드릴 수 있어요.")
t_hi = c3.time_input("늦어도 댁에서 나설 시각" if escort else "늦어도 시작할 시각", value=None, step=600,
                     key=k("hi"), help="이 시각까지는 시작해야 해요. 넉넉할수록 배정이 쉬워집니다.")

hospital_id = hospital_name = None
appt = stay = minutes = None
if service == "household_support":
    minutes = st.number_input("필요한 시간(분)", min_value=10, max_value=480, step=10, value=None, key=k("min"),
                              placeholder="예: 120", help="청소·식사 준비 등에 걸리는 시간입니다.")
elif escort:
    st.markdown("#### ④ 어느 병원")
    hos_label = {r.hospital_id: f"{r.name} · {r.class_name} · {r.address}" for r in hos.itertuples()}
    hospital_id = st.selectbox("병원", list(hos_label), index=None, format_func=hos_label.get, key=k("hos"),
                               placeholder="병원 이름을 눌러 찾으세요 (주소로 같은 이름 병원을 구분)")
    if hospital_id is not None:
        hospital_name = hos.loc[hos["hospital_id"] == hospital_id, "name"].iloc[0]
    h1, h2 = st.columns(2)
    appt = h1.time_input("병원 예약 시각", value=None, step=300, key=k("appt"))
    stay = h2.number_input("병원에 머무는 시간(분)", min_value=10, max_value=480, step=10, value=None,
                           key=k("stay"), placeholder="예: 90", help="접수·진료·검사·약 받기까지 모두 합친 시간입니다.")
    st.caption(f"병원에는 예약 {cfg['arrival_buffer_min']}분 전까지 도착하도록 계산합니다. "
               "모셔다드리고, 기다렸다가, 댁까지 모셔 오는 것을 한 번에 맡깁니다.")

with st.expander("더 적을 것 (선택)"):
    discharged = st.date_input("최근 실제 퇴원한 날", value=None, max_value=d_max, key=k("dis"), format="YYYY-MM-DD",
                               help=f"서비스 날짜가 퇴원 후 {cfg['high_priority_discharge_days']}일 이내면 "
                                    "‘먼저 챙길 어르신’으로 배정합니다.")
    planned = st.date_input("퇴원 예정일 (아직 입원 중일 때)", value=None, key=k("plan"), format="YYYY-MM-DD")
    note = st.text_input("이동할 때 알아 둘 점", key=k("note"), placeholder="예: 계단 부축 필요 (들은 그대로 적기)")

# ── 확인 ──────────────────────────────────────────────────────────────────
final = {
    "beneficiary_id": bid, "service_type": service,
    "service_date": day.isoformat() if day else None,
    "earliest_start": _hhmm(t_lo), "latest_start": _hhmm(t_hi),
    "service_minutes": int(minutes) if minutes else None,
    "hospital_name": hospital_name, "appointment_time": _hhmm(appt),
    "hospital_stay_minutes": int(stay) if stay else None,
    "mobility_note": note.strip() or None,
    "planned_discharge_date": planned.isoformat() if planned else None,
    "actual_discharge_date": discharged.isoformat() if discharged else None,
}
need = [("어르신", bid), ("서비스", service), ("서비스 날짜", day),
        ("댁에서 나설 수 있는 시각" if escort else "시작할 수 있는 시각", t_lo),
        ("늦어도 댁에서 나설 시각" if escort else "늦어도 시작할 시각", t_hi)]
if service == "household_support":
    need.append(("필요한 시간", minutes))
elif escort:
    need += [("병원", hospital_id), ("병원 예약 시각", appt), ("병원에 머무는 시간", stay)]
missing = [name for name, v in need if not v]
problems = []
if t_lo and t_hi and t_lo > t_hi:
    problems.append("‘시작할 수 있는 시각’이 ‘늦어도 시작할 시각’보다 늦습니다.")
if escort and t_lo and appt and t_lo >= appt:
    problems.append("댁에서 나설 수 있는 시각이 병원 예약 시각보다 늦거나 같습니다.")

st.divider()
st.markdown("#### 넣을 요청 확인")
if missing:
    st.markdown("아직 비어 있는 칸: " + ", ".join(f":red[**{m}**]" for m in missing))
for p in problems:
    st.error(p)

dup = None
if bid and service and day:
    same = base[(base["beneficiary_id"] == bid) & (base["service"] == service)
                & (base["service_date"] == day.isoformat())]
    if not same.empty:
        dup = same.iloc[0]["request_id"]
        st.warning(f"이 날 이 어르신의 {svc_ko} 요청({dup})이 이미 있습니다. 넣으면 **새로 넣은 내용으로 바뀝니다.**")

if not missing and not problems:
    if escort:
        what = (f"**{day.isoformat()}** · **{bid}** 어르신 · **병원동행** — {hospital_name}, 예약 {final['appointment_time']}, "
                f"병원에 {stay}분. 댁에서 {final['earliest_start']}~{final['latest_start']} 사이에 나섭니다.")
    else:
        what = (f"**{day.isoformat()}** · **{bid}** 어르신 · **가사지원 {minutes}분** — "
                f"{final['earliest_start']}~{final['latest_start']} 사이에 시작합니다.")
    st.info(what)

from app._auth import current_user  # noqa: E402

who = current_user()
reviewer = who or st.text_input("넣는 사람", placeholder="담당자 이름 또는 ID", key=k("who"))
if who:
    st.caption(f"넣는 사람: **{who}** (로그인한 아이디)")

store = Store()
if st.button("확인했어요 → 배정에 넣기", type="primary", disabled=bool(missing or problems)):
    if not str(reviewer or "").strip():
        st.error("넣는 사람을 적어 주세요.")
    else:
        now = dt.datetime.now()
        card_key = hashlib.sha256(f"{now.isoformat()}|{sorted(final.items())}".encode()).hexdigest()
        card_id = f"{FORM_PREFIX}{card_key[:6]}"
        req, conv = card_to_request(final, DATA, card_id, confirmed_at=now.strftime("%Y-%m-%dT%H:%M"),
                                    hospital_id=hospital_id)
        if conv:
            st.error("배정에 넣지 못했습니다:\n\n" + "\n".join(f"- {p}" for p in conv))
        else:
            # 양식 입력은 AI가 읽은 값이 없다(extracted 비움). ops 를 남기지 않아 메모 검토 조작 수 통계와 섞이지 않는다.
            store.save_card_review(card_key, card_id=card_id, text_hash=card_key, extracted={}, final=final,
                                   action="확인 완료", reason="", reviewer=str(reviewer).strip(), request=req)
            st.session_state["rf_last"] = {"request_id": req["request_id"], "service_date": req["service_date"],
                                           "priority": req["priority"], "reason": req["priority_reason"]}
            st.session_state["rf_n"] = n + 1
            st.rerun()

last = st.session_state.get("rf_last")
if last:
    msg = (f"**{last['request_id']}** 요청을 넣었습니다. 왼쪽 메뉴 **배정·승인**에서 날짜 **{last['service_date']}**를 "
           "고르면 이 요청을 넣어 다시 계산합니다.")
    if last["priority"] >= 2:
        msg += f" (먼저 챙길 어르신: {last['reason']})"
    st.success(msg)
    try:
        st.page_link("day_compare.py", label=f"배정·승인 화면으로 가기", icon=":material/arrow_forward:")
    except Exception:  # noqa: BLE001 — 단독 실행(테스트)에서는 메뉴가 없어 링크를 그리지 않는다
        pass

# ── 오늘 넣은 요청 ─────────────────────────────────────────────────────────
rows = []
for key in store.card_review_keys():
    h = store.card_review(key)
    if not str(h["card_id"]).startswith(FORM_PREFIX):
        continue
    f = h["final"] or {}
    rows.append({"key": key, "요청번호": f"{CARD_PREFIX}{h['card_id']}", "어르신": f.get("beneficiary_id"),
                 "서비스": SERVICE_KO.get(f.get("service_type"), ""), "날짜": f.get("service_date"),
                 "시작": f"{f.get('earliest_start')}~{f.get('latest_start')}", "상태": h["action"],
                 "넣은 시각": h["reviewed_at"][:16].replace("T", " "), "넣은 사람": h["reviewer"]})
if rows:
    st.divider()
    st.markdown(f"#### 양식으로 넣은 요청 {len(rows)}건")
    st.dataframe(pd.DataFrame(rows).drop(columns="key"), hide_index=True, width="stretch")
    live = [r for r in rows if r["상태"] == "확인 완료"]
    if live:
        with st.expander("잘못 넣은 요청 취소하기"):
            pick = st.selectbox("취소할 요청", range(len(live)), index=None, key="rf_cancel_pick",
                                format_func=lambda i: f"{live[i]['요청번호']} · {live[i]['어르신']} · "
                                                      f"{live[i]['서비스']} · {live[i]['날짜']}")
            why = st.text_input("취소 사유", key="rf_cancel_why", placeholder="예: 날짜를 잘못 넣음")
            if st.button("이 요청 취소", key="rf_cancel_btn", disabled=pick is None):
                if not why.strip():
                    st.error("취소 사유를 적어 주세요.")
                elif not str(reviewer or "").strip():
                    st.error("넣는 사람을 적어 주세요.")
                else:
                    r = live[pick]
                    h = store.card_review(r["key"])
                    store.save_card_review(r["key"], card_id=h["card_id"], text_hash=r["key"], extracted={},
                                           final=h["final"], action="취소", reason=why.strip(),
                                           reviewer=str(reviewer).strip(), request=None)
                    st.session_state.pop("rf_last", None)
                    st.rerun()
