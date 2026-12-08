"""서로ON 돌봄배정 AI — 배정·승인 페이지. app/main.py 가 이 파일을 페이지로 띄운다.

기능:
  - 날짜·방식(신청순·근거리·최적화) 선택
  - 인력별 타임라인 (이동·서비스·휴게 구분)
  - 세 방식 비교표
  - 미배정 목록과 사유

"가상 데이터 기반 실험" 을 상단에 표시하고 데이터 출처(estimate / osrm / mock)를 보여준다.
모든 숫자는 엔진·기준선 계산에서 나온다. 화면에서 직접 수치를 만들지 않는다.
"""
from __future__ import annotations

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
from app._ui import violation_frame  # noqa: E402
from store import Store

# 운영 데이터 저장소: 확인된 요청 카드, 계산 실행 기록, 승인. 새로고침·다른 화면에서도 같은 값을 본다.
_store = Store()


st.title("배정·승인")
st.caption("고른 날짜의 요청을 AI가 인력에게 나눠 맡기는 안을 만들고, 담당자가 확인해 승인합니다. "
           "위에서 아래로 ① 결과 보기 → ② 일정 확인 → ③ 승인 순서로 쓰면 됩니다.")
st.markdown(
    "<div style='display:flex;gap:6px;flex-wrap:wrap;font-size:0.85rem;margin:2px 0 10px;'>"
    "<span style='padding:2px 10px;border:1px solid rgba(128,128,128,.4);border-radius:6px;'>① 결과 — AI 배정안</span>"
    "<span style='padding:2px 10px;border:1px solid rgba(128,128,128,.4);border-radius:6px;'>② 확인 — 일정·못 맡은 요청</span>"
    "<span style='padding:2px 10px;border:1px solid rgba(128,128,128,.4);border-radius:6px;'>③ 승인 — 담당자 확정</span>"
    "</div>", unsafe_allow_html=True)


# ── 데이터 로딩 ───────────────────────────────────────────────────────────
def _data_stamp() -> str:
    """이동시간 행렬 파일(원본 또는 .gz) 수정시각을 캐시 키로 쓴다. 파일이 바뀌면 캐시가 무효화된다."""
    from planner.data import matrix_path
    from planner.data import ESCORT_TRAVEL_NAME, escort_mode
    p = matrix_path(ROOT / "data" / "processed")
    e = ROOT / "data" / "processed" / ESCORT_TRAVEL_NAME
    # 병원동행 수단·구간 표가 바뀌어도 동행 점유시간이 바뀌므로 다시 계산해야 한다
    esc = f"|escort={escort_mode()}:{e.stat().st_mtime if e.exists() else 'none'}"
    # 대중교통 인력 이동 모형이 바뀌면 그 인력들의 이동시간이 바뀐다
    wm = ROOT / "data" / "processed" / "worker_transit_model.json"
    wkm = f"|wmodel={wm.stat().st_mtime if wm.exists() else 'none'}"
    return (f"{p.name}:{p.stat().st_mtime}" if p else "missing") + esc + wkm


@st.cache_data(show_spinner="데이터 불러오는 중…")
def _load_travel(stamp: str):  # stamp 는 캐시 키 역할, 실제로 사용하지 않는다
    from planner.data import load_travel
    return load_travel(ROOT / "data" / "processed")


@st.cache_data(show_spinner="배정 계산 중…")
def _run(date: str, algo: str, stamp: str, inputs_json: str = "{}", locked_json: str = "[]"):
    # inputs_json: 저장소 값(확인된 추가 요청·취소·인력 설정·그날 근무, Store.day_inputs). 캐시 키가 되도록 JSON 문자열로 받는다.
    import json
    from planner.data import load_day
    from planner.optimize import optimize
    from verifier import verify

    # travel=None 으로 두면 load_day 가 그날 필요한 노드만으로 행렬을 만든다.
    # 전체 519,120구간 대신 70개 노드(~4,900구간)만 계산하므로 훨씬 빠르다.
    inst = load_day(ROOT / "data" / "processed", date, travel=None, **json.loads(inputs_json))
    instance = inst.as_instance()
    # 확정 일정 잠금(FR-20): 확정된 배정은 인력·도착 시각을 그대로 두고 나머지만 계산한다. 세 방식 모두.
    locked = json.loads(locked_json)
    from planner.locked import plan_with_locks

    if algo == "신청순":
        r = plan_with_locks(instance, locked, "request_order")
        assignments = r.assignments
        unassigned  = [u.as_dict() for u in r.unassigned]
        meta = {"status": "feasible", "solve_seconds": None, "config": {}}
    elif algo == "근거리":
        r = plan_with_locks(instance, locked, "nearest")
        assignments = r.assignments
        unassigned  = [u.as_dict() for u in r.unassigned]
        meta = {"status": "feasible", "solve_seconds": None, "config": {}}
    else:
        r = optimize(instance, time_limit_sec=8, locked=locked)
        assignments = r.assignments
        unassigned  = r.unassigned
        meta = {"status": r.status, "solve_seconds": r.solve_seconds,
                # AT-20: Routing 은 단일 스레드지만 시간 제한으로 멈추므로 컴퓨터 속도에 따라 결과가 달라질 수 있다
                "config": {"time_limit_sec": 8, "lock_confirmed": bool(locked), "seed": 42, "search_threads": 1,
                           "stop_rule": "time_limit", "may_vary_by_machine_speed": True}}

    rep = verify(instance, assignments)
    timelines = [t.__dict__ for t in rep.timelines]
    return inst, assignments, unassigned, timelines, rep, meta


@st.cache_data(show_spinner=False)
def _day_requests(day: str, inputs_json: str) -> list[tuple[str, str]]:
    """그날 요청 (ID, 서비스) 목록 — 계산 범위 고르기용(이동시간 없이 가볍게)."""
    from planner.data import load_day
    inst = load_day(ROOT / "data" / "processed", day, travel={}, **json.loads(inputs_json))
    return [(r["request_id"], r["service_type"]) for r in inst.requests]


@st.cache_data(show_spinner=False)
def _dates():
    from planner.data import operating_dates
    return operating_dates(ROOT / "data" / "processed")


@st.cache_data(show_spinner=False)
def _source():
    try:
        s = json.loads((ROOT / "data" / "processed" / "summary.json").read_text(encoding="utf-8"))
        return s.get("assumption_note", "")
    except Exception:
        return ""


@st.cache_data(show_spinner=False)
def _matrix_source(stamp: str):  # stamp 는 캐시 키 역할
    """이동시간 출처. travel_matrix.csv 가 없으면 추정 행렬을 쓰므로 'estimate' 다.

    파일이 없는데 unknown 이라고 적으면, 실제로는 추정값을 쓰면서 출처를 숨기는 셈이 된다
    (CLAUDE.md 절대원칙 3: 대략값은 estimate 로 표시한다).
    """
    from planner.data import matrix_path
    path = matrix_path(ROOT / "data" / "processed")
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
    inst = load_day(ROOT / "data" / "processed", day, travel={}, **json.loads(inputs_json))
    return escort_travel_status(inst.requests, ROOT / "data" / "processed")


def _escort_words(es: dict) -> str:
    if not es["legs"]:
        return "병원동행 이동: 이 날짜에 병원동행 요청이 없습니다."
    if es["mode"] != "transit":
        return f"병원동행 이동: **자동차 가정**(설정 escort_travel.default_mode=car) · {es['legs']}구간"
    bits = [f"대중교통(ODsay) {es['transit']}", f"700m 이내 도보 {es['walk']}"]
    if es["car_fallback"]:
        bits.append(f"**자동차 시간으로 대체 {es['car_fallback']}**(대중교통 조회 안 됨)")
    return (f"병원동행 이동: **대중교통 기본** · {es['legs']}구간 중 " + " · ".join(bits)
            + " · 대중교통은 출발 시각 기준 없음(ODsay)")


