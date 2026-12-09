"""처리 기록 화면: 그날 기관 전체 기록이 종류별로 보이고, '내가 한 것만'·종류로 걸러지며, 거부 사유가 남는다."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not (ROOT / "data" / "processed" / "requests.csv").exists(),
                                reason="생성 데이터 없음")
DATE = "2026-11-02"
ME = "김복지 복지사"


def _seed(path):
    """승인 1건(나), 거부 1건(다른 사람)을 저장소에 바로 남긴다."""
    from store import Store
    s = Store(path)
    con = s._connect()
    try:
        s._audit(con, ME, "accept", "assignment", "R00001", DATE, 0, 1, {"worker_id": "W01", "arrive_min": 600})
        s._audit(con, "다른 복지사", "reject", "assignment", "R00002", DATE, 1, 2,
                 {"worker_id": "W02", "reason": "어르신 입원 · 보호자와 통화함"})
        s._audit(con, ME, "accept", "assignment", "R00003", "2026-11-03", 2, 3, {"worker_id": "W01", "arrive_min": 660})
        con.commit()
    finally:
        con.close()


def _page():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app" / "activity_log.py"), default_timeout=60)
    at.session_state["auth_name"] = ME
    return at


def test_day_records_by_kind(_temp_store):
    _seed(_temp_store)
    at = _page().run()
    assert not at.exception, [e.message for e in at.exception]
    t = at.dataframe[0].value
    t = t.data if hasattr(t, "data") else t
    assert len(t) == 3                                    # 기본은 그동안의 모든 기록
    assert list(t["요청"]) == ["R00003", "R00002", "R00001"]   # 최신순
    assert set(t["종류"]) == {"승인", "거부"}
    assert "어르신 입원 · 보호자와 통화함" in set(t["요약"])

    at.session_state["al_kind"] = "거부"
    at.run()
    t = at.dataframe[0].value
    t = t.data if hasattr(t, "data") else t
    assert list(t["종류"]) == ["거부"]

    at.session_state["al_kind"] = "전체"
    at.session_state["al_mine"] = True
    at.run()
    t = at.dataframe[0].value
    t = t.data if hasattr(t, "data") else t
    assert set(t["처리한 사람"]) == {ME}

    at.session_state["al_mine"] = False
    at.session_state["al_period"] = "직접 지정"
    import datetime as dt
    at.session_state["al_range"] = (dt.date(2000, 1, 1), dt.date(2000, 1, 2))
    at.run()
    assert not at.dataframe and any("조건에 맞는" in m.value or "기간에" in m.value for m in at.info)


def test_empty_day_says_so(_temp_store):
    at = _page().run()
    assert not at.exception
    assert any("남은 처리 기록이 없습니다" in m.value for m in at.info)


def test_month_periods_run(_temp_store):
    _seed(_temp_store)
    for p in ("1주", "1개월", "3개월", "6개월"):
        at = _page()
        at.session_state["al_period"] = p
        at.run()
        assert not at.exception, (p, [e.message for e in at.exception])
