"""오늘의 현황 화면: 계산 전 → (하루 배정 비교에서 계산) → 제안·미배정 → 승인 → 확정. 카드 숫자와 표 행 수가 같다."""
from pathlib import Path

import pytest

from tests._day_helpers import approve_all

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not (ROOT / "data" / "processed" / "requests.csv").exists(),
                                reason="생성 데이터 없음")


def _counts(at) -> dict[str, int]:
    """진행 막대 아래 범례(상태 이름 + 건수)에서 읽는다. 0건인 상태는 범례에 없다(2026-12-09 '상세 확인' 뺌)."""
    from tests._status_helpers import status_counts
    return status_counts(at)


def _metric(at, label):
    return f"{_counts(at).get(label, 0)}건"


def _table(at):
    return next(d.value for d in at.dataframe if "비고" in d.value.columns)


def test_status_flow(_temp_store):
    from streamlit.testing.v1 import AppTest

    st_page = AppTest.from_file(str(ROOT / "app" / "status_board.py"), default_timeout=120)
    st_page.run()
    assert not st_page.exception, [e.message for e in st_page.exception]
    date = "2026-11-02"
    st_page.session_state["status_date"] = date   # 운영일 목록 칸은 뺐다(12/09)
    st_page.run()
    assert _metric(st_page, "승인 기다림") == "0건" and _metric(st_page, "매칭 기다림") != "0건"
    assert any("매칭을 아직 하지 않았습니다" in m.value for m in st_page.markdown)

    # 하루 배정 비교에서 같은 날짜 계산 + 모두 수락 → 승인
    day = AppTest.from_file(str(ROOT / "app" / "day_compare.py"), default_timeout=180)
    day.run()
    day.selectbox(key="dc_date").set_value(date).run()
    approve_all(day)
    assert not day.exception, [e.message for e in day.exception]

    st_page.run()
    assert not st_page.exception, [e.message for e in st_page.exception]
    assert _metric(st_page, "매칭 기다림") == "0건"
    confirmed = int(_metric(st_page, "확정").rstrip("건"))
    assert confirmed > 0 and _metric(st_page, "승인 기다림") == "0건"     # AI 최적화안을 모두 확정했으므로
    assert int(_metric(st_page, "매칭 불가").rstrip("건")) > 0
    total = sum(_counts(st_page).values())     # 상태별 건수 합 = 목록 행 수
    assert len(_table(st_page)) == total

    # 서비스 필터를 바꿔도 숫자와 표가 같다
    st_page.selectbox(key="status_service").set_value("병원동행").run()
    total = sum(_counts(st_page).values())
    table = _table(st_page)
    assert len(table) == total and all(v.startswith("병원동행") for v in table["서비스"])


def test_weather_shows_real_today_and_tomorrow_without_live_call(_temp_store):
    """날씨 칸은 실제 오늘·내일 제목을 늘 보이고, 테스트(SEORON_NO_LIVE_API=1)에서는 외부 호출 단추를 끈다."""
    import datetime as dt

    from streamlit.testing.v1 import AppTest

    from adapters import weather
    page = AppTest.from_file(str(ROOT / "app" / "status_board.py"), default_timeout=120)
    page.run()
    assert not page.exception, [e.message for e in page.exception]
    page.button(key="wx_toggle").click().run()          # 작은 날씨 카드에서 '자세히 보기'를 펼친다
    assert not page.exception, [e.message for e in page.exception]
    today = dt.datetime.now(weather.KST).date()
    md = " ".join(m.value for m in page.markdown)
    assert f"오늘 ({today.month}/{today.day})" in md
    tomorrow = today + dt.timedelta(days=1)
    assert f"내일 ({tomorrow.month}/{tomorrow.day})" in md
    btn = next(b for b in page.button if b.label == "기상청에서 지금 새로 받기")
    assert btn.disabled
    assert "weather_result" not in page.session_state
