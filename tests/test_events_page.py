"""취소·지연 대응 화면: 승인된 일정 → 취소 등록 → 바뀔 일정 확인 → 적용 → 현황·하루 계산에 반영."""
from pathlib import Path

import pytest

from tests._day_helpers import approve_all

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not (ROOT / "data" / "processed" / "requests.csv").exists(),
                                reason="생성 데이터 없음")
DATE = "2026-11-02"


def _btn(at, label):
    return next(b for b in at.button if b.label == label)


def test_cancel_flow(_temp_store):
    from streamlit.testing.v1 import AppTest
    from store import Store

    day = AppTest.from_file(str(ROOT / "app" / "day_compare.py"), default_timeout=180)
    day.run()
    day.selectbox(key="dc_date").set_value(DATE).run()
    approve_all(day)
    s = Store(_temp_store)
    conf = s.confirmed(DATE)
    target = next(c for c in sorted(conf, key=lambda c: -c["arrive_min"]) if c["arrive_min"] >= 660)

    ev = AppTest.from_file(str(ROOT / "app" / "events.py"), default_timeout=180)
    ev.run()
    ev.selectbox(key="event_date").set_value(DATE).run()
    assert not ev.exception, [e.message for e in ev.exception]
    ev.session_state["ev_tab"] = "취소·지연 등록"
    ev.run()
    req_box = next(b for b in ev.selectbox if b.label == "요청")
    req_box.set_value(target["request_id"]).run()
    _btn(ev, "다른 요청 찾기").click().run()
    assert not ev.exception, [e.message for e in ev.exception]
    assert any("바뀌는 일정" in m.value for m in ev.success)
    table = ev.dataframe[0].value
    assert (table["요청"] == target["request_id"]).any() and "취소" in set(table["바뀜"])

    # 처리자 없이 적용 → 막힘, 넣고 적용 → 반영
    _btn(ev, "이대로 적용").click().run()
    assert any("처리자" in e.value for e in ev.error)
    next(t for t in ev.text_input if t.key == "event_actor").input("테스트").run()
    _btn(ev, "이대로 적용").click().run()
    assert not ev.exception, [e.message for e in ev.exception]
    s = Store(_temp_store)
    assert target["request_id"] not in {c["request_id"] for c in s.confirmed(DATE)}
    assert target["request_id"] in s.cancelled_ids(DATE) and len(s.events(DATE)) == 1

    # 적용하면 최종 확인·바뀐 일정 카드 → '확인하고 목록에서 보기' → 목록의 그 건(빨간 표시)
    assert any("바뀐 일정 카드" in m.value and "ev-cd" in m.value for m in ev.markdown)
    _btn(ev, "확인하고 목록에서 보기").click().run()
    assert not ev.exception, [e.message for e in ev.exception]
    assert ev.session_state["ev_tab"] == "취소·지연 목록"
    assert any("방금 등록한 건" in m.value and target["request_id"] in m.value for m in ev.markdown)
    assert any("#a32d2d" in m.value and "evrow_" in m.value for m in ev.markdown)
    assert any("바뀜 · 일정" in m.value for m in ev.markdown)

    # 현황: 취소 1건, 하루 계산에서는 빠진다
    stp = AppTest.from_file(str(ROOT / "app" / "status_board.py"), default_timeout=120)
    stp.run()
    stp.session_state["status_date"] = DATE
    stp.run()
    from tests._status_helpers import status_counts
    assert status_counts(stp).get("취소") == 1
    from planner.data import load_day
    inst = load_day(ROOT / "data" / "processed", DATE, extra_requests=s.ready_requests(DATE),
                    exclude_ids=s.cancelled_ids(DATE))
    assert target["request_id"] not in {r["request_id"] for r in inst.requests}


def test_quick_cancel_and_delay(_temp_store):
    """취소이고 '다른 요청 찾기'를 끄면 계산 단추 없이 바로 적용, 지연은 계산 뒤 적용 → 목록에 두 건 모두 '바뀜'."""
    from streamlit.testing.v1 import AppTest
    from store import Store

    day = AppTest.from_file(str(ROOT / "app" / "day_compare.py"), default_timeout=180)
    day.run()
    day.selectbox(key="dc_date").set_value(DATE).run()
    approve_all(day)
    conf = sorted(Store(_temp_store).confirmed(DATE), key=lambda c: -c["arrive_min"])
    cx, dl = conf[0]["request_id"], conf[1]["request_id"]

    ev = AppTest.from_file(str(ROOT / "app" / "events.py"), default_timeout=180)
    ev.run()
    ev.selectbox(key="event_date").set_value(DATE).run()
    ev.session_state["ev_tab"] = "취소·지연 등록"
    ev.run()
    next(b for b in ev.selectbox if b.label == "요청").set_value(cx).run()
    next(c for c in ev.checkbox if c.label == "빈 시간에 넣을 다른 요청 찾기").uncheck().run()
    assert not ev.exception, [e.message for e in ev.exception]
    labels = {b.label for b in ev.button}
    assert "다른 요청 찾기" not in labels and "바뀔 일정 계산" not in labels and "이대로 적용" in labels
    assert any("취소 확인" in m.value for m in ev.markdown)
    next(t for t in ev.text_input if t.key == "event_actor").input("테스트").run()
    _btn(ev, "이대로 적용").click().run()
    assert not ev.exception, [e.message for e in ev.exception]
    assert cx in Store(_temp_store).cancelled_ids(DATE)
    _btn(ev, "확인하고 목록에서 보기").click().run()

    # 지연 30분: 계산 단추를 눌러야 적용할 수 있다
    ev.session_state["ev_tab"] = "취소·지연 등록"
    ev.run()
    ev.radio(key="ev_kind_pick").set_value("시작 지연").run()
    next(b for b in ev.selectbox if b.label == "요청").set_value(dl).run()
    assert any("바뀔 일정 계산·확인" in m.value for m in ev.markdown)
    assert "이대로 적용" not in {b.label for b in ev.button}
    _btn(ev, "바뀔 일정 계산").click().run()
    assert not ev.exception, [e.message for e in ev.exception]
    if "이대로 적용" in {b.label for b in ev.button}:
        next(t for t in ev.text_input if t.key == "event_actor").input("테스트").run()
        _btn(ev, "이대로 적용").click().run()
        assert not ev.exception, [e.message for e in ev.exception]
        _btn(ev, "확인하고 목록에서 보기").click().run()
        assert ev.session_state["ev_tab"] == "취소·지연 목록"
        assert sum("바뀜 · 일정" in m.value for m in ev.markdown) == 2
        assert len(Store(_temp_store).events(DATE)) == 2
