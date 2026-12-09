"""들어온 돌봄 요청과 접수 경로(2026-12-07 사용자 요청). 오늘의 현황 표와 왼쪽 바 실시간 칸이 함께 쓴다.

접수 경로는 두 가지다.
  연계 복지관 자동 접수: 연계 복지관 프로그램이 넘겨준 요청(저장소 요청 source 가 PARTNER_SOURCE)
  수동 접수: 가상 요청 파일·CSV·직접 입력·전화 등 담당자가 넣은 요청
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

# 연계 복지관(가상 권역 안 이름). 자동 접수 요청은 payload 'partner' 에 어느 복지관인지 적어 온다.
# 적혀 있지 않은 예전 요청은 첫 복지관으로 본다(2026-12-08 사용자 요청: 동탄 한 곳 → 여러 곳).
PARTNERS = ("동탄노인복지관", "병점노인복지관", "봉담노인복지관", "향남노인복지관")
PARTNER_NAME = PARTNERS[0]
PARTNER_SOURCE = "partner"
CH_AUTO = "연계 복지관 자동 접수"
CH_MANUAL = "수동 접수"
# 기본 요청 파일의 channel 열(2026-12-08 시연용으로 추가)로 접수 경로를 보인다.
# partner = 연계 복지관 자동 접수, 나머지는 수동 접수의 세부 경로.
ROUTE_KO = {"phone": "전화", "visit": "방문"}


@st.cache_data(show_spinner=False)
def _csv_requests(path: str, mtime: float) -> list[dict]:
    """가상 요청 파일의 받은 시각·돌봄하는 날 (파일이 바뀌면 다시 읽는다)."""
    df = pd.read_csv(path, dtype={"request_id": str, "beneficiary_id": str})
    has_ch = "channel" in df.columns
    return [{"request_id": r.request_id, "beneficiary_id": r.beneficiary_id, "service_type": r.service,
             "priority": int(r.priority), "service_date": str(r.service_date), "requested_at": str(r.requested_at),
             "start_min": r.time_window_start_min, "route": str(r.channel) if has_ch else ""}
            for r in df.itertuples()]


def _not_yet(at: str, day: str) -> bool:
    """오늘 받은 시각이 아직 오지 않은 요청(시간이 되면 하나씩 들어온다, 2026-12-08 시연용)."""
    from app._today import today_str
    if day != today_str():
        return False
    import datetime as dt
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime("%H:%M")
    return at[11:16] > now


def received_on(store, data_dir: Path, day: str) -> list[dict]:
    """day 에 들어온 돌봄 요청(받은 날 기준). 가상 요청 파일 + 담당자가 넣은 요청. 받은 시각 순."""
    f = Path(data_dir) / "requests.csv"
    out = {r["request_id"]: dict(r, store_status=None, channel=CH_AUTO if r["route"] == PARTNER_SOURCE else CH_MANUAL)
           for r in (_csv_requests(str(f), f.stat().st_mtime) if f.exists() else [])
           if r["requested_at"][:10] == day and not _not_yet(r["requested_at"], day)}
    for q in store.requests():
        pl = q["payload"] or {}
        at = str(pl.get("requested_at") or "")
        if at[:10] != day:
            continue
        out[q["request_id"]] = {"request_id": q["request_id"], "beneficiary_id": pl.get("beneficiary_id", ""),
                                "service_type": pl.get("service_type", ""), "priority": int(pl.get("priority") or 1),
                                "service_date": q["service_date"], "requested_at": at,
                                "start_min": pl.get("earliest_start_min"), "store_status": q["status"],
                                "channel": CH_AUTO if q["source"] == PARTNER_SOURCE else CH_MANUAL,
                                "partner": (pl.get("partner") or PARTNERS[0]) if q["source"] == PARTNER_SOURCE else ""}
    return sorted(out.values(), key=lambda r: (r["requested_at"], r["request_id"]))


SERVICE_KO = {"hospital_escort": "병원동행", "household_support": "가사지원"}
_WEEK = "월화수목금토일"


def partner_counts(rows: list[dict]) -> dict[str, int]:
    """복지관별 자동 접수 건수(등록된 복지관은 0건도 보인다)."""
    out = {p: 0 for p in PARTNERS}
    for r in rows:
        if r.get("channel") == CH_AUTO:
            p = r.get("partner") or PARTNERS[0]
            out[p] = out.get(p, 0) + 1
    return out


def when_text(r: dict) -> str:
    """돌봄하는 날 '12/9(수) 09:25~'(시작 시각이 없으면 날짜만)."""
    import datetime as dt
    d = dt.date.fromisoformat(r["service_date"])
    s = f"{d.month}/{d.day}({_WEEK[d.weekday()]})"
    try:
        m = int(r.get("start_min"))
    except (TypeError, ValueError):
        return s
    return s + f" {m // 60:02d}:{m % 60:02d}~"


def item_html(r: dict, names: dict | None = None) -> str:
    """실시간 칸·알림 카드의 한 줄: 들어온 시각 / 어르신 · 서비스 / 돌봄하는 날."""
    import html
    from app._names import elder_label
    return (f"<div class='it'><div class='tm'>{html.escape(r['requested_at'][11:16])}</div>"
            f"<div class='nm'>{html.escape(elder_label(r['beneficiary_id'], names))} · "
            f"{SERVICE_KO.get(r['service_type'], r['service_type'])}</div>"
            f"<div class='dd'>{when_text(r)}</div></div>")


# ── 돌봄인력 신청(2026-12-07 사용자 요청) ─────────────────────────────────────────
# 들어오는 길: ① 홈페이지 온라인 신청(구글 폼 → 구글 시트 자동 불러오기, source 가 '구글 시트'로 시작,
#               또는 웹 신청 페이지 app/apply.py → 수신함 자동 불러오기, source '웹 신청서')
#             ② 담당자가 받은 신청을 CSV 로 올림 ③ 기존 생활지원사 등을 담당자가 직접 적거나 연결.
# 알림은 저절로 들어온 ①만 띄운다. ②·③은 담당자가 직접 한 일이다.
ONLINE_PREFIX = "구글 시트"
ONLINE_PREFIXES = (ONLINE_PREFIX, "웹 신청서")


def is_online(applicant: dict) -> bool:
    return str(applicant.get("source") or "").startswith(ONLINE_PREFIXES)


def _clock(t: str) -> str:
    """'2026. 12. 1 오후 2:40:51'(구글 폼 타임스탬프) 또는 '2026-12-01T14:40:51' → '14:40'. 못 읽으면 빈 글자."""
    import re
    m = re.match(r"\d{4}\D+\d{1,2}\D+\d{1,2}\D*?(오전|오후)?\s*(\d{1,2}):(\d{2})", t or "")
    if not m:
        return ""
    ampm, h, mi = m.group(1), int(m.group(2)), m.group(3)
    if ampm:
        h = h % 12 + (12 if ampm == "오후" else 0)
    return f"{h:02d}:{mi}"


def applicant_html(a: dict) -> str:
    """알림 카드의 한 줄: 들어온 시각 / 이름 · 자격 / 활동 지역 · 근무 희망."""
    import html
    from app._names import mask_name
    from intake.applicants import SLOT_KO, WEEKDAY_KO
    sub = str(a.get("submitted_at") or "")          # 신청자가 낸 시각(없으면 불러온 시각)
    at = _clock(sub) or str(a.get("created_at") or "")[11:16]
    quals = "·".join(a.get("quals") or []) or "자격 미기재"
    days = "·".join(WEEKDAY_KO[d] for d in (a.get("weekdays") or []))
    area = a.get("area_text") or ("지역 상관없음" if a.get("anywhere") else "")
    slot = SLOT_KO.get(a.get("time_slot"), a.get("time_slot") or "")
    return (f"<div class='it'><div class='tm'>{html.escape(at)}</div>"
            f"<div class='nm'>{html.escape(mask_name(a.get('name')))} · {html.escape(quals)}</div>"
            f"<div class='dd'>{html.escape(' · '.join(x for x in (area, (days + ' ' + slot).strip()) if x))}</div></div>")
