"""'새 요청 넣기' 빈칸 양식 → 저장소 요청(ready) 흐름, 현장 체험 메모 화면 단순화."""
import datetime as dt
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not (ROOT / "data" / "processed" / "requests.csv").exists(),
                                reason="생성 데이터 없음")


def _form():
    from streamlit.testing.v1 import AppTest
    return AppTest.from_file(str(ROOT / "app" / "request_form.py"), default_timeout=120)


def _btn(at, label):
    return next(b for b in at.button if b.label == label)


def _first_day():
    d = pd.read_csv(ROOT / "data/processed/requests.csv", usecols=["service_date"])["service_date"]
    return dt.date.fromisoformat(d.min())


def test_household_form_puts_ready_request(_temp_store):
    at = _form().run()
    assert not at.exception, [e.message for e in at.exception]
    assert _btn(at, "확인했어요 → 배정에 넣기").disabled          # 빈칸이 있으면 누를 수 없다
    at.selectbox[0].set_value("B0001").run()
    at.radio[0].set_value("가사지원").run()
    at.date_input[0].set_value(_first_day()).run()
    at.time_input[0].set_value(dt.time(9, 0)).run()
    at.time_input[1].set_value(dt.time(11, 0)).run()
    at.number_input[0].set_value(120).run()
    next(t for t in at.text_input if t.label == "넣는 사람").input("테스트 담당자").run()
    assert not _btn(at, "확인했어요 → 배정에 넣기").disabled
    _btn(at, "확인했어요 → 배정에 넣기").click().run()
    assert not at.exception, [e.message for e in at.exception]

    from store import Store
    reqs = Store(_temp_store).ready_requests()
    assert len(reqs) == 1
    r = reqs[0]
    assert r["request_id"].startswith("카드-양식-") and r["service_type"] == "household_support"
    assert (r["earliest_start_min"], r["latest_start_min"], r["service_minutes"]) == (540, 660, 120)
    assert r["priority"] == 1                                     # 퇴원일을 안 넣으면 높이지 않는다
    assert any("요청을 넣었습니다" in m.value for m in at.success)
    assert at.selectbox[0].value is None                          # 저장 뒤 칸이 비워진다


def test_time_order_blocks_button(_temp_store):
    at = _form().run()
    at.selectbox[0].set_value("B0001").run()
    at.radio[0].set_value("가사지원").run()
    at.date_input[0].set_value(_first_day()).run()
    at.time_input[0].set_value(dt.time(12, 0)).run()
    at.time_input[1].set_value(dt.time(10, 0)).run()
    at.number_input[0].set_value(60).run()
    assert _btn(at, "확인했어요 → 배정에 넣기").disabled
    assert any("늦습니다" in e.value for e in at.error)


def test_escort_form_uses_chosen_hospital_and_discharge_priority(_temp_store):
    hos = pd.read_csv(ROOT / "data/processed/hospitals.csv", dtype={"hospital_id": str})
    dup_name = hos[hos["name"].duplicated(keep=False)].iloc[0]   # 같은 이름 병원도 고른 곳으로 저장된다
    day = _first_day()
    at = _form().run()
    at.selectbox[0].set_value("B0002").run()
    at.radio[0].set_value("병원동행").run()
    at.date_input[0].set_value(day).run()
    at.time_input[0].set_value(dt.time(9, 0)).run()
    at.time_input[1].set_value(dt.time(9, 30)).run()
    at.selectbox[1].set_value(dup_name["hospital_id"]).run()
    at.time_input[2].set_value(dt.time(10, 30)).run()
    at.number_input[0].set_value(90).run()
    at.date_input[1].set_value(day - dt.timedelta(days=3)).run()   # 실제 퇴원 3일 뒤
    next(t for t in at.text_input if t.label == "넣는 사람").input("테스트").run()
    _btn(at, "확인했어요 → 배정에 넣기").click().run()
    assert not at.exception, [e.message for e in at.exception]
    from store import Store
    r = Store(_temp_store).ready_requests()[0]
    assert r["hospital_node"] == f"HOSP:{dup_name['hospital_id']}"
    assert r["appointment_min"] == 630 and r["hospital_stay_min"] == 90
    assert r["priority"] == 2


def test_field_mode_memo_screen_is_simple(_temp_store):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app" / "request_cards.py"), default_timeout=120)
    at.session_state["auth_mode"] = "field"
    at.session_state["auth_user"] = "복지사A"
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert not at.sidebar.radio                                   # 정리 방식 고르기 숨김
    assert not at.selectbox                                       # 예시 40개 목록 없음
    assert at.radio[0].options == ["붙여넣기", "연습 ① 병원동행 메모", "연습 ② 가사지원 메모", "연습 ③ 시간이 빠진 메모"]
    # 새 메모: '정리하기'를 눌러야 정리하고, 저장된 AI 결과가 없으면 규칙 정리로 바꾼 것을 밝힌다
    at.text_area[0].input("[상담 메모] 접수 2026-11-10 10:00\n대상자 B0001 어르신 가사지원 요청.").run()
    _btn(at, "정리하기").click().run()
    assert not at.exception, [e.message for e in at.exception]
    assert any("규칙으로 정리" in c.value for c in at.caption)
    assert next(t for t in at.text_input if t.label == "처리자").value == "복지사A"
    assert not any("정확한가" in s.value for s in at.subheader)  # 평가 표 숨김
