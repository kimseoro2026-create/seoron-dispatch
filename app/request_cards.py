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
if FIELD:
    st.markdown(f"<div style='margin:2px 0 12px;color:#4b5563;font-size:0.92rem;'>{html.escape(_TIP)}</div>",
                unsafe_allow_html=True)
# 메모 칸이 비어 있을 때 회색으로 보이는 쓰는 예시(가상)
_EXAMPLE = ("[상담 메모] 접수 2026-12-08 10:12 · 보호자 전화\n"
            "B0033 어르신, 12월 10일 아주사랑마취통증의학과의원 외래 10:30.\n"
            "휠체어 이용, 병원에 약 140분 머무를 예정. 9:51~10:11 사이 출발 희망.")
_STATE_CSS = {"아직": "background-color:#f1f2f4;color:#5b6475", "정리됨": "background-color:#e1f5ee;color:#085041",
              "확인 완료": "background-color:#e6f1fb;color:#0c447c", "보류": "background-color:#faeeda;color:#633806",
              "취소": "background-color:#fcebeb;color:#791f1f"}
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

# 방식 고르기는 화면에 두지 않는다(2026-12-08). 키가 있으면 AI를 새로 부르고(같은 메모는 저장 결과 재사용),
# 없으면 저장된 AI 결과를 쓰며, 그것도 없으면 규칙 정리(모의)로 바꾸고 화면에 밝힌다.
_, method, model, allow_live = options[-1] if options[-1][3] else options[0]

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


