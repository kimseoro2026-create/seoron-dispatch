"""요청 접수 — 전화로 받은 요청을 번호 순서대로 빈칸 양식에 채운다(AI 없이).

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
import html
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

from f0.names import synthetic_name
from app._request_card import CSS as CARD_CSS, card_html
from app._form_time import _dur, _parse_dur, _parse_time
from app._names import elder_label
from intake.schema import from_minutes, to_minutes
from intake.to_request import BENEFICIARY_PREFIX, CARD_PREFIX, HOSPITAL_PREFIX, _config, card_to_request
from store import Store

DATA = ROOT / "data" / "processed"
FORM_PREFIX = "양식-"
SERVICE_KO = {"hospital_escort": "병원동행", "household_support": "가사지원"}
MOBILITY_KO = {"independent": "혼자 걸으심", "walker": "보행기 사용", "wheelchair": "휠체어 사용"}
REQUESTERS = ["본인", "보호자", "병원", "기관"]
AIDS = ["없음", "휠체어", "보행기", "지팡이"]
RETURNS = ["함께 귀가", "병원까지만"]
SLACK = {0: "딱 그 시각", 30: "앞뒤 30분", 60: "앞뒤 1시간", 120: "앞뒤 2시간"}

if not globals().get("EMBEDDED"):
    st.title("요청 접수")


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


store = Store()
base = _base_requests()
from planner.data import operating_dates  # noqa: E402

open_days = set(operating_dates(DATA))              # 고를 수 있는 운영일(평일, config operations.last_date 까지)
d_min, d_max = dt.date.fromisoformat(min(open_days)), dt.date.fromisoformat(max(open_days))
ben = _beneficiaries()
hos = _hospitals()
cfg = _config()
places = store.places()
from app._auth import actor_input, current_actor, current_user  # noqa: E402

who = current_actor("") or current_user()     # 로그인했으면 '이름 직함', 아니면 아이디(없으면 None)

n = st.session_state.setdefault("rf_n", 0)        # 저장 뒤 칸을 비우려고 위젯 키에 붙이는 번호
k = lambda name: f"rf_{name}_{n}"                  # noqa: E731

APPT_OPTS = [f"{h:02d}:{m:02d}" for h in range(7, 19) for m in (0, 15, 30, 45)]   # 15분 간격, 직접 적기도 됨


def _tip(text: str) -> str:
    return f"<span class='rf-tip'>?<span class='bx'>{html.escape(text)}</span></span>"


def _step(i: int, title: str):
    box = st.container(border=True, key=f"rfstep{i}")
    box.markdown(f"<div class='rf-h'>{html.escape(title)}</div>", unsafe_allow_html=True)
    return box


st.markdown("""<style>
[class*='st-key-rfstep'] {position:relative;margin-left:46px;width:calc(100% - 46px) !important;box-sizing:border-box;overflow:visible !important;border-radius:10px;
  border:1px solid #d8dbe2 !important;background:#fff;}
[class*='st-key-rfstep']::before {position:absolute;left:-47px;top:10px;width:30px;height:30px;border-radius:50%;
  display:flex;align-items:center;justify-content:center;font-weight:700;font-size:0.9rem;box-sizing:border-box;}
[class*='st-key-rfstep']::after {content:'';position:absolute;left:-33px;top:46px;bottom:-22px;border-left:2px dashed #cfd4dc;}
[class*='st-key-rfstep'] [role='radiogroup'] > div {gap:8px;}
[class*='st-key-rfstep'] [data-testid='stRadioOption'] {border:1px solid #d8dbe2;border-radius:999px;padding:5px 16px 5px 10px;
  margin:0 !important;background:#fff;cursor:pointer;}
[class*='st-key-rfstep'] [data-testid='stRadioOption']:has(input:checked) {border-color:#1b2a55;background:#eef1f7;}
[class*='st-key-rfstep'] [data-testid='stRadioOption']:has(input:checked) p {color:#1b2a55;font-weight:700;}
.rf-h {font-size:1rem;font-weight:700;color:#1f2937;margin-bottom:2px;}
.rf-calc {background:#f6f7f9;border-radius:8px;padding:8px 12px;font-size:0.92rem;color:#1f2937;}
.rf-calc b {color:#1b2a55;}
.rf-tip {position:relative;display:inline-flex;align-items:center;justify-content:center;width:18px;height:18px;margin-left:6px;
  border-radius:50%;background:#eef0f3;color:#5b6475;font-size:0.72rem;font-weight:700;cursor:help;vertical-align:middle;}
.rf-tip .bx {visibility:hidden;opacity:0;position:absolute;z-index:1000;left:0;top:130%;width:300px;background:#1f2937;
  color:#fff;font-size:0.8rem;font-weight:400;line-height:1.5;padding:9px 11px;border-radius:8px;}
.rf-tip:hover .bx {visibility:visible;opacity:1;}
[data-testid='stHorizontalBlock']:has(> [data-testid='stColumn'] .st-key-rf_final) {margin-left:46px;width:calc(100% - 46px) !important;align-items:stretch;}
div.st-key-rf_preview {border:1px solid #d8dbe2;border-radius:10px;padding:14px 16px;background:#fff;height:100%;}
div.st-key-rf_final {height:100%;border:2px solid #1b2a55;border-radius:10px;padding:16px 18px;background:#fff;}
.rf-fh {font-size:1.1rem;font-weight:800;color:#1b2a55;margin-bottom:4px;}
.rf-tb {width:100%;border-collapse:collapse;font-size:0.95rem;}
.rf-tb th {width:120px;text-align:left;font-weight:600;color:#5b6475;padding:7px 8px;border-bottom:1px solid #eef0f3;
  background:none;vertical-align:top;}
.rf-tb td {padding:7px 8px;border-bottom:1px solid #eef0f3;color:#1f2937;font-weight:600;}
.rf-empty {color:#a32d2d;font-weight:500;}
.rf-miss {font-size:0.92rem;color:#a32d2d;}
div.st-key-rf_submit button {background:#1b2a55 !important;border-color:#1b2a55 !important;min-height:44px;}
div.st-key-rf_submit button p {color:#fff !important;font-weight:700;font-size:1rem;}
</style>""", unsafe_allow_html=True)

steps: list[str] = []          # 'done' 이면 왼쪽 번호 동그라미에 ✓

# ── 어르신 ─────────────────────────────────────────────────────────────────
people = {r.beneficiary_id: f"{elder_label(r.beneficiary_id, {r.beneficiary_id: r.name})} · {r.dong} · {MOBILITY_KO.get(r.mobility, r.mobility)}"
          for r in ben.itertuples()}
for p in places:
    if p["kind"] == "beneficiary":
        people[p["item_id"]] = (f"{elder_label(p['item_id'], {p['item_id']: p['name']})} · {p['dong']} · {MOBILITY_KO.get(p['mobility'], p['mobility'])}"
                                " · 새로 등록")
order = sorted(people, key=lambda i: people[i])
new_pick = st.session_state.pop("rf_new_ben", None)      # 방금 등록한 어르신을 바로 고른 상태로
if new_pick in order:
    st.session_state[k("ben")] = new_pick
with _step(1, "어르신"):
    bid = st.selectbox("어르신", order, index=None, format_func=people.get, key=k("ben"), label_visibility="collapsed",
                       placeholder="이름으로 찾기")
    with st.expander("목록에 없는 어르신 새로 등록"):
        dongs = sorted(ben["dong"].unique())
        c1, c2, c3 = st.columns(3)
        nb_name = c1.text_input("이름", key=k("nb_name"))
        nb_dong = c2.selectbox("사는 동", dongs, index=None, key=k("nb_dong"), placeholder="동 고르기")
        nb_mob = c3.selectbox("이동할 때", list(MOBILITY_KO), index=None, format_func=MOBILITY_KO.get, key=k("nb_mob"),
                              placeholder="고르기")
        st.caption("집 위치는 사는 동의 중심으로 대략 잡습니다.")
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
    a1, a2 = st.columns(2)
    requester = a1.radio("요청한 사람", REQUESTERS, index=None, horizontal=True, key=k("req_by"))
    contact = a2.text_input("연락받을 번호", key=k("contact"), placeholder="010-0000-0000").strip()
steps.append("done" if bid else "")

# ── 서비스 ─────────────────────────────────────────────────────────────────
with _step(2, "무엇을 도와드리나요"):
    svc_ko = st.radio("서비스", list(SERVICE_KO.values()), index=None, horizontal=True, key=k("svc"),
                      label_visibility="collapsed")
service = {v: kk for kk, v in SERVICE_KO.items()}.get(svc_ko)
escort = service == "hospital_escort"
steps.append("done" if service else "")

# ── 날짜 ───────────────────────────────────────────────────────────────────
with _step(3, "언제"):
    day = st.date_input("날짜", value=None, min_value=d_min, max_value=d_max, key=k("day"), format="YYYY-MM-DD",
                        label_visibility="collapsed")
    if day is not None and day.isoformat() not in open_days:
        st.error(f"{day.isoformat()}({'월화수목금토일'[day.weekday()]})은 운영하지 않는 날입니다. 평일을 골라 주세요.")
        day = None
steps.append("done" if day else "")

# ── 시간 ───────────────────────────────────────────────────────────────────
lo = hi = minutes = appt = stay = None
bad_time = []
with _step(4, "몇 시에"):
    if escort:
        t1, t2 = st.columns(2)
        appt = _parse_time(t1.selectbox("병원 예약 시각", APPT_OPTS, index=None, key=k("appt"), accept_new_options=True,
                                        placeholder="고르거나 적기"))
        stay = _parse_dur(t2.selectbox("병원에 머무는 시간", [_dur(m) for m in range(10, 481, 10)], index=None,
                                       key=k("stay"), accept_new_options=True, placeholder="고르거나 적기",
                                       help="접수·진료·검사·약 받기까지 모두 합친 시간"), 10, 480)
        if appt == "":
            bad_time.append("병원 예약 시각은 10:30 처럼 적어 주세요.")
        if stay == 0:
            bad_time.append("병원에 머무는 시간은 10분~8시간 사이로 적어 주세요(예: 1시간 30분).")
        if appt:
            a = to_minutes(appt)
            nb = _parse_time(st.selectbox("이 시각 전에는 댁에서 못 나가요 (선택)", APPT_OPTS, index=None,
                                          key=k("not_before"), accept_new_options=True, placeholder="없으면 비워 두기"))
            lo = max(0, a - cfg["escort_depart_window_min"])
            if nb:
                lo = max(lo, to_minutes(nb))
            hi = a - cfg["arrival_buffer_min"]
            why = (f"병원에 예약 {cfg['arrival_buffer_min']}분 전까지 도착하도록 이동 시간을 계산해 실제 출발 시각을 맞춥니다. "
                   "모셔다드리고, 기다렸다가, 댁까지 모셔 오는 것을 한 사람이 맡습니다.")
            st.markdown(f"<div class='rf-calc'>댁에서 <b>{from_minutes(lo)}~{from_minutes(max(hi, 0))}</b> 사이에 나섭니다"
                        f"{_tip(why)}</div>", unsafe_allow_html=True)
        appt = appt or None
        stay = stay or None
    elif service:
        t1, t2, t3 = st.columns(3)
        want = _parse_time(t1.selectbox("시작하면 좋은 시각", APPT_OPTS, index=None, key=k("want"),
                                        accept_new_options=True, placeholder="고르거나 적기"))
        slack = t2.selectbox("시간 여유", list(SLACK), index=1, format_func=SLACK.get, key=k("slack"))
        minutes = _parse_dur(t3.selectbox("필요한 시간", [_dur(m) for m in range(30, 481, 30)], index=None,
                                          key=k("min"), accept_new_options=True, placeholder="고르거나 적기"), 10, 480)
        if want == "":
            bad_time.append("시작하면 좋은 시각은 10:30 처럼 적어 주세요.")
        if minutes == 0:
            bad_time.append("필요한 시간은 10분~8시간 사이로 적어 주세요(예: 2시간).")
        minutes = minutes or None
        if want:
            w = to_minutes(want)
            lo, hi = max(0, w - slack), min(23 * 60 + 59, w + slack)
            st.markdown(f"<div class='rf-calc'><b>{from_minutes(lo)}~{from_minutes(hi)}</b> 사이에 시작합니다</div>",
                        unsafe_allow_html=True)
    for m in bad_time:
        st.error(m)
steps.append("done" if (lo is not None and (stay if escort else minutes)) else "")

# ── 병원 (병원동행만) ──────────────────────────────────────────────────────
hospital = None            # {hospital_id, name, class_name, address, lat, lon, new}
department = ""
if escort:
    with _step(5, "어느 병원"):
        cands: dict[str, dict] = {}
        for r in hos.itertuples():
            cands[r.hospital_id] = {"hospital_id": r.hospital_id, "name": r.name, "class_name": r.class_name,
                                    "address": r.address, "lat": r.lat, "lon": r.lon, "new": False}
        for p in places:
            if p["kind"] == "hospital":
                cands[p["item_id"]] = {**{kk: p.get(kk) for kk in ("name", "class_name", "address", "lat", "lon")},
                                       "hospital_id": p["item_id"], "new": False}
        wide, _wide_meta = _hospitals_wide()
        for r in wide.itertuples():
            if r.hospital_id not in cands:
                cands[r.hospital_id] = {"hospital_id": r.hospital_id, "name": r.name, "class_name": r.class_name,
                                        "address": r.address, "lat": r.lat, "lon": r.lon, "new": True,
                                        "source": "hira_list"}
        for hits in st.session_state.get("rf_api_hits", {}).values():     # 심평원 실시간 찾기로 더한 병원
            for h in hits:
                cands.setdefault(h["hospital_id"], {**h, "new": True, "source": "hira_api"})
        _nxt = st.session_state.pop("rf_hpick_next", None)
        if _nxt in cands:
            st.session_state[k("hpick")] = _nxt

        def _area(addr) -> str:
            """주소에서 구(없으면 시·군) 이름. 앞에 붙여 두면 '동탄한림'처럼 지역부터 적어도 찾아진다."""
            toks = str(addr or "").split()
            for end in ("구", "시", "군"):
                hit = next((x for x in toks[1:4] if x.endswith(end)), None)
                if hit:
                    return f"[{hit}] "
            return ""

        h1, h2 = st.columns([2, 1])
        hid = h1.selectbox("병원", list(cands), index=None, key=k("hpick"),
                           format_func=lambda i: f"{_area(cands[i]['address'])}{cands[i]['name']} · {cands[i]['address']}"
                                                 + ({"hira_list": " · 권역 밖", "hira_api": " · 실시간 검색"}
                                                    .get(cands[i].get("source"), "")),
                           placeholder="병원 이름으로 찾기")
        department = h2.text_input("진료과", key=k("dept"), placeholder="정형외과").strip()
        hospital = cands.get(hid) if hid else None
        if hospital and hospital["new"]:
            st.caption("권역 밖 병원이라 이동시간은 좌표로 계산한 대략값입니다.")
        with st.expander("목록에 없으면 심평원에서 찾기"):
            q = st.text_input("병원 이름", key=k("hq"), placeholder="두 글자 이상")
            if st.button("그래도 없으면 심평원에서 실시간 찾기", key=k("hapi"), disabled=len(q.strip()) < 2):
                from adapters.hospital_search import search_hospitals
                with st.spinner("심평원 병원 목록에서 찾는 중… (플랫폼 응답이 느리면 25초까지 걸립니다)"):
                    res = search_hospitals(q.strip())
                if not res.ok:
                    st.session_state["rf_api_err"] = res.error
                else:
                    st.session_state.pop("rf_api_err", None)
                    st.session_state.setdefault("rf_api_hits", {})[q.strip()] = res.hospitals
                    st.session_state["rf_api_msg"] = (
                        f"심평원 검색 결과 {res.total if res.total is not None else len(res.hospitals)}곳 중 "
                        f"좌표가 있는 {len(res.hospitals)}곳을 위 '병원'에 넣었습니다(‘실시간 검색’ 표시).")
                    if len(res.hospitals) == 1:          # 하나만 찾았으면 바로 고른 상태로(다음 실행에서)
                        st.session_state["rf_hpick_next"] = res.hospitals[0]["hospital_id"]
                st.rerun()
            if st.session_state.get("rf_api_err"):
                st.error(st.session_state["rf_api_err"])
            elif st.session_state.get("rf_api_msg"):
                st.caption(st.session_state["rf_api_msg"])
    steps.append("done" if hospital else "")

# ── 이동할 때 (선택) ───────────────────────────────────────────────────────
back = None
with _step(len(steps) + 1, "이동할 때"):
    m1, m2 = st.columns(2)
    aid = m1.radio("이동 도구", AIDS, index=None, horizontal=True, key=k("aid"))
    if escort:
        back = m2.radio("귀가까지 함께", RETURNS, index=None, horizontal=True, key=k("back"),
                        help="기록으로만 남습니다. 배정은 지금처럼 병원에서 댁까지 모셔 오는 것으로 계산합니다.")
    note = st.text_input("이동할 때 알아 둘 점", key=k("note"), placeholder="계단 부축 필요")
move_done = bool(aid or back or note.strip())

# ── 더 적을 것 (선택) ──────────────────────────────────────────────────────
with _step(len(steps) + 2, "더 적을 것 (선택)"):
    o1, o2 = st.columns(2)
    discharged = o1.date_input("최근 실제 퇴원한 날", value=None, max_value=d_max, key=k("dis"), format="YYYY-MM-DD",
                               help=f"서비스 날짜가 퇴원 후 {cfg['high_priority_discharge_days']}일 이내면 "
                                    "‘먼저 챙길 어르신’으로 배정합니다.")
    planned = o2.date_input("퇴원 예정일 (아직 입원 중일 때)", value=None, key=k("plan"), format="YYYY-MM-DD")
optional_done = bool(discharged or planned)

# ── 번호 흐름(왼쪽 동그라미 + 점선) ─────────────────────────────────────────
first_open = next((i for i, s in enumerate(steps) if s != "done"), None)
states = [s if s == "done" else ("on" if i == first_open else "off") for i, s in enumerate(steps)]
for _done in (move_done, optional_done):            # 선택 단계 둘: 적었으면 ✓, 필수를 다 채웠으면 차례
    states.append("done" if _done else ("on" if first_open is None else "off"))
css = []
for i, s in enumerate(states, 1):
    mark = "✓" if s == "done" else str(i)
    look = {"done": "background:#fff;color:#1b2a55;border:2px solid #1b2a55;",
            "on": "background:#1b2a55;color:#fff;border:2px solid #1b2a55;",
            "off": "background:#eef0f3;color:#8a93a3;border:2px solid #eef0f3;"}[s]
    css.append(f".st-key-rfstep{i}::before {{content:'{mark}';{look}}}")
    css.append(f".st-key-rfstep{i}::after {{border-left-color:{'#1b2a55' if s == 'done' else '#cfd4dc'};}}"
               if i < len(states) else f".st-key-rfstep{i}::after {{display:none;}}")
st.markdown("<style>" + "\n".join(css) + "</style>", unsafe_allow_html=True)

# ── 최종 요청 확인 ─────────────────────────────────────────────────────────
final = {
    "beneficiary_id": bid, "service_type": service,
    "service_date": day.isoformat() if day else None,
    "earliest_start": from_minutes(lo) if lo is not None else None,
    "latest_start": from_minutes(hi) if hi is not None and hi >= 0 else None,
    "service_minutes": int(minutes) if minutes else None,
    "hospital_name": hospital["name"] if hospital else None, "appointment_time": appt,
    "hospital_stay_minutes": int(stay) if stay else None,
    "mobility_note": note.strip() or None,
    "planned_discharge_date": planned.isoformat() if planned else None,
    "actual_discharge_date": discharged.isoformat() if discharged else None,
    # 아래는 기록용(배정 계산에 쓰지 않음). 요청 카드에만 보인다.
    "requester": requester, "contact": contact or None, "department": department or None,
    "mobility_aid": aid, "return_trip": back,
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


def _cell(v) -> str:
    return html.escape(str(v)) if v else "<span class='rf-empty'>비어 있음</span>"


fin_col, card_col = st.columns([1, 1.6], gap="medium")          # 왼쪽: 최종 요청 확인 · 오른쪽: 접수되면 보일 요청 카드
with card_col, st.container(key="rf_preview"):
    _pv = {kk: (None if v in (None, "") else str(v)) for kk, v in final.items()}
    for _f in ("hospital_stay_minutes", "service_minutes"):
        if _pv.get(_f):
            _pv[_f] = f"{_pv[_f]}분"
    st.markdown(CARD_CSS + f"<div class='rc-hd'><span class='nm'>요청 카드{' · ' + svc_ko if svc_ko else ''}</span>"
                "<span class='rl-bd' style='background:#f1efe8;color:#444441'>접수 전</span>"
                "<span class='id'>직접 입력</span></div>"
                + card_html(_pv, {}, elder=people[bid].split(" · ")[0] if bid else None)
                + "<div class='rc-foot'>* 배정에 꼭 필요한 항목</div>", unsafe_allow_html=True)
with fin_col, st.container(key="rf_final"):
    st.markdown("<div class='rf-fh'>최종 요청 확인</div>", unsafe_allow_html=True)
    rows_ = [("어르신", people[bid] if bid else None),
             ("요청한 사람", " · ".join(x for x in (requester, contact) if x) or None),
             ("서비스", svc_ko),
             ("날짜", f"{day.isoformat()} ({'월화수목금토일'[day.weekday()]})" if day else None)]
    if escort:
        rows_ += [("병원", (f"{hospital['name']}" + (f" · {department}" if department else "")) if hospital else None),
                  ("예약 · 머무는 시간", f"{appt} · {_dur(stay)}" if appt and stay else appt),
                  ("댁에서 나서는 때", f"{from_minutes(lo)}~{from_minutes(max(hi, 0))} 사이" if lo is not None else None)]
    elif service:
        rows_ += [("시작", f"{from_minutes(lo)}~{from_minutes(hi)} 사이" if lo is not None else None),
                  ("필요한 시간", _dur(minutes) if minutes else None)]
    _move = " · ".join(x for x in (aid, back, note.strip()) if x)
    if _move:
        rows_.append(("이동", _move))
    if discharged or planned:
        rows_.append(("퇴원", " · ".join(x for x in (f"실제 {discharged.isoformat()}" if discharged else "",
                                                     f"예정 {planned.isoformat()}" if planned else "") if x)))
    if who:
        rows_.append(("넣는 사람", who))
    st.markdown("<table class='rf-tb'>" + "".join(f"<tr><th>{html.escape(a)}</th><td>{_cell(b)}</td></tr>" for a, b in rows_)
                + "</table>", unsafe_allow_html=True)
    reviewer = who or actor_input("넣는 사람", placeholder="담당자 이름 또는 ID", key=k("who"))
    if missing:
        st.markdown("<div class='rf-miss'>아직 비어 있는 칸: " + ", ".join(f"<b>{html.escape(m)}</b>" for m in missing)
                    + "</div>", unsafe_allow_html=True)
    for p in problems:
        st.error(p)
    if bid and service and day:
        same = base[(base["beneficiary_id"] == bid) & (base["service"] == service)
                    & (base["service_date"] == day.isoformat())]
        if not same.empty:
            st.warning(f"이 날 이 어르신의 {svc_ko} 요청({same.iloc[0]['request_id']})이 이미 있습니다. "
                       "접수하면 새로 넣은 내용으로 바뀝니다.")
    go = st.button("이대로 접수하기", type="primary", key="rf_submit", width="stretch",
                   disabled=bool(missing or problems or bad_time))

if go:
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
            st.error("접수하지 못했습니다:\n\n" + "\n".join(f"- {p}" for p in conv))
        else:
            # 양식 입력은 AI가 읽은 값이 없다(extracted 비움). ops 를 남기지 않아 메모 검토 조작 수 통계와 섞이지 않는다.
            store.save_card_review(card_key, card_id=card_id, text_hash=card_key, extracted={}, final=final,
                                   action="확인 완료", reason="", reviewer=actor, request=req)
            notice = (f"{req['request_id']} · {people[bid].split(' · ')[0]} · {svc_ko} · {req['service_date']}"
                      + (f" · 먼저 챙길 어르신({req['priority_reason']})" if req["priority"] >= 2 else ""))
            st.session_state["rf_last"] = {"request_id": req["request_id"], "notice": notice}
            st.session_state["rf_n"] = n + 1
            st.session_state.pop("rf_api_hits", None)
            st.session_state["goto_date"] = req["service_date"]     # 배정·승인으로 가면 이 날짜를 미리 고른다
            if globals().get("EMBEDDED"):                            # 돌봄 요청 안에서는 요청 목록으로 바로 간다
                st.session_state["req_list_goto"] = {"view": "오늘 들어온 요청", "route": "모든 경로",
                                                     "focus": req["request_id"], "notice": notice}
                st.session_state["intake_goto"] = "요청 목록"
            st.rerun()

last = st.session_state.get("rf_last")
if last and not globals().get("EMBEDDED"):
    st.success(f"요청을 넣었습니다 · {last['notice']}")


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
