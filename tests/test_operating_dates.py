"""운영 날짜를 12월 31일까지 늘림(2026-12-02 사용자 요청). 실험 날짜(service_dates)는 그대로."""
import datetime as dt
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "processed"
pytestmark = pytest.mark.skipif(not (DATA / "requests.csv").exists(), reason="생성 데이터 없음")


def test_operating_dates_extend_weekdays_to_config_last_date():
    import yaml
    from planner.data import operating_dates, service_dates
    ops = yaml.safe_load((ROOT / "config/region.yaml").read_text(encoding="utf-8"))["operations"]
    base, days = service_dates(DATA), operating_dates(DATA)
    assert days[:len(base)] == base                       # 실험 날짜는 그대로 앞에
    extra = days[len(base):]
    assert extra and extra[-1] <= ops["last_date"]
    assert all(dt.date.fromisoformat(d).weekday() < 5 for d in extra)
    assert all(d > base[-1] for d in extra)


def _extra_day():
    from planner.data import operating_dates, service_dates
    return operating_dates(DATA)[len(service_dates(DATA))]


def test_screens_open_on_day_without_virtual_requests(_temp_store):
    from streamlit.testing.v1 import AppTest
    day = _extra_day()
    for page in ("status_board.py", "day_compare.py"):
        at = AppTest.from_file(str(ROOT / "app" / page), default_timeout=180).run()
        if page == "status_board.py":
            at.session_state["status_date"] = day
            at.run()
        else:
            at.selectbox(key="dc_date").set_value(day).run()
        assert not at.exception, (page, [e.message for e in at.exception])
        if page == "day_compare.py":                     # 빈 날을 '해 없음' 실패로 보이지 않게
            assert any("아직 들어온 요청이 없음" in m.value for m in at.info)
            assert not any("해 없음" in e.value for e in at.error)


def test_card_on_extra_day_is_planned_and_verified(_temp_store):
    from intake.to_request import card_to_request
    from planner.data import load_day
    from planner.optimize import optimize
    from store import Store
    from verifier import verify
    day = _extra_day()
    final = {"beneficiary_id": "B0001", "service_type": "household_support", "service_date": day,
             "earliest_start": "10:00", "latest_start": "11:00", "service_minutes": 120}
    req, probs = card_to_request(final, DATA, "운영일테스트", "2026-12-02T09:00")
    assert probs == []
    s = Store(_temp_store)
    s.save_card_review("k", card_id="운영일테스트", text_hash="h", extracted={}, final=final,
                       action="확인 완료", reason="", reviewer="테스트", request=req)
    inst = load_day(DATA, day, **s.day_inputs(day))
    assert [r["request_id"] for r in inst.requests] == [req["request_id"]]
    res = optimize(inst.as_instance(), time_limit_sec=10)
    assignments = res.assignments if hasattr(res, "assignments") else res[0]
    assert len(assignments) == 1
    assert verify(inst.as_instance(), assignments).ok


def test_form_rejects_weekend(_temp_store):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app" / "request_form.py"), default_timeout=120).run()
    at.date_input[0].set_value(dt.date(2026, 11, 7)).run()   # 토요일
    assert any("운영하지 않는 날" in e.value for e in at.error)
