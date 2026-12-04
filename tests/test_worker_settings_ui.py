"""인력·근무 화면: 휴게 표시가 계산과 같은 규칙을 따르고, 이동수단 기본값은 대중교통(2026-12-03)."""
from pathlib import Path

import pytest

from planner.breaks import setting_label

ROOT = Path(__file__).resolve().parent.parent


def test_break_inside_rule_window_is_shown_as_flexible():
    assert setting_label(720, 60, 540, 1080) == "12:00~14:00 중 60분"
    assert setting_label(780, 60, 540, 1080) == "12:00~14:00 중 60분"     # 창 안이면 어디서 시작하든 규정대로


def test_break_outside_window_stays_fixed():
    assert setting_label(900, 60, 540, 1080) == "15:00부터 60분"


@pytest.mark.skipif(not (ROOT / "data" / "processed" / "workers.csv").exists(), reason="생성 데이터 없음")
def test_workers_page_defaults_transit_and_rule_break(_temp_store):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app" / "workers.py"), default_timeout=120).run()
    assert not at.exception, [e.message for e in at.exception]
    table = at.dataframe[0].value
    assert set(table["이동수단"]) == {"대중교통"}
    # 2026-12-05: 요일별 시간표·주 15시간 규정 — 가상 인력 모두 주 한도를 지킨다
    assert set(table["주 한도"]) == {"지킴"}
    assert all("(주 " in t for t in table["근무"])
    assert at.multiselect[0].value == ["대중교통"]
    assert not any("자동차 기준으로만" in c.value for c in at.caption)