@st.cache_data(show_spinner=False)
def _raw_sources() -> dict[str, str]:
    """병원·인구 원천이 실제 API 수집인지 모의(mock)인지 데이터 자체로 판정한다.

    모의 생성기(f0/mock.py)는 병원 ID 를 'MOCK-', 행정동 이름을 '가상동' 으로 만든다.
    판정할 수 없으면 '확인 불가' 로 둔다(실제라고 가정하지 않는다).
    """
    out: dict[str, str] = {}
    try:
        h = pd.read_csv(ROOT / "data" / "processed" / "hospitals.csv")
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


# ── 사이드바 ──────────────────────────────────────────────────────────────
with st.sidebar:
    st.header("보기 설정")
    dates = _dates()
    if not dates:
        st.error("data/processed/requests.csv 가 없습니다. python -m f0 all --offline 을 먼저 실행하세요.")
        st.stop()
    # 오늘부터 보인다(지난 날짜는 숨김, 12/02 사용자 요청). 요청 접수에서 넘어오면 그 요청 날짜를 미리 고른다.
    from app._today import from_today
    dates, _has_future = from_today(dates)
    if not _has_future:
        st.caption("운영 기간이 지나 지난 날짜를 보여 줍니다.")
    _goto = st.session_state.pop("goto_date", None)
    _focus = st.session_state.pop("goto_focus", None)       # 오늘의 현황 '처리하기'에서 넘어오면 "decide"
    if _goto in dates:
        st.session_state["dc_date"] = _goto
    if st.session_state.get("dc_date") not in dates:
        st.session_state.pop("dc_date", None)
    date = st.selectbox("날짜", dates, key="dc_date", help="오늘부터 고를 수 있어요. 지난 날짜는 보이지 않습니다.")
    # 담당자에게는 AI 배정안 하나를 보여 준다(12/02 사용자: 세 방법이 왜 보이는지 모르겠다).
    # 기존 방식 두 가지는 '전화 온 순서였다면' 비교 한 줄과 접힌 비교에만 쓰려고 함께 계산한다.
    algos = ["신청순", "근거리", "AI 최적화"]
    selected = algos

    # FR-20 요청 집합 선택: 이번 계산에 넣을 요청을 고른다(취소가 아니라 계산 범위만 바꾼다). 확정된 요청은 뺄 수 없다.
    with st.expander("계산할 요청 고르기", expanded=False):
        _day_reqs = _day_requests(date, json.dumps(_store.day_inputs(date), ensure_ascii=False, sort_keys=True))
        _locked_ids = {c["request_id"] for c in _store.confirmed(date)}
        scope = st.radio("서비스", ["전체", "병원동행만", "가사지원만"], horizontal=True, key=f"scope_{date}")
        _keep = {"전체": None, "병원동행만": "hospital_escort", "가사지원만": "household_support"}[scope]
        manual = st.multiselect("이번 계산에서 뺄 요청", [r[0] for r in _day_reqs if r[0] not in _locked_ids],
                                key=f"manual_ex_{date}")
        plan_exclude = sorted({r[0] for r in _day_reqs if _keep and r[1] != _keep and r[0] not in _locked_ids}
                              | set(manual))
        if plan_exclude:
            st.caption(f"{len(plan_exclude)}건을 이번 계산에서 뺍니다(취소 아님). '오늘의 현황'은 전체 요청 기준이라 '계산 전'으로 보일 수 있습니다.")

    st.divider()
    stamp = _data_stamp()
    # 인력별 이동수단(docs/travel_modes_plan.md 5단계). 실제 비율은 확인되지 않아 담당자가 시나리오로 고른다.
    from adapters.worker_transit import load_model as _load_wmodel
    from planner.data import worker_transit_share as _cfg_share
    _wmodel = _load_wmodel(ROOT / "data" / "processed")
    st.markdown("**인력 이동수단**")
    if _wmodel is None:
        transit_share = 0.0
        st.caption("대중교통 인력 이동 모형이 없어 모든 인력을 자차로 계산합니다 "
                   "(`python -m adapters.fetch worker-transit`).")
    else:
        _share_opts = {"모두 자차": 0.0, "절반 대중교통": 0.5, "모두 대중교통": 1.0}
        _cfg = _cfg_share()
        _idx = min(range(3), key=lambda i: abs(list(_share_opts.values())[i] - _cfg))
        _share_label = st.radio("인력이 다음 집으로 가는 수단", list(_share_opts), index=_idx, key="worker_share",
                                help="실제 자차·대중교통 비율은 아직 확인되지 않아 시나리오로 고릅니다. "
                                     "대중교통 인력은 동행 가능·가사만 묶음마다 같은 비율로 정해 둔 인력입니다.")
        transit_share = _share_opts[_share_label]
    src = _matrix_source(stamp)
    src_label = {"osrm": "OSRM 도로", "estimate": "직선거리 대략값", "kakao": "카카오 길찾기"}.get(src, src)
    _src_box = st.expander("데이터 출처", expanded=False)
    with _src_box:
        if transit_share > 0:
            st.caption(f"인력 이동시간: 자차 인력은 **자동차 · {src_label}**, 대중교통 인력은 **대략값(보정 모형)** — "
                       f"ODsay 표본 {_wmodel['n_pairs']}쌍으로 맞춘 식에 여유 {_wmodel['margin']:.0f}분을 더함. "
                       f"검사 구간 평균 오차 {_wmodel['test_mae_min']:.0f}분."
                       + ("" if field_mode() else " 승인 전 아래 '대중교통 구간 실제 확인'으로 다시 확인하세요."))
        else:
            st.caption(f"인력 이동시간: **자동차 · {src_label}** (출발 시각·교통 상황 반영 안 함)")
        _es = _escort_status(date, json.dumps(_store.day_inputs(date), sort_keys=True, default=str), stamp)
        st.caption(_escort_words(_es))
        for _label, _text in _raw_sources().items():
            st.caption(f"{_label}: **{_text}**")
        st.caption("어르신·인력·요청은 모두 가상으로 만든 데이터입니다.")

    # 담당자가 '확인 완료'한 추가 요청: 요청 카드 검토(카드-) + 자료 불러오기(가져옴-). 앱 저장소에서 읽는다.
    _all_cards = _store.ready_requests()
    day_cards = sorted((c for c in _all_cards if c["service_date"] == date), key=lambda c: c["request_id"])
    if _all_cards:
        st.divider()
        st.markdown("**담당자가 확인·변경한 요청** (요청 카드·가져온 자료·취소/지연 대응)")
        if day_cards:
            st.caption(f"이 날짜에 **{len(day_cards)}건**을 배정 계산에 넣었습니다: "
                       + ", ".join(c["request_id"] for c in day_cards))
        other = sorted({c["service_date"] for c in _all_cards} - {date})
        if other:
            st.caption("다른 날짜의 요청: " + ", ".join(other) + " (위 '날짜'에서 고르세요)")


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
    # 가상 요청이 없는 운영일(실험 기간 뒤)에 아직 넣은 요청도 없으면 계산하지 않는다.
    # 빈 계산을 '해 없음'(실패)처럼 보이지 않게 한다.
    st.subheader(f"① {date}")
    st.info(f"**{date}**에는 아직 들어온 요청이 없습니다. 왼쪽 메뉴 **요청 접수**에서 이 날 요청을 넣으면 "
            "여기서 누구에게 맡길지 계산합니다.")
    st.stop()

results = {}
for a in selected:
    with st.spinner(f"{a} 계산 중…"):
        try:
            results[a] = _compute(date, a, plan_exclude)
        except Exception as e:
            st.error(f"{a} 계산 중 오류: {e}")


# ── 핵심 결과와 비교표 ───────────────────────────────────────────────────
def _hhmm(m) -> str:
    m = int(m)
    return f"{m // 60:02d}:{m % 60:02d}"


SERVICE_KO = {"hospital_escort": "병원동행", "household_support": "가사지원"}
# FR-24 계산 상태. 기준선은 차례로 채우는 규칙이라 '가능한 배정'(feasible)만 낸다.
STATUS_KO = {"optimal": "최적 증명", "feasible": "가능한 배정(제한시간 안 개선)", "timeout": "시간 초과(해 없음)",
             "infeasible": "해 없음", "no_solution": "해 없음", "error": "계산 오류"}
