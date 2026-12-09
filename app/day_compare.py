"""서로ON 돌봄배정 AI — 돌봄 매칭 페이지(예전 이름 '배정·승인'). app/main.py 가 이 파일을 페이지로 띄운다.

2026-12-08 사용자 결정으로 탭 4개(폴더 탭 모양, 매칭 결과가 맨 앞).
  매칭 결과      그날 모든 결과. 상태(확정·승인 기다림·매칭 불가)로 거르고 날짜·거리·AI 매칭·긴급순으로 정렬
  매칭하기       기준(AI 최적화·근거리·신청순)과 매칭 갱신, 매칭된 요청과 이유, 돌보미별 하루 일정,
                 매칭 안 된 요청과 이유(확인됨·추정), 직접 매칭
  승인하기       표에서 수락·거부·보류를 정해 승인 적용, 돌보미 바꾸기(규칙 지키는 돌보미만), 확정 해제
  매칭 불가 처리 처리 전·처리함, 처리 방법을 골라 기록, 처리 기록(날짜·남긴 사람·처리별)

모든 숫자는 엔진·기준선·검증기 계산에서 나온다. 화면에서 직접 수치를 만들지 않는다.
직접 매칭·돌보미 바꾸기도 검증기로 시험한 돌보미만 고를 수 있고, 승인할 때 그날 전체를 다시 검사한다.
"""
from __future__ import annotations

import hashlib
import html
import json
import sys
from pathlib import Path

# Streamlit Cloud 에서는 app/main.py 를 루트로 실행하고, 이 파일은 그 안의 페이지로 실행된다.
# planner/, verifier/, f0/ 패키지는 프로젝트 루트 아래 있으므로 경로를 추가한다.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

from app._auth import actor_input, field_mode
from app._names import elder_label, elder_names, worker_label, worker_names  # noqa: E402
from app._ui import violation_frame  # noqa: E402
from store import Store

# 운영 데이터 저장소: 확인된 요청 카드, 계산 실행 기록, 승인. 새로고침·다른 화면에서도 같은 값을 본다.
_store = Store()
DATA = ROOT / "data" / "processed"
FIELD = field_mode()
TABS = ["자동 매칭 결과", "직접매칭", "확인·승인하기", "매칭 불가 처리"]
ALGOS = ["AI 최적화", "근거리", "신청순"]

st.markdown("""<style>
.dm-date {font-size:1.35rem;font-weight:700;color:#1f2937;}
.dm-pill {display:inline-block;font-size:0.75rem;border-radius:6px;padding:1px 8px;margin-left:8px;background:#e6f1fb;color:#0c447c;}
.dm-kp {border:1px solid #d8dbe2;border-left:4px solid;border-radius:10px;padding:8px 12px;background:#fff;}
.dm-kp.on {outline:2px solid #185fa5;outline-offset:-1px;background:#f5f9fd;}
[class*='st-key-dmc_'] {position:relative;}
[class*='st-key-dmc_']:hover .dm-kp:not(.on) {border-color:#9aa1ad;}
[class*='st-key-dmb_'] {position:absolute !important;inset:0;z-index:3;margin:0 !important;width:100% !important;height:100% !important;}
[class*='st-key-dmb_'] > div, [class*='st-key-dmb_'] .stButton {width:100% !important;height:100% !important;}
[class*='st-key-dmb_'] button {width:100% !important;height:100% !important;opacity:0;cursor:pointer;}
.dm-kp .k {font-size:0.82rem;color:#5b6475;}
.dm-kp .v {font-size:1.5rem;font-weight:600;color:#1f2937;line-height:1.3;}
.dm-kp .v small {font-size:0.9rem;font-weight:500;margin-left:2px;}
.dm-kp .s {font-size:0.76rem;color:#5b6475;}
.dm-tip {position:relative;display:inline-flex;align-items:center;justify-content:center;width:17px;height:17px;margin-left:5px;
  border-radius:50%;background:#eef0f3;color:#5b6475;font-size:0.7rem;font-weight:700;cursor:help;vertical-align:middle;}
.dm-tip .bx {visibility:hidden;opacity:0;position:absolute;z-index:1000;left:0;top:130%;width:280px;background:#1f2937;color:#fff;
  font-size:0.78rem;font-weight:400;line-height:1.5;padding:8px 10px;border-radius:8px;text-align:left;white-space:normal;}
.dm-tip:hover .bx {visibility:visible;opacity:1;}
.dm-h {font-size:1rem;font-weight:700;color:#1f2937;margin:2px 0 4px;}
.dm-mt {width:100%;border-collapse:collapse;font-size:0.88rem;margin:4px 0 2px;}
.dm-mt td {padding:6px 10px;border-bottom:1px solid #eef0f3;color:#1f2937;vertical-align:top;}
.dm-mt td.lb {color:#374151;width:34%;white-space:nowrap;}
.dm-mt td.v {font-weight:600;}
.dm-cat {display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px;vertical-align:middle;}
</style>""", unsafe_allow_html=True)


def _tip(text: str) -> str:
    """물음표에 마우스를 올리면 뜨는 짧은 설명(음슴체)."""
    return f"<span class='dm-tip'>?<span class='bx'>{html.escape(text)}</span></span>"


# ── 데이터 로딩 ───────────────────────────────────────────────────────────
def _data_stamp() -> str:
    """이동시간 행렬 파일(원본 또는 .gz) 수정시각을 캐시 키로 쓴다. 파일이 바뀌면 캐시가 무효화된다."""
    from planner.data import ESCORT_TRAVEL_NAME, escort_mode, matrix_path
    p = matrix_path(DATA)
    e = DATA / ESCORT_TRAVEL_NAME
    # 병원동행 수단·구간 표가 바뀌어도 동행 점유시간이 바뀌므로 다시 계산해야 한다
    esc = f"|escort={escort_mode()}:{e.stat().st_mtime if e.exists() else 'none'}"
    # 대중교통 인력 이동 모형이 바뀌면 그 인력들의 이동시간이 바뀐다
    wm = DATA / "worker_transit_model.json"
    wkm = f"|wmodel={wm.stat().st_mtime if wm.exists() else 'none'}"
    return (f"{p.name}:{p.stat().st_mtime}" if p else "missing") + esc + wkm


@st.cache_data(show_spinner="데이터 불러오는 중…")
def _load_travel(stamp: str):  # stamp 는 캐시 키 역할, 실제로 사용하지 않는다
    from planner.data import load_travel
    return load_travel(DATA)


@st.cache_data(show_spinner="매칭 중…")
def _run(date: str, algo: str, stamp: str, inputs_json: str = "{}", locked_json: str = "[]"):
    # inputs_json: 저장소 값(확인된 추가 요청·취소·인력 설정·그날 근무, Store.day_inputs). 캐시 키가 되도록 JSON 문자열로 받는다.
    from planner.data import load_day
    from planner.locked import plan_with_locks
    from planner.optimize import optimize
    from verifier import verify

    # travel=None 으로 두면 load_day 가 그날 필요한 노드만으로 행렬을 만든다.
    inst = load_day(DATA, date, travel=None, **json.loads(inputs_json))
    instance = inst.as_instance()
    # 확정 일정 잠금(FR-20): 확정된 배정은 인력·도착 시각을 그대로 두고 나머지만 계산한다. 세 방식 모두.
    locked = json.loads(locked_json)
    if algo == "신청순":
        r = plan_with_locks(instance, locked, "request_order")
        assignments, unassigned = r.assignments, [u.as_dict() for u in r.unassigned]
        meta = {"status": "feasible", "solve_seconds": None, "config": {}}
    elif algo == "근거리":
        r = plan_with_locks(instance, locked, "nearest")
        assignments, unassigned = r.assignments, [u.as_dict() for u in r.unassigned]
        meta = {"status": "feasible", "solve_seconds": None, "config": {}}
    else:
        r = optimize(instance, time_limit_sec=8, locked=locked)
        assignments, unassigned = r.assignments, r.unassigned
        meta = {"status": r.status, "solve_seconds": r.solve_seconds,
                # AT-20: Routing 은 단일 스레드지만 시간 제한으로 멈추므로 컴퓨터 속도에 따라 결과가 달라질 수 있다
                "config": {"time_limit_sec": 8, "lock_confirmed": bool(locked), "seed": 42, "search_threads": 1,
                           "stop_rule": "time_limit", "may_vary_by_machine_speed": True}}

    rep = verify(instance, assignments)
    timelines = [t.__dict__ for t in rep.timelines]
    return inst, assignments, unassigned, timelines, rep, meta


@st.cache_data(show_spinner=False)
def _day_requests(day: str, inputs_json: str) -> list[tuple[str, str]]:
    """그날 요청 (ID, 서비스) 목록 — 매칭 범위 고르기용(이동시간 없이 가볍게)."""
    from planner.data import load_day
    inst = load_day(DATA, day, travel={}, **json.loads(inputs_json))
    return [(r["request_id"], r["service_type"]) for r in inst.requests]


@st.cache_data(show_spinner=False)
def _dates():
    from planner.data import operating_dates
    return operating_dates(DATA)


@st.cache_data(show_spinner=False)
def _matrix_source(stamp: str):  # stamp 는 캐시 키 역할
    """이동시간 출처. travel_matrix.csv 가 없으면 추정 행렬을 쓰므로 'estimate' 다(CLAUDE.md 원칙 3)."""
    from planner.data import matrix_path
    path = matrix_path(DATA)
    if path is None:
        return "estimate"
    try:
        df = pd.read_csv(path, nrows=1)
        return df["source"].iloc[0] if "source" in df.columns else "estimate"
    except Exception:
        return "estimate"


@st.cache_data(show_spinner=False)
def _escort_status(day: str, inputs_json: str, stamp: str) -> dict:
    """그날 병원동행 구간이 대중교통·도보·자동차 대체 중 무엇으로 계산됐는지(planner 와 같은 표를 센다)."""
    from planner.data import escort_travel_status, load_day
    inst = load_day(DATA, day, travel={}, **json.loads(inputs_json))
    return escort_travel_status(inst.requests, DATA)


def _escort_words(es: dict) -> str:
    if not es["legs"]:
        return "병원동행 이동: 이 날짜에 병원동행 요청이 없음"
    if es["mode"] != "transit":
        return f"병원동행 이동: 자동차 가정 · {es['legs']}구간"
    bits = [f"대중교통(ODsay) {es['transit']}", f"700m 이내 도보 {es['walk']}"]
    if es["car_fallback"]:
        bits.append(f"자동차 시간으로 대체 {es['car_fallback']}(대중교통 조회 안 됨)")
    return f"병원동행 이동: 대중교통 기본 · {es['legs']}구간 중 " + " · ".join(bits)


@st.cache_data(show_spinner=False)
def _raw_sources() -> dict[str, str]:
    """병원·인구 원천이 실제 API 수집인지 모의(mock)인지 데이터 자체로 판정한다(판정 못 하면 '확인 불가')."""
    out: dict[str, str] = {}
    try:
        h = pd.read_csv(DATA / "hospitals.csv")
        is_mock = h["hospital_id"].astype(str).str.startswith("MOCK").any()
        out["병원"] = f"모의 데이터 {len(h)}곳" if is_mock else f"심평원 병원기본목록 API {len(h)}곳"
    except Exception:
        out["병원"] = "확인 불가"
    try:
        p = pd.read_csv(ROOT / "data" / "raw" / "population.csv")
        is_mock = p["dong"].astype(str).str.startswith("가상동").any()
        out["고령인구"] = "모의 데이터" if is_mock else "행안부 행정동별 인구 API"
    except Exception:
        out["고령인구"] = "확인 불가"
    return out


def _hhmm(m) -> str:
    m = int(m)
    return f"{m // 60:02d}:{m % 60:02d}"


SERVICE_KO = {"hospital_escort": "병원동행", "household_support": "가사지원"}
WEEK = "월화수목금토일"
# FR-24 계산 상태. 기준선은 차례로 채우는 규칙이라 '가능한 배정'(feasible)만 낸다.
STATUS_KO = {"optimal": "최적 증명", "feasible": "가능한 매칭(제한시간 안 개선)", "timeout": "시간 초과(해 없음)",
             "infeasible": "해 없음", "no_solution": "해 없음", "error": "계산 오류"}
REASON_KO = {
    "TIME_WINDOW_CONFLICT": "시간이 맞는 돌보미 없음", "NO_CAPACITY": "돌보미 일정이 꽉 참",
    "NO_SKILL_MATCH": "자격 맞는 돌보미 없음", "ROUTE_UNKNOWN": "이동경로 확인 불가",
    "SOLVER_UNRESOLVED": "매칭 중 못 넣음", "MISSING_REQUIRED": "필수 정보 부족",
    "BENEFICIARY_BUSY": "같은 어르신의 다른 일정과 시간이 겹침",
    "QUOTA_EXCEEDED": "이달 지원 시간(가사 32시간·동행 12시간)을 다 씀",
}
# 매칭 불가 이유 3가지(색으로 나눔, 2026-12-08 사용자 요청) + 그 밖
CATS = {"규칙상 불가": ("#e24b4a", "#fcebeb", "#791f1f"),
        "자리 없음": ("#ef9f27", "#faeeda", "#633806"),
        "같은 어르신 겹침": ("#7f77dd", "#eeedfe", "#3c3489"),
        "그 밖": ("#888780", "#f1efe8", "#444441")}
