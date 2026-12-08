"""지원자 리스트(2026-12-03): 구글 폼 응답 읽기 → 대기 → 복지사 승인 → 인력 등록 → 배정 입력에 들어가고 검증 위반 0건."""
from pathlib import Path

import pytest

from intake.applicants import (mask_phone, match_dongs, normalize_phone, parse_csv, parse_rows, parse_slot,
                               worker_profile)
from store import Store

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "fixtures" / "applicants" / "sample_responses.csv"
DONGS = [f"동탄{i}동" for i in range(1, 10)]


def test_parse_sample_csv():
    t = parse_csv(SAMPLE.read_bytes(), DONGS)
    assert t.error is None and len(t.rows) == 3 and all(r.data for r in t.rows)
    a, b, c = (r.data for r in t.rows)
    assert a["phone"] == "010-0000-0001" and a["time_slot"] == "종일" and a["weekdays"] == [0, 1, 2, 3, 4]
    assert a["quals"] == ["요양보호사"] and a["dongs"] == ["동탄2동"]
    assert b["phone"] == "010-0000-0002"                  # 시트가 숫자로 읽어 잃은 앞자리 0
    assert b["dongs"] == ["동탄5동", "동탄6동"] and b["time_slot"] == "오전" and b["weekdays"] == [0, 2, 4]
    assert c["anywhere"] and c["dongs"] == [] and set(c["quals"]) == {"요양보호사", "생활지원사"}


def test_row_errors_are_not_filled_in():
    header = ["타임스탬프", "자격조건", "성함", "연락처", "활동가능지역", "근무가능요일", "근무가능 시간", "개인정보 수집 및 이용 동의"]
    t = parse_rows(header, [["x", "", "", "123", "동탄1동", "", "아무때나", ""]], DONGS)
    errs = " ".join(t.rows[0].errors)
    assert t.rows[0].data is None
    for word in ("성함", "연락처", "자격", "요일", "시간", "동의"):
        assert word in errs


def test_missing_column_reports_question_name():
    t = parse_rows(["타임스탬프", "성함", "연락처"], [], DONGS)
    assert t.error and "근무가능요일" in t.error


def test_small_helpers():
    assert normalize_phone("abc") is None and mask_phone("010-1234-5678") == "010-****-5678"
    assert parse_slot("09:00~13:00, 13:00~18:00") == "종일"
    assert parse_slot("09:00~13:00, 13:00~16:00") == "종일"
    assert parse_slot("13:00~16:00") == "오후"
    assert match_dongs("동탄 9동 근처", DONGS) == (["동탄9동"], False)
    half = worker_profile(skills=["household_support"], time_slot="오후", weekdays=[1, 3])
    # 근무 규정(2026-12-05): 오후 13~18시, 4시간 이상이라 휴게 30분(13시부터)
    assert (half["shift_start_min"], half["shift_end_min"], half["break_minutes"]) == (780, 1080, 30)
    assert half["week_slots"] == {"1": "오후", "3": "오후"}
    morning = worker_profile(skills=["household_support"], time_slot="오전", weekdays=[0, 2, 4])
    assert (morning["break_start_min"], morning["break_minutes"]) == (720, 30)
    full = worker_profile(skills=["hospital_escort"], time_slot="종일", weekdays=[0])
    assert (full["break_start_min"], full["break_minutes"], full["max_work_minutes"]) == (720, 60, 480)   # 종일 휴게 1시간(12-08)


def _imported(store):
    rows = [r.data for r in parse_csv(SAMPLE.read_bytes(), DONGS).rows]
    return store.import_applicants(rows, actor="김담당", source="예시")


def test_import_dedup_by_phone_and_decisions(_temp_store):
    s = Store(_temp_store)
    assert _imported(s)["new"] == 3
    again = _imported(s)
    assert again["new"] == 0 and again["unchanged"] == 3
    ap = s.applicants()
    assert [a["status"] for a in ap] == ["대기"] * 3
    with pytest.raises(ValueError):
        s.decide_applicant(ap[0]["applicant_id"], "반려", actor="김담당")          # 반려는 사유 필요
    with pytest.raises(ValueError):
        s.decide_applicant(ap[0]["applicant_id"], "승인", actor="김담당",        # 자격 확인 체크 없이 승인 불가
                           approve={"profile": worker_profile(skills=["household_support"], time_slot="종일",
                                                              weekdays=[0]), "dong": "동탄2동", "lat": 37.2, "lon": 127.1})
    s.decide_applicant(ap[2]["applicant_id"], "보류", actor="김담당", reason="면접 뒤 결정")
    assert _imported(s)["decided"] == 1                     # 처리한 사람은 다시 불러와도 바꾸지 않는다
    assert s.applicants("보류")[0]["reason"] == "면접 뒤 결정"


