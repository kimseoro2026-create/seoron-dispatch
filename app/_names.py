"""화면에만 쓰는 가상 인력 이름. 시연에서 실제 운영 화면처럼 보이게 ID 옆에 붙인다.

계산·저장에는 쓰지 않는다(엔진과 기록은 그대로 인력 ID를 쓴다). 지원자 승인으로 등록한 인력은 신청서의 이름을 쓴다.
"""
from __future__ import annotations

import re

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
