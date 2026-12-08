"""'요청 접수' 빈칸 양식 → 저장소 요청(ready) 흐름, 현장 체험 메모 화면 단순화."""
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


def _sel(at, label):
    return next(s for s in at.selectbox if s.label == label)


def _svc(at):
    return next(r for r in at.radio if r.label == "서비스")


def _first_day():
    d = pd.read_csv(ROOT / "data/processed/requests.csv", usecols=["service_date"])["service_date"]
    return dt.date.fromisoformat(d.min())


def _who(at):
    next(t for t in at.text_input if t.label == "넣는 사람").input("테스트 담당자").run()


def test_household_form_puts_ready_request(_temp_store):
    at = _form().run()
    assert not at.exception, [e.message for e in at.exception]
    assert _btn(at, "이대로 접수하기").disabled          # 빈칸이 있으면 누를 수 없다
    from app._names import elder_label
    assert elder_label("B0001") in at.selectbox[0].format_func("B0001")   # 가린 이름(번호)으로 찾는다
    at.selectbox[0].set_value("B0001").run()
    _svc(at).set_value("가사지원").run()
    at.date_input[0].set_value(_first_day()).run()
    _sel(at, "시작하면 좋은 시각").set_value("10:00").run()          # 여유 기본 앞뒤 30분
    _sel(at, "필요한 시간").set_value("2시간").run()
    _who(at)
    assert not _btn(at, "이대로 접수하기").disabled
    _btn(at, "이대로 접수하기").click().run()
    assert not at.exception, [e.message for e in at.exception]

    from store import Store
    reqs = Store(_temp_store).ready_requests()
    assert len(reqs) == 1
    r = reqs[0]
    assert r["request_id"].startswith("카드-양식-") and r["service_type"] == "household_support"
    assert (r["earliest_start_min"], r["latest_start_min"], r["service_minutes"]) == (570, 630, 120)
    assert r["priority"] == 1                                     # 퇴원일을 안 넣으면 높이지 않는다
    assert any("요청을 넣었습니다" in m.value for m in at.success)
    assert at.selectbox[0].value is None                          # 저장 뒤 칸이 비워진다


def test_escort_form_window_from_appointment_and_discharge_priority(_temp_store):
    from intake.to_request import _config
    cfg = _config()
    hos = pd.read_csv(ROOT / "data/processed/hospitals.csv", dtype={"hospital_id": str})
    dup = hos[hos["name"].duplicated(keep=False)].iloc[0]         # 같은 이름 병원도 고른 곳으로 저장된다
    day = _first_day()
    at = _form().run()
    at.selectbox[0].set_value("B0002").run()
    _svc(at).set_value("병원동행").run()
    at.date_input[0].set_value(day).run()
    _sel(at, "병원 예약 시각").set_value("10:30").run()
    _sel(at, "병원에 머무는 시간").set_value("1시간 30분").run()
    _sel(at, "병원").set_value(dup["hospital_id"]).run()          # 이름 · 주소로 고른다
    next(r for r in at.radio if r.label == "요청한 사람").set_value("보호자").run()
    next(t for t in at.text_input if t.label == "진료과").input("정형외과").run()
    next(r for r in at.radio if r.label == "이동 도구").set_value("휠체어").run()
    next(r for r in at.radio if r.label == "귀가까지 함께").set_value("함께 귀가").run()
    preview = " ".join(m.value for m in at.markdown)
    assert "접수 전" in preview and "정형외과" in preview and "휠체어" in preview   # 오른쪽 완성 카드 미리 보기
    at.date_input[1].set_value(day - dt.timedelta(days=3)).run()   # 실제 퇴원 3일 뒤
    _who(at)
    _btn(at, "이대로 접수하기").click().run()
    assert not at.exception, [e.message for e in at.exception]
    from store import Store
    r = Store(_temp_store).ready_requests()[0]
    assert r["hospital_node"] == f"HOSP:{dup['hospital_id']}"
    assert r["appointment_min"] == 630 and r["hospital_stay_min"] == 90
    assert r["earliest_start_min"] == 630 - cfg["escort_depart_window_min"]
    assert r["latest_start_min"] == 630 - cfg["arrival_buffer_min"]
    assert r["priority"] == 2
    assert "department" not in r and "mobility_aid" not in r                 # 기록용 칸은 배정 입력에 섞지 않는다
    from app._request_card import request_fields
    v, _ = request_fields(Store(_temp_store), ROOT / "data/processed", r["request_id"])
    assert (v["requester"], v["department"], v["mobility_aid"], v["return_trip"]) == ("보호자", "정형외과", "휠체어", "함께 귀가")


