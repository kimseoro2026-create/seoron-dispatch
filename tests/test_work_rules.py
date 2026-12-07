"""근무 규정(2026-12-05, 12-08 기관 확인으로 고침): 시간표 4종, 4시간 이상 휴게 30분·종일 1시간,
주 15시간(휴게 제외) 이하."""
import pytest

from planner import work_rules as wr
from planner.data import apply_break_window, apply_worker_settings


def test_slots_and_breaks():
    assert wr.slots() == {"오전": (540, 780), "오후": (780, 1080), "종일": (540, 1080), "단축종일": (540, 990)}
    assert wr.required_break(540, 780) == 30      # 4시간 → 30분
    assert wr.required_break(780, 960) == 0       # 3시간 → 없음
    assert wr.required_break(540, 1080) == 60     # 종일(9시간) → 1시간(2026-12-08)
    assert wr.required_break(540, 990) == 30      # 단축종일(7시간 30분) → 30분
    assert wr.net_minutes(540, 1080) == 480       # 종일 8시간
    assert wr.net_minutes(540, 990) == 420        # 단축종일 7시간
    assert wr.slot_shift("오전") == {"shift_start_min": 540, "shift_end_min": 780,
                                    "break_start_min": 720, "break_minutes": 30}
    assert wr.slot_shift("오후") == {"shift_start_min": 780, "shift_end_min": 1080,
                                    "break_start_min": 780, "break_minutes": 30}   # 5시간 → 13시부터 30분
    assert wr.slot_shift("종일")["break_start_min"] == 720
    assert wr.slot_shift("종일")["break_minutes"] == 60


def test_week_minutes_and_limit():
    # 휴게 제외로 센다(2026-12-08 기관 확인)
    assert wr.week_minutes({0: "종일", 2: "오전"}) == 480 + 210
    assert wr.week_minutes({"0": "오후", "1": "오후", "2": "오후"}) == 3 * 270
    assert wr.week_minutes({0: "종일", 3: "단축종일"}) == 900         # 전일 근무자 8 + 7 = 15시간
    assert wr.week_minutes({0: "오전", 1: "오전", 2: "오전", 3: "오전"}) == 840   # 오전 근무자 4일
    wr.check_week(900)                                   # 15시간 정확히는 허용
    with pytest.raises(ValueError, match="15시간"):
        wr.check_week(wr.week_minutes({0: "종일", 1: "종일"}))   # 16시간
    with pytest.raises(ValueError, match="15시간"):
        wr.check_week(wr.week_minutes({d: "오후" for d in range(4)}))   # 오후 4일 18시간
    with pytest.raises(ValueError):
        wr.normalize_week({0: "야간"})
    assert wr.parse_week_slots("0:종일|2:오전") == {0: "종일", 2: "오전"}
    assert wr.format_week_slots({2: "오전", 0: "종일"}) == "0:종일|2:오전"
    assert wr.week_text({0: "종일", 2: "오전"}) == "월 종일, 수 오전 (주 11시간 30분)"


def test_check_shift_break_rule():
    wr.check_shift(780, 960, 0)
    wr.check_shift(540, 780, 30)
    with pytest.raises(ValueError, match="휴게 30분"):
        wr.check_shift(540, 780, 0)


def test_week_total_with_day_changes():
    base = wr.day_minutes_by_weekday({"week_slots": {0: "종일", 2: "오전"}})      # 월 480, 수 210(휴게 제외)
    assert wr.week_total_with_changes("2026-12-09", base, {}) == 690
    # 금요일(12/11)에 근무 270분 추가 → 960 > 900
    assert wr.week_total_with_changes("2026-12-09", base, {"2026-12-11": 270}) == 960
    # 월요일 휴무로 바꾸면 210
    assert wr.week_total_with_changes("2026-12-11", base, {"2026-12-07": 0}) == 210
    # 다음 주 날짜는 이번 주에 들어가지 않는다
    assert wr.week_total_with_changes("2026-12-09", base, {"2026-12-14": 540}) == 690


def test_break_window_cut_to_shift():
    """오전 근무(09~13)는 휴게창 12~14시 중 근무와 겹치는 12~13시 안에서 30분."""
    w = {"worker_id": "W1", "shift_start_min": 540, "shift_end_min": 780, "break_start_min": 720, "break_minutes": 30}
    out = apply_break_window([w], (720, 840))[0]
    assert (out["break_start_min"], out["break_latest_min"]) == (720, 750)
    full = dict(w, shift_end_min=1080)
    out = apply_break_window([full], (720, 840))[0]
    assert (out["break_start_min"], out["break_latest_min"]) == (720, 810)


def test_week_slots_decide_each_day():
    base = {"worker_id": "W1", "skills": ["household_support"], "base_node": "WORKER:W1",
            "shift_start_min": 540, "shift_end_min": 1080, "break_start_min": 720, "break_minutes": 30,
            "max_work_minutes": 480}
    prof = {"skills": [{"code": "household_support"}], "week_slots": {"0": "종일", "2": "오전"}}
    mon = apply_worker_settings([base], "2026-12-07", {"W1": prof}, {})
    tue = apply_worker_settings([base], "2026-12-08", {"W1": prof}, {})
    wed = apply_worker_settings([base], "2026-12-09", {"W1": prof}, {})
    assert (mon[0]["shift_start_min"], mon[0]["shift_end_min"]) == (540, 1080)
    assert tue == []                                         # 화요일은 쉼
    assert (wed[0]["shift_end_min"], wed[0]["break_minutes"]) == (780, 30)
    # 그날 근무를 따로 넣으면 그것을 따른다
    sh = {"W1": {"start_min": 780, "end_min": 960, "break_start_min": 780, "break_minutes": 0}}
    tue2 = apply_worker_settings([base], "2026-12-08", {"W1": prof}, sh)
    assert (tue2[0]["shift_start_min"], tue2[0]["shift_end_min"]) == (780, 960)


def test_base_worker_week_slots_without_profile():
    """가상 인력(workers.csv 의 week_slots)도 그 요일에만 일한다."""
    base = {"worker_id": "W1", "skills": ["household_support"], "base_node": "WORKER:W1",
            "shift_start_min": 540, "shift_end_min": 1080, "break_start_min": 720, "break_minutes": 30,
            "max_work_minutes": 480, "week_slots": {1: "오후"}}
    assert apply_worker_settings([base], "2026-12-07", {}, {}) == []
    tue = apply_worker_settings([base], "2026-12-08", {}, {})
    assert (tue[0]["shift_start_min"], tue[0]["shift_end_min"], tue[0]["break_minutes"]) == (780, 1080, 30)


def test_quota_remaining():
    assert wr.quota_minutes() == {"household_support": 1920, "hospital_escort": 720}
    rem = wr.remaining_quota({("B1", "household_support"): 1800}, {"B2"})
    assert rem[("B1", "household_support")] == 120
    assert rem[("B1", "hospital_escort")] == 720
    assert rem[("B2", "household_support")] == 1920
