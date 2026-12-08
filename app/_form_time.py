"""요청 접수 양식의 시각·시간 칸: 목록에서 고르거나 직접 적은 글을 읽는다."""
from __future__ import annotations

import re


def _dur(m: int) -> str:
    h, r = divmod(int(m), 60)
    return " ".join(x for x in (f"{h}시간" if h else "", f"{r}분" if r else "") if x)


def _parse_time(v) -> str | None:
    """목록에서 고른 '10:30' 이나 직접 적은 '1030'·'10시 30분'·'10' → 'HH:MM'. 못 읽으면 ''(빈칸 None 과 구분)."""
    if v is None or str(v).strip() == "":
        return None
    d = re.findall(r"\d+", str(v))
    if len(d) == 1:
        s = d[0]
        h, m = (int(s), 0) if len(s) <= 2 else (int(s[:-2]), int(s[-2:]))
    elif len(d) == 2:
        h, m = int(d[0]), int(d[1])
    else:
        return ""
    return f"{h:02d}:{m:02d}" if 0 <= h < 24 and 0 <= m < 60 else ""


def _parse_dur(v, lo: int, hi: int) -> int | None:
    """'1시간 30분'·'90'·'90분'·'1:30'·'1시간' → 분. 못 읽거나 범위 밖이면 0(빈칸 None 과 구분)."""
    if v is None or str(v).strip() == "":
        return None
    s = str(v).strip()
    if ":" in s:
        a, _, b = s.partition(":")
        m = int(a) * 60 + int(b) if a.strip().isdigit() and b.strip().isdigit() else 0
    else:
        hh, mm = re.search(r"(\d+)\s*시간", s), re.search(r"(\d+)\s*분", s)
        if hh or mm:
            m = (int(hh.group(1)) * 60 if hh else 0) + (int(mm.group(1)) if mm else 0)
        else:
            m = int(s) if s.isdigit() else 0
    return m if lo <= m <= hi else 0