def test_approve_registers_worker_used_by_engine(_temp_store):
    data = ROOT / "data" / "processed"
    if not (data / "requests.csv").exists():
        pytest.skip("생성 데이터 없음")
    import pandas as pd
    from planner.data import load_day
    from planner.optimize import optimize
    from verifier import verify

    s = Store(_temp_store)
    _imported(s)
    aid = s.applicants()[0]["applicant_id"]
    base_ids = set(pd.read_csv(data / "workers.csv", dtype={"worker_id": str})["worker_id"])
    ben = pd.read_csv(data / "beneficiaries.csv")
    inside = ben[ben["dong"] == "동탄2동"]
    prof = worker_profile(skills=["hospital_escort", "household_support"], time_slot="오전", weekdays=[3])  # 목요일
    wid = s.decide_applicant(aid, "승인", actor="김담당", qual_checked=True, taken_worker_ids=base_ids,
                             approve={"profile": prof, "dong": "동탄2동", "lat": float(inside["lat"].mean()),
                                      "lon": float(inside["lon"].mean())})
    assert wid not in base_ids and wid.startswith("W")
    assert s.applicants("승인")[0]["worker_id"] == wid
    with pytest.raises(ValueError):
        s.decide_applicant(aid, "반려", actor="김담당", reason="x")             # 승인한 뒤 결정을 바꾸지 않는다

    thu, fri = "2026-12-03", "2026-12-04"                       # 목·금
    inst = load_day(data, thu, **s.day_inputs(thu))
    new = next(w for w in inst.workers if w["worker_id"] == wid)
    assert (new["shift_start_min"], new["shift_end_min"], new["break_minutes"]) == (540, 780, 30)   # 4시간 → 휴게 30분
    assert all((new["base_node"], r["home_node"]) in inst.travel for r in inst.requests)   # 대략 이동시간이 채워짐
    assert wid not in {w["worker_id"] for w in load_day(data, fri, **s.day_inputs(fri)).workers}  # 근무 요일 아님

    res = optimize(inst.as_instance(), time_limit_sec=10)
    assert verify(inst.as_instance(), res.assignments).violations == []


class _Resp:
    def __init__(self, code, body):
        self.status_code, self._b = code, body

    def json(self):
        return self._b


class _Session:
    def __init__(self, routes):
        self.routes, self.urls = routes, []

    def get(self, url, timeout=0):
        self.urls.append(url)
        for key, resp in self.routes.items():
            if key in url:
                return resp
        return _Resp(404, {})


def test_sheet_reads_first_tab_and_reports_permission():
    from adapters.google_sheet import SheetError, read_values, settings
    cfg = {"spreadsheet_id": "abc", "sheet": None, "credentials": {}}
    ok = _Session({"fields=sheets": _Resp(200, {"sheets": [{"properties": {"title": "설문지 응답 시트1"}}]}),
                   "/values/": _Resp(200, {"values": [["타임스탬프", "성함"], ["t", "가상"]]})})
    header, rows, tab = read_values(cfg, session=ok)
    assert tab == "설문지 응답 시트1" and header == ["타임스탬프", "성함"] and rows == [["t", "가상"]]
    with pytest.raises(SheetError, match="공유"):
        read_values(cfg, session=_Session({"": _Resp(403, {})}))
    assert settings({}) is None                                   # 설정이 없으면 None(빈 표로 바꾸지 않음)
    got = settings({"google_sheet": {"spreadsheet_id": "x"}, "gcp_service_account": {"client_email": "a@b"}})
    assert got["spreadsheet_id"] == "x" and got["credentials"]["client_email"] == "a@b"


def test_page_flow_example_import_approve_then_worker_list(_temp_store):
    """화면: 예시 응답 → 목록에 넣기 → 첫 지원자 승인 → 인력·근무 목록에 '지원자 등록'으로 보인다."""
    if not (ROOT / "data" / "processed" / "workers.csv").exists():
        pytest.skip("생성 데이터 없음")
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app" / "applicants.py"), default_timeout=120)
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    at.radio(key="ap_src").set_value("예시 응답").run()
    next(b for b in at.button if b.label.startswith("목록에 넣기")).click().run()
    assert not at.exception, [e.message for e in at.exception]
    assert any("새 지원자 3명" in s.value for s in at.success)
    aid = at.session_state["ap_pick"]                                    # 표에서 누르기 전에는 맨 위 대기 지원자가 열린다
    assert aid == Store(_temp_store).applicants("대기")[0]["applicant_id"]
    # '지원서: 월~금 · 종일 09:00~18:00' 의 ~ 두 개가 취소선으로 보이지 않게(2026-12-08)
    import re
    assert not [m.value for m in at.markdown                              # HTML 블록(<div…)은 마크다운으로 읽지 않는다
                if not m.value.startswith("<") and re.search(r"(?<!\\)~", m.value)]
    at.checkbox(key=f"ap_q_{aid}").check()
    at.selectbox(key=f"ap_dong_{aid}").set_value("동탄2동")
    # 첫 지원자는 종일·월~금 → 그대로는 주 15시간을 넘어 승인되지 않는다
    at.button(key=f"ap_save_{aid}").click().run()
    assert any("15시간" in e.value for e in at.error), [e.value for e in at.error]
    for d in (1, 2, 3):
        at.selectbox(key=f"ap_wk_{aid}_{d}").set_value("쉼")
    at.selectbox(key=f"ap_wk_{aid}_4").set_value("오전")
    at.button(key=f"ap_save_{aid}").click().run()
    assert not at.exception, [e.message for e in at.exception]
    assert any("인력 W" in s.value for s in at.success), [s.value for s in at.success]
    wid = Store(_temp_store).applicants("승인")[0]["worker_id"]

    wk = AppTest.from_file(str(ROOT / "app" / "workers.py"), default_timeout=120)
    wk.run()
    assert not wk.exception, [e.message for e in wk.exception]
    table = wk.dataframe[0].value
    row = table[table["인력"].str.endswith(f"({wid})")].iloc[0]
    assert (row["월"], row["화"], row["금"], row["주 근무"]) == ("종일", "", "오전", "11시간 30분")   # 종일 휴게 1시간·휴게 제외(12-08)
    assert row["상태"] == "활동"


