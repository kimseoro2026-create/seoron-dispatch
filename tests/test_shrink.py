"""어르신 줄이기(f0/shrink.py)와 새 주간 근무 유형(2026-12-08 기관 확인)."""
from collections import Counter

import pandas as pd

from f0.generate import ESCORT, HOMECARE, week_slots_for
from f0.shrink import dong_quota, select_beneficiaries
from planner.work_rules import check_week, parse_week_slots, week_minutes


def test_dong_quota_sums_and_keeps_every_dong():
    counts = pd.Series({"가동": 50, "나동": 30, "다동": 15, "라동": 5})
    q = dong_quota(counts, 20)
    assert sum(q.values()) == 20
    assert q == {"가동": 10, "나동": 6, "다동": 3, "라동": 1}
    q = dong_quota(pd.Series({"가동": 98, "나동": 1, "다동": 1}), 3)
    assert sum(q.values()) == 3 and min(q.values()) == 1


def test_select_beneficiaries_is_subset_and_repeatable():
    ben = pd.DataFrame({"beneficiary_id": [f"B{i:04d}" for i in range(1, 61)],
                        "dong": ["가동"] * 30 + ["나동"] * 20 + ["다동"] * 10})
    a = select_beneficiaries(ben, 12, seed=42)
    b = select_beneficiaries(ben, 12, seed=42)
    assert list(a["beneficiary_id"]) == list(b["beneficiary_id"])
    assert set(a["beneficiary_id"]) <= set(ben["beneficiary_id"])
    assert a.groupby("dong").size().to_dict() == {"가동": 6, "나동": 4, "다동": 2}


def test_week_patterns_follow_rules_and_cover_every_weekday():
    ids = [f"W{i:02d}" for i in range(1, 21)]
    roles = {w: (ESCORT if i < 8 else HOMECARE) for i, w in enumerate(ids)}
    weeks = {w: parse_week_slots(s) for w, s in week_slots_for(ids, 42, roles).items()}
    escort_days = Counter()
    for w, wk in weeks.items():
        check_week(week_minutes(wk), w)                       # 휴게 제외 주 15시간 이하
        if roles[w] == ESCORT:
            assert sorted(wk.values()) == ["단축종일", "종일"]     # 전일 근무자: 8 + 7 = 15시간
            assert week_minutes(wk) == 900
            escort_days.update(wk.keys())
        else:
            assert set(wk.values()) in ({"오전"}, {"오후"})
            assert len(wk) == (4 if "오전" in wk.values() else 3)
    assert set(escort_days) == {0, 1, 2, 3, 4}                # 동행 인력이 없는 평일이 없다
    assert max(escort_days.values()) - min(escort_days.values()) <= 1
