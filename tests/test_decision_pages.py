"""화면에서 못 맡은 요청 처리 결정을 남기면 오늘의 현황 '먼저 볼 것'에서 빠진다(2026-12-03)."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "processed"
pytestmark = pytest.mark.skipif(not (DATA / "requests.csv").exists(), reason="생성 데이터 없음")
DAY = "2026-12-04"


def test_save_decision_on_day_page_then_status_board(_temp_store, monkeypatch):
    monkeypatch.setenv("SEORON_TODAY", "2026-12-03")
    from streamlit.testing.v1 import AppTest
    day = AppTest.from_file(str(ROOT / "app" / "day_compare.py"), default_timeout=300)
    day.session_state["goto_date"] = DAY
    day.run()
    assert not day.exception, [e.message for e in day.exception]
    rid = day.selectbox(key="dec_rid_AI 최적화").value
    day.selectbox(key="dec_choice_AI 최적화").set_value("다른 기관·가족 연계")
    day.text_input(key="dec_memo_AI 최적화").input("딸이 동행")
    day.text_input(key="dec_actor_AI 최적화").input("김담당").run()
    day.button(key="dec_save_AI 최적화").click().run()
    assert not day.exception, [e.message for e in day.exception]

    from store import Store
    assert Store(_temp_store).unassigned_decisions(DAY)[rid]["decision"] == "다른 기관·가족 연계"

    board = AppTest.from_file(str(ROOT / "app" / "status_board.py"), default_timeout=300)
    board.run()
    assert not board.exception, [e.message for e in board.exception]
    board.sidebar.selectbox(key="status_date").set_value(DAY).run()
    table = next(d.value for d in board.dataframe if "비고" in d.value.columns)   # 전체 목록
    assert table.loc[table["요청"] == rid, "비고"].iloc[0].startswith("다른 기관·가족 연계")
    board.session_state["status_filter"] = "확인 필요"
    board.run()
    need = next((d.value for d in board.dataframe if "비고" in d.value.columns), None)
    assert need is None or rid not in set(need["요청"])          # 처리 결정한 요청은 '확인 필요'에서 빠진다


def test_high_priority_undecided_first_and_notice(_temp_store, monkeypatch):
    """현황 '처리하기'로 넘어오면 높음·미결정 건을 안내하고, 못 맡은 요청 표 맨 위에 둔다."""
    monkeypatch.setenv("SEORON_TODAY", "2026-12-03")
    from streamlit.testing.v1 import AppTest
    day = AppTest.from_file(str(ROOT / "app" / "day_compare.py"), default_timeout=300)
    day.session_state["goto_date"] = DAY
    day.session_state["goto_focus"] = "decide"
    day.run()
    assert not day.exception, [e.message for e in day.exception]
    table = next(d.value for d in day.dataframe if "왜 못 맡았나" in d.value.columns)
    pri = list(table["우선순위"])
    n_hi = pri.count("높음 · 먼저 처리")
    assert n_hi > 0 and pri[:n_hi] == ["높음 · 먼저 처리"] * n_hi       # 맨 위에 모여 있다
    notice = next(w.value for w in day.warning if "처리 결정이 필요한 우선순위 높음" in w.value)
    assert all(rid in notice for rid in table["요청"][:n_hi])
    assert day.selectbox(key="dec_rid_AI 최적화").value == table["요청"].iloc[0]   # 결정 폼도 그 건부터
