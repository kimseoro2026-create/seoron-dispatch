"""2026-12-08: 메모에 'B0136 최용구 어르신'처럼 번호 옆 이름이 명단 이름(한분례)과 다르면 담당자에게 알린다.

이름을 고치거나 접수를 막지 않는다. 번호를 잘못 적었거나 사진에서 잘못 읽혔을 수 있음을 알리기만 한다.
"""
from app._names import memo_name_mismatch
from f0.names import synthetic_name

REG = synthetic_name("B0136")


def test_name_after_id_differs():
    assert memo_name_mismatch("B0136 최용구 어르신 가사지원 요청", "B0136") == ("최용구", REG)


def test_name_in_parentheses_differs():
    assert memo_name_mismatch("대상: 최용구(B0136) 님 병원동행", "B0136") == ("최용구", REG)


def test_same_name_is_fine():
    assert memo_name_mismatch(f"B0136 {REG} 어르신 가사지원", "B0136") is None
    assert memo_name_mismatch(f"{REG} 님 B0136", "B0136") is None


def test_no_name_in_memo_is_fine():
    assert memo_name_mismatch("대상자 B0136 어르신 병원동행 요청", "B0136") is None
    assert memo_name_mismatch("[상담 메모] 대상자 B0136 님, 2026-12-10 가사지원", "B0136") is None


def test_registered_name_wins():
    names = {"B0136": "최용구"}                 # 담당자가 새로 등록한 이름
    assert memo_name_mismatch("B0136 최용구 어르신", "B0136", names) is None
    assert memo_name_mismatch("B0136 김철수 어르신", "B0136", names) == ("김철수", "최용구")


def test_missing_id_or_text():
    assert memo_name_mismatch("", "B0136") is None
    assert memo_name_mismatch("B0136 최용구 어르신", None) is None
