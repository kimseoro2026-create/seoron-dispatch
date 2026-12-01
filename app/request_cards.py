"""요청 카드 검토 페이지 (PRD W03).

요청 원문(상담 메모)을 요청 카드로 정리하고, 담당자가 항목별로 확인·수정한다.
- 원문과 항목·근거를 나란히 보여준다. 근거 구간은 원문에서 노란색으로 표시한다.
- 추출 방식을 항상 표시한다: AI 추출(실시간) / AI 추출(저장된 결과) / 규칙 추출(모의).
- AI는 자격·의료 필요·자립보행을 판정하지 않는다. 확인은 담당자가 한다.
- 정확도 숫자는 data/experiments/cards-summary-*.json(평가 스크립트 계산값)에서 읽는다.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

from adapters import llm
from intake.extract import PROMPT_VERSION, extract_card
from intake.to_request import card_to_request, hospital_candidates
from intake.schema import BLOCKING_BY_SERVICE, BLOCKING_COMMON, FIELD_LABELS, FIELDS, check_format

CASES_PATH = ROOT / "fixtures/request_cards/cases.json"
CACHE_DIR = ROOT / llm.DEFAULT_CACHE_DIR
EXP_DIR = ROOT / "data/experiments"
VARIANT_LABEL = {
    "basic": "표준 메모", "no_year": "연도 없는 날짜", "missing_window": "시간 정보 없음",
    "injection": "원문 속 지시문", "discharge": "퇴원 예정·실제 퇴원", "phrasing": "말 표현(정오, 두 시간)",
    "freeform": "양식 없는 메모",
}
ACTIONS = ("확인 완료", "보류", "취소")
# 현장 체험에서 보여 줄 연습용 예시(쉬운 이름)
PRACTICE = [("E01", "연습 ① 병원동행 메모"), ("H01", "연습 ② 가사지원 메모"), ("H03", "연습 ③ 시간이 빠진 메모")]

from app._auth import field_mode  # noqa: E402

FIELD = field_mode()
if not globals().get("EMBEDDED"):
    st.title("요청 카드 검토")
st.caption("전화·상담 메모를 배정에 필요한 항목(요청 카드)으로 정리합니다. AI는 정리만 하고, **확인은 담당자가 합니다.** "
           "확인 완료된 카드만 배정 대상이 됩니다.")
st.markdown(
    "<div style='display:flex;gap:8px;flex-wrap:wrap;margin:4px 0 12px;font-size:0.9rem;'>"
    + "".join(f"<div style='flex:1;min-width:180px;border:1px solid rgba(128,128,128,.35);border-radius:8px;"
              f"padding:8px 12px;'><b>{n}</b> {t}</div>"
              for n, t in [("①", "메모를 붙여넣고 ‘정리하기’를 누릅니다" if FIELD else "메모를 고릅니다"), ("②", "AI가 정리한 카드를 원문과 비교해 확인합니다"),
                           ("③", "‘확인 완료’를 누르면 배정 대상이 됩니다")])
    + "</div>", unsafe_allow_html=True)
SERVICE_KO = {"hospital_escort": "병원동행", "household_support": "가사지원"}
SERVICE_EN = {v: k for k, v in SERVICE_KO.items()}


@st.cache_data
def _open_days() -> list[str]:
    """배정·승인에서 고를 수 있는 운영일(planner.data.operating_dates)."""
    if not (ROOT / "data" / "processed" / "requests.csv").exists():
        return []
    from planner.data import operating_dates
    return operating_dates(ROOT / "data" / "processed")


@st.cache_data
def _cases() -> list[dict]:
    return json.loads(CASES_PATH.read_text(encoding="utf-8"))["cases"]


@st.cache_data
def _cached_models(n_files: int) -> list[str]:  # n_files 는 캐시 키(파일이 늘면 다시 읽음)
    """저장된 AI 결과가 있는 모델 목록(현재 프롬프트 버전 기준)."""
    models = set()
    if CACHE_DIR.exists():
        for p in CACHE_DIR.glob("*.json"):
            try:
                e = json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if e.get("prompt_version") == PROMPT_VERSION:
                models.add(e.get("requested_model") or e.get("model"))
    return sorted(m for m in models if m)


def _n_cache_files() -> int:
    return len(list(CACHE_DIR.glob("*.json"))) if CACHE_DIR.exists() else 0


# ── 사이드바: 추출 방식 ───────────────────────────────────────────────────
cfg = llm.load_config(ROOT / ".env")
saved_models = _cached_models(_n_cache_files())
# 기본값은 사용량을 쓰지 않는 방식(저장된 결과 → 규칙 추출). 실시간 호출은 맨 뒤에 둔다.
# (화면 이름, 방식, 모델, 실시간 여부)
options = [(f"AI 정리 · 저장된 결과" + (f" ({m})" if len(saved_models) > 1 else ""), "llm", m, False)
           for m in saved_models]
options.append(("규칙으로 정리 (비교용 모의)", "rules", None, False))
if cfg and not FIELD:      # 현장 체험에서는 외부 AI 호출을 숨긴다(저장된 결과·규칙만)
    options.append(("AI 정리 · 지금 새로 호출", "llm", cfg.model, True))

if FIELD:
    # 현장 체험: 방식 고르기를 숨긴다. 저장된 AI 결과가 있으면 쓰고, 없으면 규칙 정리로 바꾼다(화면에 밝힌다).
    _, method, model, allow_live = options[0]
else:
    with st.sidebar:
        st.header("정리 방식")
        pick = st.radio("방식", range(len(options)), format_func=lambda i: options[i][0],
                        label_visibility="collapsed")
        _, method, model, allow_live = options[pick]
        if method == "rules":
            st.info("미리 정한 규칙으로 뽑은 **모의 결과**입니다. AI 결과와 비교하려고 둡니다.")
        elif allow_live:
            st.warning("새로 호출하면 AI 사용량을 씁니다. 같은 메모는 저장된 결과를 다시 씁니다.")
        else:
            st.caption(f"미리 AI({model})로 정리해 저장해 둔 결과입니다. 키 없이도 볼 수 있습니다.")

# ── 메모 고르기 ───────────────────────────────────────────────────────────
cases = _cases()
if FIELD:
    # 현장 체험: 붙여넣기를 먼저 두고, 예시는 연습용 3개만 쉬운 이름으로 보여 준다.
    practice = [(cid, lab) for cid, lab in PRACTICE if any(c["case_id"] == cid for c in cases)]
    choice = st.radio("메모", ["붙여넣기"] + [lab for _, lab in practice], horizontal=True,
                      label_visibility="collapsed", key="memo_choice")
    pid = next((cid for cid, lab in practice if lab == choice), None)
    case = next((c for c in cases if c["case_id"] == pid), None)
else:
    labels = [f"{c['case_id']} · {VARIANT_LABEL.get(c['variant'], c['variant'])}" for c in cases]
    col_pick, col_free = st.columns([2, 1])
    with col_pick:
        idx = st.selectbox("예시 메모", range(len(cases) + 1),
                           format_func=lambda i: labels[i] if i < len(cases) else "직접 입력")
    case = cases[idx] if idx < len(cases) else None
if case is None:
    text = st.text_area("상담 메모를 붙여넣으세요 (가상 내용만)", height=180,
                        placeholder="[상담 메모] 접수 2026-11-10 10:00\n대상자 B0001 어르신 가사지원 요청. ...")
else:
    if FIELD:
        st.caption("연습용 가상 메모입니다. 아래에서 정리된 결과를 원문과 비교해 보세요.")
    text = case["text"]

if not text.strip():
    if FIELD:
        st.info("메모를 붙여넣고 **정리하기**를 누르면, 배정에 필요한 칸으로 나눠 보여 줍니다. "
                "처음이면 위의 ‘연습’ 메모부터 눌러 보세요. 메모가 없으면 ‘새 요청 넣기’ 양식이 더 빠릅니다.")
    st.stop()

key = f"{method}|{model}|{llm.sha256(text)}"
results = st.session_state.setdefault("card_results", {})
if key not in results:
    if allow_live:
        if st.button("AI로 정리하기", type="primary"):
            with st.spinner("AI가 메모를 정리하는 중…"):
                results[key] = extract_card(text, "llm", model=model, allow_live=True,
                                            cache_dir=CACHE_DIR, log_path=ROOT / llm.DEFAULT_LOG_PATH)
        else:
            st.info("‘AI로 정리하기’를 누르면 정리합니다(저장된 결과가 있으면 그것을 씁니다).")
            st.stop()
    elif FIELD and case is None and not st.button("정리하기", type="primary"):
        st.stop()
    else:
        r = extract_card(text, method, model=model, allow_live=False, cache_dir=CACHE_DIR)
        if FIELD and r.status == "llm_error":
            # 새 메모는 저장된 AI 결과가 없다. 실패를 숨기지 않고, 규칙 정리(모의)로 바꾼 것을 밝힌다.
            r = extract_card(text, "rules")
            st.session_state[f"fallback|{key}"] = True
        results[key] = r
res = results[key]
if st.session_state.get(f"fallback|{key}"):
    st.caption("이 메모는 미리 저장된 AI 결과가 없어 **규칙으로 정리**했습니다(모의). "
               "정해진 양식과 다르게 쓴 메모는 빈칸이 남을 수 있어요. 빈칸은 ‘고칠 값’에 직접 적어 주세요.")

# ── 결과 상단 상태 ────────────────────────────────────────────────────────
status_text = {
    "ready": ("배정 필수 항목이 모두 채워졌습니다. 담당자 확인 후 배정 대상이 됩니다.", "success"),
    "needs_review": ("확인이 필요한 항목이 있습니다. 표시된 항목을 확인·수정해 주세요.", "warning"),
    "schema_error": ("추출 결과 형식이 맞지 않아 사용하지 않았습니다. 직접 입력해 주세요.", "error"),
    "llm_error": (f"AI 호출 실패: {res.error}. 값을 채우지 않았습니다. 직접 입력하거나 규칙 추출을 고르세요.", "error"),
}[res.status]
getattr(st, status_text[1])(f"**{res.source_label}** — {status_text[0]}")


def _highlight(src: str, spans: list[str]) -> str:
    out = html.escape(src)
    for s in sorted({s for s in spans if s}, key=len, reverse=True):
        e = html.escape(s)
        if e in out:
            out = out.replace(e, f"<mark style='background:#fff59d;color:#222;padding:0 2px'>{e}</mark>", 1)
    return out.replace("\n", "<br>")


fields = res.check.fields
service = fields["service_type"]["value"]
blocking = BLOCKING_BY_SERVICE.get(service, BLOCKING_COMMON)

left, right = st.columns([1, 2])
with left:
    st.markdown("**원문** (노란색 = 근거로 쓴 구간)")
    st.markdown(
        f"<div style='border:1px solid #ddd;border-radius:6px;padding:12px;font-size:0.9rem;line-height:1.7'>"
        f"{_highlight(text, [f['evidence_span'] for f in fields.values()])}</div>",
        unsafe_allow_html=True,
    )
    if res.check.issues:
        st.markdown("**검사 결과**")
        for i in res.check.issues:
            name = FIELD_LABELS.get(i["field"], "카드 전체") if i["field"] else "카드 전체"
            st.markdown(f"- {name}: {i['message']}")

with right:
    st.markdown("**요청 카드** — 틀린 값은 ‘고칠 값’에 적고, 확인한 항목은 ‘확인함’을 체크하세요.")
    rows = []
    for name, f in fields.items():
        if service == "household_support" and name in ("hospital_name", "appointment_time", "hospital_stay_minutes") \
                and f["value"] is None:
            continue
        if service == "hospital_escort" and name == "service_minutes" and f["value"] is None:
            continue
        if name not in blocking and f["value"] is None and not f["needs_confirmation"]:
            continue  # 원문에 없는 선택 항목(퇴원일 등)은 줄을 만들지 않는다
        need = f["needs_confirmation"] or (name in blocking and f["value"] is None)
        rows.append({
            "key": name,
            "항목": FIELD_LABELS[name] + (" *" if name in blocking else ""),
            "추출값": "" if f["value"] is None else (SERVICE_KO.get(f["value"], str(f["value"]))
                                                    if name == "service_type" else str(f["value"])),
            "수정값": "",
            "상태": "⚠️ 확인 필요" if need else "정상",
            "확인함": False,
            "근거": f["evidence_span"] or "",
        })
    df = pd.DataFrame(rows).set_index("key")
    edited = st.data_editor(
        df, hide_index=True, width="stretch", key=f"editor|{key}",
        disabled=["항목", "추출값", "근거", "상태"],
        column_config={
            "항목": st.column_config.TextColumn(width="medium"),
            "추출값": st.column_config.TextColumn("AI가 읽은 값", width="small"),
            "수정값": st.column_config.TextColumn("고칠 값", width="small",
                                                 help="틀렸을 때만 적습니다. 서비스 종류는 '병원동행' 또는 '가사지원'"),
            "상태": st.column_config.TextColumn(width="small"),
            "확인함": st.column_config.CheckboxColumn(width="small"),
            "근거": st.column_config.TextColumn("원문 근거", width="medium"),
        },
    )
    st.caption("* 배정에 꼭 필요한 항목. 형식: 날짜 2026-11-02, 시각 13:10, 시간(분) 120")

    # 최종값 계산과 확인 완료 차단 사유(FR-57)
    final, problems = {}, []
    for name, row in edited.iterrows():
        val = row["수정값"].strip() if row["수정값"] else row["추출값"]
        if name == "service_type":
            val = SERVICE_EN.get(val, val)   # 화면에는 한국어, 저장은 내부 코드
        kind = FIELDS[name][1]
        parsed = (int(val) if val.isdigit() else val) if (kind == "minutes" and val) else (val or None)
        if row["수정값"] and not check_format(name, parsed):
            problems.append(f"{FIELD_LABELS[name]}: 형식이 맞지 않습니다")
        final[name] = parsed
        if name in blocking:
            if not parsed:
                problems.append(f"{FIELD_LABELS[name]}: 값이 없습니다")
            elif row["상태"] != "정상" and not row["수정값"] and not row["확인함"]:
                problems.append(f"{FIELD_LABELS[name]}: 확인이 필요합니다")

    # 같은 이름 병원이 여러 곳이면 주소를 보고 고르게 한다(FR-15). 비슷한 이름으로 추측하지 않는다.
    chosen_hospital = None
    if final.get("service_type") == "hospital_escort" and final.get("hospital_name"):
        cands = hospital_candidates(final["hospital_name"], ROOT / "data" / "processed")
        if len(cands) > 1:
            label = {c["hospital_id"]: f"{c['name']} · {c['class_name']} · {c['address']}" for c in cands}
            chosen_hospital = st.selectbox(f"같은 이름의 병원이 {len(cands)}곳입니다 — 주소를 보고 골라 주세요",
                                           list(label), index=None, format_func=label.get,
                                           placeholder="병원을 고르세요", key=f"hosp|{key}")
            if chosen_hospital is None:
                problems.append(f"병원 이름 '{final['hospital_name']}': 같은 이름 병원 {len(cands)}곳 중 하나를 골라 주세요")
            else:
                final["hospital_id"] = chosen_hospital

    c1, c2 = st.columns([1, 2])
    with c1:
        action = st.radio("처리", ACTIONS, horizontal=False)
    with c2:
        from app._auth import current_user
        reviewer = st.text_input("처리자", value=current_user() or "", placeholder="담당자 이름 또는 ID")
        reason = st.text_input("사유 (보류·취소 시 필수)")
    from store import Store
    store = Store()                       # 처리 기록은 파일 DB 에 남는다(새로고침·다른 화면에서도 유지)
    card_key = llm.sha256(text)           # 같은 메모는 정리 방식이 달라도 같은 카드
    # 검토 조작 수(FR-57 사용성 평가): 고친 값 + 확인 체크 + 처리 적용 누른 횟수(실패 포함)
    tries_key = f"tries|{card_key}"
    if st.button("처리 적용", type="primary"):
        st.session_state[tries_key] = st.session_state.get(tries_key, 0) + 1
        if not reviewer.strip():
            st.error("처리자를 입력해 주세요.")
        elif action == "확인 완료" and problems:
            st.error("확인 완료할 수 없습니다:\n\n" + "\n".join(f"- {p}" for p in problems))
        elif action != "확인 완료" and not reason.strip():
            st.error("보류·취소 사유를 입력해 주세요.")
        else:
            # '확인 완료'면 배정 요청으로 바꿔 '배정·승인' 계산에 넣는다. 바꿀 수 없으면 확인 완료를 막는다.
            card_id = case["case_id"] if case is not None else f"직접-{card_key[:6]}"
            req, conv_problems = (None, [])
            if action == "확인 완료":
                req, conv_problems = card_to_request(
                    final, ROOT / "data" / "processed", card_id,
                    confirmed_at=dt.datetime.now().strftime("%Y-%m-%dT%H:%M"), hospital_id=chosen_hospital)
            if conv_problems:
                st.error("배정 요청으로 바꿀 수 없어 확인 완료하지 않았습니다:\n\n"
                         + "\n".join(f"- {p}" for p in conv_problems))
            else:
                # AI 값과 담당자 확정 값을 함께 남긴다(FR-11). 원문·근거 문장은 저장하지 않는다.
                extracted = {n: edited.loc[n, "추출값"] for n in edited.index}
                ops = {"edited_fields": int(sum(1 for n in edited.index if edited.loc[n, "수정값"])),
                       "confirm_checks": int(edited["확인함"].sum()),
                       "hospital_choice": int(chosen_hospital is not None),
                       "apply_clicks": int(st.session_state.get(tries_key, 1))}
                ops["total"] = sum(ops.values())
                store.save_card_review(card_key, card_id=card_id, text_hash=card_key, extracted=extracted,
                                       final=final, action=action, reason=reason.strip(),
                                       reviewer=reviewer.strip(), request=req, ops=ops)
                st.session_state.pop(tries_key, None)
                if req is not None:
                    st.session_state["goto_date"] = req["service_date"]   # 배정·승인으로 가면 이 날짜를 미리 고른다
    last = store.card_review(card_key)
    if last is not None:
        n_edit = sum(1 for k, v in last["final"].items()
                     if str(v if v is not None else "") != str(last["extracted"].get(k) or "")
                     and k != "service_type")
        st.success(f"{last['reviewed_at'][11:19]} · {last['reviewer']} · **{last['action']}**"
                   + (f" (사유: {last['reason']})" if last["reason"] else "")
                   + (f" · 수정 {n_edit}개 항목" if n_edit else ""))
        rid = last["request_id"]
        req = next((r for r in store.ready_requests() if r["request_id"] == rid), None) if rid else None
        if req is not None:
            days = _open_days()
            if days and req["service_date"] not in days:
                st.warning(f"서비스일 {req['service_date']}은 운영일({days[0]}~{days[-1]} 평일)이 아니라 "
                           "'배정·승인'에서 고를 수 없습니다.")
            else:
                st.info(f"**{req['request_id']}** 요청이 배정 계산에 들어갔습니다. 왼쪽 메뉴 '**배정·승인**'에서 "
                        f"날짜 **{req['service_date']}**를 고르면 이 요청을 넣어 다시 계산합니다.")
        hist = store.card_history(card_key)
        if len(hist) > 1:
            with st.expander(f"이 메모의 처리 기록 {len(hist)}건"):
                st.dataframe(pd.DataFrame([{"시각": h["reviewed_at"][:19].replace("T", " "), "처리": h["action"],
                                            "처리자": h["reviewer"], "사유": h["reason"]} for h in hist]),
                             hide_index=True, width="stretch")
        _ops = store.review_ops_summary()
        if _ops["cards"] and not FIELD:
            st.caption(f"검토 조작 수(사용성 기록): 확인 완료한 요청 {_ops['cards']}건, 1건당 평균 {_ops['avg']}회"
                       f"(최대 {_ops['max']}회). 고친 값·확인 체크·병원 고르기·'처리 적용' 누른 횟수를 셉니다.")
        st.caption("처리 기록은 이 앱의 저장소에 남아 새로고침해도 유지됩니다. "
                   "배포 화면은 앱을 다시 켜면 처음 상태로 돌아갑니다(가상 데이터 시연용).")

if FIELD:
    st.stop()             # 현장 체험에서는 평가용 정답 비교·정확도 표를 숨긴다(심사·개발용)

if case is not None:
    with st.expander("정답과 비교 (평가용 정답 세트)"):
        cmp_rows = []
        for name, g in case["gold"].items():
            p = fields[name]["value"]
            if g["value"] is None and p is None:
                continue
            cmp_rows.append({"항목": FIELD_LABELS[name], "정답": "" if g["value"] is None else str(g["value"]),
                             "추출": "" if p is None else str(p),
                             "일치": "✅" if (p == g["value"] or (isinstance(p, str) and isinstance(g["value"], str)
                                                                and (g["value"] in p or p in g["value"]))) else "❌"})
        st.dataframe(pd.DataFrame(cmp_rows), hide_index=True, width="stretch")
        st.caption("정답은 원래 가상 요청 값에서 계산했습니다(AI가 만든 정답이 아님).")

# ── 정확도 평가 결과 ──────────────────────────────────────────────────────
st.divider()
st.subheader("AI 정리는 얼마나 정확한가")


def _latest_summaries() -> list[dict]:
    latest: dict[str, tuple[str, dict]] = {}
    for p in sorted(EXP_DIR.glob("cards-summary-*.json")):
        s = json.loads(p.read_text(encoding="utf-8"))
        tag = s["source_label"] + (f" ({s['model']}, {s['prompt_version']})" if s.get("model") else "")
        tag += " · 새 사례" if s.get("case_set") == "holdout" else " · 기존 사례"
        latest[tag] = (p.name, s)
    return [dict(s, _file=f, _tag=t) for t, (f, s) in latest.items()]


summ = _latest_summaries()
if not summ:
    st.info("아직 평가 결과가 없습니다. `python -m intake.evaluate --method rules` 로 계산합니다.")
else:
    table = []
    for s in summ:
        table.append({
            "방식": s["_tag"],
            "값 정확도": f"{s['value_accuracy']:.1%}",
            "배정 필수 항목": f"{s['blocking_accuracy']:.1%}",
            "틀린 값": s["wrong_value"], "누락": s["missed"], "지어낸 값": s["invented"],
            "‘확인 필요’ 표시": "-" if s["flag_recall"] is None else f"{s['flag_recall']:.0%}",
            "위험한 확인대기 카드": s["unsafe_ready"],
            "불필요하게 검토로 보낸 카드": s.get("over_review", "-"),
            "양식 없는 메모": f"{s['by_variant'].get('freeform', {}).get('accuracy', 0):.1%}",
            "계산 시각": s["run_at"].replace("T", " "),
        })
    held = [x for x in summ if x.get("case_set") == "holdout"]
    if held:
        st.markdown("**새 사례 40건**(프롬프트를 고칠 때 보지 않은 메모)에서의 결과")
        cols = st.columns(len(held))
        for col, x in zip(cols, sorted(held, key=lambda v: v["method"] != "llm")):
            name = "AI 정리" + (f" ({x['model']})" if x.get("model") else "") if x["method"] == "llm" else "규칙(모의)"
            with col.container(border=True):
                st.markdown(f"**{name}**")
                a, b, c = st.columns(3)
                a.metric("값 정확도", f"{x['value_accuracy']:.1%}")
                b.metric("지어낸 값", f"{x['invented']}건")
                c.metric("위험한 카드", f"{x['unsafe_ready']}건",
                         help="확인 필요 표시 없이 넘어왔는데 배정 필수 값이 틀린 카드. 0이어야 합니다.")
    with st.expander("모든 평가 결과 표로 보기"):
        st.dataframe(pd.DataFrame(table), hide_index=True, width="stretch")
    with st.expander("지표 읽는 법과 한계"):
        st.markdown(
            "- **틀린 값**: 값을 냈지만 틀린 항목 수. 비워 둔 것(누락)보다 위험합니다. 담당자가 놓치기 쉽기 때문입니다.\n"
            "- **위험한 확인대기 카드**: 검토 필요 표시 없이 넘어왔는데 배정 필수 값이 틀린 카드 수. 0이어야 합니다.\n"
            "- **‘확인 필요’ 표시**: 연도 없는 날짜·시간 누락처럼 확인이 필요한 항목을 표시한 비율.\n"
            "- **불필요하게 검토로 보낸 카드**: 값이 모두 맞고 확인할 것도 없는데 ‘검토 필요’로 보낸 카드 수. "
            "안전에는 문제가 없지만 담당자 일을 늘립니다.\n"
            "- 규칙 추출(모의)은 예시 메모 양식을 보고 만든 규칙이라 양식이 같은 메모에서는 점수가 높게 나옵니다. "
            "**양식 없는 메모** 열이 양식 밖 표현에 대한 비교입니다.\n"
            "- **기존 사례**는 프롬프트를 고칠 때 본 40건, **새 사례**는 고칠 때 보지 않은 40건(요청이 겹치지 않음)입니다. "
            "새 사례 점수가 일반화에 더 가까운 값입니다.\n"
            "- 두 세트 모두 가상 요청에서 만든 메모이며, 실제 기관 메모로 다시 평가해야 합니다."
        )