def test_page_auto_imports_sheet_responses(_temp_store, monkeypatch):
    """구글 시트가 연결되면 화면을 여는 것만으로 바른 응답이 '대기'로 들어온다(승인은 자동으로 하지 않음).
    오류 행은 넣지 않고 따로 보여주고, 시트를 못 읽으면 목록을 바꾸지 않고 오류로 알린다."""
    if not (ROOT / "data" / "processed" / "workers.csv").exists():
        pytest.skip("생성 데이터 없음")
    import csv
    import io

    import adapters.google_sheet as gs
    from streamlit.testing.v1 import AppTest
    table = list(csv.reader(io.StringIO(SAMPLE.read_text(encoding="utf-8-sig"))))
    again = list(table[1]); again[7] = "09:00~13:00"                     # 김미정이 시간을 바꿔 다시 제출
    header, rows = table[0], table[1:3] + [table[3][:-1] + [""], again]  # 셋째 응답은 동의 없음
    sheet = {"rows": rows, "fail": False}

    def fake_read(cfg, session=None):
        if sheet["fail"]:
            raise gs.SheetError("시트를 읽을 권한이 없습니다")
        return header, [list(r) for r in sheet["rows"]], "설문지 응답 시트1"
    monkeypatch.setattr(gs, "read_values", fake_read)

    at = AppTest.from_file(str(ROOT / "app" / "applicants.py"), default_timeout=120)
    at.secrets["google_sheet"] = {"spreadsheet_id": "test-sheet"}
    at.secrets["gcp_service_account"] = {"client_email": "reader@test.iam.gserviceaccount.com"}
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    st_ = Store(_temp_store)
    got = st_.applicants()
    assert [a["name"] for a in got] == ["김미정", "박정숙"] and {a["status"] for a in got} == {"대기"}
    assert any("새 지원자 2명" in s.value for s in at.success), [s.value for s in at.success]
    assert any("확인이 필요한 응답 1줄" in w.value for w in at.warning)
    assert not st_.applicants("승인")                                     # 승인은 자동으로 하지 않는다
    assert got[0]["time_slot"] == "오전"                                 # 같은 연락처는 마지막 응답만
    at.run()                                                             # 다시 읽어도 바뀐 것으로 잡지 않는다
    assert not at.exception and not at.success and len(at.dataframe) >= 2

    sheet["rows"] = rows[:2] + [table[3], again]                         # 동의를 채워 다시 제출
    at.button(key="ap_sheet_now").click().run()
    assert not at.exception, [e.message for e in at.exception]
    assert len(st_.applicants()) == 3 and any("새 지원자 1명" in s.value for s in at.success)

    sheet["fail"] = True
    at.button(key="ap_sheet_now").click().run()
    assert any("읽지 못했습니다" in e.value for e in at.error) and len(st_.applicants()) == 3


def test_import_same_phone_twice_keeps_last_and_is_stable(_temp_store):
    """시트에 같은 연락처가 두 줄이면 마지막 응답만 쓰고, 다시 불러와도 '바뀜'으로 잡지 않는다(되풀이 방지)."""
    rows = [r.data for r in parse_csv(SAMPLE.read_bytes(), DONGS).rows]
    again = dict(rows[0], time_slot="오전")
    s = Store(_temp_store)
    first = s.import_applicants([rows[0], again], actor="t", source="x")
    assert first["new"] == 1 and first["updated"] == 0 and first["duplicates"] == 1
    assert s.applicants()[0]["time_slot"] == "오전"
    second = s.import_applicants([rows[0], again], actor="t", source="x")
    assert second["updated"] == 0 and second["unchanged"] == 1