CAT_TIP = {"규칙상 불가": "근무·휴게·자격 규칙 때문에 누가 맡아도 안 됨",
           "자리 없음": "다른 일정과 겹쳐 자리가 없음. 돌보미가 더 있으면 가능",
           "같은 어르신 겹침": "같은 어르신의 다른 일정과 시간이 겹침",
           "그 밖": "이동경로·필수 정보·월 지원 시간 등"}


def _cat(u: dict) -> str:
    if u.get("certainty") == "verified":
        return "규칙상 불가"
    if u.get("cause") == "CAPACITY":
        return "자리 없음"
    if u.get("cause") == "PERSON_BUSY" or u.get("reason") == "BENEFICIARY_BUSY":
        return "같은 어르신 겹침"
    return "그 밖"


# ── 날짜·매칭 조건(왼쪽 바 대신 화면 위) ───────────────────────────────────
_ss = st.session_state
dates = _dates()
if not dates:
    st.title("돌봄·배정 승인")
    st.error("data/processed/requests.csv 가 없습니다. python -m f0 all --offline 을 먼저 실행하세요.")
    st.stop()
# 오늘부터 보인다(지난 날짜는 숨김, 12/02 사용자 요청). 다른 화면에서 넘어오면 그 날짜를 미리 고른다.
from app._today import from_today, today_str  # noqa: E402
dates, _has_future = from_today(dates)
_goto = _ss.pop("goto_date", None)
_focus = _ss.pop("goto_focus", None)            # 오늘의 현황에서 넘어온 자리: decide / approve / release
_arrive_note = _ss.pop("goto_note", "")         # 도착한 자리에 빨갛게 적을 글
if _goto in dates:
    _ss["dc_date"] = _goto
if _ss.get("dc_date") not in dates:
    _ss["dc_date"] = dates[0]
if _focus == "decide":
    _ss["dm_tab"] = "매칭 불가 처리"
if _focus in ("approve", "release"):
    _ss["dm_tab"] = "확인·승인하기"
_tab_next = _ss.pop("dm_tab_next", None)        # 버튼으로 다른 탭으로 넘길 때(탭 위젯을 그리기 전에 바꾼다)
if _tab_next in TABS:
    _ss["dm_tab"] = _tab_next
# 고른 단추를 한 번 더 누르면 선택이 풀린다(None). 그때는 바로 앞에 고른 것을 그대로 둔다.
for _k, _opts, _dflt in (("dm_tab", TABS, TABS[0]), ("dm_algo", ALGOS, "AI 최적화")):
    if _ss.get(_k) not in _opts:
        _ss[_k] = _ss.get(f"{_k}_last") if _ss.get(f"{_k}_last") in _opts else _dflt
    _ss[f"{_k}_last"] = _ss[_k]
date = _ss["dc_date"]
algo = _ss["dm_algo"]

st.title("돌봄·배정 승인")
import datetime as dt  # noqa: E402
_d = dt.date.fromisoformat(date)
h1, h2, h3 = st.columns([3.2, 1.1, 1.1], vertical_alignment="center")
h1.markdown(f"<span class='dm-date'>{_d.year}년 {_d.month}월 {_d.day}일 ({WEEK[_d.weekday()]})</span>"
            + ("<span class='dm-pill'>오늘</span>" if date == today_str() else ""), unsafe_allow_html=True)
with h2.popover("날짜 바꾸기", width="stretch"):
    st.selectbox("날짜", dates, key="dc_date")
    if not _has_future:
        st.caption("운영 기간이 지나 지난 날짜를 보여 줌")

with h3.popover("매칭 조건", width="stretch"):
    # FR-20 요청 집합 선택: 이번 매칭에 넣을 요청을 고른다(취소가 아니라 범위만 바꾼다). 확정된 요청은 뺄 수 없다.
    _day_reqs = _day_requests(date, json.dumps(_store.day_inputs(date), ensure_ascii=False, sort_keys=True))
    _locked_ids = {c["request_id"] for c in _store.confirmed(date)}
    scope = st.radio("서비스", ["전체", "병원동행만", "가사지원만"], horizontal=True, key=f"scope_{date}")
    _keep = {"전체": None, "병원동행만": "hospital_escort", "가사지원만": "household_support"}[scope]
    manual_ex = st.multiselect("이번 매칭에서 뺄 요청", [r[0] for r in _day_reqs if r[0] not in _locked_ids],
                               key=f"manual_ex_{date}")
    plan_exclude = sorted({r[0] for r in _day_reqs if _keep and r[1] != _keep and r[0] not in _locked_ids}
                          | set(manual_ex))
    stamp = _data_stamp()
    # 인력별 이동수단(docs/travel_modes_plan.md 5단계). 실제 비율은 확인되지 않아 담당자가 시나리오로 고른다.
    from adapters.worker_transit import load_model as _load_wmodel
    from planner.data import worker_transit_share as _cfg_share
    _wmodel = _load_wmodel(DATA)
    if _wmodel is None:
        transit_share = 0.0
    else:
        _share_opts = {"모두 자차": 0.0, "절반 대중교통": 0.5, "모두 대중교통": 1.0}
        _cfg = _cfg_share()
        _idx = min(range(3), key=lambda i: abs(list(_share_opts.values())[i] - _cfg))
        _share_label = st.radio("돌보미가 다음 집으로 가는 수단", list(_share_opts), index=_idx, key="worker_share",
                                help="실제 자차·대중교통 비율은 아직 확인 안 됨. 시나리오로 고름")
        transit_share = _share_opts[_share_label]
    src = _matrix_source(stamp)
    src_label = {"osrm": "OSRM 도로", "estimate": "직선거리 대략값", "kakao": "카카오 길찾기"}.get(src, src)
    with st.expander("데이터 출처"):
        if transit_share > 0 and _wmodel is not None:
            st.caption(f"돌보미 이동시간: 자차는 자동차 · {src_label}, 대중교통은 대략값(보정 모형, "
                       f"ODsay 표본 {_wmodel['n_pairs']}쌍, 여유 {_wmodel['margin']:.0f}분, "
                       f"검사 구간 평균 오차 {_wmodel['test_mae_min']:.0f}분)")
        else:
            st.caption(f"돌보미 이동시간: 자동차 · {src_label} (출발 시각·교통 상황 반영 안 함)")
        st.caption(_escort_words(_escort_status(date, json.dumps(_store.day_inputs(date), sort_keys=True, default=str),
                                                stamp)))
        for _label, _text in _raw_sources().items():
            st.caption(f"{_label}: {_text}")
        st.caption("어르신·돌보미·요청은 모두 가상 데이터")

# 담당자가 '확인 완료'한 추가 요청: 요청 카드(카드-) + 자료 불러오기(가져옴-). 앱 저장소에서 읽는다.
day_cards = sorted((c for c in _store.ready_requests() if c["service_date"] == date), key=lambda c: c["request_id"])


# ── 각 방식 계산 ──────────────────────────────────────────────────────────
def _algo_key(a: str) -> str:
    return {"신청순": "신청순", "근거리": "근거리", "AI 최적화": "최적화"}[a]


def _compute(day: str, a: str, plan_exclude: list[str] | tuple = ()) -> dict:
    """한 날짜·한 방식 계산 + 실행 기록(FR-23). plan_exclude: 이번 계산에서만 뺄 요청(취소 아님)."""
    inputs = _store.day_inputs(day)
    inputs["transit_share"] = transit_share
    if plan_exclude:
        inputs["exclude_ids"] = sorted(set(inputs["exclude_ids"]) | set(plan_exclude))
    inst, assignments, unassigned, timelines, rep, meta = _run(
        day, _algo_key(a), _data_stamp(), json.dumps(inputs, ensure_ascii=False, sort_keys=True),
        json.dumps([{k: c[k] for k in ("request_id", "worker_id", "arrive_min")}
                    for c in _store.confirmed(day)], sort_keys=True))
    # 실행 기록(FR-23): 입력 스냅샷 해시·엔진 버전·설정. 같은 입력이면 같은 실행 ID.
    run_id = _store.record_run(
        day, a, inst.as_instance(), config=meta["config"], status=meta["status"],
        solve_seconds=meta["solve_seconds"],
        metrics={"assigned": len(assignments), "unassigned": len(unassigned),
                 "violations": len(rep.violations)},
        # 검증을 통과한 결과만 제안으로 남긴다(위반이 있으면 배정안으로 보여주지 않는다, CLAUDE.md 원칙 2)
        assignments=None if rep.violations else assignments,
        unassigned=None if rep.violations else unassigned)
    # FR-24: 해를 찾지 못한 계산(시간 초과·해 없음·오류)은 배정안으로 쓰지 않는다. '미배정 0건'으로 보이지 않게 한다.
    from planner.optimize import plan_usable
    usable = plan_usable(meta["status"], assignments)
    return dict(inst=inst, assignments=assignments, unassigned=unassigned,
                timelines=timelines, rep=rep, run_id=run_id, meta=meta, usable=usable)


if not _day_reqs:
    # 요청이 없는 운영일에 빈 계산을 '해 없음'(실패)처럼 보이지 않게 한다.
    st.info("이 날은 아직 들어온 요청이 없음. 왼쪽 메뉴 '돌봄 요청·접수'에서 요청을 넣으면 여기서 매칭함")
    st.stop()

# 화면을 열 때는 AI 최적화(오늘의 현황이 읽는 안)와 지금 고른 기준만 계산한다. 다른 기준은 '세 방식 비교'에서.
results = {}
for a in dict.fromkeys(["AI 최적화", algo]):
    with st.spinner(f"{a} 매칭 중…"):
        try:
            results[a] = _compute(date, a, plan_exclude)
        except Exception as e:
            st.error(f"{a} 매칭 중 오류: {e}")
if algo not in results:
    st.stop()

d_sel = results[algo]
ok_sel = d_sel["usable"] and not d_sel["rep"].violations
inst_d = d_sel["inst"].as_instance()
req_by_id = {r["request_id"]: r for r in d_sel["inst"].requests}
_enames = elder_names(_store)
_wnames = worker_names(_store)
confirmed = _store.confirmed(date)
confirmed_ids = {c["request_id"] for c in confirmed}

# 직접 매칭·돌보미 바꾸기(승인 전까지 이 화면에만 둔다). 매칭안이 새로 나오면(run_id 바뀜) 비운다.
_mkey = f"dm_manual|{date}|{algo}|{d_sel['run_id']}"
manual: dict[str, dict] = _ss.setdefault(_mkey, {})            # 매칭 불가였던 요청에 담당자가 직접 고른 돌보미
_ckey = f"dm_change|{date}|{algo}|{d_sel['run_id']}"
changes: dict[str, dict] = _ss.setdefault(_ckey, {})           # 매칭안의 돌보미를 담당자가 바꾼 것

proposal = [dict(a) for a in d_sel["assignments"]] if ok_sel else []
for a in proposal:
    if a["request_id"] in changes:
        a.update(changes[a["request_id"]], modified=True)
proposal += [dict(request_id=rid, modified=True, manual=True, **v) for rid, v in manual.items()
             if rid not in {a["request_id"] for a in proposal}]
pending = [a for a in proposal if a["request_id"] not in confirmed_ids]
unassigned = [u for u in d_sel["unassigned"] if u["request_id"] not in manual] if ok_sel else []
decided = _store.unassigned_decisions(date)


def _open_dec(rid: str) -> bool:          # 결정 안 했거나 대기·보류 = 아직 해결 안 됨
    from store.db import UNASSIGNED_OPEN
    dec = decided.get(rid)
    return dec is None or dec["decision"] in UNASSIGNED_OPEN


n_open = sum(1 for u in unassigned if _open_dec(u["request_id"]))


def _plan_now(skip: str | None = None) -> list[dict]:
    """지금 일정(확정 + 승인 기다림 + 직접 매칭). skip 요청은 뺀다."""
    out = [{k: c[k] for k in ("request_id", "worker_id", "arrive_min")} for c in confirmed]
    out += [{k: a[k] for k in ("request_id", "worker_id", "arrive_min")} for a in pending]
    return [a for a in out if a["request_id"] != skip]


def _cands(rid: str, prefer: int | None = None) -> list[dict]:
    """rid 를 맡을 수 있는 돌보미(검증기로 시험). 같은 일정이면 다시 시험하지 않는다."""
    from app._manual_match import candidates
    plan = _plan_now(skip=rid)
    k = "dm_cand|" + hashlib.sha256(json.dumps([d_sel["run_id"], rid, prefer, sorted(map(str, plan))],
                                               sort_keys=True).encode()).hexdigest()[:16]
    if k not in _ss:
        with st.spinner("맡을 수 있는 돌보미를 찾는 중…"):
            _ss[k] = candidates(inst_d, plan, rid, prefer=prefer)
    return _ss[k]


# ── 탭(폴더 탭 모양, 2026-12-08) ─────────────────────────────────────────────
from app._combine import folder_tab_css  # noqa: E402

