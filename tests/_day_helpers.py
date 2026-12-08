"""돌봄 매칭(day_compare) 화면 테스트 공용 도구(2026-12-08 4탭 개편)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def day_page(timeout: int = 240):
    from streamlit.testing.v1 import AppTest
    return AppTest.from_file(str(ROOT / "app" / "day_compare.py"), default_timeout=timeout)


def kpis(at) -> dict[str, tuple[int, str]]:
    """숫자 칸(dm-kp) 이름 → (숫자, 아래 작은 글)."""
    out = {}
    for m in at.markdown:
        hit = re.search(r"class='dm-kp(?: on)?'.*?<div class='k'>(.*?)(?:<span|</div>).*?<div class='v'>(\d+)<small>.*?"
                        r"<div class='s'>(.*?)</div>", m.value, re.S)
        if hit:
            out[hit.group(1).strip()] = (int(hit.group(2)), hit.group(3))
    return out


def frame(at, column: str):
    """그 열이 있는 첫 표(스타일을 입힌 표는 원래 자료로)."""
    for d in at.dataframe:
        v = d.value
        v = getattr(v, "data", v)
        if column in v.columns:
            return v
    raise AssertionError(f"'{column}' 열이 있는 표 없음")


def frames(at, column: str):
    """그 열이 있는 표를 모두 이어 붙인다(매칭된 표 + 매칭 안 된 표)."""
    import pandas as pd
    got = []
    for d in at.dataframe:
        v = getattr(d.value, "data", d.value)
        if column in v.columns:
            got.append(v)
    if not got:
        raise AssertionError(f"'{column}' 열이 있는 표 없음")
    return pd.concat(got, ignore_index=True)


def accept_all(at):
    """지금 열린 '승인하기' 탭에서 '모두 수락으로 채우기' → '승인 적용'."""
    at.button(key="dm_ap_fill").click().run()
    at.button(key="dm_ap_apply").click().run()
    return at


def approve_all(at):
    """'승인하기' 탭에서 모두 수락하고 승인 적용한다."""
    at.session_state["dm_tab"] = "승인하기"
    at.run()
    return accept_all(at)
