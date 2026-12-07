"""인력 계약(화면용): 첫 근무일부터 1개월, 1회(1개월) 연장. 배정 계산에는 쓰지 않는다(2026-12-07)."""
import datetime as dt
from pathlib import Path

import pytest

from app import _contracts as ct

ROOT = Path(__file__).resolve().parent.parent


def test_one_month_and_one_extension():
    s = dt.date(2026, 12, 7)
    assert ct.end_of(s, False) == dt.date(2027, 1, 6)
    assert ct.end_of(s, True) == dt.date(2027, 2, 6)
    assert ct.end_of(dt.date(2026, 1, 31), False) == dt.date(2026, 2, 27)       # 달 끝 처리
    c = ct.make(s)
    assert ct.can_extend(c) and not ct.can_extend(ct.make(s, True))


def test_start_is_first_work_day_after_approval():
    # 12/5(토) 승인, 화·목 근무 → 첫 근무일 12/8(화)
    c = ct.of({}, "W21", dt.date(2026, 12, 7), approved_on="2026-12-05T10:00", workdays=[1, 3])
    assert c["start"] == "2026-12-08" and c["end"] == "2027-01-07"
    saved = ct.make(dt.date(2026, 11, 2), True)
    assert ct.of({"contract": saved}, "W01", dt.date(2026, 12, 7)) == saved      # 저장된 계약이 먼저


def test_demo_defaults_show_mixed_states_without_expired():
    today = dt.date(2026, 12, 7)
    states = [ct.status(ct.demo_default(f"W{n:02d}", today), today)[0] for n in range(1, 21)]
    assert "만료" not in states and {"계약 중", "만료 임박"} <= set(states)
    assert any(ct.demo_default(f"W{n:02d}", today)["extended"] for n in range(1, 21))


@pytest.mark.skipif(not (ROOT / "data" / "processed" / "workers.csv").exists(), reason="생성 데이터 없음")
def test_extend_once_from_people_card(_temp_store):
    from streamlit.testing.v1 import AppTest
    from store import Store
    at = AppTest.from_file(str(ROOT / "app" / "workers.py"), default_timeout=120).run()
    assert not at.exception, [e.message for e in at.exception]
    assert "계약" in at.dataframe[0].value.columns
    at.session_state["sel_worker"] = "W01"
    at.button(key="ext_W01").click().run()
    assert not at.exception, [e.message for e in at.exception]
    c = Store(_temp_store).worker_profiles()["W01"]["contract"]
    assert c["extended"] is True and c["extended_by"] == "복지관"
    assert c["end"] == ct.end_of(dt.date.fromisoformat(c["start"]), True).isoformat()
    assert at.button(key="ext_W01").disabled                                     # 연장은 한 번만
