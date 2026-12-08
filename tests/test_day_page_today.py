"""배정·승인: 오늘부터 보이기, 요청 접수에서 넘어온 날짜 미리 고르기, 직접 넣은 요청 결과 상자(2026-12-02 사용자 요청)."""
import datetime as dt
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "processed"
pytestmark = pytest.mark.skipif(not (DATA / "requests.csv").exists(), reason="생성 데이터 없음")


def _day_page():
    from streamlit.testing.v1 import AppTest
    return AppTest.from_file(str(ROOT / "app" / "day_compare.py"), default_timeout=240)


def test_dates_start_from_today(monkeypatch):
    monkeypatch.setenv("SEORON_TODAY", "2026-12-02")
    at = _day_page().run()
    assert not at.exception, [e.message for e in at.exception]
    box = at.sidebar.selectbox[0]
    assert box.value == "2026-12-02" and min(box.options) == "2026-12-02"


def test_entered_request_shows_in_box_with_result(monkeypatch, _temp_store):
    monkeypatch.setenv("SEORON_TODAY", "2026-12-02")
    from streamlit.testing.v1 import AppTest
    form = AppTest.from_file(str(ROOT / "app" / "request_form.py"), default_timeout=120).run()
    import pandas as pd
    ben_id = str(pd.read_csv(DATA / "beneficiaries.csv", dtype={"beneficiary_id": str})["beneficiary_id"].iloc[0])
    form.selectbox[0].set_value(ben_id).run()   # 2026-12-08 어르신 80명으로 줄여 ID가 띄엄띄엄이다
    next(r for r in form.radio if r.label == "서비스").set_value("가사지원").run()
    form.date_input[0].set_value(dt.date(2026, 12, 11)).run()
    next(x for x in form.selectbox if x.label == "시작하면 좋은 시각").set_value("10:00").run()
    next(x for x in form.selectbox if x.label == "필요한 시간").set_value("2시간").run()
    next(t for t in form.text_input if t.label == "넣는 사람").input("테스트").run()
    next(b for b in form.button if b.label == "이대로 접수하기").click().run()
    assert form.session_state["goto_date"] == "2026-12-11"

    day = _day_page()
    day.session_state["goto_date"] = "2026-12-11"       # 같은 세션에서 넘어온 것처럼
    day.run()
    assert not day.exception, [e.message for e in day.exception]
    assert day.sidebar.selectbox[0].value == "2026-12-11"
    assert any("직접 넣은 요청 1건" in m.value for m in day.markdown)
    from app._names import elder_label
    table = next(d.value for d in day.dataframe if "요청번호" in d.value.columns)
    assert table.iloc[0]["어르신"] == elder_label(ben_id)   # 이름(번호)
    result = table.iloc[0][[c for c in table.columns if c.endswith("결과")][0]]
    assert result.startswith(("✅", "❌"))


def test_ai_plan_first_others_folded(monkeypatch, _temp_store):
    """세 방법을 나란히 두지 않는다: AI 배정 결과가 먼저, 기존 방식은 비교 한 줄과 접힌 곳·켜야 보이는 탭에만(12/02)."""
    monkeypatch.setenv("SEORON_TODAY", "2026-12-02")
    at = _day_page().run()
    assert not at.exception, [e.message for e in at.exception]
    assert any("AI 배정 결과" in h.value for h in at.subheader)
    assert [m.label for m in at.metric][:3] == ["제때 돌봄받는 어르신", "맡은 요청", "못 맡은 요청"]
    assert len(at.tabs) == 0                                       # 기본은 AI 일정만
    sel = next(s for s in at.selectbox if s.label == "승인할 배정안")
    assert sel.value == "AI 최적화"
    next(t for t in at.toggle if t.label == "다른 방법의 일정도 보기").set_value(True).run()
    assert not at.exception, [e.message for e in at.exception]
    assert [t.label for t in at.tabs] == ["AI 최적화", "신청순", "근거리"]


def test_metrics_show_out_of_totals(monkeypatch, _temp_store):
    """숫자 칸에 '몇 명 중 / 몇 건 중'이 바로 보이고, 맡은 + 못 맡은 = 들어온 요청이다(계산값에서)."""
    monkeypatch.setenv("SEORON_TODAY", "2026-12-02")
    at = _day_page().run()
    assert not at.exception, [e.message for e in at.exception]
    m = {x.label: x for x in at.metric[:3]}
    got = int(m["맡은 요청"].value.rstrip("건"))
    miss = int(m["못 맡은 요청"].value.rstrip("건"))
    total = int(m["맡은 요청"].delta.split()[1].rstrip("건"))
    assert got + miss == total
    assert m["제때 돌봄받는 어르신"].delta.startswith("요청한 ") and m["못 맡은 요청"].delta.startswith("못 받은 어르신 ")