_count = {"확인·승인하기": len(pending), "매칭 불가 처리": n_open}
st.markdown(folder_tab_css("dm_tab"), unsafe_allow_html=True)
# 날짜 줄과 탭 줄도 제목 줄(main.py, 위 117px 까지) 아래에 고정한다(2026-12-08 사용자 요청).
# 줄 사이 16px 띄움도 바탕색으로 채워(padding 16 + margin -16) 고정된 뒤에도 간격이 같고 아래 내용이 비치지 않는다.
# 날짜 줄은 117px(높이 40 + 띄움 16 = 56), 탭은 173px 에 붙인다.
st.markdown("<style>"
            "[data-testid='stMainBlockContainer'] > [data-testid='stVerticalBlock'] > div:has(.dm-date)"
            " {position:sticky;top:117px;z-index:898;padding-top:16px;margin-top:-16px;background:#f3f5f9;box-shadow:0 0 0 100vmax #f3f5f9;"
            "clip-path:inset(-20px -100vmax 0 -100vmax);}"
            "[data-testid='stMainBlockContainer'] > [data-testid='stVerticalBlock'] > div.st-key-dm_tab"
            " {position:sticky;top:173px;z-index:897;padding-top:16px;margin-top:-16px;background:#f3f5f9;box-shadow:0 0 0 100vmax #f3f5f9;"
            "clip-path:inset(-20px -100vmax 0 -100vmax);}"
            "</style>", unsafe_allow_html=True)
st.segmented_control("탭", TABS, key="dm_tab", label_visibility="collapsed",
                     format_func=lambda t: f"{t} {_count[t]}" if _count.get(t) else t)
tab = _ss.get("dm_tab") or TABS[0]
STATE_COLOR = {"확정": "#085041", "승인 기다림": "#0c447c", "직접 매칭": "#0c447c", "돌보미 바꿈": "#0c447c",
               "매칭 불가": "#a32d2d"}


def _kp(col, label: str, value, unit: str, color: str, sub: str = "", tip: str = "", on: bool = False) -> None:
    col.markdown(f"<div class='dm-kp{' on' if on else ''}' style='border-left-color:{color}'><div class='k'>{label}{_tip(tip) if tip else ''}</div>"
                 f"<div class='v'>{value}<small>{unit}</small></div><div class='s'>{sub or '&nbsp;'}</div></div>",
                 unsafe_allow_html=True)


def _not_usable_box() -> None:
    """매칭안을 쓸 수 없을 때 이유. 확정 일정이 지금 요청·규칙과 안 맞으면 그것을 먼저 알린다."""
    from app._manual_match import lock_conflicts
    if not d_sel["usable"]:
        st.error(f"{algo} 매칭안을 만들지 못함: {STATUS_KO.get(d_sel['meta']['status'], d_sel['meta']['status'])}. "
                 "'못 맡은 요청 0건'이 아님. 확정된 일정은 그대로 둠")
    elif d_sel["rep"].violations:
        st.error(f"{algo} 매칭안에 규칙 위반 {len(d_sel['rep'].violations)}건이 있어 쓸 수 없음")
        st.dataframe(violation_frame([v.as_dict() for v in d_sel["rep"].violations]), width="stretch", hide_index=True)
    bad = lock_conflicts(inst_d, confirmed)
    if bad:
        ids = sorted({v.get("request_id") or "" for v in bad} - {""})
        with _Arrive("release"):
            st.warning(f"확정된 일정 중 {len(ids)}건이 지금 요청 목록·근무 규칙과 맞지 않음. 확정을 고정한 채로는 매칭할 수 없음. "
                       "아래 확정 해제로 정리 필요")
            st.dataframe(violation_frame(bad), width="stretch", hide_index=True)
            _release_box()


def _chips(items: list[tuple[str, str, str]]) -> str:
    """(글, 바탕색, 글자색) 작은 표시들."""
    return "".join(f"<span style='display:inline-block;font-size:0.8rem;border-radius:6px;padding:2px 9px;"
                   f"margin:0 6px 4px 0;background:{bg};color:{fg};font-weight:600'>{html.escape(t)}</span>"
                   for t, bg, fg in items)


_tl_by_rid = {t.get("request_id"): t for t in d_sel["timelines"] if t.get("request_id")}


def _state_of(a: dict) -> str:
    return "직접 매칭" if a.get("manual") else ("돌보미 바꿈" if a.get("modified") else "승인 기다림")


def _when(rid: str, a: dict | None) -> tuple[str, int | None]:
    """(시간 글, 이동 분). 계산 결과(timeline)와 돌보미가 같을 때만 끝나는 시각·이동을 보인다(바꾼 건은 도착만)."""
    if a is None:
        return "-", None
    t = _tl_by_rid.get(a["request_id"])
    if t is not None and t.get("worker_id") == a["worker_id"] and int(t["arrive_min"]) == int(a["arrive_min"]):
        return f"{_hhmm(a['arrive_min'])}~{_hhmm(t['end_min'])}", int(t.get("travel_min") or 0)
    return f"{_hhmm(a['arrive_min'])} 도착", None


def _result_rows() -> list[dict]:
    """그날 요청마다 지금 상태(확정·승인 기다림·매칭 불가). 매칭하기·승인하기와 같은 계산값(d_sel)에서 만든다."""
    asg = {a["request_id"]: a for a in proposal}
    conf = {c["request_id"]: c for c in confirmed}
    una = {u["request_id"] for u in unassigned}
    cards = {c["request_id"] for c in day_cards}
    rows = []
    for r in d_sel["inst"].requests:
        rid = r["request_id"]
        a = conf.get(rid) or asg.get(rid)
        if rid in conf:
            state = "확정"
        elif rid in asg:
            state = "승인 기다림"
        elif rid in una:
            state = "매칭 불가"
        else:
            continue
        when, travel = _when(rid, a)
        start = int(a["arrive_min"]) if a else int(r["earliest_start_min"])
        rows.append({"_start": start, "_prio": int(r.get("priority") or 1), "_late": int(r["latest_start_min"]),
                     "_asked": str(r.get("requested_at") or ""),
                     "돌봄하는 날": f"{int(date[5:7])}/{int(date[8:10])} {_hhmm(start)}",
                     "요청": rid,
                     "어르신 · 서비스": f"{elder_label(r['beneficiary_id'], _enames)} · "
                                    f"{SERVICE_KO.get(r['service_type'], r['service_type'])}",
                     "긴급": "긴급" if int(r.get("priority") or 1) >= 2 else "",
                     "돌보미": worker_label(a["worker_id"], _wnames) if a else "",
                     "댁까지 이동": f"{travel}분" if travel is not None else "-",
                     "시간": when, "상태": state,
                     "직접 넣은 요청": "예" if rid in cards else ""})
    return rows


# ── 탭 1: 매칭 결과 ───────────────────────────────────────────────────────
SORTS = ["날짜순", "요청일순", "돌봄 긴급순"]
RES_STATES = ["전체", "확정", "승인 기다림", "매칭 불가"]
RES_COLOR = {"전체": "#1f2a44", "확정": "#1d9e75", "승인 기다림": "#2f5d8a", "매칭 불가": "#e24b4a"}


def _set_res(state: str) -> None:
    _ss["dm_res"] = state


def _tab_results() -> None:
    if not ok_sel:
        _not_usable_box()
        return
    rows = _result_rows()
    cnt = {s_: (len(rows) if s_ == "전체" else sum(1 for x in rows if x["상태"] == s_)) for s_ in RES_STATES}
    for k_, opts, dflt in (("dm_res", RES_STATES, "전체"), ("dm_sort", SORTS, "날짜순")):
        if _ss.get(k_) not in opts:
            _ss[k_] = dflt
    state = _ss.get("dm_res") or "전체"
    # 숫자 칸 = 상태 거르기(누르면 아래 표가 그 상태로)
    for i_, (col, s_) in enumerate(zip(st.columns(4), RES_STATES)):
        with col.container(key=f"dmc_{i_}"):
            _kp(st, s_, cnt[s_], "건", RES_COLOR[s_], on=state == s_)
            st.button(s_, key=f"dmb_{i_}", on_click=_set_res, args=(s_,))
    g1, g2, g3 = st.columns([3, 1.2, 1], vertical_alignment="center")
    g1.segmented_control("정렬", SORTS, key="dm_sort", label_visibility="collapsed",
                         help="요청일순: 요청이 먼저 들어온 순 · "
                              "돌봄 긴급순: 퇴원 14일 안 된 어르신 먼저, 그다음 늦어도 시작할 시각 순 · 매칭 불가는 맨 뒤")
    by_worker = g2.toggle("돌보미별 보기", key="dm_by_worker")
    show = [x for x in rows if state == "전체" or x["상태"] == state]
    sort = _ss.get("dm_sort") or "날짜순"
    keyf = {"날짜순": lambda x: (x["_start"], x["요청"]),
            "요청일순": lambda x: (x["_asked"], x["요청"]),
            "돌봄 긴급순": lambda x: (-x["_prio"], x["_late"], x["요청"])}[sort]
    show.sort(key=lambda x: (x["상태"] == "매칭 불가", keyf(x)) if sort != "날짜순" else keyf(x))
    if not show:
        st.info(f"‘{state}’ 건이 없음")
        return
    df = pd.DataFrame(show).drop(columns=[c for c in show[0] if c.startswith("_")])
    if not day_cards:
        df = df.drop(columns=["직접 넣은 요청"])
    g3.download_button("CSV 내려받기", df.to_csv(index=False).encode("utf-8-sig"), key="dm_res_csv",
                       file_name=f"matching-{state}-{date}.csv", mime="text/csv", width="stretch")

    def _sty(d: pd.DataFrame):
        return d.style.map(lambda v: f"color:{STATE_COLOR.get(v, '#1f2937')};font-weight:600", subset=["상태"]) \
            .map(lambda v: "color:#633806;font-weight:600" if v == "긴급" else "", subset=["긴급"])

    if by_worker:
        for w_, part in df.groupby("돌보미", sort=False):
            st.markdown(f"<div class='dm-h' style='margin-top:8px'>{html.escape(str(w_) or '돌보미 없음(매칭 불가)')} "
                        f"<span style='font-weight:400;color:#5b6475;font-size:0.85rem'>· {len(part)}건</span></div>",
                        unsafe_allow_html=True)
            st.dataframe(_sty(part.drop(columns=["돌보미"])), width="stretch", hide_index=True)
    else:
        st.dataframe(_sty(df), width="stretch", hide_index=True, height=min(35 * (len(df) + 1) + 3, 520))


