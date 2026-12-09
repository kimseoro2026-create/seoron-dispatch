"""웹 신청서(2026-12-09): 신청 페이지 제출 → 수신함 → 지원자 리스트가 '대기'로 불러온다(승인은 복지사)."""
import datetime as dt
from pathlib import Path

import pytest

from intake import web_inbox as wi
from intake.applicants import parse_csv
from store import Store

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "fixtures" / "applicants" / "sample_responses.csv"
DONGS = [f"동탄{i}동" for i in range(1, 10)]


def _answers(**kw):
    a = {"notice": list(wi.NOTICE_ITEMS), "quals": [wi.QUAL_OPTIONS[0]], "name": "김미정", "phone": "010-0000-0001",
         "area": "동탄2동", "weekdays": ["월", "수"], "time": ["09:00~13:00"], "consent": True}
    a.update(kw)
    return a


def test_header_matches_google_form_sample():
    """질문 제목이 구글 폼 응답(예시 CSV)과 같아야 지원자 리스트가 그대로 읽는다."""
    import csv
    import io
    head = next(csv.reader(io.StringIO(SAMPLE.read_text(encoding="utf-8-sig"))))
    assert head == wi.FORM_HEADER and wi.HEADER[:-1] == wi.FORM_HEADER    # 마지막 '요일별 근무가능 시간'만 더함


def test_submit_then_read_parses_like_google_form(tmp_path):
    p = tmp_path / "inbox.db"
    now = dt.datetime(2026, 12, 9, 14, 5, 7, tzinfo=wi.KST)
    n = wi.submit(_answers(time=["09:00~13:00", "13:00~18:00"], weekdays=["월", "화", "수", "목", "금"]),
                  DONGS, path=p, now=now)
    assert n == 1
    header, rows, tab = wi.read_values(p)
    assert header == wi.HEADER and tab == "웹 신청서" and rows[0][0] == "2026. 12. 9 오후 2:05:07"
    d = wi.read_parsed(DONGS, p).rows[0].data
    assert d["name"] == "김미정" and d["phone"] == "010-0000-0001" and d["time_slot"] == "종일"
    assert d["weekdays"] == [0, 1, 2, 3, 4] and d["dongs"] == ["동탄2동"] and d["quals"] == ["요양보호사"]
    assert d["consent"]
    # 구글 폼 CSV 의 같은 사람 줄과 같은 결과(제출 시각, 쓰지 않는 공고 항목 수만 다름)
    same = parse_csv(SAMPLE.read_bytes(), DONGS).rows[0].data
    skip = ("submitted_at", "notice_checked", "week_slots")
    assert {k: v for k, v in d.items() if k not in skip} == {k: v for k, v in same.items() if k not in skip}


@pytest.mark.parametrize("change, word", [
    ({"consent": False}, "동의"),
    ({"notice": wi.NOTICE_ITEMS[:3]}, "모집공고"),
    ({"phone": "1234"}, "연락처"),
    ({"name": " "}, "성함"),
    ({"quals": []}, "자격"),
    ({"weekdays": []}, "요일"),
    ({"time": []}, "시간"),
])
def test_submit_refuses_incomplete(tmp_path, change, word):
    p = tmp_path / "inbox.db"
    with pytest.raises(ValueError, match=word):
        wi.submit(_answers(**change), DONGS, path=p)
    assert wi.read_values(p)[1] == []                       # 아무것도 쌓지 않는다


def test_week_slots_by_day(tmp_path):
    """요일마다 다른 시간: 웹 신청서에만 있는 열로 받아 지원자 행에 week_slots 로 남긴다(구글 폼 응답은 그대로)."""
    from intake.applicants import parse_week_slots
    assert parse_week_slots("월 오전, 수 단축종일, 금 종일") == {0: "오전", 2: "단축종일", 4: "종일"}
    p = tmp_path / "inbox.db"
    wi.submit(_answers(weekdays=None, time=None, week_slots={"화": "종일", "목": "오전"}), DONGS, path=p)
    d = wi.read_parsed(DONGS, p).rows[0].data
    assert d["weekdays"] == [1, 3] and d["week_slots"] == {"1": "종일", "3": "오전"}
    assert "week_slots" not in parse_csv(SAMPLE.read_bytes(), DONGS).rows[0].data