REASON_KO = {
    "TIME_WINDOW_CONFLICT": "시간이 맞는 인력 없음", "NO_CAPACITY": "인력 일정이 꽉 참",
    "NO_SKILL_MATCH": "자격 맞는 인력 없음", "ROUTE_UNKNOWN": "이동경로 확인 불가",
    "SOLVER_UNRESOLVED": "계산 중 배정 못 함", "MISSING_REQUIRED": "필수 정보 부족",
    "BENEFICIARY_BUSY": "같은 어르신의 다른 일정과 시간이 겹침",
    "QUOTA_EXCEEDED": "이달 지원 시간(가사 32시간·동행 12시간)을 다 씀",
}
CERT_KO = {"verified": "확인됨", "diagnostic": "추정", "unknown": "미상"}

if results:
    rows, served_n, travel_n = [], {}, {}
    for a, d in results.items():
        tl = d["timelines"]
        assigned = len(d["assignments"])
        total = len(d["inst"].requests)
        # 고유 인원: 같은 사람이 2건 배정되어도 1명으로 센다(PRD 4.1)
        req_by_id = {r["request_id"]: r for r in d["inst"].requests}
        served = {req_by_id[x["request_id"]]["beneficiary_id"] for x in d["assignments"]}
        all_people = {r["beneficiary_id"] for r in d["inst"].requests}
        served_n[a] = (len(served), len(all_people))
        travel_sum = sum(t.get("travel_min", 0) for t in tl)
        travel_n[a] = travel_sum
        work_sum = sum(d["rep"].work_minutes.values()) if d["rep"].work_minutes else 0
        cap_sum = sum(max(0, w["shift_end_min"] - w["shift_start_min"] - w["break_minutes"])
                      for w in d["inst"].workers)
        rows.append({
            "방식": a,
            "제때 돌봄받은 어르신(명)": f"{len(served)} / {len(all_people)}",
            "배정한 요청(건)": f"{assigned} / {total}",
            "못 맡은 요청(건)": len(d["unassigned"]),
            "인력 이동 합계": f"{int(travel_sum) // 60}시간 {int(travel_sum) % 60}분",
            "인력이 일한 비율": f"{100*work_sum/cap_sum:.0f}%" if cap_sum else "-",
            "규칙 위반(건)": len(d["rep"].violations),
            "계산 상태": STATUS_KO.get(d["meta"]["status"], d["meta"]["status"]),
        })

    if _focus == "decide" and "AI 최적화" in results and results["AI 최적화"]["usable"]:
        _req = {r_["request_id"]: r_ for r_ in results["AI 최적화"]["inst"].as_instance()["requests"]}
        _dec = _store.unassigned_decisions(date)
        _hi_open = [u["request_id"] for u in results["AI 최적화"]["unassigned"]
                    if int(_req.get(u["request_id"], {}).get("priority", 1)) >= 2
                    and (u["request_id"] not in _dec or _dec[u["request_id"]]["decision"] == "보류")]
        if _hi_open:
            st.warning(f"**처리 결정이 필요한 우선순위 높음 {len(_hi_open)}건:** {', '.join(_hi_open)}  \n"
                       "② 확인 맨 아래 '못 맡은 요청' 표 맨 위에 '높음 · 먼저 처리'로 있습니다. "
                       "그 아래 '못 맡은 요청 처리 결정 남기기'에서 결정을 저장하면 오늘의 현황에서 빠집니다.")
    st.subheader(f"① {date} AI 배정 결과")
    st.caption("AI가 근무시간·점심 휴게·자격·병원 예약 시각을 모두 지키면서 짠 이 날의 배정안입니다. "
               "아래 ②에서 누가 언제 어디로 가는지 확인하고, ③에서 승인하면 확정됩니다.")
    if day_cards:
        # 담당자가 직접 넣은 요청이 계산에 들어갔는지, 누가 맡는지를 맨 위에서 바로 보여 준다(12/02 사용자 확인 요청).
        from app._names import elder_label, elder_names, worker_label, worker_names
        _names = elder_names(_store)
        _pick = next((a for a in ("AI 최적화", *results) if a in results and results[a]["usable"]), None)
        _asg = {x["request_id"]: x for x in results[_pick]["assignments"]} if _pick else {}
        _una = {u["request_id"]: u for u in results[_pick]["unassigned"]} if _pick else {}
        _rows = []
        for c in day_cards:
            rid = c["request_id"]
            if rid in _asg:
                res = f"✅ {worker_label(_asg[rid]['worker_id'], worker_names(_store))} · {_hhmm(_asg[rid]['arrive_min'])} 도착"
            elif rid in _una:
                res = "❌ 못 맡음 · " + REASON_KO.get(_una[rid].get("reason"), _una[rid].get("reason") or "사유 미상")
            elif rid in plan_exclude:
                res = "이번 계산에서 뺌"
            else:
                res = "계산 결과 없음"
            if c["service_type"] == "hospital_escort":
                when = f"예약 {_hhmm(c['appointment_min'])}"
            else:
                when = f"{_hhmm(c['earliest_start_min'])}~{_hhmm(c['latest_start_min'])} 시작"
            _rows.append({"요청번호": rid,
                          "어르신": elder_label(c["beneficiary_id"], _names),
                          "서비스": SERVICE_KO.get(c["service_type"], c["service_type"]), "시간": when,
                          f"{_pick or '계산'} 결과": res})
        with st.container(border=True):
            st.markdown(f"**직접 넣은 요청 {len(day_cards)}건** — 이 날 계산에 들어갔습니다")
            st.dataframe(pd.DataFrame(_rows), hide_index=True, width="stretch")
            st.caption("같은 날 같은 어르신·같은 서비스 요청이 원래 목록에 있으면, 새로 넣은 내용으로 바꿔 계산합니다. "
                       "확정하려면 아래 ③ 승인에서 수락하세요.")
    if plan_exclude:
        st.info(f"'계산할 요청 고르기'에서 **{len(plan_exclude)}건**을 이번 계산에서 뺐습니다(취소가 아닙니다).")
    n_locked = len(_store.confirmed(date))
    if n_locked:
        st.info(f"이미 확정된 **{n_locked}건**은 인력·도착 시각을 그대로 두고(잠금) 나머지 요청만 다시 계산했습니다.")
    for a, d in results.items():
        if not d["usable"]:
            st.error(f"{a}: {STATUS_KO.get(d['meta']['status'], d['meta']['status'])} — 계산에서 해를 찾지 못했습니다. "
                     "'미배정 0건'이 아닙니다. 이 결과는 배정안으로 쓰지 않고, 이전 계획(확정 일정)은 그대로 유지됩니다.")
    AI = "AI 최적화"
    base = "신청순" if "신청순" in served_n else None
    ai_ok = AI in results and results[AI]["usable"] and not results[AI]["rep"].violations
    if ai_ok:
        _d = results[AI]
        n_ai, tot_ai = served_n[AI]
        c1, c2, c3 = st.columns(3)
        # '몇 명 중 / 몇 건 중'을 숫자 칸에 바로 보인다(12/02 사용자: 44건인데 왜 41명인지, 합이 68건인지 헷갈림).
        _n_req = len(_d["inst"].requests)
        _rb = {r["request_id"]: r["beneficiary_id"] for r in _d["inst"].requests}
        _una_people = len({_rb[u["request_id"]] for u in _d["unassigned"] if u["request_id"] in _rb})
        c1.metric("제때 돌봄받는 어르신", f"{n_ai}명", delta=f"요청한 {tot_ai}명 중", delta_color="off",
                  delta_arrow="off",
                  help="같은 분이 하루에 2건을 받아도 1명으로 셉니다. 그래서 맡은 요청 건수보다 적을 수 있습니다.")
        c2.metric("맡은 요청", f"{len(_d['assignments'])}건", delta=f"들어온 {_n_req}건 중", delta_color="off",
                  delta_arrow="off", help="한 어르신이 2건(예: 병원동행과 가사지원)을 낸 날도 있습니다.")
        c3.metric("못 맡은 요청", f"{len(_d['unassigned'])}건", delta=f"못 받은 어르신 {tot_ai - n_ai}명",
                  delta_color="off", delta_arrow="off",
                  help="맡은 요청 + 못 맡은 요청 = 들어온 요청. "
                       + (f"못 맡은 요청은 어르신 {_una_people}명의 것인데, 그중 {_una_people - (tot_ai - n_ai)}명은 "
                          "다른 요청 1건은 받았습니다. " if _una_people > tot_ai - n_ai else "")
                       + "이유는 아래 ② 맨 아래 목록에서 봅니다.")
        if base:
            n_b = served_n[base][0]
            diff = n_ai - n_b
            if diff > 0:
                st.success(f"전화 온 순서대로 배정했다면 **{n_b}명** → AI 배정 **{n_ai}명**. "
                           f"같은 인력으로 어르신 **{diff}명을 더** 제때 돌봅니다.")
            elif diff == 0:
                st.info(f"이 날은 전화 온 순서대로 배정해도 돌보는 어르신 수가 같습니다({n_ai}명).")
            else:
                st.warning(f"이 날은 전화 온 순서대로 배정할 때보다 {-diff}명 적습니다({n_b}명 → {n_ai}명). "
                           "퇴원 직후 등 급한 요청을 먼저 배정한 결과일 수 있습니다.")
            from simulator.report import load_cost_config, travel_saving_text
            _ts = travel_saving_text(travel_n[base] - travel_n[AI], load_cost_config(ROOT), "AI 배정은 전화 온 순서")
            if _ts:
                st.caption(_ts)
        st.caption("✅ 근무시간·점심 휴게·자격·병원 예약 시각을 모두 지켰습니다(위반 0건). 별도 검사기로 다시 확인했습니다.")
    elif AI in results:
        st.error("AI 배정안을 쓸 수 없습니다. 아래 '다른 방법과 비교해 보기'에서 다른 방법의 결과를 볼 수 있습니다.")

    with st.expander("다른 방법과 비교해 보기 (효과 확인용 · 평소에는 안 보셔도 됩니다)", expanded=not ai_ok):
        st.caption("같은 요청·같은 인력으로 기존 방식 두 가지도 계산해 AI와 견줘 본 것입니다. "
                   "**신청순**은 전화 온 순서대로, **근거리**는 급한 요청부터 가장 가까운 인력에게 맡기는 방식입니다. "
                   "여러 날의 평균은 '효과 요약' 화면에서 봅니다.")
        cols = st.columns(len(results))
        for col, a in zip(cols, results):
            n, tot = served_n[a]
            delta = None if base is None or a == base else f"{n - served_n[base][0]:+d}명 (신청순 대비)"
            col.metric(a, f"{n}명", delta=delta,
                       help=f"제때 돌봄받은 어르신. 요청이 있던 {tot}명 중, 같은 분이 2건을 받아도 1명으로 셉니다.")
        st.dataframe(pd.DataFrame(rows).set_index("방식"), width="stretch")
        st.caption("규칙 위반 = 근무시간·휴게·자격·병원 예약 시각을 어긴 건수. 모든 배정은 별도 검증기로 다시 검사합니다.")
        if any(r["rep"].violations for r in results.values()):
            st.warning("⚠️ 규칙 위반이 있는 방식은 배정안으로 사용할 수 없습니다.")
        else:
            st.caption("✅ 세 방법 모두 규칙을 지켰습니다(위반 0건).")


