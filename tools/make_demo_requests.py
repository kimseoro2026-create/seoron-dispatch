"""기본 요청 파일(data/processed/requests.csv)을 12/9 시연 영상에 맞춘다(2026-12-08).

이미 저장된 실험 결과(data/experiments)는 그대로다. 30일 실험을 다시 돌리면 12/9~12/11 값이 달라진다.
channel 열이 이미 있으면(적용됨) 아무것도 하지 않는다. 원본은 git 의 이전 판(9eb5903)에 있다.
- 시연일(DEMO_DAY)과 그 뒤 운영일은 요청 수를 실제 기관 하루 규모(20건 안팎)로 줄인다.
  기본 자료는 인력 부족 실험용이라 하루 50~60건이고, 그날 근무 인력 11~12명으로는 15건 남짓만 맡을 수 있다.
  남기는 요청: 전체로 계산했을 때 맡겨진 요청 + 못 맡은 요청 몇 건(매칭 불가·AI 비교가 보이도록).
- 접수 경로(channel): partner(연계 복지관 자동 접수) · phone(전화) · visit(방문). 요청 번호로 정해 늘 같다.
- 시연일 아침에 들어온 요청: 시연일·다음 운영일 요청 몇 건의 받은 시각을 시연일 08~11시로 옮긴다.

실행: python -m tools.make_demo_requests
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SRC = ROOT / "data" / "processed" / "requests.csv"
OUT = SRC
DEMO_DAY = "2026-12-09"
# 날짜별: 전체 계산에서 못 맡은 요청 중 남길 건수
KEEP_UNASSIGNED = {"2026-12-09": 2, "2026-12-10": 3, "2026-12-11": 3}
# 시연일 아침에 들어온 것으로 바꿀 요청 수(돌봄하는 날별)
MORNING = {"2026-12-09": 2, "2026-12-10": 7, "2026-12-11": 4}


def _h(s: str) -> int:
    return int(hashlib.sha256(s.encode()).hexdigest()[:8], 16)


def channel(rid: str) -> str:
    v = _h("ch|" + rid) % 100
    return "partner" if v < 60 else ("phone" if v < 90 else "visit")


def _assigned(day: str) -> tuple[list[str], list[str]]:
    from planner.data import load_day
    from planner.optimize import optimize
    inst = load_day(ROOT / "data" / "processed", day, travel=None).as_instance()
    r = optimize(inst, time_limit_sec=8)
    got = sorted(a["request_id"] for a in r.assignments)
    miss = sorted((u["request_id"] for u in r.unassigned), key=lambda x: _h("u|" + x))
    return got, miss


def main() -> None:
    df = pd.read_csv(SRC, dtype={"request_id": str, "beneficiary_id": str, "hospital_id": str})
    if "channel" in df.columns:
        print("이미 시연용으로 맞춘 파일입니다. 다시 만들려면 git 의 원본(9eb5903)으로 되돌린 뒤 실행하세요.")
        return
    drop = set()
    for day, k in KEEP_UNASSIGNED.items():
        got, miss = _assigned(day)
        keep = set(got) | set(miss[:k])
        day_ids = set(df.loc[df["service_date"] == day, "request_id"])
        drop |= day_ids - keep
        print(day, "전체", len(day_ids), "→", len(keep), f"(맡김 {len(got)}, 못 맡음 남김 {min(k, len(miss))})")
    df = df[~df["request_id"].isin(drop)].copy()
    df["channel"] = df["request_id"].map(channel)

    # 시연일 아침 접수: 받은 시각을 시연일 08:05~11:40 사이로(요청 번호로 고른 n건)
    slots = []
    for day, n in MORNING.items():
        pool = df[df["service_date"] == day]
        if day == DEMO_DAY:          # 당일 요청은 오후에 시작하는 것만(아침에 받아 오후에 가는 흐름)
            pool = pool[pool["time_window_start_min"] >= 13 * 60]
        slots += sorted(pool["request_id"], key=lambda x: _h("m|" + x))[:n]
    same_day = [x for x in slots if df.loc[df["request_id"] == x, "service_date"].iloc[0] == DEMO_DAY]
    slots = same_day + sorted((x for x in slots if x not in same_day), key=lambda x: _h("t|" + x))
    # 당일 요청이 맨 앞(이른 시각)에 온다
    for i, rid in enumerate(slots):
        m = 8 * 60 + 5 + round(i * (215 / max(1, len(slots) - 1)))
        df.loc[df["request_id"] == rid, "requested_at"] = f"{DEMO_DAY}T{m // 60:02d}:{m % 60:02d}"
    # 시연일 이후에 받은 것으로 적힌 요청은 시연일 전날 오후로 당긴다(시연 날 화면에 '미래 접수'가 없게)
    late = df["requested_at"].str[:10] > DEMO_DAY
    df.loc[late, "requested_at"] = "2026-12-08T" + df.loc[late, "request_id"].map(
        lambda x: f"{13 + _h('l|' + x) % 5:02d}:{_h('lm|' + x) % 60:02d}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUT, index=False, encoding="utf-8-sig")
    print("저장:", OUT.relative_to(ROOT), len(df), "건 · 시연일 아침 접수", len(slots), "건")


if __name__ == "__main__":
    main()