def test_applicants_page_prefills_week_from_web(_temp_store):
    """승인 화면의 요일별 근무 칸이 지원서에 적은 요일별 시간으로 채워진다."""
    _need_data()
    from streamlit.testing.v1 import AppTest
    wi.submit(_answers(weekdays=None, time=None, week_slots={"월": "오전", "수": "단축종일"}), DONGS)
    at = AppTest.from_file(str(ROOT / "app" / "applicants.py"), default_timeout=120)
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    aid = at.session_state["ap_pick"]
    got = [at.selectbox(key=f"ap_wk_{aid}_{d}").value for d in range(5)]
    assert got == ["오전", "쉼", "단축종일", "쉼", "쉼"]


def test_missing_inbox_is_empty(tmp_path):
    assert wi.read_values(tmp_path / "none.db")[1] == [] and not (tmp_path / "none.db").exists()


def test_inbox_cap(tmp_path, monkeypatch):
    p = tmp_path / "inbox.db"
    monkeypatch.setattr(wi, "MAX_ROWS", 1)
    wi.submit(_answers(), DONGS, path=p)
    with pytest.raises(ValueError, match="받을 수 없습니다"):
        wi.submit(_answers(phone="010-0000-0002"), DONGS, path=p)


def test_web_applicant_counts_as_online():
    from app._received import is_online
    assert is_online({"source": "웹 신청서"}) and is_online({"source": "구글 시트 '시트1'"})
    assert not is_online({"source": "CSV a.csv"})


def _need_data():
    if not (ROOT / "data" / "processed" / "workers.csv").exists():
        pytest.skip("생성 데이터 없음")


def _walk_to_confirm(at):
    """신청 페이지를 질문 하나씩 넘겨 마지막 동의 화면까지 간다(순서는 구글 폼과 같음)."""
    at.checkbox(key="w_start").check().run()                  # 첫 화면: 확인 체크하면 바로 다음
    assert at.session_state["ap_step"] == 0
    assert at.button(key="next").disabled                     # 모집공고 8가지를 다 체크하기 전에는 다음이 꺼져 있다
    for i in range(len(wi.NOTICE_ITEMS) - 1):
        at.checkbox(key=f"w_nt_{i}").check().run()
    assert at.button(key="next").disabled
    at.checkbox(key=f"w_nt_{len(wi.NOTICE_ITEMS) - 1}").check().run()
    assert not at.button(key="next").disabled
    at.button(key="next").click().run()
    assert at.session_state["ap_step"] == 1 and at.session_state["ap"]["notice"] is True
    at.button(key="next").click().run()                       # 자격을 안 고르면 막힘
    assert at.session_state["ap_step"] == 1
    at.pills(key="w_quals").set_value([wi.QUAL_OPTIONS[0]]).run()
    at.button(key="next").click().run()
    at.button[-1].click().run()                               # 이름 없이 다음 → 막힘
    assert at.session_state["ap_step"] == 2
    at.text_input(key="w_name").input("박정숙")
    at.button[-1].click().run()
    at.text_input(key="w_phone").input("1234")
    at.button[-1].click().run()
    assert at.session_state["ap_step"] == 3                   # 번호 형식이 틀리면 넘어가지 않는다
    at.text_input(key="w_phone").input("01000000002")
    at.button[-1].click().run()
    at.pills(key="w_east").set_value(["전체"]).run()          # '전체' → 동부권 9개 모두
    assert at.pills(key="w_east").value == ["전체", *wi.AREA_EAST]
    at.pills(key="w_east").set_value([]).run()                # '전체'를 다시 누르면 모두 풀림
    assert at.pills(key="w_east").value == []
    at.pills(key="w_east").set_value(["동탄5동"]).run()
    at.pills(key="w_north").set_value(list(wi.AREA_NORTH[:-1])).run()
    assert "전체" not in at.pills(key="w_north").value
    at.pills(key="w_north").set_value(list(wi.AREA_NORTH)).run()   # 하나씩 다 고르면 '전체'도 켜짐
    assert at.pills(key="w_north").value[0] == "전체"
    at.pills(key="w_north").set_value(["전체", "봉담읍"]).run()   # 다 고른 데서 나머지를 빼면 전체도 꺼짐
    assert at.pills(key="w_north").value == ["봉담읍"]
    at.button(key="next").click().run()
    at.pills(key="w_days").set_value(["전체"]).run()
    assert at.pills(key="w_days").value == ["전체", *wi.DAY_OPTIONS]
    at.pills(key="w_days").set_value(["전체", "월", "수"]).run()   # 다 고른 상태에서 화·목·금을 빼면 전체도 꺼짐
    assert at.pills(key="w_days").value == ["월", "수"]
    at.button(key="next").click().run()
    at.pills(key="w_slot_월").set_value("오후").run()          # 요일마다 시간을 따로 고른다
    at.button(key="next").click().run()
    assert at.session_state["ap_step"] == 6                   # 수요일 시간을 안 고르면 막힘
    at.pills(key="w_slot_수").set_value("단축종일").run()
    at.button(key="next").click().run()
    assert at.session_state["ap_step"] == 7
    assert not at.exception, [e.message for e in at.exception]


