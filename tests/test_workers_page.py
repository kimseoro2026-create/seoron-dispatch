"""인력·근무 화면: 설정 저장 → 확정 일정과 충돌 알림(자동 변경 없음) → 근무표 CSV 가져오기."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not (ROOT / "data" / "processed" / "requests.csv").exists(),
                                reason="생성 데이터 없음")
DATE = "2026-11-02"


def _btn(at, label):
    return next(b for b in at.button if b.label == label)


def test_workers_page_flow(_temp_store):
    from streamlit.testing.v1 import AppTest
    from store import Store

    day = AppTest.from_file(str(ROOT / "app" / "day_compare.py"), default_timeout=180)
    day.run()
    day.sidebar.selectbox[0].set_value(DATE).run()
    _btn(day, "모두 수락으로 채우기").click().run()
    _btn(day, "승인 적용").click().run()
    s = Store(_temp_store)
    busy = s.confirmed(DATE)[0]["worker_id"]
    n_conf = len(s.confirmed(DATE))

    at = AppTest.from_file(str(ROOT / "app" / "workers.py"), default_timeout=180)
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert len(at.dataframe[0].value) == 20

    # 처리자 입력칸 없이 저장 → 기록은 '복지관'
    assert not any(t.label == "담당자" for t in at.text_input)
    at.button(key="save_info_W01").click().run()
    assert not at.error and Store(_temp_store).worker_profiles()["W01"]["_actor"] == "복지관"

    # 확정 일정이 있는 인력을 그날 휴무로 → 충돌 알림, 확정은 그대로
    at.session_state["sel_worker"] = busy
    at.run()
    at.selectbox(key=f"shift_date_{busy}").set_value(DATE).run()
    at.selectbox(key=f"dc_{busy}_{DATE}").set_value("휴무").run()
    at.button(key=f"save_day_{busy}").click().run()
    assert not at.exception, [e.message for e in at.exception]
    assert any("맞지 않는 확정 일정" in w.value for w in at.warning)
    s = Store(_temp_store)
    assert s.day_shifts(DATE)[busy]["off"] is True and len(s.confirmed(DATE)) == n_conf

    # 근무표 가져오기 창: 예시 근무표 → 정상 4행 가져오기(W99 오류)
    next(b for b in at.button if b.label == "근무표 가져오기").click().run()
    at.radio(key="shift_src").set_value("예시 근무표").run()
    next(b for b in at.button if b.label.startswith("정상 ") and b.label.endswith("행 가져오기")).click().run()
    assert not at.exception, [e.message for e in at.exception]
    assert any("오류 1행" in m.value for m in at.success)
    # 2026-12-08 근무 유형 변경: W05(전일 근무자, 주 15시간 꽉 참) 대신 W12(오후 3일)로 예시를 바꿨다
    assert set(Store(_temp_store).day_shifts("2026-11-24")) == {"W01", "W06", "W11", "W12"}