def test_new_beneficiary_and_api_hospital_flow_into_day(_temp_store, monkeypatch):
    """새 어르신(동 중심 위치)과 심평원 검색 병원으로 넣은 요청이 그날 계산 입력에 이동시간과 함께 들어간다."""
    import adapters.hospital_search as hs
    fake = {"hospital_id": "TESTYKIHO1", "name": "방주테스트병원", "class_name": "의원",
            "address": "경기도 화성시 가상로 1", "lat": 37.20, "lon": 127.07}
    monkeypatch.setattr(hs, "search_hospitals", lambda name: hs.SearchResult(ok=True, hospitals=[fake], total=1))
    day = _first_day()
    at = _form().run()
    _who(at)
    nb = [t for t in at.text_input if t.label == "이름"][0]
    nb.input("김동민").run()
    at.selectbox[1].set_value(sorted(pd.read_csv(ROOT / "data/processed/beneficiaries.csv")["dong"].unique())[0]).run()
    at.selectbox[2].set_value("walker").run()
    _btn(at, "이 어르신 등록").click().run()
    assert not at.exception, [e.message for e in at.exception]
    assert "김동민" in at.selectbox[0].format_func(at.selectbox[0].value)     # 등록하자마자 골라져 있다(전체 이름)
    _svc(at).set_value("병원동행").run()
    at.date_input[0].set_value(day).run()
    _sel(at, "병원 예약 시각").set_value("11:00").run()
    _sel(at, "병원에 머무는 시간").set_value("1시간").run()
    next(t for t in at.text_input if t.label == "병원 이름").input("방주").run()
    _btn(at, "그래도 없으면 심평원에서 실시간 찾기").click().run()
    assert _sel(at, "병원").value == "TESTYKIHO1"                   # 하나만 찾았으면 바로 골라진다
    _btn(at, "이대로 접수하기").click().run()
    assert not at.exception, [e.message for e in at.exception]

    from planner.data import load_day
    from store import Store
    s = Store(_temp_store)
    assert {p["location_source"] for p in s.places()} == {"dong_center", "hira_api"}
    req = s.ready_requests()[0]
    inst = load_day(ROOT / "data/processed", day.isoformat(), **s.day_inputs(day.isoformat()))
    mine = next(r for r in inst.requests if r["request_id"] == req["request_id"])
    assert (mine["home_node"], mine["hospital_node"]) in inst.travel        # 집↔병원 이동시간이 있다
    assert (mine["hospital_node"], mine["home_node"]) in inst.travel
    w0 = inst.workers[0]["base_node"]
    if inst.worker_travel:                                                  # 대중교통 인력 이동표에도 들어간다
        assert (w0, mine["home_node"]) in inst.worker_travel["transit"]
    else:
        assert (w0, mine["home_node"]) in inst.travel


def test_time_and_duration_typed_by_hand():
    """목록에 없는 값을 직접 적어도 읽는다. 못 읽는 글은 빈칸과 구분한다('' / 0)."""
    from app._form_time import _dur, _parse_dur, _parse_time
    assert [_parse_time(v) for v in ("10:30", "1030", "930", "9시 45분", "10", None, "")] ==         ["10:30", "10:30", "09:30", "09:45", "10:00", None, None]
    assert _parse_time("아무거나") == "" and _parse_time("25:00") == ""
    assert [_parse_dur(v, 10, 480) for v in ("1시간 30분", "90", "90분", "1:30", "2시간", None)] == [90, 90, 90, 90, 120, None]
    assert _parse_dur("9시간", 10, 480) == 0 and _parse_dur("모름", 10, 480) == 0
    assert (_dur(90), _dur(60), _dur(40)) == ("1시간 30분", "1시간", "40분")


def test_api_search_failure_is_shown_not_hidden(_temp_store, monkeypatch):
    import adapters.hospital_search as hs
    monkeypatch.setattr(hs, "search_hospitals",
                        lambda name: hs.SearchResult(ok=False, error="병원 검색 API가 제때 응답하지 않았습니다."))
    at = _form().run()
    _svc(at).set_value("병원동행").run()
    next(t for t in at.text_input if t.label == "병원 이름").input("없는병원이름").run()
    _btn(at, "그래도 없으면 심평원에서 실시간 찾기").click().run()
    assert any("제때 응답하지" in e.value for e in at.error)


