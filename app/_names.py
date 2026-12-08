"""화면에만 쓰는 가상 이름 표기. 이름 뒤에 괄호로 번호를 붙인다. 예: 김영희(B0025), 김영숙(W01)

- 어르신: f0.names.synthetic_name, 담당자가 새로 등록한 어르신은 저장소 places 의 이름(2026-12-07).
- 인력: virtual_name(번호로 만든 가상 이름), 지원자 승인으로 등록한 인력은 신청서의 이름.
- 2026-12-08: 가운데 글자 가리기를 없애고 전체 이름을 보인다.
계산·저장에는 쓰지 않는다(엔진과 기록은 그대로 ID를 쓴다).
"""
from __future__ import annotations

import re

from f0.names import synthetic_name

_NAMES = (
    "김영숙", "이미경", "박정희", "최순자", "정혜숙", "강민정", "조은희", "윤경자", "장미숙", "임선영",
    "한지영", "오현주", "서명숙", "신옥순", "권미라", "황정숙", "안경희", "송은주", "류혜진", "홍성희",
)
_SUR = "김이박최정강조윤장임한오서신권황안송류홍"
_GIVEN = ("순희", "말순", "정순", "춘자", "미정", "선희", "경숙", "영자", "은정", "현숙", "지숙", "명희")


def virtual_name(worker_id: str, registered_name: str | None = None) -> str:
    """W01 → '김영숙'. 등록 이름이 있으면 그것."""
    if registered_name:
        return registered_name
    m = re.search(r"(\d+)$", str(worker_id))
    n = int(m.group(1)) if m else sum(map(ord, str(worker_id)))
    if 1 <= n <= len(_NAMES):
        return _NAMES[n - 1]
    return _SUR[n % len(_SUR)] + _GIVEN[(n // len(_SUR)) % len(_GIVEN)]


def label(worker_id: str, registered_name: str | None = None) -> str:
    """'김영숙 (W01)'."""
    return f"{virtual_name(worker_id, registered_name)} ({worker_id})"


def mask_name(name: str | None) -> str:
    """화면에 보일 이름. 2026-12-08 사용자 요청으로 가리지 않고 전체 이름을 보인다(모두 가상 이름)."""
    return str(name or "").strip()


def elder_names(store) -> dict[str, str]:
    """담당자가 새로 등록한 어르신 이름 {번호: 이름}. 기본 가상 어르신은 synthetic_name 으로 만든다."""
    return {p["item_id"]: p["name"] for p in store.places("beneficiary") if p.get("name")}


def elder_label(bid: str | None, names: dict[str, str] | None = None) -> str:
    """'김영희(B0025)'. 번호가 없으면 빈 글자."""
    if not bid:
        return ""
    return f"{mask_name((names or {}).get(bid) or synthetic_name(bid))}({bid})"


def worker_names(store) -> dict[str, str]:
    """지원자 승인으로 등록한 인력의 이름 {인력 번호: 이름}."""
    return {w["worker_id"]: w["name"] for w in store.registered_workers() if w.get("name")}


def worker_label(wid: str | None, names: dict[str, str] | None = None) -> str:
    """'김영숙(W01)'. 인력 화면(label)과 같은 이름을 쓴다. 번호가 없으면 빈 글자."""
    if not wid:
        return ""
    return f"{mask_name(virtual_name(wid, (names or {}).get(wid)))}({wid})"


_NOT_NAME = {"어르신", "대상자", "대상", "고객", "이용자", "본인", "보호자", "님"}


def memo_name_mismatch(text: str | None, bid: str | None,
                       names: dict[str, str] | None = None) -> tuple[str, str] | None:
    """메모에서 번호 바로 옆에 적힌 이름이 명단 이름과 다르면 (메모 이름, 명단 이름). 아니면 None.

    2026-12-08: 'B0136 최용구 어르신'이 명단의 B0136(한분례)으로 아무 표시 없이 접수될 뻔했다.
    번호 뒤 'B0136 최용구 어르신/님/씨', 괄호 'B0136' 앞 '최용구(B0136)' 두 가지만 이름으로 본다.
    판정하지 않고 담당자에게 알리기만 한다(이름·번호를 고치지 않음).
    """
    if not text or not bid:
        return None
    b = re.escape(str(bid))
    found = [m.group(1) for m in re.finditer(rf"{b}\s*[,:·)\]]?\s*([가-힣]{{2,4}})\s*(?:어르신|님|씨)", text)]
    found += [m.group(1) for m in re.finditer(rf"([가-힣]{{2,4}})\s*[(\[]\s*{b}\s*[)\]]", text)]
    reg = str((names or {}).get(bid) or synthetic_name(bid)).strip()
    for nm in found:
        if nm not in _NOT_NAME and nm != reg:
            return nm, reg
    return None