# ── 탭 2: 매칭하기 ────────────────────────────────────────────────────────
def _tab_match() -> None:
    c1, c2, c3 = st.columns([3, 1.3, 1], vertical_alignment="center")
    c1.segmented_control("기준", ALGOS, key="dm_algo", label_visibility="collapsed",
                         help="AI 최적화: 규칙을 지키며 제때 돌보는 어르신이 가장 많게 · "
                              "근거리: 급한 요청부터 가까운 돌보미 · 신청순: 전화 온 순서대로")
    _lk = f"dm_last|{date}|{algo}|{d_sel['run_id']}"
    _ss.setdefault(_lk, dt.datetime.now().strftime("%H:%M"))
    c2.markdown(f"<div style='text-align:right;font-size:0.85rem;color:#5b6475'>마지막 매칭 {_ss[_lk]}</div>",
                unsafe_allow_html=True)
    if c3.button("매칭 갱신", key="dm_refresh", type="primary", width="stretch",
                 help="새로 들어온 요청·바뀐 근무를 넣어 다시 매칭"):
        _run.clear()
        _ss.pop(_lk, None)
        st.rerun()
    if algo != "AI 최적화":
        st.caption(f"지금 {algo} 매칭안을 보는 중 · 승인도 이 안으로 함")
    if not ok_sel:
        _not_usable_box()
        return
    total = len(d_sel["inst"].requests)
    served = {req_by_id[a["request_id"]]["beneficiary_id"] for a in proposal if a["request_id"] in req_by_id}
    people = {r["beneficiary_id"] for r in d_sel["inst"].requests}
    k1, k2, k3, k4 = st.columns(4)
    _kp(k1, "들어온 요청", total, "건", "#1f2a44", f"어르신 {len(people)}명 · 제때 돌봄 {len(served)}명",
        "같은 분이 하루 2건을 받아도 1명으로 셈")
    _kp(k2, "매칭됨", len(proposal), "건", "#1d9e75", f"들어온 {total}건 중 · 확정 {len(confirmed_ids & set(req_by_id))}건")
    _kp(k3, "매칭 불가", len(unassigned), "건", "#e24b4a",
        f"못 받은 어르신 {len(people - served)}명 · 처리 안 함 {n_open}건")
    _kp(k4, "규칙 위반", len(d_sel["rep"].violations), "건", "#888780", "",
        "근무시간·휴게·자격·병원 예약 시각을 어긴 건수")
    n_lock = len(confirmed_ids & set(req_by_id))
    if not d_sel["rep"].violations:
        st.markdown("<div style='background:#e1f5ee;color:#085041;border-radius:8px;padding:8px 12px;margin:10px 0 4px;"
                    "font-size:0.9rem'>근무시간·휴게·자격·병원 예약 시각을 모두 지킴(위반 0건)"
                    + (f" · 확정된 {n_lock}건은 잠가 두고 나머지만 다시 매칭함" if n_lock else "") + "</div>",
                    unsafe_allow_html=True)
    if plan_exclude:
        st.info(f"'매칭 조건'에서 {len(plan_exclude)}건을 이번 매칭에서 뺌(취소 아님)")

    # 매칭된 요청과 이유
    cards = {c["request_id"] for c in day_cards}
    mrows = []
    for a in sorted(proposal, key=lambda a: (int(a["arrive_min"]), a["request_id"])):
        rid = a["request_id"]
        r = req_by_id.get(rid, {})
        when, travel = _when(rid, a)
        if rid in confirmed_ids:
            why, state = "확정됨 · 잠금", "확정"
        elif a.get("manual") or a.get("modified"):
            why, state = "담당자가 고름 · 승인할 때 규칙 다시 검사", _state_of(a)
        else:
            why = "자격 맞음 · 희망 시간 안 도착" + (f" · 이동 {travel}분" if travel is not None else "")
            state = "승인 기다림"
        mrows.append({"요청": rid, "어르신": elder_label(r.get("beneficiary_id"), _enames),
                      "서비스": SERVICE_KO.get(r.get("service_type"), ""), "돌보미": worker_label(a["worker_id"], _wnames),
                      "시간": when, "왜 이 돌보미인지": why, "상태": state,
                      "직접 넣은 요청": "예" if rid in cards else ""})
    st.markdown(f"<div class='dm-h' style='margin-top:12px'>매칭된 요청 {len(mrows)}건</div>", unsafe_allow_html=True)
    if mrows:
        df = pd.DataFrame(mrows)
        if not day_cards:
            df = df.drop(columns=["직접 넣은 요청"])
        st.dataframe(df.style.map(lambda v: f"color:{STATE_COLOR.get(v, '#1f2937')}", subset=["상태"]),
                     hide_index=True, width="stretch", key=f"dm_list_{date}_{algo}",
                     height=min(35 * (len(df) + 1) + 3, 420))

    _timeline_block()

    # 매칭 안 된 요청과 이유
    st.markdown(f"<div class='dm-h' style='margin-top:14px'>매칭 안 된 요청 {len(unassigned)}건 · 이유</div>",
                unsafe_allow_html=True)
    if not unassigned:
        st.success("매칭 안 된 요청이 없음")
    else:
        urows = _unassigned_rows()
        n = {c: sum(1 for r_ in urows if r_["분류"] == c) for c in CATS}
        st.markdown(_chips([(f"{c} {n[c]}" + (" · 돌보미가 더 있으면 가능" if c == "자리 없음" else ""),
                             CATS[c][1], CATS[c][2]) for c in CATS if n[c]])
                    + _tip(" / ".join(f"{c}: {CAT_TIP[c]}" for c in CATS)), unsafe_allow_html=True)
        udf = pd.DataFrame([{"분류": r_["분류"], "요청": r_["요청"], "어르신": r_["어르신"], "서비스": r_["서비스"],
                             "원하는 시간": r_["희망 시작"], "이유": r_["왜 못 맡았나"], "확실한 정도": r_["확실한 정도"],
                             "상태": "매칭 불가",
                             "직접 넣은 요청": "예" if r_["요청"] in cards else ""} for r_ in urows])
        if not day_cards:
            udf = udf.drop(columns=["직접 넣은 요청"])
        st.dataframe(udf.style.map(lambda v: f"background-color:{CATS[v][1]};color:{CATS[v][2]};font-weight:600"
                                   if v in CATS else "", subset=["분류"])
                     .map(lambda v: "color:#a32d2d", subset=["상태"]),
                     width="stretch", hide_index=True, height=min(35 * (len(udf) + 1) + 3, 420),
                     column_config={"확실한 정도": st.column_config.TextColumn(
                         help="확인됨: 빈 일정의 자격 돌보미에게 이 요청 하나만 넣어 봐도 안 됨 · "
                              "추정: 혼자라면 되는데 다른 일정 때문에 못 넣음")})
        _manual_box()

    with st.expander("여러 날 한꺼번에 매칭"):
        p_dates = st.multiselect("날짜(최대 5일)", dates, max_selections=5, key="period_dates")
        p_algo = st.selectbox("방식", ALGOS, key="period_algo")
        if st.button("기간 매칭", disabled=not p_dates):
            prow = []
            bar = st.progress(0.0)
            for i, d_ in enumerate(sorted(p_dates)):
                try:
                    r_ = _compute(d_, p_algo)
                    req_by = {q["request_id"]: q for q in r_["inst"].requests}
                    prow.append({"날짜": d_, "계산 상태": STATUS_KO.get(r_["meta"]["status"], r_["meta"]["status"]),
                                 "매칭(건)": len(r_["assignments"]), "매칭 불가(건)": len(r_["unassigned"]),
                                 "제때 돌보는 어르신(명)": len({req_by[x["request_id"]]["beneficiary_id"]
                                                            for x in r_["assignments"]}),
                                 "규칙 위반(건)": len(r_["rep"].violations),
                                 "매칭안으로 사용": "가능" if r_["usable"] and not r_["rep"].violations else "불가",
                                 "실행 ID": r_["run_id"]})
                except Exception as e:      # 한 날짜가 실패해도 나머지는 계산하고, 실패를 숨기지 않는다
                    prow.append({"날짜": d_, "계산 상태": f"오류: {e}"})
                bar.progress((i + 1) / len(p_dates))
            st.dataframe(pd.DataFrame(prow), hide_index=True, width="stretch")

    with st.expander("세 방식 비교"):
        others = [a for a in ALGOS if a not in results]
        if others and st.button("다른 기준도 매칭해 비교", key="dm_cmp_go"):
            for a in others:
                with st.spinner(f"{a} 매칭 중…"):
                    try:
                        results[a] = _compute(date, a, plan_exclude)
                    except Exception as e:
                        st.error(f"{a} 매칭 중 오류: {e}")
        rows = []
        for a, d in results.items():
            ppl = {r["beneficiary_id"] for r in d["inst"].requests}
            rb = {r["request_id"]: r["beneficiary_id"] for r in d["inst"].requests}
            srv = {rb[x["request_id"]] for x in d["assignments"] if x["request_id"] in rb}
            travel = sum(t.get("travel_min", 0) for t in d["timelines"])
            rows.append({"방식": a, "제때 돌보는 어르신(명)": f"{len(srv)} / {len(ppl)}",
                         "매칭(건)": f"{len(d['assignments'])} / {len(d['inst'].requests)}",
                         "매칭 불가(건)": len(d["unassigned"]),
                         "돌보미 이동 합계": f"{int(travel) // 60}시간 {int(travel) % 60}분",
                         "규칙 위반(건)": len(d["rep"].violations),
                         "계산 상태": STATUS_KO.get(d["meta"]["status"], d["meta"]["status"])})
        st.dataframe(pd.DataFrame(rows).set_index("방식"), width="stretch")


def _manual_box() -> None:
    """직접 매칭: 매칭 불가 요청에 돌보미를 직접 고른다(규칙을 지키는 돌보미만, 검증기로 시험)."""
    targets = [u["request_id"] for u in unassigned]
    if not targets:
        return
    with st.expander("직접 매칭 · 매칭 불가 요청에 돌보미 직접 고르기"):
        lab = {rid: f"{rid} · {elder_label(req_by_id[rid]['beneficiary_id'], _enames)} · "
                    f"{SERVICE_KO.get(req_by_id[rid]['service_type'], '')} · "
                    f"{_hhmm(req_by_id[rid]['earliest_start_min'])}~{_hhmm(req_by_id[rid]['latest_start_min'])}"
               for rid in targets if rid in req_by_id}
        m1, m2, m3 = st.columns([2.2, 2, 1], vertical_alignment="bottom")
        mrid = m1.selectbox("매칭 불가 요청", list(lab), format_func=lab.get, key=f"dm_mrid_{date}",
                            help="근무·휴게·자격·시간 규칙을 지키는 돌보미만 보임. 고른 건은 '확인·승인하기'로 가고, "
                                 "승인할 때 그날 일정 전체를 다시 검사함")
        cands = _cands(mrid) if mrid else []
        if not cands:
            m2.markdown("<div style='padding-bottom:8px;color:#5b6475;font-size:0.88rem'>"
                        "지금 일정으로 맡을 수 있는 돌보미 없음</div>", unsafe_allow_html=True)
        else:
            cl = {i: f"{worker_label(c['worker_id'], _wnames)} · {_hhmm(c['arrive_min'])} 도착"
                  for i, c in enumerate(cands)}
            ci = m2.selectbox(f"맡을 수 있는 돌보미 {len(cands)}명", list(cl), format_func=cl.get,
                              key=f"dm_mw_{date}_{mrid}")
            if m3.button("이 돌보미로 매칭", key="dm_manual_go", type="primary", width="stretch"):
                manual[mrid] = {"worker_id": cands[ci]["worker_id"], "arrive_min": int(cands[ci]["arrive_min"])}
                _ss["dm_flash"] = f"{mrid}을(를) {worker_label(cands[ci]['worker_id'], _wnames)}에게 매칭함 · 승인하기에서 확정"
                st.rerun()
    if _ss.get("dm_flash"):
        st.success(_ss.pop("dm_flash"))


# ── 탭 3: 승인하기 ────────────────────────────────────────────────────────
DECISIONS = ["입력 필요", "수락", "보류", "거부"]      # 처음은 늘 '입력 필요'(2026-12-09 팀 의견: 확인하고 고르게)


def _basis(req: dict, a: dict) -> str:
    """매칭 근거(FR-25): 시간창 안 도착, 병원 예약 도착, 자격."""
    tmap = d_sel["inst"].travel
    bits = [f"희망 {_hhmm(req['earliest_start_min'])}~{_hhmm(req['latest_start_min'])} 안 도착 {_hhmm(a['arrive_min'])}"]
    if req["service_type"] == "hospital_escort":
        to_h = tmap.get((req["home_node"], req["hospital_node"]))
        if to_h is not None:
            bits.append(f"병원 도착 {_hhmm(a['arrive_min'] + round(to_h))} ≤ 예약 {_hhmm(req['appointment_min'])}"
                        f"−{req['arrival_buffer_min']}분")
    bits.append(f"자격 {SERVICE_KO[req['service_type']]}")
    return " · ".join(bits)


def _approve(rids: list[str], approve_inst: dict, plan: list[dict], seen_version: int, approve_basis,
             reject: dict[str, str] | None = None) -> None:
    """고른 건을 승인(수락), reject 는 거부(사유 필수). 저장소가 그날 확정 전체와 함께 다시 검사한다."""
    from planner.approval import ACCEPT, REJECT, Decision
    reject = reject or {}
    decisions = [Decision(rid, ACCEPT) for rid in rids] + [Decision(rid, REJECT, why) for rid, why in reject.items()]
    approver = _ss.get("auth_name") or _ss.get("approver") or "담당자"
    idem = hashlib.sha256(json.dumps(
        [date, d_sel["run_id"], approve_basis, seen_version, [(d.request_id, d.action, d.reason) for d in decisions],
         sorted((a["request_id"], a["worker_id"], a["arrive_min"]) for a in plan if a["request_id"] in rids)],
        ensure_ascii=False).encode()).hexdigest()
    try:
        res = _store.approve(date, approve_inst, plan, decisions, expected_version=seen_version, actor=approver,
                             idempotency_key=idem, run_id=d_sel["run_id"], basis=approve_basis)
    except Exception as e:
        st.error(f"승인 처리 중 오류: {e}")
        return
    if res.ok:
        for rid in rids + list(reject):
            manual.pop(rid, None)
            changes.pop(rid, None)
        _ss[f"seen_version_{date}_{d_sel['run_id']}"] = res.schedule_version
        _ss["dm_flash2"] = res.message
        st.rerun()
    st.error(res.message)
    if res.violations:
        st.dataframe(violation_frame(res.violations), width="stretch", hide_index=True)


class _Arrive:
    """오늘의 현황에서 '확인하기'로 온 그 자리: 빨간 테두리와 글, 그 자리로 화면 이동. 아니면 아무것도 안 한다."""

    def __init__(self, kind: str, extra: str = ""):
        self.on = _focus == kind
        self.extra = extra
        self.box = None

    def __enter__(self):
        if self.on:
            import streamlit.components.v1 as components
            st.markdown("<style>.st-key-dm_arrive {outline:2px solid #e24b4a;outline-offset:4px;border-radius:10px;"
                        "padding:4px 2px;}</style>", unsafe_allow_html=True)
            self.box = st.container(key="dm_arrive")
            self.box.__enter__()
            if _arrive_note:
                st.markdown(f"<span style='display:inline-block;background:#fcebeb;color:#791f1f;font-weight:600;"
                            f"font-size:0.85rem;border-radius:6px;padding:2px 10px'>{html.escape(_arrive_note + self.extra)}</span>",
                            unsafe_allow_html=True)
            components.html("<script>(function(){const d=window.parent.document;let n=0;const t=setInterval(function(){"
                            "const el=d.querySelector('.st-key-dm_arrive');n++;"
                            "if(el){el.scrollIntoView({block:'start'});let p=el.parentElement;"
                            "while(p&&!(p.scrollHeight>p.clientHeight+1&&/(auto|scroll)/.test(getComputedStyle(p).overflowY)))p=p.parentElement;"
                            "if(p)p.scrollTop=Math.max(0,p.scrollTop-110);clearInterval(t);}"
                            "if(n>50)clearInterval(t);},120);})();</script>", height=0)
        return self

    def __exit__(self, *a):
        if self.box is not None:
            self.box.__exit__(*a)
        return False


