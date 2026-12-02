"""못 맡은 요청의 처리 결정 기록(2026-12-03, 업무 시나리오 빈틈 3)."""
from __future__ import annotations

import pytest

from store import Store
from store.db import UNASSIGNED_DECISIONS


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "s.db")


def test_record_and_read_latest_decision(store):
    store.set_unassigned_decision("2026-12-04", "R1", "시간 조정 요청", memo="병원에 11시로 변경 문의", actor="김담당")
    store.set_unassigned_decision("2026-12-04", "R1", "다른 기관·가족 연계", memo="딸이 동행", actor="김담당")
    d = store.unassigned_decisions("2026-12-04")
    assert d["R1"]["decision"] == "다른 기관·가족 연계" and d["R1"]["memo"] == "딸이 동행"
    assert d["R1"]["actor"] == "김담당" and d["R1"]["updated_at"]
    assert store.unassigned_decisions("2026-12-05") == {}
    acts = [a for a in store.audit(limit=1000) if a["entity_id"] == "R1"]
    assert len(acts) == 2 and acts[-1]["detail"]["decision"] == "다른 기관·가족 연계"


def test_clear_decision(store):
    store.set_unassigned_decision("2026-12-04", "R1", UNASSIGNED_DECISIONS[0], actor="김담당")
    store.set_unassigned_decision("2026-12-04", "R1", None, actor="김담당")
    assert store.unassigned_decisions("2026-12-04") == {}


@pytest.mark.parametrize("decision, actor", [("아무거나", "김담당"), (UNASSIGNED_DECISIONS[0], " ")])
def test_rejects_unknown_decision_or_missing_actor(store, decision, actor):
    with pytest.raises(ValueError):
        store.set_unassigned_decision("2026-12-04", "R1", decision, actor=actor)