# ── 인력별 하루 일정 ─────────────────────────────────────────────────────
# 색은 dataviz 기본 팔레트(범주형 1~4번)를 쓰고 validate_palette.js 로 밝은·어두운 화면 모두 검사했다.
# 밝은 화면에서 노랑·청록은 배경 대비가 낮으므로 범례 + 마우스 설명 + '표로 보기'를 함께 둔다.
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
    """인력 한 명의 하루를 (시작분, 끝분, 종류, 요청) 구간으로 나눈다.

    분 단위로 칠한다. 구간을 그냥 이어 붙이면 휴게와 서비스가 겹칠 때 폭 합이 100%를 넘는다
    (중복을 먼저 지우고 칠해야 한다). 우선순위: 서비스 > 이동 > 휴게 > 빈 시간.
    """
    shift_s, shift_e = int(w["shift_start_min"]), int(w["shift_end_min"])
    # 휴게는 휴게창(12~14시)과 근무가 겹치는 시간 중 30분(2026-12-05). 창 안 가장 이른 빈 시간을 휴게로 칠한다(검증기와 같은 규칙).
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
    for t in timelines:
        if t.get("worker_id") != worker_id:
            continue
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


from app._names import worker_label, worker_names  # noqa: E402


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
    from app._names import worker_label, worker_names
    return (f'<div style="font-size:0.85rem;margin:2px 0 3px;"><b>{worker_label(worker_id, worker_names(_store))}</b> '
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
        marks += (f'<span style="position:absolute;left:{left:.2f}%;transform:translateX({shift});">'
                  f'{h}시</span>')
    return (f'<div style="position:relative;height:16px;font-size:0.72rem;color:{MUTED};'
            f'margin:0 0 2px;">{marks}</div>')


def _unassigned_rows(d: dict) -> list[dict]:
    """못 맡은 요청 표. 엔진 사유에 더해, 빈 일정의 자격 인력이면 가능했는지 다시 시험한 쉬운 설명을 붙인다."""
    import importlib

    import simulator.experiment as ex
    # 배포 서버는 프로세스를 다시 시작하지 않고 화면 파일만 다시 읽는다. 예전 simulator.experiment 가
    # 메모리에 남아 있으면 진단 함수가 없으므로 한 번 다시 읽는다(2026-11-12 배포에서 ImportError 확인).
    if not hasattr(ex, "idle_check"):
        ex = importlib.reload(ex)
    inst_d = d["inst"].as_instance()
    req_by_id = {r_["request_id"]: r_ for r_ in inst_d["requests"]}
    idle_ko = {"CAPACITY": "다른 일정과 겹침 (인력이 더 있으면 가능)",
               "BREAK": "점심 휴게 시간과 겹침",
               "WINDOW": "희망 시간이 근무시간과 안 맞음",
               "NO_SKILL": "자격 맞는 인력 없음", "ROUTE": "이동경로 확인 불가"}

    def explain(r_: dict | None) -> str:
        # 진단은 보조 정보다. 실패하면 지어내지 않고 '진단 불가'로 둔다(화면 전체를 멈추지 않음).
        if not r_:
            return "진단 불가"
        try:
            return idle_ko.get(ex.idle_check(r_, inst_d["workers"], tmap, wt), "진단 불가")
        except Exception:
            return "진단 불가"

    try:
        from planner.travel_modes import worker_travels
        tmap = ex._travel_map(inst_d["travel"])
        wt = worker_travels(inst_d, tmap)
    except Exception:
        tmap, wt = None, None
    decided = _store.unassigned_decisions(date)
    rows = []

    def _open(dec) -> bool:          # 결정 안 했거나 보류 = 아직 처리할 것
        return dec is None or dec["decision"] == "보류"

    def _order(u):
        r_ = req_by_id.get(u["request_id"]) or {}
        hi = int(r_.get("priority", 1)) >= 2
        op = _open(decided.get(u["request_id"]))
        # 높음·미결정 → 일반·미결정 → 결정함, 같은 묶음은 늦어도 시작할 시각 순
        return (0 if hi and op else 1 if op else 2, int(r_.get("latest_start_min", 0)), u["request_id"])

    for u in sorted(d["unassigned"], key=_order):
        r_ = req_by_id.get(u["request_id"])
        dec = decided.get(u["request_id"])
        rows.append({
            "요청": u["request_id"],
            "서비스": SERVICE_KO.get(r_["service_type"], "") if r_ else "",
            "희망 시작": f"{_hhmm(r_['earliest_start_min'])}~{_hhmm(r_['latest_start_min'])}" if r_ else "",
            "우선순위": (("높음 · 먼저 처리" if _open(dec) else "높음") if int(r_.get("priority", 1)) >= 2
                         else "일반") if r_ else "",
            # 엔진이 빈 일정 시험(planner.diagnose)으로 붙인 설명을 먼저 쓴다. 없으면(예전 결과) 화면에서 다시 시험한다.
            "왜 못 맡았나": u.get("detail") or (explain(r_) if tmap is not None else "진단 불가"),
            "확실성": {"verified": "확인됨 (누가 맡아도 불가능)", "diagnostic": "추정",
                       "unknown": "미상"}.get(u.get("certainty"), u.get("certainty", "")),
            "처리 결정": (dec["decision"] + (f" — {dec['memo']}" if dec["memo"] else "")) if dec else "아직 안 정함",
        })
    return rows


def _decision_form(a: str, d: dict, urows: list[dict]) -> None:
    """못 맡은 요청마다 담당자 처리 결정을 남긴다(AI 는 정하지 않는다). 결정은 방식과 상관없이 요청에 붙는다."""
    from store.db import UNASSIGNED_DECISIONS
    open_n = sum(1 for r_ in urows if r_["처리 결정"] == "아직 안 정함" or r_["처리 결정"].startswith("보류"))
    with st.expander(f"못 맡은 요청 처리 결정 남기기 (아직 안 정함·보류 {open_n}건)", expanded=open_n > 0):
        st.caption("어떻게 처리할지 정해 기록해 두면 '오늘의 현황'의 '먼저 볼 것'에서 빠집니다. "
                   "'보류'는 아직 정하지 않은 것으로 남습니다. 기록은 모두 남고 나중에 바꿀 수 있습니다.")
        label = {r_["요청"]: f"{r_['요청']} · {r_['서비스']} {r_['희망 시작']} · {r_['처리 결정']}" for r_ in urows}
        c1, c2 = st.columns([3, 2])
        rid = c1.selectbox("요청", list(label), format_func=label.get, key=f"dec_rid_{a}")
        choice = c2.selectbox("처리 결정", list(UNASSIGNED_DECISIONS) + ["결정 지우기"], key=f"dec_choice_{a}")
        c3, c4 = st.columns([3, 2])
        memo = c3.text_input("메모 (예: 병원에 11시로 변경 문의, 딸이 동행)", key=f"dec_memo_{a}")
        actor = actor_input("담당자", where=c4, key=f"dec_actor_{a}")
        if st.button("처리 결정 저장", key=f"dec_save_{a}", disabled=not actor.strip()):
            _store.set_unassigned_decision(date, rid, None if choice == "결정 지우기" else choice,
                                           memo=memo, actor=actor)
            st.success(f"{rid}: {choice} 저장했습니다.")
            st.rerun()


def _render_day(a: str) -> None:
    """한 방식의 인력별 하루 일정·못 맡은 요청."""
    d = results[a]
    assigned_wids = {x["worker_id"] for x in d["assignments"]}
    workers_map = {w["worker_id"]: w for w in d["inst"].workers}
    busy = [wid for wid in workers_map if wid in assigned_wids]
    show_all = st.toggle("모든 인력 보기", value=False, key=f"all_{a}",
                         help="기본은 배정이 있는 인력 8명만 보여줍니다.")
    show_wids = busy if show_all else busy[:8]

    legend = "　".join(
        f'<span style="display:inline-block;width:14px;height:14px;background:{PALETTE[k]};'
        f'border-radius:3px;vertical-align:middle;"></span> {k}' for k in KINDS)
    st.markdown(f'<div style="font-size:0.85rem;margin-bottom:8px;">{legend}</div>',
                unsafe_allow_html=True)
    if show_wids:
        w0 = workers_map[show_wids[0]]
        html_rows = _hour_ticks(int(w0["shift_start_min"]), int(w0["shift_end_min"]))
        html_rows += "".join(_timeline_html(wid, workers_map[wid], d["timelines"]) for wid in show_wids)
        st.markdown(html_rows, unsafe_allow_html=True)
    if not show_all and len(busy) > len(show_wids):
        st.caption(f"배정이 있는 인력 {len(busy)}명 중 {len(show_wids)}명만 보여줍니다. "
                   "'모든 인력 보기'를 켜면 다 보입니다.")

    with st.expander("일정을 표로 보기"):
        rows_t = [{"인력": worker_label(wid, worker_names(_store)), "시작": _hhmm(sa), "끝": _hhmm(sb), "하는 일": kind, "요청": text}
                  for wid in show_wids
                  for sa, sb, kind, text in _segments(wid, workers_map[wid], d["timelines"])
                  if kind != "빈 시간"]
        st.dataframe(pd.DataFrame(rows_t), width="stretch", hide_index=True)

    if d["unassigned"]:
        urows = _unassigned_rows(d)
        n_rule = sum(1 for u in d["unassigned"] if u.get("certainty") == "verified")
        n_room = sum(1 for u in d["unassigned"] if u.get("cause") == "CAPACITY")
        n_person = sum(1 for u in d["unassigned"] if u.get("cause") == "PERSON_BUSY")
        parts = [f"근무·휴게·자격 규칙 때문에 **누가 맡아도 불가능** {n_rule}건"]
        if n_room:
            parts.append(f"다른 일정과 겹쳐 **자리가 없음** {n_room}건(인력이 더 있으면 가능)")
        if n_person:
            parts.append(f"같은 어르신의 다른 일정과 겹침 {n_person}건")
        st.markdown(f"**못 맡은 요청 {len(urows)}건** — " + ", ".join(parts))
        st.dataframe(pd.DataFrame(urows), width="stretch", hide_index=True)
        st.caption("'왜 못 맡았나'는 하루 일정이 빈 자격 인력에게 이 요청 하나만 넣어 본 결과입니다. "
                   "그래도 안 되면 '확인됨', 혼자라면 되는데 다른 일정 때문에 못 넣었으면 '추정'입니다.")
        _decision_form(a, d, urows)
    else:
        st.success("못 맡은 요청이 없습니다.")

    if d["rep"].violations:
        st.error("**규칙 위반 — 이 배정안은 사용할 수 없습니다.**")
        vdf = violation_frame([v.as_dict() for v in d["rep"].violations])
        st.dataframe(vdf, width="stretch", hide_index=True)


tab_names = sorted(results.keys(), key=lambda k: k != "AI 최적화")  # AI 최적화 일정을 먼저 보여준다
if tab_names:
    st.subheader("② 인력별 하루 일정과 못 맡은 요청")
    st.caption("막대 한 줄이 인력 한 명의 하루입니다. 막대에 마우스를 올리면 시각과 요청 번호가 보입니다. "
               "검은 칸은 빈 시간이라 요청을 더 받을 수 있는 여유입니다. 맨 아래에서 못 맡은 요청과 그 이유를 볼 수 있습니다.")
    _others = [a for a in tab_names if a != "AI 최적화"]
    _show_others = bool(_others) and st.toggle(
        "다른 방법의 일정도 보기", value="AI 최적화" not in tab_names, key="dc_show_other_plans",
        help="효과를 비교할 때만 켜세요. 평소에는 AI 배정안만 보면 됩니다.")
    if _show_others:
        for _tab, _a in zip(st.tabs(tab_names), tab_names):
            with _tab:
                _render_day(_a)
    elif "AI 최적화" in results:
        _render_day("AI 최적화")
    else:
        st.info("AI 배정 결과가 없습니다. '다른 방법의 일정도 보기'를 켜면 다른 방법의 일정을 볼 수 있습니다.")


# ── 대중교통 인력 이동 실제 확인 (docs/travel_modes_plan.md 3-2의 3번) ───────────
# 엔진은 대중교통 인력의 이동을 대략값(보정 모형)으로 계산한다. 승인 전에 그 배정안이 실제로 지나는
# 연결 구간만 ODsay 로 조회해 다시 검증하고, 늦어지는 인력의 일정만 같은 순서로 시각을 다시 맞춘다.
if transit_share > 0 and results and not field_mode():   # 현장 체험에서는 외부 길찾기 호출을 숨긴다
    with st.expander("② 대중교통 구간 실제 확인 (승인 전 권장)", expanded=False):
        st.caption("대중교통 인력의 이동은 대략값으로 계산했습니다. 버튼을 누르면 이 배정안이 실제로 지나는 연결 구간만 "
                   "ODsay 대중교통 길찾기로 조회해(이미 조회한 구간은 다시 부르지 않음) 규칙을 다시 확인합니다. "
                   "늦어지는 인력이 있으면 그 사람 일정만 순서는 그대로 두고 시각을 늦춰 맞추고, 시간창에 못 들어가는 요청은 따로 보여 줍니다.")
        _chk_opts = [a for a in tab_names if results[a]["usable"] and not results[a]["rep"].violations]
        if not _chk_opts:
            st.info("확인할 수 있는 배정안이 없습니다.")
        else:
            c1, c2 = st.columns([2, 1])
            _chk_algo = c1.selectbox("확인할 배정안", _chk_opts, key=f"chk_algo_{date}")
            _ck = f"wchk|{date}|{_chk_algo}|{transit_share}|{results[_chk_algo]['run_id']}"
            if c2.button("연결 구간 실제 조회", key=f"chk_btn_{date}", type="primary"):
                import os

                from dotenv import load_dotenv

                from adapters import worker_transit as _wt
                load_dotenv(ROOT / ".env")
                try:
                    from f0.apiclient import PlatformClient
                    _q, _lr, _wk = _wt.live_tools(ROOT / "data" / "raw", ROOT / "data" / "processed" / "nodes.csv",
                                                  os.environ.get("OSRM_FOOT_URL") or None, PlatformClient())
                    _d = results[_chk_algo]
                    with st.spinner("연결 구간을 조회하고 다시 확인하는 중…"):
                        st.session_state[_ck] = _wt.confirm_plan(
                            _d["inst"].as_instance(), _d["assignments"], query=_q, load_raw=_lr, walk_km=_wk,
                            walk_kmh=float(_wmodel.get("walk_kmh", 4.0)))
                        st.session_state[_ck]["foot_down"] = _wk.state.get("up") is False
                except Exception as e:      # 조회 실패를 '확인됨'으로 바꾸지 않는다
                    st.error(f"실제 확인을 하지 못했습니다: {type(e).__name__}")
            _res = st.session_state.get(_ck)
            if _res:
                first = {a["request_id"]: a for a in _res["first_plan"]}
                last = {a["request_id"]: a for a in _res["plan"]}
                r_last = _res["rounds"][-1]
                if _res["confirmed"]:
                    st.success(f"모든 연결 구간({r_last['n_legs']}개)을 실제 값으로 확인했고 규칙을 지킵니다. "
                               f"시각이 바뀐 요청 {len(_res['retimed'])}건, 빠진 요청 {len(_res['dropped'])}건.")
                elif r_last["n_unchecked"]:
                    st.warning(f"연결 구간 {r_last['n_unchecked']}개를 조회하지 못했습니다(인증키·호출 한도·경로 없음). "
                               "확인되지 않은 구간은 대략값 그대로이므로, 담당자가 직접 확인해 주세요.")
                else:
                    st.warning("정해진 횟수 안에 모든 구간이 확인된 안을 만들지 못했습니다. 담당자가 직접 확인해 주세요.")
                ch = []
                for rid in _res["retimed"]:
                    if rid in first and rid in last:
                        ch.append({"요청": rid, "인력": worker_label(last[rid]["worker_id"], worker_names(_store)), "원래 도착": _hhmm(first[rid]["arrive_min"]),
                                   "실제 값 기준 도착": _hhmm(last[rid]["arrive_min"]), "바뀜": "시각 늦춤"})
                for rid in _res["dropped"]:
                    if rid in first:
                        ch.append({"요청": rid, "인력": worker_label(first[rid]["worker_id"], worker_names(_store)), "원래 도착": _hhmm(first[rid]["arrive_min"]),
                                   "실제 값 기준 도착": "—", "바뀜": "시간창에 못 들어가 빠짐"})
                if ch:
                    st.dataframe(pd.DataFrame(ch), width="stretch", hide_index=True)
                    if _res["confirmed"]:
                        st.caption("아래 '담당자 승인'에서 같은 배정안을 고르고 '실제 조회 반영안'을 선택하면 이 시각으로 승인합니다.")
                    else:
                        st.caption("모든 구간이 확인되지 않아 이 변경은 승인에 쓰지 않습니다. 담당자가 직접 확인해 주세요.")
                st.dataframe(pd.DataFrame([{"회차": r["round"], "연결 구간": r["n_legs"], "새로 조회": r["called"],
                                            "확인": r["n_checked"], "확인 실패": r["n_unchecked"],
                                            "실제−대략값 평균(분)": r["mean_diff_min"], "최대(분)": r["max_diff_min"],
                                            "실제 값으로 규칙": "지킴" if r["ok"] else "어긋남",
                                            "늦어지는 요청": ", ".join(r["late_requests"])} for r in _res["rounds"]]),
                             width="stretch", hide_index=True)
                if _res.get("foot_down"):
                    st.caption("도보 경로 서버(OSRM 도보)가 꺼져 있어 도보 시간은 비교하지 못했습니다. "
                               "대중교통 조회값만 썼고, 700m 이내라 대중교통 경로가 없는 구간은 '확인 실패'로 남습니다.")
                st.caption("대중교통 시간은 출발 시각 기준이 없습니다(ODsay). 인력 보행 속도 시속 4km는 가정값입니다.")


# ── 담당자 승인 ───────────────────────────────────────────────────────────
st.divider()
st.subheader("③ 담당자 승인")

st.caption(
    "AI는 배정 후보와 이유만 제시합니다. 확정은 담당자가 합니다. "
    "수락하지 않은 건은 배정이 아닙니다."
)

if not results:
    st.info("위에서 방식을 하나 이상 선택하세요.")
else:
    import hashlib

    from planner.approval import ACCEPT, PENDING, REJECT, Decision

    algo_opts = list(results.keys())
    # 평소에는 AI 배정안을 승인한다. 다른 방법을 승인할 일은 드물어 접어 둔다.
    with st.expander("다른 방법의 배정안을 승인하려면 (보통은 필요 없음)", expanded="AI 최적화" not in algo_opts):
        approve_algo = st.selectbox("승인할 배정안", algo_opts, key="approve_algo",
                                    index=algo_opts.index("AI 최적화") if "AI 최적화" in algo_opts else 0)
    if approve_algo != "AI 최적화":
        st.warning(f"지금 **{approve_algo}** 배정안을 승인하려고 합니다. AI 배정안이 아닙니다.")
    d_sel = results[approve_algo]
    proposal = d_sel["assignments"]
    run_id = d_sel["run_id"]
    # 승인 재검증에 쓸 입력. 대중교통 인력은 기본이 대략값(모형)이고, 실제 확인을 마친 안을 고르면 실제 값이 든 입력으로 바꾼다.
    approve_inst = d_sel["inst"].as_instance()
    approve_basis = None
    rq_retimed: set = set()
    if transit_share > 0 and proposal:
        from app._approval_rows import requery_choice
        _rq_raw = st.session_state.get(f"wchk|{date}|{approve_algo}|{transit_share}|{run_id}")
        _rq = requery_choice(_rq_raw)
        if _rq is not None:
            _use = st.radio("승인할 시각", ["실제 조회 반영안", "대략값으로 계산한 안"], horizontal=True,
                            key=f"rq_use_{run_id}",
                            help="실제 조회 반영안: 대중교통 연결 구간을 실제로 조회해 늦어지는 일정만 시각을 늦춘 안입니다. "
                                 "승인할 때도 실제 조회값으로 규칙을 다시 검사합니다.")
            if _use == "실제 조회 반영안":
                proposal, approve_inst, approve_basis = _rq["proposal"], _rq["instance"], "transit_actual"
                rq_retimed = _rq["retimed"]
                msg = f"실제 조회 반영안입니다. 시각을 늦춘 요청 {len(_rq['retimed'])}건"
                if _rq["dropped"]:
                    msg += f", 시간창에 못 들어가 빠진 요청 {len(_rq['dropped'])}건({', '.join(_rq['dropped'])})은 표에 없습니다"
                st.caption(msg + ".")
        elif _rq_raw:
            st.warning("대중교통 구간 실제 확인에서 모든 구간이 확인되지 않았습니다. 아래 표는 대략값 시각입니다.")
        else:
            st.info("대중교통으로 이동하는 인력이 있습니다. 아래 표의 시각은 대략값입니다."
                    + ("" if field_mode() else " 승인 전에 위 '대중교통 구간 실제 확인'을 먼저 해 보세요."))

    # 담당자가 이 배정안을 처음 본 시점의 일정 버전. 그사이 다른 승인이 있으면 오래된 화면으로 보고 막는다(PRD 7장).
    seen_key = f"seen_version_{date}_{run_id}"
    current_version = _store.schedule_version(date)
    seen_version = st.session_state.setdefault(seen_key, current_version)
    confirmed_ids = {c["request_id"] for c in _store.confirmed(date)}

    if not proposal:
        st.warning("이 방식은 배정된 요청이 없습니다. 승인할 내용이 없습니다.")
    elif not d_sel["usable"]:
        st.error("이 방식은 계산에서 해를 찾지 못해 승인할 수 없습니다. 이전 계획(확정 일정)은 그대로입니다.")
    elif d_sel["rep"].violations:
        st.error("이 배정안은 하드 제약 위반이 있어 승인할 수 없습니다. 위반이 없는 배정안을 선택하세요.")
    else:
        if seen_version != current_version:
            st.warning("이 화면을 연 뒤에 일정이 바뀌었습니다(다른 승인·해제). "
                       "아래 '최신 일정으로 다시 보기'를 누른 뒤 결정해 주세요.")
            if st.button("최신 일정으로 다시 보기"):
                st.session_state[seen_key] = current_version
                st.rerun()
        # '모두 수락' 은 표의 기본값만 채운다. 실제 확정은 '승인 적용'을 눌러야 한다.
        fill_key = f"fill_{date}_{approve_algo}"
        fill = st.session_state.get(fill_key, "보류")
        st.markdown(
            "**이렇게 쓰세요**\n"
            "1. 표의 '**결정**' 칸을 두 번 눌러 **수락 / 거부 / 보류** 중 하나를 고릅니다. "
            "모두 괜찮으면 '**모두 수락으로 채우기**' 단추를 한 번 누르면 됩니다.\n"
            "2. 거부한 줄은 '**거부 사유**' 칸을 꼭 적습니다.\n"
            "3. 다른 인력이나 다른 시각으로 바꾸고 싶으면 그 줄을 '수락'으로 두고 "
            "'**바꿀 인력**' · '**바꿀 도착**' 칸을 고칩니다. 승인할 때 규칙을 다시 검사합니다.\n"
            "4. 아래 칸에 담당자 이름을 적고 '**승인 적용**' 단추를 누릅니다. 수락한 건만 확정됩니다.")
        b1, b2, _ = st.columns([1, 1, 1])
        if b1.button("모두 수락으로 채우기", help="표의 '결정'을 모두 '수락'으로 바꿉니다. "
                                              "거부할 건만 골라 바꾼 뒤 '승인 적용'을 누르세요."):
            st.session_state[fill_key] = "수락"
            st.rerun()
        if b2.button("모두 보류로 되돌리기"):
            st.session_state[fill_key] = "보류"
            st.rerun()
        req_by_id = {r["request_id"]: r for r in d_sel["inst"].requests}
        tmap = d_sel["inst"].travel
        prev = _store.previous_run(date, approve_algo, run_id)
        prev_map = {a["request_id"]: a for a in (prev["assignments"] if prev else [])}

        def _basis(req, a):
            """배정 근거(FR-25): 시간창 안 도착, 병원 예약 도착, 자격."""
            bits = [f"희망 {_hhmm(req['earliest_start_min'])}~{_hhmm(req['latest_start_min'])} 안 도착 {_hhmm(a['arrive_min'])}"]
            if req["service_type"] == "hospital_escort":
                to_h = tmap.get((req["home_node"], req["hospital_node"]))
                if to_h is not None:
                    bits.append(f"병원 도착 {_hhmm(a['arrive_min'] + round(to_h))} ≤ 예약 {_hhmm(req['appointment_min'])}"
                                f"−{req['arrival_buffer_min']}분")
            bits.append(f"자격 {SERVICE_KO[req['service_type']]}")
            return " · ".join(bits)

        def _vs_prev(rid, a):
            if rid in rq_retimed:
                return "실제 조회로 시각 늦춤"
            if prev is None:
                return "처음 계산"
            b = prev_map.get(rid)
            if b is None:
                return "새로 배정"
            if b["worker_id"] != a["worker_id"]:
                return f"인력 바뀜({worker_label(b['worker_id'], _wn)}→{worker_label(a['worker_id'], _wn)})"
            if int(b["arrive_min"]) != int(a["arrive_min"]):
                return f"시각 바뀜({_hhmm(b['arrive_min'])}→{_hhmm(a['arrive_min'])})"
            return "같음"

        from app._approval_rows import KEEP_WORKER
        from app._names import elder_label, elder_names, worker_label, worker_names
        _ben_names = elder_names(_store)
        _wn = worker_names(_store)

        def _ben_label(bid):
            return elder_label(bid, _ben_names)

        rows = []
        for a in proposal:
            req = req_by_id[a["request_id"]]
            done = a["request_id"] in confirmed_ids
            rows.append({
                "요청": a["request_id"],
                "대상자": _ben_label(req["beneficiary_id"]),
                "인력": worker_label(a["worker_id"], _wn),
                "도착 시각": _hhmm(a["arrive_min"]),
                "서비스": "병원동행" if req["service_type"] == "hospital_escort" else "가사지원",
                "지금 상태": "확정" if done else "확정 대기",
                "기존 대비": "확정됨(잠금)" if done else _vs_prev(a["request_id"], a),
                "근거": _basis(req, a),
                "결정": "보류" if done else fill,
                "거부 사유": "",
                "바꿀 인력": KEEP_WORKER,
                "바꿀 도착": "",
            })
        worker_ids = sorted(w["worker_id"] for w in d_sel["inst"].workers)

        edited = st.data_editor(
            pd.DataFrame(rows),
            width="stretch",
            hide_index=True,
            disabled=["요청", "대상자", "인력", "도착 시각", "서비스", "지금 상태", "기존 대비", "근거"],
            # 담당자가 가장 많이 만지는 '결정'을 앞쪽에 둔다(근거·수정 칸은 뒤로)
            column_order=["요청", "대상자", "인력", "도착 시각", "서비스", "지금 상태", "결정", "거부 사유",
                          "기존 대비", "근거", "바꿀 인력", "바꿀 도착"],
            column_config={
                "결정": st.column_config.SelectboxColumn(
                    "결정", options=["수락", "거부", "보류"], required=True, width="small"),
                "거부 사유": st.column_config.TextColumn(
                    "거부 사유", help="거부를 선택했다면 사유를 적어 주세요(필수)"),
                "바꿀 인력": st.column_config.SelectboxColumn(
                    "바꿀 인력", options=[KEEP_WORKER] + worker_ids, required=True, help="수락하면서 인력을 바꿀 때만 고릅니다. 승인할 때 다시 검사합니다."),
                "바꿀 도착": st.column_config.TextColumn(
                    "바꿀 도착", help="수락하면서 도착 시각을 바꿀 때만 13:10 형식으로 적습니다. 승인할 때 다시 검사합니다."),
            },
            key=f"editor_{date}_{approve_algo}_{fill}_{current_version}_{approve_basis or 'model'}",
        )
        if prev is not None:
            st.caption(f"'기존 대비'는 같은 날짜·방식의 바로 앞 계산(`{prev['run_id']}`)과 비교한 것입니다.")
        st.caption(f"계산 실행 ID `{run_id}` · 일정 버전 {current_version} · "
                   "'확정됨' 줄은 이미 확정되어 잠겨 있습니다(바꾸려면 아래에서 확정 해제).")

        cols = st.columns([1, 1, 3])
        apply_clicked = cols[0].button("승인 적용", type="primary")
        reset_clicked = cols[1].button("확정 초기화", help="실험용: 이 날짜의 확정을 모두 해제합니다. 기록은 남습니다.")
        approver = actor_input("승인자", where=cols[2], value=st.session_state.get("approver", "담당자"),
                                      label_visibility="collapsed", placeholder="승인자 이름")
        st.session_state["approver"] = approver

        if reset_clicked:
            _store.reset_date(date, actor=approver or "담당자")
            st.session_state[seen_key] = _store.schedule_version(date)
            st.session_state.pop(fill_key, None)
            st.success("이 날짜의 확정을 모두 해제했습니다(기록은 남습니다).")
            st.rerun()

        if apply_clicked:
            from app._approval_rows import parse_decisions
            # 담당자 수정(FR-26): 수락한 줄의 인력·도착을 바꿀 수 있다. 승인 트랜잭션이 검증기로 다시 검사한다.
            final_proposal, decisions, errors = parse_decisions(edited.to_dict("records"), proposal, confirmed_ids)
            modified = {a["request_id"]: a for a in final_proposal if a.get("modified")}
            if errors:
                for e in errors:
                    st.error(e)
            elif not decisions:
                st.info("결정한 항목이 없습니다. '수락' 또는 '거부'를 선택하세요.")
            else:
                # 같은 화면에서 같은 결정을 두 번 눌러도 한 번만 반영되도록(AT-08) 결정 내용으로 키를 만든다.
                idem = hashlib.sha256(json.dumps(
                    [date, run_id, approve_basis, seen_version, [(d.request_id, d.action, d.reason) for d in decisions],
                     sorted((k, v["worker_id"], v["arrive_min"]) for k, v in modified.items())],
                    ensure_ascii=False).encode()).hexdigest()
                if modified:
                    st.caption(f"담당자가 바꾼 {len(modified)}건을 포함해 규칙을 다시 검사합니다.")
                try:
                    res = _store.approve(date, approve_inst, final_proposal, decisions,
                                         expected_version=seen_version, actor=approver or "담당자",
                                         idempotency_key=idem, run_id=run_id, basis=approve_basis)
                except Exception as e:
                    st.error(f"승인 처리 중 오류: {e}")
                else:
                    if res.ok:
                        st.session_state[seen_key] = res.schedule_version
                        st.success(res.message)
                    else:
                        st.error(res.message)
                    if res.violations:
                        st.dataframe(pd.DataFrame(res.violations), width="stretch", hide_index=True)

    # 확정 내역(저장소)
    confirmed = _store.confirmed(date)
    if confirmed:
        st.markdown(f"**{date} 확정된 배정 {len(confirmed)}건** (일정 버전 {_store.schedule_version(date)})")
        cdf = pd.DataFrame(confirmed)[["request_id", "worker_id", "arrive_min", "actor", "run_id"]]
        cdf["arrive_min"] = cdf["arrive_min"].map(_hhmm)
        cdf["worker_id"] = cdf["worker_id"].map(lambda w: worker_label(w, worker_names(_store)))
        cdf = cdf.rename(columns={"request_id": "요청", "worker_id": "인력", "arrive_min": "도착 시각",
                                  "actor": "승인자", "run_id": "계산 실행 ID"})
        st.dataframe(cdf, width="stretch", hide_index=True)
        st.download_button("확정 내역 CSV 내려받기", cdf.to_csv(index=False).encode("utf-8-sig"),
                           file_name=f"confirmed-{date}.csv", mime="text/csv")
        with st.expander("확정 해제 (사유 필수)"):
            rel_id = st.selectbox("해제할 요청", [c["request_id"] for c in confirmed], key=f"rel_{date}")
            rel_reason = st.text_input("해제 사유", key=f"rel_reason_{date}")
            if st.button("확정 해제"):
                if not rel_reason.strip():
                    st.error("해제 사유를 입력해 주세요.")
                else:
                    _store.release(date, rel_id, actor=st.session_state.get("approver") or "담당자",
                                   reason=rel_reason.strip())
                    st.session_state[seen_key] = _store.schedule_version(date)
                    st.rerun()
    else:
        st.info("아직 확정된 배정이 없습니다. 위에서 '수락'을 선택하고 승인 적용을 누르세요.")
    st.caption("승인 기록은 이 앱의 저장소에 남아 새로고침해도 유지됩니다. "
               "배포 화면은 앱을 다시 켜면 처음 상태로 돌아갑니다(가상 데이터 시연용).")


# ── 기간 반복 실행 (FR-20) ───────────────────────────────────────────────
with st.expander("여러 날 한꺼번에 계산하기 (기간 반복 실행)"):
    st.caption("고른 날짜마다 그날의 확정 일정 잠금·인력 근무를 그대로 적용해 계산하고, 실행 기록을 남깁니다. "
               "결과는 '오늘의 현황'에서 날짜별 제안·미배정으로 보입니다. AI 최적화는 하루 약 8초 걸립니다.")
    p_dates = st.multiselect("날짜(최대 5일)", dates, max_selections=5, key="period_dates")
    p_algo = st.selectbox("방식", ["AI 최적화", "근거리", "신청순"], key="period_algo")
    if st.button("기간 계산", disabled=not p_dates):
        prow = []
        bar = st.progress(0.0)
        for i, d_ in enumerate(sorted(p_dates)):
            try:
                r_ = _compute(d_, p_algo)
                req_by = {q["request_id"]: q for q in r_["inst"].requests}
                prow.append({"날짜": d_, "계산 상태": STATUS_KO.get(r_["meta"]["status"], r_["meta"]["status"]),
                             "배정(건)": len(r_["assignments"]), "못 맡음(건)": len(r_["unassigned"]),
                             "제때 돌봄받은 어르신(명)": len({req_by[x["request_id"]]["beneficiary_id"]
                                                         for x in r_["assignments"]}),
                             "규칙 위반(건)": len(r_["rep"].violations),
                             "배정안으로 사용": "가능" if r_["usable"] and not r_["rep"].violations else "불가",
                             "실행 ID": r_["run_id"]})
            except Exception as e:      # 한 날짜가 실패해도 나머지는 계산하고, 실패를 숨기지 않는다
                prow.append({"날짜": d_, "계산 상태": f"오류: {e}"})
            bar.progress((i + 1) / len(p_dates))
        st.dataframe(pd.DataFrame(prow), hide_index=True, width="stretch")


# ── 병원동행 대중교통 참고 시간(FR-49, AT-06·21·26) ─────────────────────────
@st.cache_data(show_spinner=False)
def _transit_rows(stamp: str) -> list[dict]:
    from adapters import transit
    from planner.data import load_travel
    t = transit.load_cache(ROOT / "data" / "raw")
    if t is None or t.empty:
        return []
    travel = load_travel(ROOT / "data" / "processed", set(t["from_id"]) | set(t["to_id"]), escort="car")
    rows = []
    for r in t.to_dict("records"):
        r = {k: (None if isinstance(v, float) and pd.isna(v) else v) for k, v in r.items()}
        car = travel.get((r["from_id"], r["to_id"]))
        m, why = transit.display_minutes(r, car)
        rows.append({"요청": r.get("request_id"), "병원까지 자동차(분)": round(car) if car else None,
                     "대중교통(분)": round(r["duration_seconds"] / 60) if r.get("duration_seconds") else None,
                     "화면에 쓸 시간(분)": round(m) if m else None, "설명": why,
                     "조회 시각": str(r.get("fetched_at", ""))[:16].replace("T", " ")})
    return rows


with st.expander("병원동행: 대중교통으로 가면? (참고, ODsay 표본)"):
    _tf = ROOT / "data" / "raw" / "transit_sample.csv"
    _tr = _transit_rows(_data_stamp() + (str(_tf.stat().st_mtime) if _tf.exists() else ""))
    if not _tr:
        st.info("저장된 대중교통 조회가 없습니다. `python -m adapters.fetch transit` 로 표본을 받으면 여기에 보입니다.")
    else:
        st.dataframe(pd.DataFrame(_tr), width="stretch", hide_index=True)
        st.caption("처음 받은 대중교통 표본(5건)입니다. 지금 배정 계산은 병원동행 집↔병원을 전체 구간 대중교통 조회값"
                   "(escort_travel.csv)으로 계산하며, 이 표의 숫자는 배정에 직접 쓰지 않습니다. ODsay는 출발 시각을 받지 않아 "
                   "'시간 기준 미지정'이고, 미래 서비스일의 확정 시간이 아닙니다. 대중교통 조회가 실패하면(가까워서 경로 없음 등) "
                   "0분으로 두지 않고 자동차 시간으로 대체해 그렇게 적습니다.")