def _release_box() -> None:
    """확정 해제(사유 필수). 승인하기 탭 맨 아래, 확정 일정이 규칙과 안 맞을 때도 보인다."""
    if not confirmed:
        return
    with st.expander(f"확정 해제 (사유 꼭 적기) · 확정된 매칭 {len(confirmed)}건 · 일정 버전 {_store.schedule_version(date)}",
                     expanded=_focus == "release"):
        lab = {c["request_id"]: f"{c['request_id']} · {worker_label(c['worker_id'], _wnames)} · {_hhmm(c['arrive_min'])}"
               for c in confirmed}
        rel_id = st.selectbox("해제할 요청", list(lab), format_func=lab.get, key=f"rel_{date}")
        rel_reason = st.text_input("해제 사유", key=f"rel_reason_{date}")
        if st.button("확정 해제", disabled=not rel_reason.strip()):
            _store.release(date, rel_id, actor=_ss.get("auth_name") or _ss.get("approver") or "담당자",
                           reason=rel_reason.strip())
            st.rerun()
        if not FIELD and st.button("이 날짜 확정 모두 해제", help="실험용. 기록은 남음"):
            _store.reset_date(date, actor=_ss.get("auth_name") or _ss.get("approver") or "담당자")
            st.rerun()


def _tab_approve() -> None:
    if not ok_sel:
        _not_usable_box()
        return
    if _ss.get("dm_flash2"):
        st.success(_ss.pop("dm_flash2"))
    if algo != "AI 최적화":
        st.warning(f"지금 {algo} 매칭안을 승인하려고 함. AI 최적화 안이 아님")
    plan = proposal
    approve_inst = inst_d
    approve_basis = None
    # 대중교통 인력: 기본은 대략값(모형). 실제 조회를 마친 안을 고르면 실제 값이 든 입력으로 바꾼다.
    if transit_share > 0 and plan:
        from app._approval_rows import requery_choice
        _rq_raw = _ss.get(f"wchk|{date}|{algo}|{transit_share}|{d_sel['run_id']}")
        _rq = requery_choice(_rq_raw)
        if _rq is not None and not manual and not changes:
            _use = st.radio("승인할 시각", ["실제 조회 반영안", "대략값으로 계산한 안"], horizontal=True,
                            key=f"rq_use_{d_sel['run_id']}",
                            help="실제 조회 반영안: 대중교통 연결 구간을 실제로 조회해 늦어지는 일정만 시각을 늦춘 안. "
                                 "승인할 때도 실제 조회값으로 다시 검사함")
            if _use == "실제 조회 반영안":
                plan, approve_inst, approve_basis = _rq["proposal"], _rq["instance"], "transit_actual"
        elif _rq_raw:
            st.warning("대중교통 구간 실제 확인에서 모든 구간이 확인되지 않음. 아래 시각은 대략값")
        else:
            st.info("대중교통으로 이동하는 돌보미가 있음. 아래 시각은 대략값"
                    + ("" if FIELD else " · 맨 아래 '대중교통 구간 실제 확인'으로 확인 가능"))
    plan_pending = [a for a in plan if a["request_id"] not in confirmed_ids]
    # 담당자가 이 매칭안을 처음 본 시점의 일정 버전. 그사이 다른 승인이 있으면 오래된 화면으로 보고 막는다(PRD 7장).
    seen_key = f"seen_version_{date}_{d_sel['run_id']}"
    current_version = _store.schedule_version(date)
    seen_version = _ss.setdefault(seen_key, current_version)
    if seen_version != current_version:
        st.warning("이 화면을 연 뒤에 일정이 바뀜(다른 승인·해제). 최신 일정으로 다시 본 뒤 결정")
        if st.button("최신 일정으로 다시 보기"):
            _ss[seen_key] = current_version
            st.rerun()
        return
    if not plan_pending:
        with _Arrive("approve"):
            st.info("승인 기다리는 매칭이 없음")
        with _Arrive("release"):
            _release_box()
        return

    # 줄마다 결정(수락·보류·거부)과 거부 사유. 처음은 '입력 필요'이고, 한꺼번에 수락하는 단추는 두지 않는다
    # (2026-12-09 팀 의견: 위험하고 필요 없음).
    dkey = f"dm_dec|{date}|{d_sel['run_id']}|{current_version}"
    dec: dict[str, dict] = _ss.setdefault(dkey, {})
    vkey = dkey + "|v"
    _ss.setdefault(vkey, 0)

    _arr = _Arrive("approve", f" {len(plan_pending)}건").__enter__()
    # 할 순서(단계 배지): 결정 고르기 → 거부면 사유 → 승인 적용
    st.markdown("<style>.dm-ap-steps {display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:2px 0 10px;}"
                ".dm-ap-steps .b {display:inline-flex;align-items:center;height:28px;padding:2px 12px 0;box-sizing:border-box;"
                "border:1.5px solid #1f2a44;border-radius:999px;color:#1f2a44;background:#fff;font-weight:700;font-size:0.8rem;"
                "white-space:nowrap;line-height:1;}"
                ".dm-ap-steps .ln {width:32px;border-top:1.5px solid #d3d7df;position:relative;}"
                ".dm-ap-steps .ln::after {content:'';position:absolute;right:0;top:-3.75px;width:6px;height:6px;"
                "border-radius:50%;background:#9aa1ad;}"
                ".dm-ap-left {color:#a32d2d;font-size:0.88rem;font-weight:600;}</style>"
                "<div class='dm-ap-steps'><span class='b'>① 결정 고르기 (수락·보류·거부)</span><span class='ln'></span>"
                "<span class='b'>② 거부면 사유 적기</span><span class='ln'></span><span class='b'>③ 승인 적용</span></div>",
                unsafe_allow_html=True)
    t1, t0, t3 = st.columns([3.6, 1.2, 1.1], vertical_alignment="center")
    hd_slot = t1.empty()                                    # 건수·결정한 수는 표를 읽은 뒤 채운다
    # 로그인하지 않았으면 누가 승인하는지 적는다(감사 기록에 남는다). 로그인했으면 칸 없이 그 이름을 쓴다.
    _ss.setdefault("approver", "담당자")
    actor_input("승인자", where=t0, label_visibility="collapsed", placeholder="승인자 이름", key="approver")
    go = t3.button("승인 적용", key="dm_ap_apply", type="primary", width="stretch")
    prog_slot = st.empty()                                  # 진행 막대는 제목 줄 아래 전체 너비

    rows = []
    for a in plan_pending:
        rid = a["request_id"]
        r = req_by_id.get(rid, {})
        when, _ = _when(rid, a)
        d0 = dec.get(rid, {})
        rows.append({"요청": rid, "어르신 · 서비스": f"{elder_label(r.get('beneficiary_id'), _enames)} · "
                                                f"{SERVICE_KO.get(r.get('service_type'), '')}",
                     "돌보미": worker_label(a["worker_id"], _wnames), "시간": when,
                     "표시": "직접 매칭" if a.get("manual") else ("돌보미 바꿈" if a.get("modified") else ""),
                     "결정": d0.get("결정", DECISIONS[0]), "거부 사유": d0.get("거부 사유", ""),
                     "_r": r, "_w": a["worker_id"]})
    # 표: 결정은 수락·보류·거부 세 단추(누르기만 하면 됨), 거부를 누른 줄 아래에만 긴 사유 칸이 열린다.
    # 처음은 아무것도 안 고른 '입력 필요'(2026-12-09 팀 의견 + 사용자 선택 나안)
    CHOICES = DECISIONS[1:]                                   # 수락·보류·거부
    QUICK = ["어르신 입원", "본인 거절", "시간 안 맞음", "돌보미 사정"]

    def _dk(rid_: str) -> str:
        return f"dm_ap_dec|{dkey}|{_ss[vkey]}|{rid_}"

    def _wk(rid_: str) -> str:
        return f"dm_ap_why|{dkey}|{_ss[vkey]}|{rid_}"

    def _sk(rid_: str) -> str:                                # 저장한 거부 사유(이 화면에 적어 둠)
        return f"dm_ap_saved|{dkey}|{_ss[vkey]}|{rid_}"

    def _ek(rid_: str) -> str:                                # 저장한 사유를 고치는 중
        return f"dm_ap_editing|{dkey}|{_ss[vkey]}|{rid_}"

    def _save(rid_: str) -> None:
        text = (_ss.get(_wk(rid_)) or "").strip()
        if text:
            _ss[_sk(rid_)] = text
            _ss[_ek(rid_)] = False

    def _edit(rid_: str) -> None:
        _ss[_ek(rid_)] = True
        _ss[_wk(rid_)] = _ss.get(_sk(rid_), "")

    def _quick(rid_: str, text: str) -> None:
        cur = (_ss.get(_wk(rid_)) or "").strip()
        _ss[_wk(rid_)] = text if not cur else (cur if cur.startswith(text) else f"{text} · {cur}")

    cur_dec = {}
    for r_ in rows:
        v_ = _ss.get(_dk(r_["요청"]), r_["결정"] if r_["결정"] in CHOICES else None)
        cur_dec[r_["요청"]] = v_ if v_ in CHOICES else None
    n_done = sum(1 for v_ in cur_dec.values() if v_)
    hd_slot.markdown(f"<div class='dm-h'>승인 기다림 {len(rows)}건 <span style='font-weight:400;color:#5b6475;"
                     f"font-size:0.85rem'>· {n_done}건 결정함</span></div>", unsafe_allow_html=True)
    prog_slot.markdown(f"<div class='dm-ap-prog'><i style='width:{int(100 * n_done / max(1, len(rows)))}%'></i></div>",
                       unsafe_allow_html=True)
    _W = [0.7, 2.3, 1.4, 1.0, 0.6, 2.5]
    _css = ["<style>div.st-key-dm_ap_tbl {border:1px solid #dde2ea;border-radius:10px;background:#fff;"
            "padding:0 0 4px;gap:0;overflow:hidden;}",
            "div.st-key-dm_ap_tbl [data-testid='stHorizontalBlock'] {padding:8px 16px;gap:12px;"
            "border-bottom:1px solid #eef1f6;align-items:center;}",
            "div.st-key-dm_ap_hd {background:#eef1f6;}",
            "div.st-key-dm_ap_hd [data-testid='stHorizontalBlock'] {padding:10px 16px;align-items:center;}",
            "div.st-key-dm_ap_tbl [data-testid='stMarkdownContainer'] {margin-bottom:0;}",
            ".dm-tip {position:relative;display:inline-block;cursor:help;color:#3d5a80;margin-right:3px;}",
            ".dm-tip .bx {display:none;position:absolute;z-index:1000;left:0;top:130%;width:280px;background:#1f2937;"
            "color:#fff;font-size:0.8rem;font-weight:400;line-height:1.5;padding:9px 11px;border-radius:8px;white-space:normal;}",
            ".dm-tip:hover .bx {display:block;}",
            "div.st-key-dm_ap_tbl [data-testid='stHorizontalBlock'], div.st-key-dm_ap_hd {overflow:visible;}",
            "[class*='st-key-dmn_'] {gap:4px;flex-wrap:nowrap;}",
            "[class*='st-key-dmn_'] > div {flex-shrink:0;width:auto !important;}",
            "[class*='st-key-dmn_'] .dm-ap-td {white-space:nowrap;}",
            "[class*='st-key-dmn_'] [data-testid='stMarkdownContainer'] {margin-bottom:0 !important;}",
            "[class*='st-key-dmn_'] [data-testid='stMarkdownContainer'] p {margin:0;line-height:26px;}",
            "[class*='st-key-dmn_'] button {min-width:max-content;}",
            "[class*='st-key-dmn_'] button p {overflow:visible !important;text-overflow:clip !important;}",
            "[class*='st-key-dmn_'] button {min-height:0 !important;padding:1px 8px !important;background:#f5f8fc;"
            "border-color:#d5deea;white-space:nowrap;}",
            "[class*='st-key-dmn_'] button p {font-size:0.88rem !important;color:#1f2a44;}",
            "[class*='st-key-dmn_'] button [data-testid='stIconMaterial'] {display:none;}",
            ".dm-ap-prog {height:6px;background:#eef1f6;border-radius:3px;overflow:hidden;margin:6px 0 2px;}",
            ".dm-ap-prog i {display:block;height:100%;background:#2a78d6;}",
            ".dm-ap-th {font-size:0.85rem;color:#5b6475;font-weight:600;white-space:nowrap;}",
            ".dm-ap-th.e {color:#1b2a55;font-weight:800;}",
            ".dm-ap-td {font-size:0.9rem;color:#5b6475;}",
            ".dm-ap-td b {color:#1f2a44;font-weight:600;}",
            ".dm-ap-need {color:#a32d2d;font-weight:700;font-size:0.8rem;white-space:nowrap;}",
            "div.st-key-dm_ap_tbl button[data-variant='segmented_control'] {background:#fff;min-height:32px;width:58px;"
            "padding:0;justify-content:center;}",
            "div.st-key-dm_ap_tbl button[data-variant='segmented_control'] p {color:#5b6475;font-size:0.88rem;}",
            "[class*='st-key-dmr_'] {background:#fffafa;border-bottom:1px solid #eef1f6;padding:10px 16px 12px;gap:8px;}",
            "[class*='st-key-dms_'] {background:#fffafa;border-bottom:1px solid #eef1f6;padding:8px 16px;}",
            ".dm-ap-sv {display:flex;align-items:flex-start;gap:10px;font-size:0.88rem;line-height:1.5;}",
            ".dm-ap-sv .tag {background:#fcebeb;color:#a32d2d;border-radius:5px;padding:1px 7px;font-weight:700;"
            "font-size:0.78rem;white-space:nowrap;}",
            ".dm-ap-sv .tx {color:#3d4350;flex:1;}",
            ".dm-ap-sv .ok {color:#0f6e46;font-weight:700;font-size:0.8rem;white-space:nowrap;}",
            "[class*='st-key-dms_'] [data-testid='stElementContainer']:has(.dm-ap-sv) {flex:1;}",
            "[class*='st-key-dms_'] button, [class*='st-key-dmf_'] button {min-height:0 !important;padding:3px 12px !important;}",
            "[class*='st-key-dms_'] button p {font-size:0.82rem !important;}",
            "[class*='st-key-dmf_'] button {background:#a32d2d !important;border-color:#a32d2d !important;}",
            "[class*='st-key-dmf_'] button p {color:#fff !important;font-size:0.82rem !important;font-weight:700;}",
            ".dm-ap-rt {font-weight:700;color:#a32d2d;font-size:0.85rem;}",
            "[class*='st-key-dmq_'] button {min-height:0 !important;padding:2px 9px !important;background:#fff;}",
            "[class*='st-key-dmq_'] button p {font-size:0.8rem !important;color:#444c5a;}",
            "[class*='st-key-dmq_'] .dm-ap-ql {font-size:0.8rem;color:#8a919e;}",
            "[class*='st-key-dmr_'] textarea {background:#fff !important;min-height:58px !important;height:auto !important;"
            "field-sizing:content;}",
            "[class*='st-key-dmr_'] [data-testid='stTextAreaRootElement'] {min-height:0 !important;}",
            "[class*='st-key-dmr_'] [data-baseweb='textarea'] {border:1.5px solid #a32d2d !important;border-radius:8px;"
            "background:#fff !important;}"]
    _ACT = "button[aria-checked='true']"
    for rid_, v_ in cur_dec.items():
        g = f"div.st-key-dmc_{rid_}"
        if v_ is None:                                        # 아직 안 고름: 단추 묶음에 빨간 테두리
            _css.append(f"{g} button[data-variant='segmented_control'] {{border-color:#e3b3b3 !important;}}")
        else:
            bg, fg = {"수락": ("#e3f4ec", "#0f6e46"), "보류": ("#eceff3", "#1f2a44"), "거부": ("#fcebeb", "#a32d2d")}[v_]
            _css.append(f"{g} {_ACT} {{background:{bg} !important;border-color:{fg} !important;}}"
                        f"{g} {_ACT} p {{color:{fg} !important;font-weight:800;}}")
    st.markdown("".join(_css) + "</style>", unsafe_allow_html=True)
    _help = {"어르신 · 서비스": "확인할 내용이 있으면 돌봄 전에 어르신(보호자)께 미리 전화함 · 시간 바뀜, 준비물, 병원 예약, 집 출입 등",
             "돌보미": "돌보미에게 미리 전화해 일정·이동·주의할 점을 알리고, 갈 수 있는지 확인함"}
    from app._contact import contact_popover
    _src = {q["request_id"]: q for q in _store.requests() if q.get("request_id")}
    with st.container(key="dm_ap_tbl"):
        with st.container(key="dm_ap_hd"):
            hc = st.columns(_W, vertical_alignment="center")
            for col, t in zip(hc, ["요청", "☏ 어르신 · 서비스", "☏ 돌보미", "시간", "표시", "결정"]):
                e = " e" if t == "결정" else ""
                tip = _help.get(t.replace("☏ ", ""))
                lab = (f"<span class='dm-tip'>☏<span class='bx'>{html.escape(tip)}</span></span>{t[2:]}"
                       if tip else t)
                col.markdown(f"<div class='dm-ap-th{e}'>{lab}</div>", unsafe_allow_html=True)
        for r_ in rows:
            rid = r_["요청"]
            c = st.columns(_W, vertical_alignment="center")
            for col, v in zip([c[0], c[3], c[4]], [f"<b>{html.escape(rid)}</b>", html.escape(r_["시간"]),
                                                   html.escape(r_["표시"])]):
                col.markdown(f"<div class='dm-ap-td'>{v}</div>", unsafe_allow_html=True)
            # 이름 앞 ☏: 누르면 번호(본인·보호자·병원·기관 / 돌보미)와 복사 단추
            _r0 = r_["_r"]
            with c[1]:
                with st.container(key=f"dmn_e_{rid}", horizontal=True, vertical_alignment="center"):
                    if _r0.get("beneficiary_id"):
                        _q = _src.get(rid) or {}
                        _pt = ((_q.get("payload") or {}).get("partner") or "연계 복지관")                             if _q.get("source") == "partner" else None
                        contact_popover(elder_label(_r0["beneficiary_id"], _enames).split("(")[0], "elder", _r0["beneficiary_id"],
                                        elder_label(_r0["beneficiary_id"], _enames), key=f"dm_rct_e_{rid}",
                                        request=_r0, partner=_pt)
                    st.markdown(f"<span class='dm-ap-td'>· {html.escape(SERVICE_KO.get(_r0.get('service_type'), ''))}"
                                f"</span>", unsafe_allow_html=True)
            with c[2]:
                with st.container(key=f"dmn_w_{rid}", horizontal=True, vertical_alignment="center"):
                    contact_popover(r_["돌보미"].split("(")[0], "worker", r_["_w"], r_["돌보미"], key=f"dm_rct_w_{rid}_{r_['_w']}")
            with c[5]:
                with st.container(key=f"dmc_{rid}", horizontal=True, vertical_alignment="center", gap="small",
                                  horizontal_alignment="left"):
                    if _dk(rid) not in _ss and cur_dec[rid]:
                        _ss[_dk(rid)] = cur_dec[rid]
                    d_ = st.segmented_control("결정", CHOICES, key=_dk(rid), label_visibility="collapsed")
                    if not d_:
                        st.markdown("<span class='dm-ap-need'>입력 필요</span>", unsafe_allow_html=True)
            if _sk(rid) not in _ss and r_["거부 사유"]:        # 전에 저장해 둔 사유
                _ss[_sk(rid)] = r_["거부 사유"]
            if _wk(rid) not in _ss:
                _ss[_wk(rid)] = _ss.get(_sk(rid), "")
            saved = None if _ss.get(_ek(rid)) else _ss.get(_sk(rid))
            if d_ == "거부" and saved:                         # 저장한 사유: 한 줄로 접고 '고치기'
                with st.container(key=f"dms_{rid}", horizontal=True, vertical_alignment="center", gap="small"):
                    st.markdown(f"<div class='dm-ap-sv'><span class='tag'>거부 사유</span>"
                                f"<span class='tx'>{html.escape(saved)}</span><span class='ok'>저장됨</span></div>",
                                unsafe_allow_html=True)
                    st.button("고치기", key=f"dm_ap_edit|{rid}", on_click=_edit, args=(rid,))
            elif d_ == "거부":                                 # 거부한 줄 아래: 자주 쓰는 사유 + 긴 사유 칸 + 저장
                with st.container(key=f"dmr_{rid}"):
                    st.markdown(f"<div class='dm-ap-rt'>{html.escape(rid)} 거부 사유</div>", unsafe_allow_html=True)
                    with st.container(key=f"dmq_{rid}", horizontal=True, vertical_alignment="center", gap="small"):
                        st.markdown("<span class='dm-ap-ql'>자주 쓰는 사유</span>", unsafe_allow_html=True)
                        for qi, q in enumerate(QUICK):
                            st.button(q, key=f"dm_ap_q|{rid}|{qi}", on_click=_quick, args=(rid, q))
                    st.text_area("거부 사유", key=_wk(rid), label_visibility="collapsed", height="content",
                                 placeholder="기록을 꼭 남겨주세요.", on_change=_save, args=(rid,))
                    with st.container(key=f"dmf_{rid}", horizontal=True, vertical_alignment="center"):
                        st.markdown("<span class='dm-ap-ql'>아직 저장 안 됨</span>", unsafe_allow_html=True)
                        st.space("stretch")
                        st.button("사유 저장", key=f"dm_ap_save|{rid}", on_click=_save, args=(rid,))
            dec[rid] = {"결정": d_ or DECISIONS[0], "거부 사유": (saved or "") if d_ == "거부" else ""}
    _left = [r_["요청"] for r_ in rows if dec[r_["요청"]]["결정"] == DECISIONS[0]]
    if _left and len(_left) < len(rows):
        st.markdown(f"<div class='dm-ap-left'>아직 결정 안 한 {len(_left)}건({', '.join(_left[:5])}"
                    f"{' 외' if len(_left) > 5 else ''})은 승인 적용해도 그대로 기다림에 남음</div>", unsafe_allow_html=True)
    st.caption("돌보미를 바꾸면 승인할 때 규칙을 다시 검사함 · 수락한 건만 확정됨")
    _arr.__exit__(None, None, None)

    if go:
        acc = [r_["요청"] for r_ in rows if dec[r_["요청"]]["결정"] == "수락"]
        rej = {r_["요청"]: dec[r_["요청"]]["거부 사유"] for r_ in rows
               if dec[r_["요청"]]["결정"] == "거부"}
        no_why = [rid for rid, why in rej.items() if not why]
        if no_why:
            st.error("거부 사유를 적고 '사유 저장'을 눌러 주세요: " + ", ".join(no_why))
        elif not acc and not rej:
            st.warning("수락하거나 거부한 건이 없음. '결정' 칸에서 수락·보류·거부를 골라 주세요")
        else:
            for rid in [x for x in rej if x in manual]:      # 직접 매칭은 아직 저장 전이라 지우기만 한다
                manual.pop(rid, None)
                rej.pop(rid)
            if acc or rej:
                _approve(acc, approve_inst, plan, seen_version, approve_basis, reject=rej)
            else:
                st.rerun()

    # 한 건 자세히 보고 돌보미 바꾸기
    lab = {i: f"{r_['요청']} · {r_['어르신 · 서비스']} · {r_['돌보미']}" for i, r_ in enumerate(rows)}
    with st.container(border=True, key="dm_card"):
        fi = st.selectbox("자세히 볼 매칭", list(lab), format_func=lab.get, key=f"dm_ap_focus_{date}")
        a = plan_pending[min(fi or 0, len(plan_pending) - 1)]
        rid = a["request_id"]
        r = req_by_id.get(rid, {})
        # 연락처(어르신·보호자, 돌보미): 누르면 번호와 복사 단추(2026-12-09 사용자 요청)
        from app._contact import contact_popover
        with st.container(key="dm_ap_contact", horizontal=True, vertical_alignment="center"):
            st.markdown(f"<span style='font-size:0.9rem;color:#5b6475'>{html.escape(rid)} 연락처</span>",
                        unsafe_allow_html=True)
            if r.get("beneficiary_id"):
                _en = elder_label(r["beneficiary_id"], _enames).split("(")[0]
                _q = next((q for q in _store.requests() if q.get("request_id") == rid), {}) or {}
                _pt = ((_q.get("payload") or {}).get("partner") or "연계 복지관") if _q.get("source") == "partner" else None
                contact_popover(f"{_en} 어르신", "elder", r["beneficiary_id"],
                                elder_label(r["beneficiary_id"], _enames), key=f"dm_ct_e_{rid}", request=r, partner=_pt)
            contact_popover(f"{worker_label(a['worker_id'], _wnames).split('(')[0]} 돌보미", "worker", a["worker_id"],
                            worker_label(a["worker_id"], _wnames), key=f"dm_ct_w_{rid}_{a['worker_id']}")
        from app._request_card import CSS as CARD_CSS, card_html, request_fields
        badge = _state_of(a)
        end = next((t["end_min"] for t in d_sel["timelines"] if t.get("request_id") == rid), None) \
            if not a.get("modified") else None
        prev_run = _store.previous_run(date, algo, d_sel["run_id"])
        before = {x["request_id"]: x for x in (prev_run["assignments"] if prev_run else [])}.get(rid)
        vs = ("처음 매칭" if prev_run is None else "새로 매칭" if before is None
              else f"돌보미 바뀜({worker_label(before['worker_id'], _wnames)})" if before["worker_id"] != a["worker_id"]
              else f"시각 바뀜({_hhmm(before['arrive_min'])})" if int(before["arrive_min"]) != int(a["arrive_min"])
              else "지난 매칭과 같음")
        info = [("돌보미", worker_label(a["worker_id"], _wnames)), ("도착", _hhmm(a["arrive_min"]))]
        if end is not None:
            info.append(("끝나는 때", _hhmm(end)))
        if r:
            info.append(("근거", _basis(r, a)))
        info.append(("지난 매칭과 비교", vs))
        left, right = st.columns([1, 1.3], gap="medium")
        left.markdown(CARD_CSS + f"<div class='rc-hd'><span class='nm'>매칭 카드 · {SERVICE_KO.get(r.get('service_type'), '')}</span>"
                      f"<span class='rl-bd' style='background:#e6f1fb;color:#0c447c;border-radius:6px;padding:0 7px;"
                      f"font-size:0.75rem'>{badge}</span><span class='id'>{html.escape(rid)}</span></div>"
                      "<table class='dm-mt'>" + "".join(f"<tr><td class='lb'>{html.escape(k)}</td>"
                                                       f"<td class='v'>{html.escape(v)}</td></tr>" for k, v in info)
                      + "</table>", unsafe_allow_html=True)
        cands = _cands(rid, prefer=int(a["arrive_min"]))
        cl = {i: f"{worker_label(c['worker_id'], _wnames)} · {_hhmm(c['arrive_min'])} 도착" for i, c in enumerate(cands)}
        cur = next((i for i, c in enumerate(cands) if c["worker_id"] == a["worker_id"]), None)
        if cl:
            ci = left.selectbox("바꿀 돌보미", list(cl), format_func=cl.get, index=cur if cur is not None else 0,
                                key=f"dm_chg_{rid}_{a['worker_id']}",
                                help="규칙을 지키는 돌보미만 보임. 승인할 때 다시 검사함")
            pick = cands[ci]
            if pick["worker_id"] != a["worker_id"] or int(pick["arrive_min"]) != int(a["arrive_min"]):
                if a.get("manual"):
                    manual[rid] = {"worker_id": pick["worker_id"], "arrive_min": int(pick["arrive_min"])}
                else:
                    changes[rid] = {"worker_id": pick["worker_id"], "arrive_min": int(pick["arrive_min"])}
                st.rerun()
        else:
            left.caption("바꿀 수 있는 다른 돌보미 없음")
        vals, evd = request_fields(_store, DATA, rid)
        if not vals.get("service_type") and r:
            vals["service_type"] = r.get("service_type")
        right.markdown(CARD_CSS + card_html(vals, {}, elder=elder_label(r.get("beneficiary_id"), _enames)),
                       unsafe_allow_html=True)

    if transit_share > 0 and not FIELD:
        _transit_check()
    with _Arrive("release"):
        _release_box()


