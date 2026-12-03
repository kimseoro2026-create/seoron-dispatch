"""화면 공용 도우미."""
from app._ui import VIOLATION_KO, violation_frame


def test_violation_frame_uses_plain_korean_and_keeps_code():
    df = violation_frame([{"code": "BENEFICIARY_OVERLAP", "constraint": "6.3-2", "request_id": "R1",
                           "worker_id": None, "detail": "겹침"}])
    assert list(df.columns) == ["무엇이 문제인가", "요청", "인력", "자세히", "검사 코드"]
    assert df.iloc[0]["무엇이 문제인가"] == "같은 어르신 일정 겹침" and df.iloc[0]["인력"] == "—"


def test_every_verifier_code_has_korean_label():
    import verifier
    codes = set(verifier.CONSTRAINT_OF)
    assert codes <= set(VIOLATION_KO)
