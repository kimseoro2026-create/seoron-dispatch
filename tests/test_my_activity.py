"""로그인한 사람 이름이 처리 기록에 남고, '내 활동 기록'에 그 사람 기록만 보인다."""
from pathlib import Path

import pytest

from tests._day_helpers import approve_all

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not (ROOT / "data" / "processed" / "requests.csv").exists(),
                                reason="생성 데이터 없음")
DATE = "2026-11-02"
ME = "김복지 복지사"


def _btn(at, label):
    return next(b for b in at.button if b.label == label)


def test_login_name_is_recorded_and_listed(_temp_store):
    from streamlit.testing.v1 import AppTest
    from store import Store

    day = AppTest.from_file(str(ROOT / "app" / "day_compare.py"), default_timeout=180)
    day.session_state["auth_name"] = ME          # 로그인한 상태
    day.run()
    day.selectbox(key="dc_date").set_value(DATE).run()
    assert not any(t.label == "승인자" for t in day.text_input)     # 로그인하면 이름 칸이 없다
    approve_all(day)
    assert not day.exception, [e.message for e in day.exception]

    s = Store(_temp_store)
    mine = s.audit_by(ME)
    assert mine and all(r["actor"] == ME for r in mine)
    assert {r["action"] for r in mine} == {"accept"}

    page = AppTest.from_file(str(ROOT / "app" / "my_activity.py"), default_timeout=60)
    page.session_state["auth_name"] = ME
    page.run()
    assert not page.exception, [e.message for e in page.exception]
    table = page.dataframe[0].value
    assert len(table) == len(mine) and set(table["한 일"]) == {"배정 확정"}
    assert not table["대상"].str.fullmatch(r"R\d+").any()      # 요청 번호만 덩그러니 보이지 않는다

    other = AppTest.from_file(str(ROOT / "app" / "my_activity.py"), default_timeout=60)
    other.session_state["auth_name"] = "다른 복지사"
    other.run()
    assert not other.dataframe and any("아직 없습니다" in m.value for m in other.info)


def test_without_login_name_box_stays(_temp_store):
    from streamlit.testing.v1 import AppTest

    day = AppTest.from_file(str(ROOT / "app" / "day_compare.py"), default_timeout=180)
    day.run()
    day.selectbox(key="dc_date").set_value(DATE).run()
    day.session_state["dm_tab"] = "확인·승인하기"          # 승인자 칸은 '승인하기' 탭에 있다
    day.run()
    assert any(t.placeholder == "승인자 이름" for t in day.text_input)
