"""돌봄 진행 화면: 확정 일정을 기준 시각으로 진행 중·시작 전·끝남으로 나누고, 시간표 블록·표 줄을 고르면 카드에서 취소·지연 등록으로 간다."""
from pathlib import Path

import pytest

from tests._day_helpers import approve_all

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not (ROOT / "data" / "processed" / "requests.csv").exists(),
                                reason="생성 데이터 없음")
DATE = "2026-11-02"


def test_menu_has_care_progress_under_status():
    src = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert src.index('"care_progress.py", "돌봄 진행"') > src.index('"status_board.py", "오늘의 현황"')
    assert src.index('"care_progress.py"') < src.index('"request_intake.py"')


def test_phases_and_register_button(_temp_store, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from store import Store

    day = AppTest.from_file(str(ROOT / "app" / "day_compare.py"), default_timeout=180)
    day.run()
    day.selectbox(key="dc_date").set_value(DATE).run()
    approve_all(day)
    conf = Store(_temp_store).confirmed(DATE)
    assert conf

    monkeypatch.setenv("SEORON_TODAY", "2026-11-01")         # 앞날이면 모두 '시작 전'
    at = AppTest.from_file(str(ROOT / "app" / "care_progress.py"), default_timeout=180)
    at.run()
    at.selectbox(key="cp_date").set_value(DATE).run()
    assert not at.exception, [e.message for e in at.exception]
    kp = [m.value for m in at.markdown if m.value.startswith("<div class='cp-kp")]
    assert f">{len(conf)}<small>" in kp[0] and ">0<small>" in kp[1] and f">{len(conf)}<small>" in kp[2]
    # 시간표: 확정 건마다 블록 하나, 블록을 누르면 아래 카드가 그 건으로 바뀌고 카드에 '취소·지연 등록'
    blocks = [b for b in at.button if (b.key or "").startswith("cp_b_")]
    assert len(blocks) == len(conf)
    assert len([b for b in at.button if b.label == "취소·지연 등록"]) == 1
    pick = blocks[-1].key.removeprefix("cp_b_")
    at.button(key=f"cp_b_{pick}").click().run()
    assert at.session_state["cp_pick"] == pick
    assert at.button(key=f"cp_ev_{pick}")
    # 달력: 그날 칸에 확정 건수, 다른 날 칸을 누르면 그날로 바뀐다
    assert any(f"확정 {len(conf)}" in m.value for m in at.markdown if "mc-d" in m.value and "2</span>" in m.value)
    at.button(key="cp_cal_b_2026-11-03").click().run()
    assert at.session_state["cp_date"] == "2026-11-03"
    at.selectbox(key="cp_date").set_value(DATE).run()

    for t in ("어르신순", "돌보미순"):
        at.session_state["cp_tab"] = t
        at.run()
        assert not at.exception, [e.message for e in at.exception]
        assert at.dataframe and len([b for b in at.button if b.label == "취소·지연 등록"]) == 1

    monkeypatch.setenv("SEORON_TODAY", "2026-11-03")         # 지난 날이면 모두 '끝남', 등록 단추 없음
    at2 = AppTest.from_file(str(ROOT / "app" / "care_progress.py"), default_timeout=180)
    at2.run()
    at2.selectbox(key="cp_date").set_value(DATE).run()
    assert not at2.exception, [e.message for e in at2.exception]
    kp = [m.value for m in at2.markdown if m.value.startswith("<div class='cp-kp")]
    assert f">{len(conf)}<small>" in kp[3]
    assert not [b for b in at2.button if b.label == "취소·지연 등록"]