# 대중교통 인력 이동 실제 확인(docs/travel_modes_plan.md 3-2의 3번). 매칭안이 지나는 연결 구간만 ODsay 로 조회한다.
def _transit_check() -> None:
    with st.expander("대중교통 구간 실제 확인"):
        _ck = f"wchk|{date}|{algo}|{transit_share}|{d_sel['run_id']}"
        if st.button("연결 구간 실제 조회", key=f"chk_btn_{date}", type="primary"):
            import os

            from dotenv import load_dotenv

            from adapters import worker_transit as _wt
            load_dotenv(ROOT / ".env")
            try:
                from f0.apiclient import PlatformClient
                _q, _lr, _wk = _wt.live_tools(ROOT / "data" / "raw", DATA / "nodes.csv",
                                              os.environ.get("OSRM_FOOT_URL") or None, PlatformClient())
                with st.spinner("연결 구간을 조회하고 다시 확인하는 중…"):
                    _ss[_ck] = _wt.confirm_plan(inst_d, d_sel["assignments"], query=_q, load_raw=_lr, walk_km=_wk,
                                                walk_kmh=float(_wmodel.get("walk_kmh", 4.0)))
                    _ss[_ck]["foot_down"] = _wk.state.get("up") is False
            except Exception as e:      # 조회 실패를 '확인됨'으로 바꾸지 않는다
                st.error(f"실제 확인을 하지 못함: {type(e).__name__}")
            else:
                st.rerun()              # 위쪽 '승인할 시각' 고르기가 바로 보이게 다시 그린다
        _res = _ss.get(_ck)
        if not _res:
            return
        first = {a["request_id"]: a for a in _res["first_plan"]}
        last = {a["request_id"]: a for a in _res["plan"]}
        r_last = _res["rounds"][-1]
        if _res["confirmed"]:
            st.success(f"모든 연결 구간({r_last['n_legs']}개)을 실제 값으로 확인했고 규칙을 지킴. "
                       f"시각이 바뀐 요청 {len(_res['retimed'])}건, 빠진 요청 {len(_res['dropped'])}건")
        elif r_last["n_unchecked"]:
            st.warning(f"연결 구간 {r_last['n_unchecked']}개를 조회하지 못함(인증키·호출 한도·경로 없음). 담당자 확인 필요")
        else:
            st.warning("정해진 횟수 안에 모든 구간이 확인된 안을 만들지 못함. 담당자 확인 필요")
        ch = []
        for rid in _res["retimed"]:
            if rid in first and rid in last:
                ch.append({"요청": rid, "돌보미": worker_label(last[rid]["worker_id"], _wnames),
                           "원래 도착": _hhmm(first[rid]["arrive_min"]),
                           "실제 값 기준 도착": _hhmm(last[rid]["arrive_min"]), "바뀜": "시각 늦춤"})
        for rid in _res["dropped"]:
            if rid in first:
                ch.append({"요청": rid, "돌보미": worker_label(first[rid]["worker_id"], _wnames),
                           "원래 도착": _hhmm(first[rid]["arrive_min"]), "실제 값 기준 도착": "—",
                           "바뀜": "시간창에 못 들어가 빠짐"})
        if ch:
            st.dataframe(pd.DataFrame(ch), width="stretch", hide_index=True)
        st.dataframe(pd.DataFrame([{"회차": r["round"], "연결 구간": r["n_legs"], "새로 조회": r["called"],
                                    "확인": r["n_checked"], "확인 실패": r["n_unchecked"],
                                    "실제−대략값 평균(분)": r["mean_diff_min"], "최대(분)": r["max_diff_min"],
                                    "실제 값으로 규칙": "지킴" if r["ok"] else "어긋남",
                                    "늦어지는 요청": ", ".join(r["late_requests"])} for r in _res["rounds"]]),
                     width="stretch", hide_index=True)
        if _res.get("foot_down"):
            st.caption("도보 경로 서버가 꺼져 있어 도보 시간은 비교하지 못함")