def _txt_memo(file) -> str | None:
    """올린 .txt 파일 하나 = 메모 한 건. 글자 형식을 읽지 못하면 None."""
    raw = file.getvalue()
    for enc in ("utf-8-sig", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


case = None
memos: list[dict] = []        # 이번에 넣은 메모 {"where": 넣은 시각·파일 이름, "text": 글}
where = ""
paste_mode = True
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
    _how = ["메모 한 건을 칸에 붙여넣고 ‘AI로 정리하기’를 누름. 붙여넣은 메모는 아래 목록에 쌓이고, "
            "하나를 골라 원문과 요청 카드를 비교해 확인함.",
            "메모 파일(.txt)을 여러 개 한꺼번에 올림. 파일 하나가 메모 한 건. ‘메모’ 열이 있는 CSV도 됨"
            "(한 줄에 메모 하나). ‘AI로 모두 정리하기’ 뒤 표에서 하나씩 골라 확인함.",
            "종이 메모·접수지를 사진 찍어 올림. 사진 속 글자를 자동으로 읽어 메모 칸에 채움. "
            "읽은 글을 사진과 비교해 고친 뒤 ‘AI로 정리하기’를 누름."]
    # 선택지 옆 ? 에 마우스를 올리면 설명이 뜬다(2026-12-08 사용자 요청)
    st.markdown("<style>" + "".join(
        f"div.st-key-memo_src [role='radiogroup'] > div:nth-child({i + 1}){{position:relative;overflow:visible;"
        "display:inline-flex;flex-direction:row;align-items:center;}"
        f"div.st-key-memo_src [role='radiogroup'] > div:nth-child({i + 1})::after{{content:'?';display:inline-flex;"
        "align-items:center;justify-content:center;width:17px;height:17px;margin-left:6px;border-radius:50%;"
        "background:#eef0f3;color:#5b6475;font-size:0.72rem;font-weight:700;cursor:help;}"
        f"div.st-key-memo_src [role='radiogroup'] > div:nth-child({i + 1}):hover::before{{content:'{t}';"
        "position:absolute;z-index:1000;left:0;top:130%;width:320px;background:#1f2937;color:#fff;"
        "font-size:0.8rem;font-weight:400;line-height:1.5;padding:9px 11px;border-radius:8px;white-space:normal;}"
        for i, t in enumerate(_how))
        + ".mc-h {font-size:1rem;font-weight:700;color:#1f2a44;margin:6px 0 2px;}"
        + ".mc-empty {font-size:0.85rem;color:#6b7280;border:1px dashed #d8dbe2;border-radius:8px;padding:12px 14px;}"
        + "div.st-key-memo_paste textarea::placeholder {color:#9aa1ad;opacity:1;}"
        + "</style>", unsafe_allow_html=True)
    src = st.radio("메모 넣는 방법", ["메모 붙여넣기", "메모 파일 올리기", "사진 업로드"], horizontal=True,
                   label_visibility="collapsed", key="memo_src")
    paste_mode = src != "메모 파일 올리기"          # 붙여넣기·사진은 같은 '넣은 메모' 목록에 쌓인다
    if "memo_pasted" not in st.session_state:
        # 처음 열면 가상 예시 메모 몇 건을 목록에 넣어 둔다(평가용 정답 세트의 가상 메모).
        _ex = {c["case_id"]: c["text"] for c in cases}
        st.session_state["memo_pasted"] = [{"where": t, "text": _ex[cid]} for cid, t in
                                           (("E01", "09:05"), ("H01", "09:32"), ("E06", "10:10"),
                                            ("H06", "10:48"), ("E07", "11:20")) if cid in _ex]
    pasted = st.session_state["memo_pasted"]
    if src == "메모 붙여넣기":

        def _add_paste():
            """붙여넣은 글을 목록에 쌓고 칸을 비운다. 정리는 다음 화면 그리기에서 한다."""
            t = (st.session_state.get("memo_paste") or "").strip()
            if not t:
                return
            if all(m["text"] != t for m in pasted):
                pasted.append({"where": dt.datetime.now().strftime("%H:%M"), "text": t})
            st.session_state["memo_pick"] = llm.sha256(t)
            st.session_state["memo_go"] = True
            st.session_state["memo_paste"] = ""

        st.text_area("상담 메모 (가상 내용만)", height=150, key="memo_paste", placeholder=_EXAMPLE)
        _, _bc = st.columns([4, 1])
        _bc.button("AI로 정리하기", type="primary", key="memo_one", on_click=_add_paste, width="stretch")
        memos = list(reversed(pasted))          # 최근 것이 위
    elif src == "사진 업로드":
        from app._photo_text import read_photo_text
        photo = st.file_uploader("메모 사진 (.jpg · .png)", type=["jpg", "jpeg", "png"], key="memo_photo")
        if photo is not None:
            pkey = f"memo_photo_text|{llm.sha256(photo.name + str(photo.size))[:10]}"
            if pkey not in st.session_state:
                with st.spinner("사진 속 글자를 읽는 중…"):
                    got, why = read_photo_text(photo.getvalue())
                st.session_state[pkey] = got or ""
                st.session_state[pkey + "|why"] = why
            pc1, pc2 = st.columns([1, 1.4], gap="medium")
            pc1.image(photo, width="stretch")
            with pc2:
                if st.session_state.get(pkey + "|why"):
                    st.warning(st.session_state[pkey + "|why"])
                st.text_area("사진에서 읽은 글 (고칠 수 있음)", height=220, key=pkey)

                def _add_photo(k: str = pkey) -> None:
                    t = (st.session_state.get(k) or "").strip()
                    if not t:
                        return
                    if all(m["text"] != t for m in pasted):
                        pasted.append({"where": "사진 " + dt.datetime.now().strftime("%H:%M"), "text": t})
                    st.session_state["memo_pick"] = llm.sha256(t)
                    st.session_state["memo_go"] = True

                st.button("AI로 정리하기", type="primary", key="memo_photo_go", on_click=_add_photo,
                          width="stretch", disabled=not (st.session_state.get(pkey) or "").strip())
        memos = list(reversed(pasted))
    else:
        ups = st.file_uploader("메모 파일 (.txt · 여러 개 가능 · ‘메모’ 열이 있는 CSV도 가능)", type=["txt", "csv"],
                               accept_multiple_files=True, key="memo_files")
        for up in ups or []:
            if up.name.lower().endswith(".csv"):
                ms, err = _csv_memos(up)
                if err:
                    st.error(f"{up.name}: {err}")
                    continue
                memos += [{"where": up.name if len(ms) == 1 else f"{up.name} #{i + 1}", "text": m}
                          for i, m in enumerate(ms)]
            else:
                t = _txt_memo(up)
                if t is None:
                    st.error(f"{up.name}: 글자를 읽지 못했습니다. UTF-8로 저장한 파일인지 확인해 주세요.")
                elif t.strip():
                    memos.append({"where": up.name, "text": t.strip()})

    text = ""
    if memos:
        from store import Store
        _store = Store()

        def _state(t: str) -> str:
            last = _store.card_review(llm.sha256(t))
            if last is not None:
                return last["action"]
            return "정리됨" if _key(t) in results else "아직"

        states = [_state(m["text"]) for m in memos]
        tkey = f"memo_tbl|{int(paste_mode)}|{llm.sha256(''.join(m['text'] for m in memos))[:8]}"
        # 보여 줄 메모: 표에서 고른 것 → 방금 붙여넣은 것 → 맨 위
        _prev = ((st.session_state.get(tkey) or {}).get("selection") or {}).get("rows") or []
        if _prev:
            cur = _prev[0]
        else:
            _pk = st.session_state.get("memo_pick")
            cur = next((i for i, m in enumerate(memos) if llm.sha256(m["text"]) == _pk), 0) if paste_mode else 0
        hc1, hc2 = st.columns([4, 1.2], vertical_alignment="bottom")
        hc1.markdown(f"<div class='mc-h'>{'붙여넣은' if paste_mode else '올린'} 메모 {len(memos)}건</div>",
                     unsafe_allow_html=True)
        if not paste_mode:
            if hc2.button("AI로 모두 정리하기", type="primary", width="stretch", key="memo_all",
                          disabled=all(_key(m["text"]) in results for m in memos)):
                with st.spinner("메모를 정리하는 중…"):
                    for m in memos:
                        if _key(m["text"]) not in results:
                            _extract(m["text"], live=allow_live)
                st.rerun()
        tbl = pd.DataFrame([{"": "●" if i == cur else "", ("넣은 시각" if paste_mode else "파일"): m["where"],
                             "메모 첫 줄": m["text"].splitlines()[0][:70], "상태": stt}
                            for i, (m, stt) in enumerate(zip(memos, states))])
        st.dataframe(tbl.style.map(lambda v: _STATE_CSS.get(v, ""), subset=["상태"]),
                     hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row", key=tkey,
                     column_config={"": st.column_config.TextColumn(width=30),
                                    "상태": st.column_config.TextColumn(width="small")})
        text = memos[cur]["text"]
        where = memos[cur]["where"]
    else:
        st.markdown(f"<div class='mc-h'>{'붙여넣은' if paste_mode else '올린'} 메모 0건</div>"
                    "<div class='mc-empty'>아직 없음</div>", unsafe_allow_html=True)
    # 붙여넣은 글이 평가용 정답 세트 메모와 같으면 그 사례로 다룬다(카드 번호·정답 비교 유지).
    case = next((c for c in cases if c["text"].strip() == text.strip()), None) if text.strip() else None

def _card_list_block() -> None:
    """상담 메모에서 '확인 완료'해 카드 목록(배정 요청)에 들어간 요청. 저장소에서 읽어 새로고침해도 남는다."""
    from app._names import elder_label
    from store import Store
    reqs = [q for q in Store().requests(source="card")
            if q["status"] == "ready" and not q["request_id"].startswith(("카드-양식-", "양식-"))]   # 요청 접수 양식은 뺀다
    reqs.sort(key=lambda q: q["updated_at"] or "", reverse=True)
    h1, h2 = st.columns([4, 1.2], vertical_alignment="bottom")
    h1.markdown(f"<div class='mc-h' style='margin-top:14px'>카드 목록에 들어간 요청 {len(reqs)}건</div>",
                unsafe_allow_html=True)
    if not reqs:
        st.markdown("<div class='mc-empty'>아직 없음</div>", unsafe_allow_html=True)
        return
    rows = [{"요청": q["request_id"], "어르신": elder_label((q["payload"] or {}).get("beneficiary_id", "")),
             "돌봄하는 날": q["service_date"],
             "서비스": SERVICE_KO.get((q["payload"] or {}).get("service_type"), ""),
             "확인한 때": (q["updated_at"] or "")[:16].replace("T", " ")} for q in reqs]
    _fresh = st.session_state.get("mc_fresh")

    def _mark(row: pd.Series) -> list[str]:
        # 방금 접수한 줄: 연한 초록 바탕 + 굵은 글씨(잘 쌓였는지 바로 보이게)
        on = row["요청"] == _fresh
        return ["background-color:#e1f5ee;font-weight:700;color:#0f3d30" if on else "" for _ in row]

    ev = st.dataframe(pd.DataFrame(rows).style.apply(_mark, axis=1), hide_index=True, width="stretch",
                      on_select="rerun", selection_mode="single-row", key="memo_cards")
    sel = ev.selection.get("rows") if ev is not None else None
    rid = rows[sel[0]]["요청"] if sel else None

    def _go_list(r_: str) -> None:
        st.session_state["intake_goto"] = "요청 목록"
        st.session_state["req_list_goto"] = {"focus": r_, "notice": f"{r_} · 상담 메모에서 확인 완료한 요청"}

    h2.button("요청 목록에서 보기", key="memo_go_list", width="stretch", disabled=rid is None,
              on_click=_go_list, args=(rid,))


if not text.strip():
    if not FIELD:
        _card_list_block()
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
        if not st.session_state.pop("memo_go", False) and \
                not st.button("이 메모 AI로 정리하기", type="primary", key="memo_this"):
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
left, right = left.container(border=True), right.container(border=True)
with left:
    st.markdown(f"**원문**{' · ' + html.escape(where) if where else ''}  \n"
                "<span style='font-size:0.8rem;color:#6b7280'>노란색 = 근거로 쓴 구간</span>",
                unsafe_allow_html=True)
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
    st.markdown(f"**요청 카드 · {SERVICE_KO.get(service, '서비스 미정')}**")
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

    # 보류·취소는 접어 두고, 맨 아래 '최종 요청 확인'에서 접수한다(2026-12-08 사용자 요청: 요청 접수 탭과 같은 완료 화면).
    with st.expander("보류·취소하기"):
        hb1, hb2 = st.columns([1, 2])
        hold_action = hb1.radio("처리", ACTIONS[1:], horizontal=False, key=f"hold|{key}")
        reason = hb2.text_input("사유 (보류·취소 시 필수)", key=f"reason|{key}")
        hold_go = hb2.button("보류·취소 적용", key=f"hold_go|{key}")

from store import Store  # noqa: E402
store = Store()                       # 처리 기록은 파일 DB 에 남는다(새로고침·다른 화면에서도 유지)
card_key = llm.sha256(text)           # 같은 메모는 정리 방식이 달라도 같은 카드
# 검토 조작 수(FR-57 사용성 평가): 고친 값 + 확인 체크 + 접수·처리 단추 누른 횟수(실패 포함)
tries_key = f"tries|{card_key}"


def _apply(action: str, reason: str, reviewer: str) -> bool:
    """확인 완료 / 보류 / 취소를 저장소에 남긴다. 막히면 이유를 보여 주고 저장하지 않는다."""
    st.session_state[tries_key] = st.session_state.get(tries_key, 0) + 1
    if not reviewer.strip():
        st.error("처리자를 입력해 주세요.")
        return False
    if action == "확인 완료" and problems:
        st.error("접수할 수 없습니다:\n\n" + "\n".join(f"- {p}" for p in problems))
        return False
    if action != "확인 완료" and not reason.strip():
        st.error("보류·취소 사유를 입력해 주세요.")
        return False
    # '확인 완료'면 배정 요청으로 바꿔 '매칭|돌봄·배정' 계산에 넣는다. 바꿀 수 없으면 확인 완료를 막는다.
    card_id = case["case_id"] if case is not None else f"직접-{card_key[:6]}"
    req, conv_problems = (None, [])
    if action == "확인 완료":
        req, conv_problems = card_to_request(
            final, ROOT / "data" / "processed", card_id,
            confirmed_at=dt.datetime.now().strftime("%Y-%m-%dT%H:%M"), hospital_id=chosen_hospital)
    if conv_problems:
        st.error("배정 요청으로 바꿀 수 없어 접수하지 않았습니다:\n\n" + "\n".join(f"- {p}" for p in conv_problems))
        return False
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
        st.session_state["goto_date"] = req["service_date"]   # 배정 화면으로 가면 이 날짜를 미리 고른다
        st.session_state["mc_fresh"] = req["request_id"]       # 아래 카드 목록에서 색으로 표시
    return True


# ── 최종 요청 확인(왼쪽) · 접수되면 보일 요청 카드(오른쪽) ───────────────────
from app._names import elder_label  # noqa: E402
from app._request_card import CSS as CARD_CSS, card_html  # noqa: E402

st.markdown("""<style>
div.st-key-mc_preview {border:1px solid #d8dbe2;border-radius:10px;padding:14px 16px;background:#fff;height:100%;}
div.st-key-mc_final {height:100%;border:2px solid #1b2a55;border-radius:10px;padding:16px 18px;background:#fff;}
.mf-fh {font-size:1.1rem;font-weight:800;color:#1b2a55;margin-bottom:4px;}
.mf-tb {width:100%;border-collapse:collapse;font-size:0.95rem;}
.mf-tb th {width:120px;text-align:left;font-weight:600;color:#5b6475;padding:7px 8px;border-bottom:1px solid #eef0f3;
  background:none;vertical-align:top;}
.mf-tb td {padding:7px 8px;border-bottom:1px solid #eef0f3;color:#1f2937;font-weight:600;}
.mf-empty {color:#a32d2d;font-weight:500;}
.mf-miss {font-size:0.92rem;color:#a32d2d;margin:6px 0;}
div.st-key-mc_submit button {background:#1b2a55 !important;border-color:#1b2a55 !important;min-height:44px;}
div.st-key-mc_submit button p {color:#fff !important;font-weight:700;font-size:1rem;}
</style>""", unsafe_allow_html=True)

_svc = final.get("service_type")
_svc_ko = SERVICE_KO.get(_svc, "")
_elder = elder_label(final.get("beneficiary_id"))


def _day(v) -> str | None:
    try:
        d = dt.date.fromisoformat(str(v))
        return f"{d.isoformat()} ({'월화수목금토일'[d.weekday()]})"
    except (TypeError, ValueError):
        return v or None


def _mins(v) -> str | None:
    return f"{v}분" if v not in (None, "") else None


def _cell(v) -> str:
    return html.escape(str(v)) if v else "<span class='mf-empty'>비어 있음</span>"


_lo, _hi = final.get("earliest_start"), final.get("latest_start")
_between = f"{_lo}~{_hi} 사이" if _lo and _hi else (_lo or _hi)
rows_ = [("어르신", _elder or None), ("서비스", _svc_ko or None), ("날짜", _day(final.get("service_date")))]
if _svc == "hospital_escort":
    _appt, _stay = final.get("appointment_time"), _mins(final.get("hospital_stay_minutes"))
    rows_ += [("병원", final.get("hospital_name")),
              ("예약 · 머무는 시간", f"{_appt} · {_stay}" if _appt and _stay else (_appt or _stay)),
              ("댁에서 나서는 때", _between)]
else:
    rows_ += [("시작", _between), ("필요한 시간", _mins(final.get("service_minutes")))]
if final.get("mobility_note"):
    rows_.append(("이동", final["mobility_note"]))
_dis = " · ".join(x for x in (f"실제 {final['actual_discharge_date']}" if final.get("actual_discharge_date") else "",
                              f"예정 {final['planned_discharge_date']}" if final.get("planned_discharge_date") else "") if x)
if _dis:
    rows_.append(("퇴원", _dis))

last = store.card_review(card_key)
_done = last is not None and last["action"] == "확인 완료" and last["request_id"]
_src = "사진에서 읽음" if where.startswith("사진") else ("메모 파일" if where and not where[:1].isdigit() else "상담 메모")

fin_col, card_col = st.columns([1, 1.6], gap="medium")
with card_col, st.container(key="mc_preview"):
    _pv = {kk: (None if v in (None, "") else str(v)) for kk, v in final.items()}
    for _f in ("hospital_stay_minutes", "service_minutes"):
        if _pv.get(_f):
            _pv[_f] = f"{_pv[_f]}분"
    _badge = ("<span class='rl-bd' style='background:#e1f5ee;color:#085041'>접수됨</span>" if _done
              else "<span class='rl-bd' style='background:#f1efe8;color:#444441'>접수 전</span>")
    st.markdown(CARD_CSS + f"<div class='rc-hd'><span class='nm'>요청 카드{' · ' + _svc_ko if _svc_ko else ''}</span>"
                f"{_badge}<span class='id'>{_src}</span></div>"
                + card_html(_pv, {}, elder=_elder or None)
                + "<div class='rc-foot'>* 배정에 꼭 필요한 항목</div>", unsafe_allow_html=True)
with fin_col, st.container(key="mc_final"):
    st.markdown("<div class='mf-fh'>최종 요청 확인</div>", unsafe_allow_html=True)
    from app._auth import current_user
    reviewer = actor_input("처리자", value=current_user() or "", placeholder="담당자 이름 또는 ID")
    if reviewer.strip():
        rows_.append(("넣는 사람", reviewer.strip()))
    st.markdown("<table class='mf-tb'>" + "".join(f"<tr><th>{html.escape(a)}</th><td>{_cell(b)}</td></tr>"
                                                  for a, b in rows_) + "</table>", unsafe_allow_html=True)
    if problems:
        st.markdown("<div class='mf-miss'>아직 확인할 것: " + ", ".join(f"<b>{html.escape(p)}</b>" for p in problems)
                    + "</div>", unsafe_allow_html=True)
    go = st.button("이대로 접수하기", type="primary", key="mc_submit", width="stretch")

if (go and _apply("확인 완료", "", reviewer)) or (hold_go and _apply(hold_action, reason, reviewer)):
    st.rerun()                        # 카드 표시(접수됨)와 아래 목록을 바로 새로 그린다

# 필수 칸이 다 채워지면(메모·사진·파일 어느 쪽이든) 한 번만 이 완료 화면으로 내려 준다.
_scrolled = f"mc_scrolled|{card_key}"
if not problems and not st.session_state.get(_scrolled):
    st.session_state[_scrolled] = True
    import streamlit.components.v1 as components
    components.html("""<script>
setTimeout(function () {
  const el = window.parent.document.querySelector('.st-key-mc_final');
  if (el) el.scrollIntoView({behavior: 'smooth', block: 'center'});
}, 400);
</script>""", height=0)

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
                       "'매칭|돌봄·배정'에서 고를 수 없습니다.")
        else:
            st.info(f"**{req['request_id']}** 요청이 배정 계산에 들어갔습니다. 왼쪽 메뉴 '**매칭|돌봄·배정**'에서 "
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
                   f"(최대 {_ops['max']}회). 고친 값·확인 체크·병원 고르기·접수 단추 누른 횟수를 셉니다.")


if not FIELD:
    _card_list_block()
