"""어르신 명단: 등록된 어르신이 모두 보이고, 서비스로 걸러지며, 줄을 고르면 카드가 열린다."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not (ROOT / "data" / "processed" / "beneficiaries.csv").exists(),
                                reason="생성 데이터 없음")


def _table(at):
    t = at.dataframe[0].value
    return t.data if hasattr(t, "data") else t


def test_roster_lists_all_and_filters(_temp_store):
    import pandas as pd
    from streamlit.testing.v1 import AppTest

    n = len(pd.read_csv(ROOT / "data" / "processed" / "beneficiaries.csv", encoding="utf-8-sig"))
    at = AppTest.from_file(str(ROOT / "app" / "elders.py"), default_timeout=60).run()
    assert not at.exception, [e.message for e in at.exception]
    t = _table(at)
    assert len(t) == n
    assert "_id" not in t.columns

    at.session_state["el_kind"] = "병원동행"
    at.run()
    t = _table(at)
    assert 0 < len(t) < n and t["받는 서비스"].str.contains("병원동행").all()


def test_edit_saves_and_shows_last_editor(_temp_store):
    from streamlit.testing.v1 import AppTest
    from store import Store

    at = AppTest.from_file(str(ROOT / "app" / "elders.py"), default_timeout=60)
    at.session_state["auth_name"] = "김복지 복지사"
    at.run()
    s = Store(_temp_store)
    s.save_elder_profile("B0001", {"phone": "010-1111-2222", "guardian_relation": "딸",
                                   "guardian_phone": "010-3333-4444", "mobility": "walker",
                                   "note": "현관 비밀번호는 보호자에게 확인", "cautions": "치매·낙상 위험",
                                   "discharge_date": "2026-11-20"}, actor="김복지 복지사")
    at.run()
    t = _table(at)
    row = t[t["어르신"].str.contains("B0001")].iloc[0]
    assert row["본인 전화"] == "010-1111-2222" and row["보호자"] == "딸"
    assert row["보호자 전화"] == "010-3333-4444" and "현관" in row["특이사항"]
    assert row["주의"] == "치매 · 낙상 위험" and row["퇴원"].startswith("11/20")
    assert s.elder_profiles()["B0001"]["_actor"] == "김복지 복지사"
    assert any(a["action"] == "elder:profile" for a in s.audit(50))
    # 연락처 팝업도 고친 번호를 쓴다
    from app._contact import elder_contacts
    assert ("보호자", "딸", "010-3333-4444") in elder_contacts("B0001")


def test_discharge_filter_keeps_recent_only(_temp_store):
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(ROOT / "app" / "elders.py"), default_timeout=60)
    at.session_state["el_kind"] = "퇴원 2주 안"
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    if at.dataframe:
        t = _table(at)
        days = t["퇴원"].str.extract(r"(\d+)일째")[0].astype(int)
        assert days.between(0, 14).all() and days.is_monotonic_increasing
