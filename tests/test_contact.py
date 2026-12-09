"""연락처(가상 번호): 같은 ID면 늘 같은 번호, 구분(본인·보호자·병원·기관)을 붙인다."""
import re

from app._contact import elder_contacts, phone


def test_phone_is_stable_and_shaped():
    assert phone("elder", "B0136") == phone("elder", "B0136")
    assert phone("elder", "B0136") != phone("guardian", "B0136") != phone("worker", "W09")
    assert re.fullmatch(r"010-\d{4}-\d{4}", phone("worker", "W09"))


def test_elder_contacts_tags():
    tags = [t for t, _, _ in elder_contacts("B0001")]
    assert tags == ["본인", "보호자"]
    esc = {"service_type": "hospital_escort", "hospital_node": "HOSP:X1"}
    tags = [t for t, _, _ in elder_contacts("B0001", esc, "동탄노인복지관")]
    assert tags == ["본인", "보호자", "병원", "기관"]
