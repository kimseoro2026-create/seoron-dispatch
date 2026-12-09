"""돌봄 인력 지원자 응답 읽기 — 구글 폼 응답(구글 시트 또는 CSV 내려받기)을 지원자 행으로 바꾼다(2026-12-03).

폼 질문(docs/applicant_form_guide.md)과 같은 열을 찾는다. 열 이름을 통째로 맞추지 않고 핵심 낱말로 찾는다
(예: '성함', '연락처', '근무가능요일'). 구글 폼 응답 시트의 첫 열은 '타임스탬프'다.

AI 는 쓰지 않는다. 자격은 지원자가 고른 값을 그대로 옮길 뿐이고, 실제 자격 확인은 복지사가 한다(CLAUDE.md 3-6).
읽을 수 없는 행은 고치지 않고 오류로 돌려준다(빈 값을 지어내지 않는다).
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field

# (내부 이름, 열 이름에 들어 있으면 그 열로 보는 낱말들) — 앞에서부터 먼저 맞는 것을 쓴다
COLUMNS: list[tuple[str, tuple[str, ...]]] = [
    ("week_slots", ("요일별",)),          # (선택) 웹 신청서의 '요일별 근무가능 시간'. 구글 폼에는 없다(2026-12-09)
    ("submitted_at", ("타임스탬프", "timestamp", "제출 시각", "제출시각")),
    ("notice", ("모집공고", "확인했")),
    ("quals", ("자격",)),
    ("name", ("성함", "이름")),
    ("phone", ("연락처", "전화")),
    ("area", ("활동가능지역", "활동 가능 지역", "지역")),
    ("weekdays", ("요일",)),
    ("time", ("시간",)),
    ("consent", ("동의",)),
]
REQUIRED = ("name", "phone", "quals", "area", "weekdays", "time", "consent")
COLUMN_KO = {"submitted_at": "타임스탬프", "notice": "모집공고 확인", "quals": "자격조건", "name": "성함",
             "phone": "연락처", "area": "활동가능지역", "weekdays": "근무가능요일", "time": "근무가능 시간",
             "consent": "개인정보 수집 및 이용 동의"}

WEEKDAY_KO = "월화수목금토일"
# 근무 가능 시간 → (근무 시작 분, 끝 분). 근무 규정(2026-12-05): 오전 09~13, 오후 13~18, 종일 09~18.
# 4시간 이상(오전·종일)은 휴게 30분, 오후(3시간)는 휴게 없음. 값은 planner.work_rules(config work_rules)에서 온다.
from planner.work_rules import slot_label as _slot_label, slots as _slots  # noqa: E402

SLOTS = _slots()
SLOT_KO = {k: _slot_label(k) for k in SLOTS}
QUALS = {"요양보호사": "요양보호사 자격증", "생활지원사": "생활지원사 경력 3년 이상"}


@dataclass
class ApplicantRow:
    line: int                      # 표의 줄 번호(머리글 = 1)
    data: dict | None = None
    errors: list[str] = field(default_factory=list)


@dataclass
class ParsedTable:
    columns: dict[str, int] = field(default_factory=dict)
    rows: list[ApplicantRow] = field(default_factory=list)
    error: str | None = None


def map_columns(header: list[str]) -> tuple[dict[str, int], list[str]]:
    """머리글 → {내부 이름: 열 번호}, 못 찾은 필수 열(한국어 이름)."""
    out: dict[str, int] = {}
    for i, h in enumerate(header):
        hn = str(h).strip().lower()
        for key, words in COLUMNS:
            if key not in out and any(w.lower() in hn for w in words):
                out[key] = i
                break
    return out, [COLUMN_KO[k] for k in REQUIRED if k not in out]


def normalize_phone(text: str) -> str | None:
    """숫자만 남겨 010-0000-0000 꼴로. 시트가 숫자로 읽어 앞의 0을 잃은 경우(10자리, 10…)도 되살린다. 아니면 None."""
    d = re.sub(r"\D", "", str(text or ""))
    if len(d) == 10 and d.startswith("10"):
        d = "0" + d
    if len(d) == 11 and d.startswith("01"):
        return f"{d[:3]}-{d[3:7]}-{d[7:]}"
    if len(d) == 10 and d.startswith("01"):
        return f"{d[:3]}-{d[3:6]}-{d[6:]}"
    return None


def mask_phone(phone: str) -> str:
    """목록에서는 가운데를 가린다: 010-****-5678."""
    parts = str(phone).split("-")
    return f"{parts[0]}-****-{parts[-1]}" if len(parts) == 3 else "****"


def parse_weekdays(text: str) -> list[int]:
    return [i for i, ch in enumerate(WEEKDAY_KO) if ch in str(text or "")]


def parse_slot(text: str) -> str | None:
    t = str(text or "").replace(" ", "")
    if not t:
        return None
    if "종일" in t or ("09:00~13:00" in t and ("13:00~18:00" in t or "13:00~16:00" in t)):
        return "종일"
    if "09:00~13:00" in t or t.startswith("09"):
        return "오전"
    if "13:00~18:00" in t or "13:00~16:00" in t or t.startswith("13"):
        return "오후"
    return None


def parse_week_slots(text: str) -> dict[int, str]:
    """'월 오전, 수 단축종일' → {0: '오전', 2: '단축종일'}. 요일마다 시간표 이름 하나(긴 이름부터 찾는다)."""
    out = {}
    names = sorted(SLOTS, key=len, reverse=True)
    for part in re.split(r"[,/]\s*", str(text or "")):
        part = part.strip()
        day = next((i for i, ch in enumerate(WEEKDAY_KO) if part.startswith(ch)), None)
        slot = next((n for n in names if n in part), None)
        if day is not None and slot:
            out[day] = slot
    return out


def parse_quals(text: str) -> list[str]:
    return [k for k in QUALS if k in str(text or "")]


def match_dongs(text: str, known: list[str]) -> tuple[list[str], bool]:
    """활동 가능 지역 글 → (권역 안 행정동들, '상관없음' 여부). '동탄 1동'처럼 띄어 써도 찾는다."""
    t = re.sub(r"\s+", "", str(text or ""))
    anywhere = "상관없" in t
    found = [d for d in known if re.sub(r"\s+", "", d) in t]
    return found, anywhere


def parse_rows(header: list[str], rows: list[list[str]], known_dongs: list[str]) -> ParsedTable:
    cols, missing = map_columns(header)
    if missing:
        return ParsedTable(columns=cols, error="응답 표에서 찾지 못한 질문이 있습니다: " + ", ".join(missing)
                           + ". 구글 폼 질문 제목을 안내서(docs/applicant_form_guide.md)와 맞춰 주세요.")
    out = ParsedTable(columns=cols)
    for n, raw in enumerate(rows, start=2):
        cell = lambda k: str(raw[cols[k]]).strip() if k in cols and cols[k] < len(raw) else ""  # noqa: E731
        if not any(str(c).strip() for c in raw):
            continue                                   # 빈 줄
        errors = []
        name = cell("name")
        phone = normalize_phone(cell("phone"))
        quals = parse_quals(cell("quals"))
        days = parse_weekdays(cell("weekdays"))
        slot = parse_slot(cell("time"))
        consent_text = cell("consent")
        consent = bool(consent_text) and "않" not in consent_text
        dongs, anywhere = match_dongs(cell("area"), known_dongs)
        week = parse_week_slots(cell("week_slots"))       # 요일마다 다른 시간(웹 신청서). 있으면 요일도 여기서
        if week:
            days = sorted(week)
        if not name:
            errors.append("성함이 비어 있음")
        if phone is None:
            errors.append(f"연락처 형식이 맞지 않음({cell('phone') or '빈 값'})")
        if not quals:
            errors.append("자격조건을 고르지 않음")
        if not days:
            errors.append("근무가능요일이 없음")
        if slot is None:
            errors.append(f"근무가능 시간을 읽을 수 없음({cell('time') or '빈 값'})")
        if not consent:
            errors.append("개인정보 수집·이용에 동의하지 않음")
        if errors:
            out.rows.append(ApplicantRow(n, None, errors))
            continue
        out.rows.append(ApplicantRow(n, {
            "submitted_at": cell("submitted_at"), "name": name, "phone": phone, "quals": quals,
            "area_text": cell("area"), "dongs": dongs, "anywhere": anywhere, "weekdays": days, "time_slot": slot,
            "consent": True, "notice_checked": len([x for x in re.split(r",\s*", cell("notice")) if x.strip()]),
            **({"week_slots": {str(d): v for d, v in sorted(week.items())}} if week else {}),
        }))
    return out


def parse_csv(data: bytes, known_dongs: list[str]) -> ParsedTable:
    """구글 폼 '응답 다운로드(.csv)' 또는 시트 CSV 내려받기 파일. UTF-8(BOM 포함)·CP949 모두 받는다."""
    for enc in ("utf-8-sig", "cp949"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        return ParsedTable(error="파일 글자 형식을 읽을 수 없습니다(UTF-8 CSV로 저장해 주세요).")
    table = list(csv.reader(io.StringIO(text)))
    if not table:
        return ParsedTable(error="빈 파일입니다.")
    return parse_rows(table[0], table[1:], known_dongs)


def worker_profile(*, skills: list[str], time_slot: str | None = None, weekdays: list[int] | None = None,
                   week_slots: dict | None = None) -> dict:
    """승인할 때 인력 설정(저장소 worker_profiles 형식)을 만든다.

    week_slots({요일: 시간표})를 주면 요일마다 다른 시간표, 아니면 고른 요일마다 time_slot 하나.
    휴게는 근무 규정대로(4시간 이상이면 30분). 주 15시간(휴게 포함)을 넘으면 저장소가 승인을 막는다."""
    from planner.work_rules import normalize_week, slot_shift
    week = normalize_week(week_slots) if week_slots else {int(d): time_slot for d in (weekdays or [])}
    first = slot_shift(next(iter(week.values())) if week else (time_slot or "종일"))
    return {"skills": [{"code": s, "valid_to": None} for s in skills],
            **first, "max_work_minutes": min(480, first["shift_end_min"] - first["shift_start_min"]), "active": True,
            "transport_modes": ["대중교통"], "region": "", "weekdays": sorted(week),
            "week_slots": {str(d): v for d, v in sorted(week.items())}}
