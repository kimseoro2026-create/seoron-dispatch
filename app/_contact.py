"""연락처(가상 번호) — 발표용 합성 데이터라 실제 번호가 없다. ID에서 늘 같은 번호를 만든다(2026-12-09 사용자 요청).

어르신·보호자·돌보미 번호를 각각 다르게 만든다. 화면은 작은 팝업(st.popover)에 번호와 복사 단추(st.code)를 보인다.
앱은 전화를 걸지 않는다.
"""
from __future__ import annotations

import hashlib

import streamlit as st

PHONE_HELP = {
    "elder": "확인할 내용이 있으면 돌봄 전에 어르신(보호자)께 미리 전화함 · 시간 바뀜, 준비물, 병원 예약, 집 출입 등",
    "worker": "돌보미에게 미리 전화해 일정·이동·주의할 점을 알리고, 갈 수 있는지 확인함",
}


def phone(kind: str, item_id: str) -> str:
    """kind: elder / guardian / worker. 같은 ID면 늘 같은 번호."""
    h = int(hashlib.sha256(f"{kind}|{item_id}".encode()).hexdigest(), 16)
    return f"010-{2000 + h % 8000:04d}-{(h // 8000) % 10000:04d}"


GUARDIAN = ["아들", "딸", "며느리", "배우자", "사위", "손녀"]


def guardian_relation(elder_id: str) -> str:
    h = int(hashlib.sha256(f"rel|{elder_id}".encode()).hexdigest(), 16)
    return GUARDIAN[h % len(GUARDIAN)]


TAG = {"본인": ("#e6f1fb", "#0c447c"), "보호자": ("#eeedfe", "#3c3489"), "병원": ("#e3f4ec", "#0f6e46"),
       "기관": ("#faeeda", "#633806"), "돌보미": ("#f1efe8", "#444441")}


@st.cache_data(show_spinner=False)
def _hospital_names() -> dict[str, str]:
    import csv
    from pathlib import Path
    f = Path(__file__).resolve().parent.parent / "data" / "processed" / "hospitals.csv"
    if not f.exists():
        return {}
    with f.open(encoding="utf-8-sig") as fh:
        return {r["hospital_id"]: r["name"] for r in csv.DictReader(fh)}


def elder_info(elder_id: str, saved: dict | None = None) -> dict:
    """어르신 연락처·보호자 → 담당자가 어르신 명단에서 고친 값이 있으면 그 값, 없으면 가상 기본값."""
    if saved is None:
        try:
            from store import Store
            saved = Store().elder_profiles().get(elder_id) or {}
        except Exception:                      # 저장소를 못 열면 기본값(화면은 계속 보인다)
            saved = {}
    return {"phone": saved.get("phone") or phone("elder", elder_id),
            "guardian_relation": saved.get("guardian_relation") or guardian_relation(elder_id),
            "guardian_phone": saved.get("guardian_phone") or phone("guardian", elder_id),
            "mobility": saved.get("mobility") or "", "note": saved.get("note") or "",
            "cautions": [c for c in (saved.get("cautions") or "").split("·") if c],
            "discharge_date": saved.get("discharge_date") or ""}


def elder_contacts(elder_id: str, request: dict | None = None, partner: str | None = None) -> list[tuple[str, str, str]]:
    """어르신 쪽 연락처 → [(구분, 누구, 번호)]. 구분: 본인·보호자·병원·기관(돌봄 요청 접수의 '요청한 사람'과 같은 말)."""
    info = elder_info(elder_id)
    out = [("본인", "어르신", info["phone"]),
           ("보호자", info["guardian_relation"], info["guardian_phone"])]
    req = request or {}
    hn = str(req.get("hospital_node") or "")
    if req.get("service_type") == "hospital_escort" and hn:
        hid = hn.removeprefix("HOSP:")
        out.append(("병원", _hospital_names().get(hid, "병원"), phone("hospital", hid)))
    if partner:
        out.append(("기관", partner, phone("partner", partner)))
    return out


# 팝업 안 모양: 이름 → (구분 표시 + 누구) → 번호 칸. 번호 칸의 복사 단추는 늘 보이게(기본은 마우스를 올려야 보임)
POP_CSS = ("<style>"
           "[data-testid='stPopoverBody'] {min-width:250px;}"
           "[data-testid='stPopoverBody'] [data-testid='stMarkdownContainer'] {margin-bottom:0 !important;}"
           ".ct-ti {font-weight:800;font-size:0.95rem;color:#1f2a44;margin-bottom:2px;}"
           ".ct-who {display:flex;align-items:center;gap:6px;font-size:0.82rem;color:#5b6475;margin-top:6px;}"
           ".ct-who span {border-radius:5px;padding:0 7px;font-weight:700;font-size:0.78rem;line-height:1.6;}"
           "[data-testid='stPopoverBody'] [data-testid='stCode'] pre {padding:6px 44px 6px 10px !important;}"
           "[data-testid='stPopoverBody'] [data-testid='stCode'] code {font-size:0.92rem;}"
           "[data-testid='stPopoverBody'] [data-testid='stCode'] button {visibility:visible !important;opacity:1 !important;"
           "background:#fff !important;border:1px solid #d5deea !important;border-radius:6px;}"
           "[data-testid='stPopoverBody'] [data-testid='stCode'] > div {visibility:visible !important;opacity:1 !important;}"
           "[data-testid='stPopoverBody'] [data-testid='stCode'] [data-testid='stElementToolbarButton'],"
           " [data-testid='stPopoverBody'] [data-testid='stCode'] div:has(> [data-testid='stElementToolbarButton'])"
           " {visibility:visible !important;opacity:1 !important;}"
           "</style>")


def contact_popover(label: str, kind: str, item_id: str, title: str, *, key: str,
                    request: dict | None = None, partner: str | None = None) -> None:
    """'☏ 이름' 단추 → 누르면 누구 번호인지(본인·보호자·병원·기관·돌보미) 표시와 번호·복사 단추."""
    rows = elder_contacts(item_id, request, partner) if kind == "elder" else [("돌보미", "본인", phone(kind, item_id))]
    with st.popover(f"☏ {label}", key=key):
        st.markdown(POP_CSS + f"<div class='ct-ti'>{title}</div>", unsafe_allow_html=True)
        for tag, who, num in rows:
            bg, fg = TAG[tag]
            st.markdown(f"<div class='ct-who'><span style='background:{bg};color:{fg}'>{tag}</span>{who}</div>",
                        unsafe_allow_html=True)
            st.code(num, language=None)
