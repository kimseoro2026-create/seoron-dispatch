"""가상 어르신 이름. 대상자 ID 로 항상 같은 이름을 만든다(파일·실험 결과를 바꾸지 않기 위해 저장하지 않는다).

실제 개인정보가 아니다. 흔한 성·이름 글자를 해시로 골라 붙인 가상 이름이다.
"""
from __future__ import annotations

import hashlib

_SURNAMES = "김이박최정강조윤장임한오서신권황안송류홍"
_FIRST = "영순옥자숙희분남정덕춘명길동수철호석종만복금선미"
_SECOND = "자순희숙례녀선임분옥남수식호철길만봉섭환구"


def synthetic_name(beneficiary_id: str, seed: int = 42) -> str:
    h = hashlib.sha256(f"{seed}|{beneficiary_id}".encode()).digest()
    return _SURNAMES[h[0] % len(_SURNAMES)] + _FIRST[h[1] % len(_FIRST)] + _SECOND[h[2] % len(_SECOND)]
