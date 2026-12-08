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
import io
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
VARIANT_LABEL = {
    "basic": "표준 메모", "no_year": "연도 없는 날짜", "missing_window": "시간 정보 없음",
    "injection": "원문 속 지시문", "discharge": "퇴원 예정·실제 퇴원", "phrasing": "말 표현(정오, 두 시간)",
    "freeform": "양식 없는 메모",
}
ACTIONS = ("확인 완료", "보류", "취소")
# 현장 체험에서 보여 줄 연습용 예시(쉬운 이름)
PRACTICE = [("E01", "연습 ① 병원동행 메모"), ("H01", "연습 ② 가사지원 메모"), ("H03", "연습 ③ 시간이 빠진 메모")]

from app._auth import actor_input, field_mode  # noqa: E402

FIELD = field_mode()
if not globals().get("EMBEDDED"):
    st.title("요청 카드 검토")
_TIP = ("전화·상담 메모를 배정에 필요한 항목(요청 카드)으로 정리합니다. AI는 정리만 하고, 확인은 담당자가 합니다. "
        "확인 완료된 카드만 배정 대상이 됩니다.")
st.markdown(f"<div style='margin:2px 0 12px;color:#4b5563;font-size:0.92rem;'>{html.escape(_TIP)}</div>",
            unsafe_allow_html=True)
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

# ── 메모 넣기: 붙여넣기 / CSV 파일 올리기 ────────────────────────────────
cases = _cases()
results = st.session_state.setdefault("card_results", {})


def _key(t: str) -> str:
    return f"{method}|{model}|{llm.sha256(t)}"


def _extract(t: str, live: bool = False):
    """메모 하나를 정리해 results 에 넣는다. 저장된 AI 결과가 없으면 규칙 정리(모의)로 바꾸고 밝힌다."""
    k = _key(t)
    if live:
        r = extract_card(t, "llm", model=model, allow_live=True,
                         cache_dir=CACHE_DIR, log_path=ROOT / llm.DEFAULT_LOG_PATH)
    else:
        r = extract_card(t, method, model=model, allow_live=False, cache_dir=CACHE_DIR)
        if r.status == "llm_error":
            r = extract_card(t, "rules")
            st.session_state[f"fallback|{k}"] = True
    results[k] = r
    return r


def _csv_memos(file) -> tuple[list[str], str | None]:
    """올린 CSV 에서 메모 글 목록을 꺼낸다. (메모 목록, 문제 설명)"""
    raw = file.getvalue()
    df = None
    for enc in ("utf-8-sig", "cp949"):
        try:
            df = pd.read_csv(io.BytesIO(raw), encoding=enc, dtype=str)
            break
        except (UnicodeDecodeError, pd.errors.ParserError, pd.errors.EmptyDataError):
            continue
    if df is None or df.empty:
        return [], "CSV 파일을 읽지 못했습니다. 글자 형식(UTF-8)과 내용을 확인해 주세요."
    names = {str(c).strip().lower(): c for c in df.columns}
    col = next((names[n] for n in ("메모", "상담 메모", "상담메모", "원문", "내용", "memo", "text") if n in names), None)
    if col is None:      # 이름이 맞는 열이 없으면 글이 가장 긴 열을 쓴다
        col = max(df.columns, key=lambda c: df[c].fillna("").str.len().mean())
    memos = [str(v).strip() for v in df[col].fillna("") if str(v).strip()]
    if not memos:
        return [], f"'{col}' 열에 메모 글이 없습니다."
    return memos, None


case = None
if FIELD:
    # 현장 체험: 붙여넣기를 먼저 두고, 예시는 연습용 3개만 쉬운 이름으로 보여 준다.
    practice = [(cid, lab) for cid, lab in PRACTICE if any(c["case_id"] == cid for c in cases)]
    choice = st.radio("메모", ["붙여넣기"] + [lab for _, lab in practice], horizontal=True,
                      label_visibility="collapsed", key="memo_choice")
    pid = next((cid for cid, lab in practice if lab == choice), None)
    case = next((c for c in cases if c["case_id"] == pid), None)
    if case is None:
        text = st.text_area("상담 메모를 붙여넣으세요 (가상 내용만)", height=180)
    else:
        st.caption("연습용 가상 메모입니다. 아래에서 정리된 결과를 원문과 비교해 보세요.")
        text = case["text"]
    src = "paste"