def test_apply_page_submit_flow():
    """신청 페이지: 질문 하나씩 → 확인·동의 → 접수. 수신함 한 줄이 구글 폼 응답과 같은 꼴."""
    _need_data()
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app" / "apply.py"), default_timeout=60)
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    _walk_to_confirm(at)
    at.button(key="back").click().run()                       # 이전으로 가도 답이 남아 있다
    assert at.session_state["ap_step"] == 6 and at.session_state["ap"]["week"] == {"월": "오후", "수": "단축종일"}
    at.button(key="next").click().run()
    at.button(key="submit").click().run()                     # 동의 없이 → 막힘
    assert at.session_state["ap_step"] == 7 and wi.read_values()[1] == []
    at.checkbox(key="w_consent").check()
    at.button(key="submit").click().run()
    assert not at.exception, [e.message for e in at.exception]
    assert at.session_state["ap_step"] == 8
    rows = wi.read_values()[1]
    assert len(rows) == 1 and rows[0][3:5] == ["박정숙", "010-0000-0002"]
    d = wi.read_parsed(DONGS).rows[0].data
    assert d["dongs"] == ["동탄5동"] and d["area_text"] == "동탄5동, 봉담읍"   # 북부권은 권역 밖 → 승인 때 복지사가 고름
    assert d["weekdays"] == [0, 2] and d["week_slots"] == {"0": "오후", "2": "단축종일"}
    assert "박정숙" not in " ".join(m.value for m in at.markdown)   # 접수 뒤 입력 내용을 다시 보여 주지 않는다


def test_apply_page_honeypot_is_dropped():
    """숨은 칸이 채워진 자동 제출은 접수 화면만 보여 주고 저장하지 않는다."""
    _need_data()
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app" / "apply.py"), default_timeout=60)
    at.run()
    _walk_to_confirm(at)
    at.text_input(key="hp_url").input("http://spam")
    at.checkbox(key="w_consent").check()
    at.button(key="submit").click().run()
    assert at.session_state["ap_step"] == 8 and wi.read_values()[1] == []
    at.button(key="again").click().run()
    assert at.session_state["ap_step"] == -1


def test_applicants_page_imports_web_inbox(_temp_store):
    """수신함이 있으면 지원자 리스트를 여는 것만으로 '대기'에 들어온다. 출처는 '웹 신청서', 승인은 하지 않는다."""
    _need_data()
    from streamlit.testing.v1 import AppTest
    wi.submit(_answers(), DONGS)
    wi.submit(_answers(name="이순자", phone="010-0000-0003", consent=True, area="상관없음"), DONGS)
    at = AppTest.from_file(str(ROOT / "app" / "applicants.py"), default_timeout=120)
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    got = Store(_temp_store).applicants()
    assert [a["name"] for a in got] == ["김미정", "이순자"] and {a["source"] for a in got} == {"웹 신청서"}
    assert {a["status"] for a in got} == {"대기"}
    assert any("웹 신청서에서 새 지원자 2명" in s.value for s in at.success), [s.value for s in at.success]
    at.run()                                                  # 다시 읽어도 바뀐 것으로 잡지 않는다
    assert not at.exception and not at.success and len(Store(_temp_store).applicants()) == 2


def test_applicants_page_without_inbox_has_no_web_panel():
    _need_data()
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app" / "applicants.py"), default_timeout=120)
    at.run()
    assert not at.exception and not wi.inbox_path().exists()
    assert not any("웹 신청서 연동" in c.value for c in at.caption)
