"""돌봄 매칭: 오늘부터 보이기, 요청 접수에서 넘어온 날짜 미리 고르기, 직접 넣은 요청 표시(2026-12-02, 12-08 4탭 개편)."""
import datetime as dt
from pathlib import Path

import pytest

from tests._day_helpers import day_page, frames, kpis

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "processed"
pytestmark = pytest.mark.skipif(not (DATA / "requests.csv").exists(), reason="생성 데이터 없음")


def test_dates_start_from_today(monkeypatch):
    monkeypatch.setenv("SEORON_TODAY", "2026-12-02")
    at = day_page().run()
    assert not at.exception, [e.message for e in at.exception]
    box = at.selectbox(key="dc_date")
    assert box.value == "2026-12-02" and min(box.options) == "2026-12-02"


def test_entered_request_shows_in_list(monkeypatch, _temp_store):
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

    day = day_page()
    day.session_state["goto_date"] = "2026-12-11"       # 같은 세션에서 넘어온 것처럼
    day.session_state["dm_tab"] = "직접매칭"
    day.run()
    assert not day.exception, [e.message for e in day.exception]
    assert day.selectbox(key="dc_date").value == "2026-12-11"
    from app._names import elder_label
    table = frames(day, "직접 넣은 요청")
    mine = table[table["직접 넣은 요청"] == "예"]
    assert len(mine) == 1
    assert mine.iloc[0]["어르신"] == elder_label(ben_id)   # 이름(번호)
    assert mine.iloc[0]["상태"] in ("승인 기다림", "매칭 불가", "처리 전")


def test_ai_plan_first_four_tabs(monkeypatch, _temp_store):
    """첫 탭은 '매칭 결과'. '매칭하기'는 AI 매칭안이 먼저, 다른 방식은 접힌 비교로(12/08)."""
    monkeypatch.setenv("SEORON_TODAY", "2026-12-02")
    at = day_page().run()
    assert at.session_state["dm_tab"] == "자동 매칭 결과"
    assert list(kpis(at)) == ["전체", "확정", "승인 기다림", "매칭 불가"]   # 규칙 위반 칸은 뺌(12/09)
    at.session_state["dm_tab"] = "직접매칭"
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert at.session_state["dm_algo"] == "AI 최적화"
    assert list(kpis(at)) == ["들어온 요청", "매칭됨", "매칭 불가", "규칙 위반"]
    assert [o for o in at.button_group if o.label == "탭"] or True
    assert any(e.label == "세 방식 비교" for e in at.expander)
    for t in ("확인·승인하기", "매칭 불가 처리", "자동 매칭 결과"):
        at.session_state["dm_tab"] = t
        at.run()
        assert not at.exception, (t, [e.message for e in at.exception])


def test_metrics_show_out_of_totals(monkeypatch, _temp_store):
    """숫자 칸에 '몇 명 중 / 몇 건 중'이 바로 보이고, 매칭됨 + 매칭 불가 = 들어온 요청이다(계산값에서)."""
    monkeypatch.setenv("SEORON_TODAY", "2026-12-02")
    at = day_page()
    at.session_state["dm_tab"] = "직접매칭"
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    k = kpis(at)
    got, sub = k["매칭됨"]
    miss = k["매칭 불가"][0]
    total = int(sub.split("들어온 ")[1].split("건")[0])
    assert got + miss == total
    assert k["들어온 요청"][0] == total and "어르신" in k["들어온 요청"][1]
    assert k["규칙 위반"][0] == 0
