"""담당자 승인(돌봄 매칭 '승인하기' 탭): AI 최적화가 기본이고, 수락으로 채운 뒤 '승인 적용'을 눌러야만 확정된다(2026-12-08 4탭 개편)."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


from tests._day_helpers import accept_all, kpis  # noqa: E402


def _btn(at, label):
    return next(b for b in at.button if b.label == label)


def _approve_tab():
    from tests._day_helpers import day_page
    at = day_page(180)
    at.session_state["dm_tab"] = "확인·승인하기"
    return at


def test_accept_all_then_apply(_temp_store):
    if not (ROOT / "data" / "processed" / "requests.csv").exists():
        pytest.skip("생성 데이터 없음")
    from store import Store

    at = _approve_tab().run()
    assert not at.exception, [e.message for e in at.exception]
    assert at.session_state["dm_algo"] == "AI 최적화"
    date = at.selectbox(key="dc_date").value
    assert not Store(_temp_store).confirmed(date)       # 화면을 연 것만으로는 확정되지 않는다
    assert any("승인 기다림" in m.value for m in at.markdown)

    accept_all(at)
    assert not at.exception, [e.message for e in at.exception]
    confirmed = Store(_temp_store).confirmed(date)      # 승인한 뒤에만 확정 — 저장소에 남는다
    assert confirmed and all(c["run_id"].startswith("run-") for c in confirmed)
    assert at.success, "승인 결과를 알려야 한다"

    # 새로고침(새 세션)해도 확정이 남아 있고, '매칭 결과'에서 확정 내역이 보인다
    from tests._day_helpers import day_page
    at2 = day_page(180)
    at2.session_state["dm_tab"] = "자동 매칭 결과"
    at2.run()
    assert not at2.exception, [e.message for e in at2.exception]
    assert kpis(at2)["확정"][0] == len(confirmed)
    assert at2.dataframe, "확정 내역 표가 보여야 한다"


def test_double_click_apply_confirms_once(_temp_store):
    """AT-08: 승인한 뒤에는 같은 건을 다시 승인할 단추가 없고, 일정 버전은 1에 머문다."""
    if not (ROOT / "data" / "processed" / "requests.csv").exists():
        pytest.skip("생성 데이터 없음")
    from store import Store

    at = _approve_tab().run()
    date = at.selectbox(key="dc_date").value
    accept_all(at)
    n = len(Store(_temp_store).confirmed(date))
    assert n > 0 and Store(_temp_store).schedule_version(date) == 1
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert len(Store(_temp_store).confirmed(date)) == n
    assert Store(_temp_store).schedule_version(date) == 1


def test_approve_with_actual_transit_check(_temp_store, monkeypatch):
    """인력 모두 대중교통 → '연결 구간 실제 조회'(가짜 조회: 모든 구간 대략값 +6분) → 승인에서 '실제 조회 반영안'을
    고르면 늦춘 시각 그대로 확정되고, 감사 기록에 근거(transit_actual)가 남는다."""
    if not (ROOT / "data" / "processed" / "requests.csv").exists():
        pytest.skip("생성 데이터 없음")
    if not (ROOT / "data" / "processed" / "worker_transit_model.json").exists():
        pytest.skip("대중교통 보정 모형 없음")
    import pandas as pd
    from streamlit.testing.v1 import AppTest

    import f0.apiclient
    from adapters import worker_transit as wt
    from planner.approval import ACCEPT
    from store import Store

    seen: dict = {}

    def fake_live_tools(raw_dir, nodes_path, foot_url, client):
        def query(legs):
            new = [l for l in legs if (l["from_id"], l["to_id"]) not in seen]
            for l in new:
                seen[(l["from_id"], l["to_id"])] = (l["model_min"] or 30.0) + 6
            return len(new)

        def load_raw():
            return pd.DataFrame([{"from_id": a, "to_id": b, "pair_status": "ok", "duration_seconds": m * 60}
                                 for (a, b), m in seen.items()])

        def walk(a, b):
            return None
        walk.state = {"up": True}
        return query, load_raw, walk

    monkeypatch.setattr(wt, "live_tools", fake_live_tools)
    monkeypatch.setattr(f0.apiclient, "PlatformClient", lambda *a, **k: object())

    at = AppTest.from_file(str(ROOT / "app" / "day_compare.py"), default_timeout=240)
    at.session_state["dm_tab"] = "확인·승인하기"
    at.run()
    at.radio(key="worker_share").set_value("모두 대중교통").run()
    assert not at.exception, [e.message for e in at.exception]
    assert any("대략값" in i.value for i in at.info), "확인 전에는 승인 표가 대략값이라고 알려야 한다"

    date = at.selectbox(key="dc_date").value
    at.button(key=f"chk_btn_{date}").click().run()
    assert not at.exception, [e.message for e in at.exception]
    assert any("실제 값으로 확인" in s.value for s in at.success), [w.value for w in at.warning]
    rq = next(r for r in at.radio if r.label == "승인할 시각")
    assert rq.value == "실제 조회 반영안"
    res = next(v for k, v in at.session_state.items() if str(k).startswith("wchk|"))
    assert res["confirmed"] and res["retimed"], "가짜 조회(+6분)인데 시각이 바뀐 요청이 없다"

    accept_all(at)
    assert not at.exception, [e.message for e in at.exception]
    got = {c["request_id"]: c["arrive_min"] for c in Store(_temp_store).confirmed(date)}
    want = {a["request_id"]: int(a["arrive_min"]) for a in res["plan"]}
    assert got == want, "확정 시각이 실제 조회 반영안과 다르다"
    acc = [r for r in Store(_temp_store).audit() if r["action"] == ACCEPT]
    assert acc and all(r["detail"].get("basis") == "transit_actual" for r in acc)


def test_decision_starts_as_needs_input(_temp_store):
    """2026-12-09 팀 의견: 결정은 처음 '입력 필요', '모두 수락으로 채우기' 단추 없음, 고르지 않고 적용하면 막고 알린다."""
    if not (ROOT / "data" / "processed" / "requests.csv").exists():
        pytest.skip("생성 데이터 없음")
    from store import Store

    at = _approve_tab().run()
    assert not at.exception, [e.message for e in at.exception]
    assert not [b for b in at.button if b.key == "dm_ap_fill"]
    assert any("① 결정 고르기" in m.value for m in at.markdown)
    decs = [v for k, v in at.session_state.to_dict().items() if k.startswith("dm_dec|") and not k.endswith("|v")]
    assert decs and all(d["결정"] == "입력 필요" for d in decs[0].values())
    date = at.selectbox(key="dc_date").value
    at.button(key="dm_ap_apply").click().run()
    assert any("수락·보류·거부" in w.value for w in at.warning)
    assert not Store(_temp_store).confirmed(date)