# ── 돌보미별 하루 일정(직접매칭 탭) ─────────────────────────────────────────
# 하루 일정 막대 색은 dataviz 기본 팔레트(범주형 1~4번), 밝은·어두운 화면 모두 검사했다.
def _is_dark() -> bool:
    try:
        return (st.context.theme.type or "light") == "dark"
    except Exception:
        return False


DARK = _is_dark()
KINDS = ["가사지원", "병원동행", "이동", "휴게", "빈 시간"]
PALETTE = ({"가사지원": "#3987e5", "병원동행": "#d95926", "이동": "#199e70", "휴게": "#c98500", "빈 시간": "#2c2c2a"}
           if DARK else
           {"가사지원": "#2a78d6", "병원동행": "#eb6834", "이동": "#1baf7a", "휴게": "#eda100", "빈 시간": "#e8e7e3"})
MUTED = "#9a998f" if DARK else "#6b6a64"
SKILL_KO = {"hospital_escort": "병원동행", "household_support": "가사"}


def _segments(worker_id: str, w: dict, timelines: list[dict]) -> list[tuple[int, int, str, str]]:
    """돌보미 한 명의 하루를 (시작분, 끝분, 종류, 요청) 구간으로 나눈다. 우선순위: 서비스 > 이동 > 휴게 > 빈 시간."""
    shift_s, shift_e = int(w["shift_start_min"]), int(w["shift_end_min"])
    from planner.breaks import slot as break_slot
    mine = [t for t in timelines if t.get("worker_id") == worker_id]
    brk_s = break_slot([(int(t["arrive_min"]) - int(t["travel_min"]), int(t["end_min"])) for t in mine], w)
    brk_s = int(w["break_start_min"]) if brk_s is None else brk_s
    brk_e = brk_s + int(w["break_minutes"])
    span = max(1, shift_e - shift_s)
    rank = {"빈 시간": 0, "휴게": 1, "이동": 2, "가사지원": 3, "병원동행": 4}
    paint = [0] * span
    note = [""] * span

    def fill(s_: int, e_: int, kind: str, text: str = "") -> None:
        a = max(shift_s, min(s_, shift_e)) - shift_s
        b = max(shift_s, min(e_, shift_e)) - shift_s
        for i in range(a, b):
            if paint[i] < rank[kind]:
                paint[i] = rank[kind]
                note[i] = text

    fill(brk_s, brk_e, "휴게")
    for t in mine:
        arrive, end = int(t["arrive_min"]), int(t["end_min"])
        kind = "병원동행" if t.get("service_type") == "hospital_escort" else "가사지원"
        rid = str(t.get("request_id", ""))
        fill(arrive - int(t["travel_min"]), arrive, "이동", rid)
        fill(arrive, end, kind, rid)
    name = {v: k for k, v in rank.items()}
    out, i = [], 0
    while i < span:
        j = i
        while j < span and paint[j] == paint[i] and note[j] == note[i]:
            j += 1
        out.append((shift_s + i, shift_s + j, name[paint[i]], note[i]))
        i = j
    return out


def _timeline_html(worker_id: str, w: dict, timelines: list[dict]) -> str:
    shift_s, shift_e = int(w["shift_start_min"]), int(w["shift_end_min"])
    span = max(1, shift_e - shift_s)
    bars = ""
    for a, b, kind, text in _segments(worker_id, w, timelines):
        tip = f"{kind} {_hhmm(a)}~{_hhmm(b)}" + (f" · 요청 {text}" if text else "")
        bars += (f'<div style="display:inline-block;width:{(b - a) / span * 100:.3f}%;height:26px;'
                 f'background:{PALETTE[kind]};vertical-align:top;" title="{tip}"></div>')
    skills = "·".join(SKILL_KO.get(x, x) for x in w.get("skills", []))
    mode = " · 대중교통 이동" if w.get("travel_mode") == "transit" else ""
    return (f'<div style="font-size:0.85rem;margin:2px 0 3px;"><b>{html.escape(worker_label(worker_id, _wnames))}</b> '
            f'<span style="color:{MUTED};">{skills} · 근무 {_hhmm(shift_s)}~{_hhmm(shift_e)}{mode}</span></div>'
            f'<div style="height:26px;border-radius:4px;overflow:hidden;white-space:nowrap;">{bars}</div>'
            f'<div style="margin-bottom:10px;"></div>')