def test_field_mode_memo_screen_is_same_as_full(_temp_store, monkeypatch):
    """2026-12-08: 현장 체험(field) 계정도 붙여넣기·파일·사진 업로드가 있는 같은 상담 메모 화면을 쓴다.
    (예전에는 field 에서 '붙여넣기 + 연습 3개'만 보이고 사진 올리기가 없어, 본 링크에서 사진을 못 올렸다.)"""
    import adapters.llm as llm
    monkeypatch.setattr(llm, "load_config", lambda *a, **k: None)   # 테스트에서 외부 AI를 부르지 않는다
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app" / "request_cards.py"), default_timeout=120)
    at.session_state["auth_mode"] = "field"
    at.session_state["auth_user"] = "복지사A"
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert at.radio(key="memo_src").options == ["메모 붙여넣기", "메모 파일 올리기", "사진 업로드"]
    at.radio(key="memo_src").set_value("사진 업로드").run()
    assert not at.exception, [e.message for e in at.exception]
    at.radio(key="memo_src").set_value("메모 붙여넣기").run()
    # 새 메모: AI 연결이 없으면 규칙 정리로 바꾼 것을 밝히고, 처리자는 로그인 이름으로 채운다
    at.text_area(key="memo_paste").input("[상담 메모] 접수 2026-11-10 10:00\n대상자 B0001 어르신 가사지원 요청.").run()
    _btn(at, "AI로 정리하기").click().run()
    assert not at.exception, [e.message for e in at.exception]
    assert any("규칙으로 정리" in c.value for c in at.caption)
    assert next(t for t in at.text_input if t.label == "처리자").value == "복지사A"


def test_hospital_search_parses_and_drops_rows_without_coords():
    from adapters.hospital_search import search_hospitals

    class Fake:
        def fetch_body(self, api, **v):
            assert api == "hospital_search" and v == {"name": "방주"}
            return ("<response><body><totalCount>2</totalCount><items>"
                    "<item><ykiho>A1</ykiho><yadmNm>방주의원</yadmNm><clCdNm>의원</clCdNm><addr>주소1</addr>"
                    "<XPos>127.1</XPos><YPos>37.2</YPos></item>"
                    "<item><ykiho>A2</ykiho><yadmNm>좌표없음의원</yadmNm><clCdNm>의원</clCdNm><addr>주소2</addr></item>"
                    "</items></body></response>")

    r = search_hospitals("방주", client=Fake())
    assert r.ok and r.total == 2 and [h["hospital_id"] for h in r.hospitals] == ["A1"]
    assert r.hospitals[0]["lat"] == 37.2 and r.hospitals[0]["lon"] == 127.1
    assert not search_hospitals("방").ok                     # 한 글자는 찾지 않는다


def test_hospital_search_without_key_says_so(monkeypatch):
    from adapters.hospital_search import search_hospitals
    monkeypatch.delenv("KOREACONNECT_API_USER_KEY_ID", raising=False)
    import dotenv
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)   # 실제 .env 키로 호출하지 않게
    r = search_hospitals("방주")
    assert not r.ok and "인증키" in r.error and r.hospitals == []


def test_hospital_search_html_page_is_explained():
    from adapters.hospital_search import search_hospitals

    class Html:
        def fetch_body(self, api, **v):
            return "<!DOCTYPE html><html><body>접근이 차단되었습니다</body></html>"

    r = search_hospitals("방주", client=Html())
    assert not r.ok and "웹페이지" in r.error and r.hospitals == []


def test_hospital_search_unreadable_body_shows_what_came():
    from adapters.hospital_search import search_hospitals
    from f0.apiclient import ApiCallError

    class Plain:
        def fetch_body(self, api, **v):
            e = ApiCallError("invalid_response", "알 수 없는 응답 형식(text/plain)")
            e.body_head, e.content_type, e.status = "Access Denied", "text/plain", 200
            raise e

    r = search_hospitals("방주", client=Plain())
    assert not r.ok and "Access Denied" in r.error and "text/plain" in r.error


def test_firewall_block_message():
    from adapters.hospital_search import search_hospitals
    from f0.apiclient import ApiCallError

    class Waf:
        def fetch_body(self, api, **v):
            e = ApiCallError("invalid_response", "x")
            e.body_head = "<br> <br> <center> <h2> The request / response that are contrary to the Web firewall"
            e.content_type, e.status = "text/html", 200
            raise e

    r = search_hospitals("방주", client=Waf())
    assert not r.ok and "방화벽" in r.error and "미리 받아 둔" in r.error


