"""새 요청 넣기 — 전화로 받은 요청을 빈칸 양식에 바로 채운다(AI 없이).

순서: ① 어르신 이름 → ② 서비스 → ③ 날짜(달력) → ④ 시간 → ⑤ 병원(병원동행만).
- 어르신은 등록 목록(가상 이름)에서 고르고, 없으면 이름·사는 동·이동 조건으로 새로 등록한다.
  새 어르신의 집 위치는 주소 검색 키가 없어 '사는 동 중심'으로 대략 잡는다(estimate, 화면에 밝힘).
- 병원은 등록 목록에서 먼저 찾고, 없으면 심평원 병원기본목록 API 로 이름 검색한다(좌표가 있는 병원만).
- 시간은 '원하는 시각 + 여유'로 받는다. 병원동행은 예약 시각에서 출발 가능 시간을 정한 규칙(config)으로 만든다.
- 저장은 요청 카드와 같은 길(card_to_request → store.save_card_review). 지어내지 않고, 빈 칸이 있으면 막는다.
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

from f0.names import synthetic_name
from intake.schema import from_minutes, to_minutes
from intake.to_request import BENEFICIARY_PREFIX, CARD_PREFIX, HOSPITAL_PREFIX, _config, card_to_request
from store import Store

DATA = ROOT / "data" / "processed"
FORM_PREFIX = "양식-"
SERVICE_KO = {"hospital_escort": "병원동행", "household_support": "가사지원"}
MOBILITY_KO = {"independent": "혼자 걸으심", "walker": "보행기 사용", "wheelchair": "휠체어 사용"}
SLACK = {0: "딱 그 시각", 30: "앞뒤 30분", 60: "앞뒤 1시간", 120: "앞뒤 2시간"}

if not globals().get("EMBEDDED"):
    st.title("새 요청 넣기")


@st.cache_data
def _beneficiaries() -> pd.DataFrame:
    b = pd.read_csv(DATA / "beneficiaries.csv", dtype={"beneficiary_id": str})
    b["name"] = b["beneficiary_id"].map(synthetic_name)
    return b


@st.cache_data
def _hospitals() -> pd.DataFrame:
    return pd.read_csv(DATA / "hospitals.csv", dtype={"hospital_id": str})


@st.cache_data
def _hospitals_wide() -> tuple[pd.DataFrame, dict]:
    """요청 접수용 넓은 병원 목록(국내에서 미리 받은 심평원 병원기본목록). 없으면 빈 표."""
    import json
    p, m = DATA / "hospitals_wide.csv", DATA / "hospitals_wide.json"
    if not p.exists():
        return pd.DataFrame(columns=["hospital_id", "name", "class_name", "address", "lat", "lon"]), {}
    return (pd.read_csv(p, dtype={"hospital_id": str}),
            json.loads(m.read_text(encoding="utf-8")) if m.exists() else {})


@st.cache_data
def _base_requests() -> pd.DataFrame:
    return pd.read_csv(DATA / "requests.csv", usecols=["request_id", "service_date", "beneficiary_id", "service"],
                       dtype={"beneficiary_id": str})


def _hhmm(t: dt.time | None) -> str | None:
    return None if t is None else t.strftime("%H:%M")


store = Store()
base = _base_requests()
from planner.data import operating_dates  # noqa: E402

open_days = set(operating_dates(DATA))              # 고를 수 있는 운영일(평일, config operations.last_date 까지)
d_min, d_max = dt.date.fromisoformat(min(open_days)), dt.date.fromisoformat(max(open_days))
ben = _beneficiaries()
hos = _hospitals()
cfg = _config()
places = store.places()
from app._auth import current_user  # noqa: E402

who = current_user()

st.caption("전화로 받은 요청을 위에서부터 차례로 채웁니다. 다 채우고 **배정에 넣기**를 누르면 그날 배정 계산에 들어갑니다.")

n = st.session_state.setdefault("rf_n", 0)        # 저장 뒤 칸을 비우려고 위젯 키에 붙이는 번호
k = lambda name: f"rf_{name}_{n}"                  # noqa: E731

# ── ① 어르신 ─────────────────────────────────────────────────────────────
st.markdown("#### ① 어르신 이름")
people = {r.beneficiary_id: f"{r.name} · {r.dong} · {MOBILITY_KO.get(r.mobility, r.mobility)}"
          for r in ben.itertuples()}
for p in places:
    if p["kind"] == "beneficiary":
        people[p["item_id"]] = (f"{p['name']} · {p['dong']} · {MOBILITY_KO.get(p['mobility'], p['mobility'])}"
                                " · 새로 등록")
order = sorted(people, key=lambda i: people[i])
new_pick = st.session_state.pop("rf_new_ben", None)      # 방금 등록한 어르신을 바로 고른 상태로
if new_pick in order:
    st.session_state[k("ben")] = new_pick
bid = st.selectbox("어르신", order, index=None, format_func=people.get, key=k("ben"), label_visibility="collapsed",
                   placeholder="이름을 적으면 찾아 줍니다 (예: 김영자)")
st.caption("이름이 같은 분이 여럿이면 사는 동을 보고 고르세요. 어르신 이름은 모두 **가상**입니다.")

with st.expander("목록에 없는 어르신이에요 (새로 등록)"):
    dongs = sorted(ben["dong"].unique())
    c1, c2, c3 = st.columns(3)
    nb_name = c1.text_input("이름", key=k("nb_name"), placeholder="예: 김동민 (가상 이름)")
    nb_dong = c2.selectbox("사는 동", dongs, index=None, key=k("nb_dong"), placeholder="동을 고르세요")
    nb_mob = c3.selectbox("이동할 때", list(MOBILITY_KO), index=None, format_func=MOBILITY_KO.get, key=k("nb_mob"),
                          placeholder="고르세요")
    st.caption("집 위치는 주소 검색 키가 없어 **사는 동의 중심**으로 대략 잡습니다. 이동시간도 그만큼 대략값입니다.")
    if st.button("이 어르신 등록", key=k("nb_btn"), disabled=not (nb_name.strip() and nb_dong and nb_mob)):
        if not who and not st.session_state.get(k("who"), "").strip():
            st.error("아래 ‘넣는 사람’을 먼저 적어 주세요.")
        else:
            used = set(ben["beneficiary_id"]) | {p["item_id"] for p in places if p["kind"] == "beneficiary"}
            num = max(int(x[1:]) for x in used) + 1
            new_id = f"B{num:04d}"
            if num > 9999:
                st.error("더 등록할 수 없습니다(번호가 가득 찼습니다).")
            else:
                inside = ben[ben["dong"] == nb_dong]
                store.add_place(kind="beneficiary", item_id=new_id, node_id=f"{BENEFICIARY_PREFIX}{new_id}",
                                lat=float(inside["lat"].mean()), lon=float(inside["lon"].mean()),
                                location_source="dong_center",
                                payload={"name": nb_name.strip(), "dong": nb_dong, "mobility": nb_mob},
                                actor=who or st.session_state.get(k("who"), "").strip())
                st.session_state["rf_new_ben"] = new_id
                st.rerun()

# ── ② 서비스 ─────────────────────────────────────────────────────────────
st.markdown("#### ② 무엇을 도와드리나요")
svc_ko = st.radio("서비스", list(SERVICE_KO.values()), index=None, horizontal=True, key=k("svc"),
                  label_visibility="collapsed")
service = {v: kk for kk, v in SERVICE_KO.items()}.get(svc_ko)
escort = service == "hospital_escort"

# ── ③ 날짜 ───────────────────────────────────────────────────────────────
st.markdown("#### ③ 언제")
day = st.date_input("날짜", value=None, min_value=d_min, max_value=d_max, key=k("day"), format="YYYY-MM-DD",
                    help=f"달력을 눌러 고르세요. {d_min}~{d_max} 사이 평일을 고를 수 있어요.")
if day is not None and day.isoformat() not in open_days:
    st.error(f"{day.isoformat()}({'월화수목금토일'[day.weekday()]})은 운영하지 않는 날입니다. 평일을 골라 주세요.")
    day = None

# ── ④ 시간 ───────────────────────────────────────────────────────────────
st.markdown("#### ④ 몇 시에")
lo = hi = minutes = appt = stay = None
if service is None:
    st.caption("② 서비스를 먼저 고르면 알맞은 시간 칸이 나옵니다.")
elif escort:
    t1, t2 = st.columns(2)
    appt = t1.time_input("병원 예약 시각", value=None, step=300, key=k("appt"))
    stay = t2.number_input("병원에 머무는 시간(분)", min_value=10, max_value=480, step=10, value=None,
                           key=k("stay"), placeholder="예: 90", help="접수·진료·검사·약 받기까지 모두 합친 시간입니다.")
    if appt is not None:
        a = to_minutes(_hhmm(appt))
        earliest_ok = st.time_input("이 시각 전에는 댁에서 못 나가요 (선택)", value=None, step=600, key=k("not_before"),
                                    help=f"비워 두면 예약 {cfg['escort_depart_window_min']}분 전부터 나설 수 있다고 봅니다.")
        lo = max(0, a - cfg["escort_depart_window_min"])
        if earliest_ok is not None:
            lo = max(lo, to_minutes(_hhmm(earliest_ok)))
        hi = a - cfg["arrival_buffer_min"]
        st.caption(f"댁에서 **{from_minutes(lo)}~{from_minutes(max(hi, 0))}** 사이에 나섭니다. 실제 출발 시각은 "
                   f"이동 시간을 계산해 병원에 예약 {cfg['arrival_buffer_min']}분 전까지 도착하도록 맞춥니다. "
                   "모셔다드리고, 기다렸다가, 댁까지 모셔 오는 것을 한 사람이 맡습니다.")
else:
    t1, t2, t3 = st.columns(3)
    want = t1.time_input("시작하면 좋은 시각", value=None, step=600, key=k("want"))
    slack = t2.selectbox("시간 여유", list(SLACK), index=1, format_func=SLACK.get, key=k("slack"),
                         help="여유가 클수록 배정이 쉬워집니다.")
    minutes = t3.number_input("필요한 시간(분)", min_value=30, max_value=480, step=30, value=None, key=k("min"),
                              placeholder="예: 120", help="청소·식사 준비 등에 걸리는 시간입니다.")
    if want is not None:
        w = to_minutes(_hhmm(want))
        lo, hi = max(0, w - slack), min(23 * 60 + 59, w + slack)
        st.caption(f"**{from_minutes(lo)}~{from_minutes(hi)}** 사이에 시작합니다.")

# ── ⑤ 병원 ───────────────────────────────────────────────────────────────
hospital = None            # {hospital_id, name, class_name, address, lat, lon, new}
if escort:
    st.markdown("#### ⑤ 어느 병원")
    # 2026-12-07: 적는 대로 바로 좁혀지게(엔터 없이) — 미리 받은 목록 전체를 한 번에 넣은 고르기 칸.
    # Streamlit 고르기 칸은 적은 글자를 순서대로 포함하는 항목만 남긴다(예: '동탄성심', '한림동탄').
    cands: dict[str, dict] = {}
    for r in hos.itertuples():
        cands[r.hospital_id] = {"hospital_id": r.hospital_id, "name": r.name, "class_name": r.class_name,
                                "address": r.address, "lat": r.lat, "lon": r.lon, "new": False}
    for p in places:
        if p["kind"] == "hospital":
            cands[p["item_id"]] = {**{kk: p.get(kk) for kk in ("name", "class_name", "address", "lat", "lon")},
                                   "hospital_id": p["item_id"], "new": False}
    wide, wide_meta = _hospitals_wide()
    for r in wide.itertuples():
        if r.hospital_id not in cands:
            cands[r.hospital_id] = {"hospital_id": r.hospital_id, "name": r.name, "class_name": r.class_name,
                                    "address": r.address, "lat": r.lat, "lon": r.lon, "new": True,
                                    "source": "hira_list"}
    api_key = k("api_hits")
    for h in st.session_state.get(api_key, []):
        cands.setdefault(h["hospital_id"], {**h, "new": True, "source": "hira_api"})
    def _area(addr) -> str:
        """주소에서 구(없으면 시·군) 이름. 앞에 붙여 두면 '동탄한림'처럼 지역부터 적어도 찾아진다."""
        toks = str(addr or "").split()
        for end in ("구", "시", "군"):
            hit = next((x for x in toks[1:4] if x.endswith(end)), None)
            if hit:
                return f"[{hit}] "
        return ""

    hid = st.selectbox("병원 고르기", list(cands), index=None, key=k("hpick"),
                       format_func=lambda i: f"{_area(cands[i]['address'])}{cands[i]['name']} · {cands[i]['class_name']} · "
                                             f"{cands[i]['address']}" + ({"hira_list": " · 권역 밖", "hira_api": " · 실시간 검색"}
                                                                     .get(cands[i].get("source"), "")),
                       placeholder="병원 이름을 적으면 바로 좁혀집니다 (예: 동탄성심)")
    hospital = cands.get(hid) if hid else None
    if hospital and hospital["new"]:
        st.caption("권역 밖 병원일 수 있어요. 이동시간은 좌표로 계산한 **대략값**입니다.")
    if wide_meta:
        st.caption(f"동탄 권역 병원과, 미리 받아 둔 주변 병원(반경 {wide_meta['radius_m'] // 1000}km, "
                   f"{wide_meta['saved']:,}곳, {wide_meta['fetched_at']} 기준) {len(cands):,}곳에서 찾습니다.")
    with st.expander("목록에 없으면: 심평원에서 실시간 찾기"):
        q = st.text_input("병원 이름", key=k("hq"), placeholder="예: 동탄성심 (두 글자 이상)")
        if st.button("심평원에서 실시간 찾기", key=k("hapi"), disabled=len(q.strip()) < 2):
            from adapters.hospital_search import search_hospitals
            with st.spinner("심평원 병원 목록에서 찾는 중… (플랫폼 응답이 느리면 25초까지 걸립니다)"):
                res = search_hospitals(q.strip())
            st.session_state[k("api_last")] = res
            if res.ok:
                seen = {h["hospital_id"] for h in st.session_state.get(api_key, [])}
                st.session_state[api_key] = st.session_state.get(api_key, []) + [
                    h for h in res.hospitals if h["hospital_id"] not in seen]
                st.rerun()
        res = st.session_state.get(k("api_last"))
        if res is not None:
            if not res.ok:
                st.error(res.error)
            else:
                st.caption(f"심평원 검색 결과 {res.total if res.total is not None else len(res.hospitals)}곳 중 "
                           f"좌표가 있는 {len(res.hospitals)}곳을 위 '병원 고르기'에 넣었습니다(‘실시간 검색’ 표시).")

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
    "earliest_start": from_minutes(lo) if lo is not None else None,
    "latest_start": from_minutes(hi) if hi is not None and hi >= 0 else None,
    "service_minutes": int(minutes) if minutes else None,
    "hospital_name": hospital["name"] if hospital else None, "appointment_time": _hhmm(appt),
    "hospital_stay_minutes": int(stay) if stay else None,
    "mobility_note": note.strip() or None,
    "planned_discharge_date": planned.isoformat() if planned else None,
    "actual_discharge_date": discharged.isoformat() if discharged else None,
}
need = [("어르신", bid), ("서비스", service), ("날짜", day)]
if service == "household_support":
    need += [("시작하면 좋은 시각", lo is not None), ("필요한 시간", minutes)]
elif escort:
    need += [("병원 예약 시각", appt), ("병원에 머무는 시간", stay), ("병원", hospital)]
missing = [name for name, v in need if not v]
problems = []
if escort and lo is not None and hi is not None and lo > hi:
    problems.append("‘못 나가는 시각’이 너무 늦어 예약 시각에 맞춰 도착할 수 없습니다.")

st.divider()
st.markdown("#### 넣을 요청 확인")
if missing:
    st.markdown("아직 비어 있는 칸: " + ", ".join(f":red[**{m}**]" for m in missing))
for p in problems:
    st.error(p)

if bid and service and day:
    same = base[(base["beneficiary_id"] == bid) & (base["service"] == service)
                & (base["service_date"] == day.isoformat())]
    if not same.empty:
        st.warning(f"이 날 이 어르신의 {svc_ko} 요청({same.iloc[0]['request_id']})이 이미 있습니다. "
                   "넣으면 **새로 넣은 내용으로 바뀝니다.**")

if not missing and not problems:
    name = people[bid].split(" · ")[0]
    if escort:
        what = (f"**{day.isoformat()}** · **{name}** 어르신 · **병원동행** — {hospital['name']}, "
                f"예약 {final['appointment_time']}, 병원에 {stay}분.")
    else:
        what = (f"**{day.isoformat()}** · **{name}** 어르신 · **가사지원 {minutes}분** — "
                f"{final['earliest_start']}~{final['latest_start']} 사이에 시작.")
    st.info(what)

reviewer = who or st.text_input("넣는 사람", placeholder="담당자 이름 또는 ID", key=k("who"))
if who:
    st.caption(f"넣는 사람: **{who}** (로그인한 아이디)")

if st.button("확인했어요 → 배정에 넣기", type="primary", disabled=bool(missing or problems)):
    if not str(reviewer or "").strip():
        st.error("넣는 사람을 적어 주세요.")
    else:
        actor = str(reviewer).strip()
        if hospital and hospital["new"]:
            store.add_place(kind="hospital", item_id=hospital["hospital_id"],
                            node_id=f"{HOSPITAL_PREFIX}{hospital['hospital_id']}", lat=hospital["lat"],
                            lon=hospital["lon"], location_source=hospital.get("source", "hira_api"),
                            payload={kk: hospital[kk] for kk in ("name", "class_name", "address")}, actor=actor)
        now = dt.datetime.now()
        card_key = hashlib.sha256(f"{now.isoformat()}|{sorted(final.items())}".encode()).hexdigest()
        card_id = f"{FORM_PREFIX}{card_key[:6]}"
        req, conv = card_to_request(final, DATA, card_id, confirmed_at=now.strftime("%Y-%m-%dT%H:%M"),
                                    hospital_id=hospital["hospital_id"] if hospital else None,
                                    extra_places=store.places())
        if conv:
            st.error("배정에 넣지 못했습니다:\n\n" + "\n".join(f"- {p}" for p in conv))
        else:
            # 양식 입력은 AI가 읽은 값이 없다(extracted 비움). ops 를 남기지 않아 메모 검토 조작 수 통계와 섞이지 않는다.
            store.save_card_review(card_key, card_id=card_id, text_hash=card_key, extracted={}, final=final,
                                   action="확인 완료", reason="", reviewer=actor, request=req)
            st.session_state["rf_last"] = {"request_id": req["request_id"], "service_date": req["service_date"],
                                           "priority": req["priority"], "reason": req["priority_reason"]}
            st.session_state["rf_n"] = n + 1
            st.session_state["goto_date"] = req["service_date"]     # 배정·승인으로 가면 이 날짜를 미리 고른다
            st.rerun()

last = st.session_state.get("rf_last")
if last:
    msg = (f"**{last['request_id']}** 요청을 넣었습니다. 왼쪽 메뉴 **배정·승인**에서 날짜 **{last['service_date']}**를 "
           "고르면 이 요청을 넣어 다시 계산합니다.")
    if last["priority"] >= 2:
        msg += f" (먼저 챙길 어르신: {last['reason']})"
    st.success(msg)
    try:
        st.page_link("day_compare.py", label=f"배정·승인 화면으로 가기 ({last['service_date']} 계산)",
                     icon=":material/arrow_forward:")
    except Exception:  # noqa: BLE001 — 단독 실행(테스트)에서는 메뉴가 없어 링크를 그리지 않는다
        pass

# ── 양식으로 넣은 요청 ─────────────────────────────────────────────────────
rows = []
for key in store.card_review_keys():
    h = store.card_review(key)
    if not str(h["card_id"]).startswith(FORM_PREFIX):
        continue
    f = h["final"] or {}
    rows.append({"key": key, "요청번호": f"{CARD_PREFIX}{h['card_id']}",
                 "어르신": people.get(f.get("beneficiary_id"), f.get("beneficiary_id") or "").split(" · ")[0],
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
