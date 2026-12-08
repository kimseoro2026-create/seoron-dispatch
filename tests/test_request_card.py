"""돌봄 요청 목록에서 펼치는 요청 카드: 서비스마다 맞는 칸, 빈 필수 칸은 '확인 필요'."""
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "processed"
pytestmark = pytest.mark.skipif(not (DATA / "requests.csv").exists(), reason="생성 데이터 없음")


def test_escort_and_household_cards_show_their_own_rows(_temp_store):
    from app._request_card import card_html, request_fields
    from store import Store
    s = Store(_temp_store)
    b = pd.read_csv(DATA / "requests.csv", dtype={"request_id": str})
    esc = b[b["service"] == "hospital_escort"].iloc[0]
    hh = b[b["service"] == "household_support"].iloc[0]
    v, ev = request_fields(s, DATA, esc["request_id"])
    h = card_html(v, ev)
    assert "병원 이름" in h and "병원 예약 시각" in h and "병원에 머무는 시간" in h and "필요한 시간" not in h
    assert "댁에서 나설 수 있는 시각" in h
    assert v["appointment_time"] == f"{int(esc['appointment_min']) // 60:02d}:{int(esc['appointment_min']) % 60:02d}"
    assert "원문 근거" not in h                       # 기본 자료에는 원문이 없다
    v, ev = request_fields(s, DATA, hh["request_id"])
    h = card_html(v, ev)
    assert "필요한 시간" in h and "병원 이름" not in h and "시작 가능 시각" in h and f"{int(hh['service_duration_min'])}분" in h
    assert "확인 필요" not in h


def test_blank_required_value_is_flagged():
    from app._request_card import card_html
    h = card_html({"beneficiary_id": "B0205", "service_type": "household_support", "service_date": "2026-11-20",
                   "earliest_start": None, "latest_start": None, "service_minutes": "120분"},
                  {"service_minutes": "2시간 정도"})
    assert h.count("확인 필요") == 2 and "원문 근거" in h and "2시간 정도" in h