def test_wide_list_hospital_is_found_without_api(_temp_store):
    """미리 받은 넓은 목록에 있는 권역 밖 병원은 실시간 검색 없이 찾고, 고르면 장소(hira_list)로 저장된다."""
    wide = ROOT / "data/processed/hospitals_wide.csv"
    if not wide.exists():
        pytest.skip("넓은 병원 목록 없음")
    region = pd.read_csv(ROOT / "data/processed/hospitals.csv", dtype={"hospital_id": str})
    w = pd.read_csv(wide, dtype={"hospital_id": str})
    outside = w[~w["hospital_id"].isin(region["hospital_id"])].iloc[0]
    day = _first_day()
    at = _form().run()
    at.selectbox[0].set_value("B0003").run()
    _svc(at).set_value("병원동행").run()
    at.date_input[0].set_value(day).run()
    _sel(at, "병원 예약 시각").set_value("11:00").run()
    _sel(at, "병원에 머무는 시간").set_value("1시간").run()
    _sel(at, "병원").set_value(outside["hospital_id"]).run()
    _who(at)
    _btn(at, "이대로 접수하기").click().run()
    assert not at.exception, [e.message for e in at.exception]
    from store import Store
    s = Store(_temp_store)
    assert [p["location_source"] for p in s.places()] == ["hira_list"]
    assert s.ready_requests()[0]["hospital_node"] == f"HOSP:{outside['hospital_id']}"


def test_submit_inside_intake_goes_to_list_with_notice(_temp_store):
    """돌봄 요청 안에서 접수하면 요청 목록으로 넘어가고, 방금 넣은 요청을 알림과 함께 펼쳐 보여 준다."""
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app" / "request_intake.py"), default_timeout=180)
    at.session_state["intake_view"] = "요청 접수"
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    at.selectbox[0].set_value("B0001").run()
    _svc(at).set_value("가사지원").run()
    at.date_input[0].set_value(_first_day()).run()
    _sel(at, "시작하면 좋은 시각").set_value("10:00").run()
    _sel(at, "필요한 시간").set_value("2시간").run()
    _who(at)
    _btn(at, "이대로 접수하기").click().run()
    assert not at.exception, [e.message for e in at.exception]
    assert at.session_state["intake_view"] == "요청 목록"
    assert any("접수했습니다" in m.value and "카드-양식-" in m.value for m in at.markdown)


def test_hospital_pick_lists_everything_without_typing(_temp_store):
    """병원 고르기 칸에 권역·미리 받은 목록이 처음부터 들어 있어, 엔터 없이 적는 대로 좁혀진다."""
    at = _form().run()
    _svc(at).set_value("병원동행").run()
    pick = next(s for s in at.selectbox if s.label == "병원")
    region = pd.read_csv(ROOT / "data/processed/hospitals.csv", dtype={"hospital_id": str})
    assert len(pick.options) >= len(region)                        # 이름을 적기 전부터 전체 목록
    assert next(b for b in at.button if b.label == "그래도 없으면 심평원에서 실시간 찾기").disabled   # 이름 전엔 꺼짐


@pytest.mark.parametrize("kind, word", [("timeout", "25초"), ("server", "느려")])
def test_hospital_search_slow_platform_words(kind, word):
    from adapters.hospital_search import search_hospitals
    from f0.apiclient import ApiCallError

    class C:
        def fetch_body(self, *a, **k):
            raise ApiCallError(kind, "x", 503 if kind == "server" else None)
    r = search_hospitals("동탄", client=C())
    assert not r.ok and word in r.error


def test_memo_name_differs_from_registry_shows_warning(_temp_store, monkeypatch):
    """2026-12-08: 메모 'B0136 최용구 어르신'이 명단의 B0136(다른 이름)으로 아무 표시 없이 접수될 뻔했다."""
    import adapters.llm as llm
    from f0.names import synthetic_name
    monkeypatch.setattr(llm, "load_config", lambda *a, **k: None)
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app" / "request_cards.py"), default_timeout=120)
    at.session_state["auth_user"] = "복지사A"
    at.run()
    at.text_area(key="memo_paste").input("[상담 메모] 접수 2026-11-10 10:00\n대상자 B0136 최용구 어르신 가사지원 요청.").run()
    _btn(at, "AI로 정리하기").click().run()
    assert not at.exception, [e.message for e in at.exception]
    warn = [m.value for m in at.markdown if "<div class='mf-warn'>" in m.value]
    assert warn and "최용구" in warn[0] and synthetic_name("B0136") in warn[0]