else:
    _how = ["전화·상담 메모 한 건을 칸에 붙여넣고 ‘AI로 정리하기’를 누릅니다. 정리된 요청 카드를 원문과 비교해 "
            "확인한 뒤 ‘처리 적용’을 누릅니다.",
            "메모 여러 건을 한 번에 올립니다. 한 줄에 메모 하나씩 ‘메모’ 열에 적은 CSV 파일(UTF-8)을 올리고 "
            "‘AI로 모두 정리하기’를 누릅니다. 표에서 메모를 하나씩 골라 확인합니다."]
    # 선택지 옆 ? 에 마우스를 올리면 설명이 뜬다(2026-12-08 사용자 요청)
    st.markdown("<style>" + "".join(
        f"div.st-key-memo_src [role='radiogroup'] > div:nth-child({i + 1}){{position:relative;overflow:visible;}}"
        f"div.st-key-memo_src [role='radiogroup'] > div:nth-child({i + 1})::after{{content:'?';display:inline-flex;"
        "align-items:center;justify-content:center;width:17px;height:17px;margin-left:6px;border-radius:50%;"
        "background:#eef0f3;color:#5b6475;font-size:0.72rem;font-weight:700;cursor:help;}"
        f"div.st-key-memo_src [role='radiogroup'] > div:nth-child({i + 1}):hover::before{{content:'{t}';"
        "position:absolute;z-index:1000;left:0;top:130%;width:320px;background:#1f2937;color:#fff;"
        "font-size:0.8rem;font-weight:400;line-height:1.5;padding:9px 11px;border-radius:8px;white-space:normal;}"
        for i, t in enumerate(_how)) + "</style>", unsafe_allow_html=True)
    src = st.radio("메모 넣는 방법", ["메모 붙여넣기", "CSV 파일 올리기"], horizontal=True,
                   label_visibility="collapsed", key="memo_src")
    if src == "메모 붙여넣기":
        text = st.text_area("상담 메모 (가상 내용만)", height=180, key="memo_paste")
    else:
        up = st.file_uploader("상담 메모 CSV 파일", type=["csv"], key="memo_csv")
        text = ""
        if up is not None:
            memos, err = _csv_memos(up)
            if err:
                st.error(err)
                st.stop()
            done = [_key(m) in results for m in memos]
            hc1, hc2 = st.columns([3, 1.2], vertical_alignment="center")
            with hc1:
                st.markdown(f"**{up.name}** · 메모 {len(memos)}건 · 정리됨 {sum(done)}건")
            with hc2:
                if st.button("AI로 모두 정리하기", type="primary", width="stretch", disabled=all(done),
                             key="memo_all"):
                    with st.spinner("메모를 정리하는 중…"):
                        for m, d in zip(memos, done):
                            if not d:
                                _extract(m, live=allow_live)
                    st.rerun()
            tbl = pd.DataFrame([{"번호": i + 1, "메모 첫 줄": m.splitlines()[0][:60],
                                 "정리": "정리됨" if d else "아직"} for i, (m, d) in enumerate(zip(memos, done))])
            ev = st.dataframe(tbl, hide_index=True, width="stretch", on_select="rerun",
                              selection_mode="single-row", key=f"memo_tbl|{llm.sha256(''.join(memos))[:8]}",
                              column_config={"번호": st.column_config.NumberColumn(width="small"),
                                             "정리": st.column_config.TextColumn(width="small")})
            sel = ev.selection.get("rows") if ev is not None else None
            if sel:
                text = memos[sel[0]]
            else:
                st.caption("검토할 메모를 표에서 고르세요.")
                st.stop()
    # 붙여넣은 글이 평가용 정답 세트 메모와 같으면 그 사례로 다룬다(카드 번호·정답 비교 유지).
    case = next((c for c in cases if c["text"].strip() == text.strip()), None) if text.strip() else None

if not text.strip():
    if FIELD:
        st.info("메모를 붙여넣고 **정리하기**를 누르면, 배정에 필요한 칸으로 나눠 보여 줍니다. "
                "처음이면 위의 ‘연습’ 메모부터 눌러 보세요. 메모가 없으면 ‘요청 접수’ 양식이 더 빠릅니다.")
    st.stop()

key = _key(text)
if key not in results:
    if FIELD:
        if case is None and not st.button("정리하기", type="primary"):
            st.stop()
        _extract(text)
    else:
        if not st.button("AI로 정리하기", type="primary", key="memo_one"):
            st.stop()
        with st.spinner("메모를 정리하는 중…"):
            _extract(text, live=allow_live)
res = results[key]
if st.session_state.get(f"fallback|{key}"):
    st.caption("이 메모는 미리 저장된 AI 결과가 없어 **규칙으로 정리**했습니다(모의). "
               "정해진 양식과 다르게 쓴 메모는 빈칸이 남을 수 있어요. 빈칸은 ‘고칠 값’에 직접 적어 주세요.")
elif method == "rules":
    st.caption("규칙으로 정리한 결과입니다(모의). 빈칸은 ‘고칠 값’에 직접 적어 주세요.")

# ── 결과 상단 상태 ────────────────────────────────────────────────────────
status_text = {
    "ready": ("배정 필수 항목이 모두 채워졌습니다. 담당자 확인 후 배정 대상이 됩니다.", "success"),
    "needs_review": ("확인이 필요한 항목이 있습니다. 표시된 항목을 확인·수정해 주세요.", "warning"),
    "schema_error": ("추출 결과 형식이 맞지 않아 사용하지 않았습니다. 직접 입력해 주세요.", "error"),
    "llm_error": (f"AI 호출 실패: {res.error}. 값을 채우지 않았습니다. 직접 입력하거나 규칙 추출을 고르세요.", "error"),
}[res.status]
if res.status != "ready":       # 다 채워졌으면 따로 알리지 않는다(확인할 것이 있을 때만 상자)
    getattr(st, status_text[1])(status_text[0])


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
        reviewer = actor_input("처리자", value=current_user() or "", placeholder="담당자 이름 또는 ID")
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