def _hour_ticks(shift_s: int, shift_e: int) -> str:
    span = max(1, shift_e - shift_s)
    marks = ""
    hours = list(range((shift_s + 59) // 60, shift_e // 60 + 1))
    for h in hours:
        left = (h * 60 - shift_s) / span * 100
        shift = "0" if h == hours[0] else ("-100%" if h == hours[-1] else "-50%")
        marks += f'<span style="position:absolute;left:{left:.2f}%;transform:translateX({shift});">{h}시</span>'
    return (f'<div style="position:relative;height:16px;font-size:0.72rem;color:{MUTED};'
            f'margin:0 0 2px;">{marks}</div>')


def _timeline_block() -> None:
    st.markdown("<div class='dm-h' style='margin-top:14px'>돌보미별 하루 일정 "
                "<span style='font-weight:400;color:#5b6475;font-size:0.85rem'>· 빈 칸 = 더 맡을 수 있는 시간</span></div>",
                unsafe_allow_html=True)
    d = d_sel
    assigned_wids = {x["worker_id"] for x in d["assignments"]}
    workers_map = {w["worker_id"]: w for w in d["inst"].workers}
    busy = [wid for wid in workers_map if wid in assigned_wids]
    show_all = st.toggle(f"모든 돌보미 보기 ({len(busy)}명)", value=False, key=f"all_{algo}")
    show_wids = busy if show_all else busy[:8]
    legend = "　".join(
        f'<span style="display:inline-block;width:14px;height:14px;background:{PALETTE[k]};'
        f'border-radius:3px;vertical-align:middle;"></span> {k}' for k in KINDS)
    st.markdown(f'<div style="font-size:0.85rem;margin-bottom:8px;">{legend}</div>', unsafe_allow_html=True)
    if show_wids:
        w0 = workers_map[show_wids[0]]
        st.markdown(_hour_ticks(int(w0["shift_start_min"]), int(w0["shift_end_min"]))
                    + "".join(_timeline_html(wid, workers_map[wid], d["timelines"]) for wid in show_wids),
                    unsafe_allow_html=True)
    with st.expander("일정을 표로 보기"):
        rows_t = [{"돌보미": worker_label(wid, _wnames), "시작": _hhmm(sa), "끝": _hhmm(sb), "하는 일": kind, "요청": text}
                  for wid in show_wids
                  for sa, sb, kind, text in _segments(wid, workers_map[wid], d["timelines"]) if kind != "빈 시간"]
        st.dataframe(pd.DataFrame(rows_t), width="stretch", hide_index=True)


# ── 탭 4: 매칭 불가 처리 ──────────────────────────────────────────────────
CERTAINTY_KO = {"verified": "확인됨", "diagnostic": "추정"}


def _unassigned_rows() -> list[dict]:
    """매칭 불가 표. 엔진 사유에 더해, 빈 일정의 자격 돌보미면 가능했는지 다시 시험한 쉬운 설명을 붙인다."""
    import importlib

    import simulator.experiment as ex
    # 배포 서버는 프로세스를 다시 시작하지 않고 화면 파일만 다시 읽는다. 예전 모듈이 남아 있으면 한 번 다시 읽는다.
    if not hasattr(ex, "idle_check"):
        ex = importlib.reload(ex)
    rq = {r_["request_id"]: r_ for r_ in inst_d["requests"]}
    idle_ko = {"CAPACITY": "다른 일정과 겹침 (돌보미가 더 있으면 가능)", "BREAK": "점심 휴게 시간과 겹침",
               "WINDOW": "희망 시간이 근무시간과 안 맞음", "NO_SKILL": "자격 맞는 돌보미 없음", "ROUTE": "이동경로 확인 불가"}
    try:
        from planner.travel_modes import worker_travels
        tmap = ex._travel_map(inst_d["travel"])
        wt = worker_travels(inst_d, tmap)
    except Exception:
        tmap, wt = None, None

    def explain(r_: dict | None) -> str:
        # 진단은 보조 정보다. 실패하면 지어내지 않고 '진단 불가'로 둔다.
        if not r_ or tmap is None:
            return "진단 불가"
        try:
            return idle_ko.get(ex.idle_check(r_, inst_d["workers"], tmap, wt), "진단 불가")
        except Exception:
            return "진단 불가"

    def _order(u):
        r_ = rq.get(u["request_id"]) or {}
        hi = int(r_.get("priority", 1)) >= 2
        op = _open_dec(u["request_id"])
        # 긴급·미결정 → 일반·미결정 → 결정함, 같은 묶음은 늦어도 시작할 시각 순
        return (0 if hi and op else 1 if op else 2, int(r_.get("latest_start_min", 0)), u["request_id"])

    rows = []
    for u in sorted(unassigned, key=_order):
        r_ = rq.get(u["request_id"])
        dec = decided.get(u["request_id"])
        hi = bool(r_) and int(r_.get("priority", 1)) >= 2
        rows.append({
            "분류": _cat(u),
            "요청": u["request_id"],
            "어르신": elder_label(r_["beneficiary_id"], _enames) if r_ else "",
            "서비스": SERVICE_KO.get(r_["service_type"], "") if r_ else "",
            "희망 시작": f"{_hhmm(r_['earliest_start_min'])}~{_hhmm(r_['latest_start_min'])}" if r_ else "",
            "긴급": ("긴급 · 먼저 처리" if _open_dec(u["request_id"]) else "긴급") if hi else "",
            "왜 못 맡았나": u.get("detail") or explain(r_),
            "확실한 정도": CERTAINTY_KO.get(u.get("certainty"), "확인 불가"),
            "처리": dec["decision"] if dec else "처리 전",
            "메모": dec["memo"] if dec else "",
            "마지막 기록": f"{dec['updated_at'][5:16].replace('-', '/').replace('T', ' ')} · {dec['actor']}" if dec else "",
        })
    return rows


DEC_COLOR = {"보호자에게 연락": ("#e1f5ee", "#085041"), "연계 기관에 연락": ("#eeedfe", "#3c3489"),
             "다른 날로 옮김": ("#faeeda", "#633806"), "대기": ("#f1efe8", "#444441"),
             "처리 전": ("#fcebeb", "#791f1f")}


@st.cache_data(show_spinner=False)
def _base_requests(stamp: str) -> dict[str, dict]:
    """처리 기록에 어르신·돌봄하는 날을 붙이려고 가상 요청 파일을 한 번 읽는다(stamp 는 캐시 키)."""
    p = DATA / "requests.csv"
    if not p.exists():
        return {}
    df = pd.read_csv(p, dtype={"request_id": str, "beneficiary_id": str})
    df = df.rename(columns={"service": "service_type"})          # 가상 요청 파일의 칸 이름은 service
    return {r["request_id"]: r for r in df[["request_id", "beneficiary_id", "service_type"]].to_dict("records")}


def _decision_log_block() -> None:
    """처리 기록: 남긴 모든 처리 결정(감사 기록). 기간·남긴 사람·처리로 골라 본다."""
    from store.db import UNASSIGNED_DECISIONS
    log = _store.decision_log()
    base = _base_requests(_data_stamp())
    extra = {q["request_id"]: q for q in _store.ready_requests()}
    rows = []
    for e in log:
        d_ = e["detail"] or {}
        q = extra.get(e["entity_id"]) or base.get(e["entity_id"]) or {}
        ben = q.get("beneficiary_id") or (q.get("payload") or {}).get("beneficiary_id")
        svc = q.get("service_type") or (q.get("payload") or {}).get("service_type")
        sday = e.get("service_date") or ""
        rows.append({"_day": e["at"][:10], "남긴 때": f"{int(e['at'][5:7])}/{int(e['at'][8:10])} {e['at'][11:16]}",
                     "남긴 사람": e["actor"], "요청": e["entity_id"],
                     "어르신 · 돌봄하는 날": f"{elder_label(ben, _enames) if ben else ''}"
                                         f"{' · ' + SERVICE_KO.get(svc, '') if svc else ''}"
                                         f" · {int(sday[5:7])}/{int(sday[8:10])}" if sday else "",
                     "처리": d_.get("decision") or "결정 지움", "메모": d_.get("memo") or ""})
    st.markdown(f"<div class='dm-h' style='margin-top:18px;padding-top:12px;border-top:1px solid #d8dbe2'>처리 기록 "
                f"<span style='font-weight:400;color:#5b6475;font-size:0.85rem'>· 모든 날짜 {len(rows)}건</span></div>",
                unsafe_allow_html=True)
    if not rows:
        st.markdown("<div style='color:#6b7383;font-size:0.9rem'>아직 남긴 기록 없음</div>", unsafe_allow_html=True)
        return
    days = sorted({r_["_day"] for r_ in rows}, reverse=True)
    people_ = sorted({r_["남긴 사람"] for r_ in rows})
    acts = [x for x in UNASSIGNED_DECISIONS if any(r_["처리"] == x for r_ in rows)] + \
        sorted({r_["처리"] for r_ in rows} - set(UNASSIGNED_DECISIONS))
    f1, f2, f3, f4 = st.columns([1.3, 1.1, 1.3, 1], vertical_alignment="bottom")
    fd = f1.selectbox("기간", ["전체 기간"] + days, key="dm_log_day",
                      format_func=lambda x: x if x == "전체 기간" else f"{int(x[5:7])}/{int(x[8:10])}({WEEK[dt.date.fromisoformat(x).weekday()]})")
    fw = f2.selectbox("남긴 사람", ["모두"] + people_, key="dm_log_who")
    fa = f3.selectbox("처리", ["모두"] + acts, key="dm_log_act")
    show = [r_ for r_ in rows if (fd == "전체 기간" or r_["_day"] == fd) and (fw == "모두" or r_["남긴 사람"] == fw)
            and (fa == "모두" or r_["처리"] == fa)]
    df = pd.DataFrame(show or [{}]).drop(columns=["_day"], errors="ignore")
    f4.download_button("CSV 내려받기", df.to_csv(index=False).encode("utf-8-sig"), key="dm_log_csv",
                       file_name="unmatched-decisions.csv", mime="text/csv", width="stretch", disabled=not show)
    if not show:
        st.markdown("<div style='color:#6b7383;font-size:0.9rem'>고른 조건에 맞는 기록 없음</div>", unsafe_allow_html=True)
        return
    st.dataframe(df.style.map(lambda v: f"background-color:{DEC_COLOR[v][0]};color:{DEC_COLOR[v][1]};font-weight:600"
                              if v in DEC_COLOR else "", subset=["처리"]),
                 width="stretch", hide_index=True, height=min(35 * (len(df) + 1) + 3, 420))


def _tab_unassigned() -> None:
    from store.db import UNASSIGNED_DECISIONS
    if not ok_sel:
        _not_usable_box()
        _decision_log_block()
        return
    if not unassigned:
        st.success("매칭 불가 요청이 없음")
        _decision_log_block()
        return
    urows = _unassigned_rows()
    hi_open = [r_["요청"] for r_ in urows if r_["긴급"] == "긴급 · 먼저 처리"]
    if _focus == "decide" and hi_open:
        st.warning(f"처리 결정이 필요한 긴급 {len(hi_open)}건: {', '.join(hi_open)}")
    n_todo = sum(1 for r_ in urows if r_["처리"] == "처리 전")
    states = {"처리 전": n_todo, "처리함": len(urows) - n_todo}
    if _ss.get("dm_un_state") not in states:
        _ss["dm_un_state"] = "처리 전" if n_todo else "처리함"
    f1, f2 = st.columns([1.4, 2.6], vertical_alignment="center")
    f1.segmented_control("처리", list(states), key="dm_un_state", label_visibility="collapsed",
                         format_func=lambda s_: f"{s_} {states[s_]}")
    n = {c: sum(1 for r_ in urows if r_["분류"] == c) for c in CATS}
    f2.markdown("<div style='text-align:right'>" + _chips([(c, CATS[c][1], CATS[c][2]) for c in CATS if n[c]])
                + _tip(" / ".join(f"{c}: {CAT_TIP[c]}" for c in CATS)) + "</div>", unsafe_allow_html=True)
    state = _ss.get("dm_un_state") or "처리 전"
    show = [r_ for r_ in urows if (r_["처리"] == "처리 전") == (state == "처리 전")]
    if show:
        tdf = pd.DataFrame([{"요청": r_["요청"], "어르신 · 서비스": f"{r_['어르신']} · {r_['서비스']}",
                             "원하는 시간": r_["희망 시작"], "긴급": r_["긴급"], "분류": r_["분류"],
                             "매칭 안 된 이유": r_["왜 못 맡았나"], "처리": r_["처리"],
                             "마지막 기록": r_["마지막 기록"] + (f" · {r_['메모']}" if r_["메모"] else "")} for r_ in show])
        st.dataframe(tdf.style.map(lambda v: f"background-color:{CATS[v][1]};color:{CATS[v][2]};font-weight:600"
                                   if v in CATS else "", subset=["분류"])
                     .map(lambda v: f"background-color:{DEC_COLOR[v][0]};color:{DEC_COLOR[v][1]};font-weight:600"
                          if v in DEC_COLOR else "", subset=["처리"])
                     .map(lambda v: "color:#633806;font-weight:600" if v else "", subset=["긴급"]),
                     width="stretch", hide_index=True, height=min(35 * (len(tdf) + 1) + 3, 420))
    else:
        st.info(f"‘{state}’ 요청이 없음")

    # 처리 방법 고르고 기록 남기기(AI 는 정하지 않는다). 결정은 방식과 상관없이 요청에 붙는다.
    a = algo
    pick_rows = show or urows
    label = {r_["요청"]: f"{r_['요청']} · {r_['어르신']} · {r_['서비스']} {r_['희망 시작']} · {r_['처리']}"
             for r_ in pick_rows}
    with st.container(border=True, key="dm_decide"):
        rid = st.selectbox("처리할 요청", list(label), format_func=label.get, key=f"dec_rid_{a}")
        r0 = next(r_ for r_ in pick_rows if r_["요청"] == rid)
        st.markdown(f"<div class='dm-h'>{html.escape(r0['어르신'])} · {html.escape(r0['서비스'])} · "
                    f"{int(date[5:7])}/{int(date[8:10])} {html.escape(r0['희망 시작'])} — 어떻게 처리할까요"
                    + _tip("정해 두면 오늘의 현황 '놓치고 있는 일'에서 빠짐. 대기는 아직 해결 안 된 것으로 남음. "
                           "기록은 모두 남고 나중에 바꿀 수 있음") + "</div>", unsafe_allow_html=True)
        opts = list(UNASSIGNED_DECISIONS) + (["결정 지우기"] if r0["처리"] != "처리 전" else [])
        choice = st.radio("처리 방법", opts, horizontal=True, key=f"dec_choice_{a}", label_visibility="collapsed")
        c3, c4, c5 = st.columns([3, 1.2, 1], vertical_alignment="bottom")
        memo = c3.text_input("메모", key=f"dec_memo_{a}", placeholder="통화 내용 등", label_visibility="collapsed")
        actor = actor_input("처리자", where=c4, key=f"dec_actor_{a}", label_visibility="collapsed",
                            placeholder="처리자 이름")
        if c5.button("기록 남기기", key=f"dec_save_{a}", type="primary", width="stretch", disabled=not actor.strip()):
            _store.set_unassigned_decision(date, rid, None if choice == "결정 지우기" else choice,
                                           memo=memo, actor=actor)
            st.success(f"{rid}: {choice} 기록함")
            st.rerun()
    _decision_log_block()


with st.container(border=True, key="dm_tab_body"):
    {"자동 매칭 결과": _tab_results, "직접매칭": _tab_match, "확인·승인하기": _tab_approve,
     "매칭 불가 처리": _tab_unassigned}[tab]()
