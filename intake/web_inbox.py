"""웹 신청서 수신함 (2026-12-09) — 구글 폼 대신 받는 돌봄인력 지원서를 서버 안 파일 하나에 쌓는다.

왜 따로 두나: 앱 저장소는 로그인 아이디마다 파일이 따로라서(app/_auth.py), 로그인 없는 신청 페이지가
어느 한 사람 파일에 바로 쓸 수 없다. 구글 시트처럼 공용 수신함에 쌓고, 지원자 리스트 화면이 이 수신함을
읽어 '대기'로 넣는다(app/applicants.py). 승인은 지금처럼 복지사가 한다.

- 질문 제목·선택지는 지금 구글 폼(입사 지원서 양식)과 같다. 그래서 응답 해석은 intake.applicants.parse_rows 를 그대로 쓴다.
- 파일: SEORON_INBOX_PATH, 없으면 data/store/web_applications.db (git 제외 폴더).
- 제출 시각은 구글 폼 타임스탬프와 같은 꼴('2026. 12. 9 오전 10:50:12', 한국 시간)로 남긴다.
- 어떤 동의 문구(CONSENT_VERSION)에 언제 동의했는지 함께 남긴다.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
from pathlib import Path

from intake.applicants import ParsedTable, parse_rows

ROOT = Path(__file__).resolve().parent.parent
KST = dt.timezone(dt.timedelta(hours=9))
SOURCE = "웹 신청서"              # 지원자 기록의 출처 이름(app/_received.is_online 도 이 이름으로 온라인 신청을 안다)
MAX_ROWS = 5000                  # 수신함이 끝없이 커지지 않게(장난 제출 대비)

# ── 질문(구글 폼과 같은 제목) ────────────────────────────────────────────
Q_TIME = "타임스탬프"
Q_NOTICE = "1. 해당 모집공고 내용을 확인했습니다.(복수선택)"
Q_QUALS = "2. 자격조건(복수선택)"
Q_NAME = "3. 이름"
Q_PHONE = "4. 전화번호"
Q_AREA = "5. 활동가능지역: 행정동(읍·면·동) 작성 / 상관없을 시 상관없음 기재"
Q_DAYS = "6. 근무가능요일(복수선택)"
Q_SLOT = "7. 근무가능 시간(복수선택)"
Q_CONSENT = "8. 개인정보 수집 및 이용 동의 (미동의 시 지원 불가)"
Q_WEEK = "요일별 근무가능 시간"   # 구글 폼에는 없는 열. 요일마다 시간이 다를 수 있어 웹 신청서에서만 받는다
FORM_HEADER = [Q_TIME, Q_NOTICE, Q_QUALS, Q_NAME, Q_PHONE, Q_AREA, Q_DAYS, Q_SLOT, Q_CONSENT]
HEADER = FORM_HEADER + [Q_WEEK]

# 아래 문구는 실제 구글 폼(입사 지원서 양식)을 2026-12-09 에 열어 그대로 옮겼다.
FORM_TITLE = "입사 지원서 양식"
FORM_INTRO = [
    "노인복지관 2026년 노인맞춤돌봄서비스 「퇴원환자 단기집중 서비스」 돌봄제공인력 인력풀 등재 모집 신청",
    "2026년도 노인맞춤돌봄서비스 ‘퇴원환자 단기집중 서비스’ 사업을 운영함에 따라 종사자 인력풀(초단시간 근로계약) "
    "등재자를 모집 공고합니다.",
    "‘퇴원환자 단기집중서비스 인력풀’에 등록하는 것으로 향후 종사자로 채용이 되는 것은 아니며, 사업 운영에 의하여 "
    "종사자가 필요로 할 경우, 별도의 공고 절차를 거치지 않고도 인력풀에 등록되어 있는 자 중에서 임의 선정한 후 소정의 "
    "절차를 거쳐 퇴원환자 단기 집중 서비스 종사자 계약을 할 수 있도록 운영하는 제도입니다.",
    "상세 내용을 확인하신 후 신청해 주시기 바랍니다.",
]
NOTICE_ITEMS = [
    "모집분야: 퇴원환자 단기집중 서비스 종사자(돌봄제공인력)",
    "업무내용: 영양지원, 가사지원, 동행지원",
    "인제풀 등재기간: 2026년 3월 25일~2026년 12월 31일",
    "근무시간: 평일 09:00~18:00 내 주 15시간 미만(단, 이용자에 따라 근무시간 상이함.)",
    "근무지역 및 장소: 화성시 북부권(봉담읍, 기배동, 병점1동, 2동, 화산동, 반월동, 진안동) 및 동부권(동탄1동~9동) "
    "대상자 가정, 퇴원환자 외출동행 필요 장소 등",
    "보수: 시급 13,500원",
    "서비스 제공 전 직무교육 이수 필수",
    "인력풀 등록 신청유의사항 확인",
]
AREA_EAST = [f"동탄{i}동" for i in range(1, 10)]                       # 동부권
AREA_NORTH = ["봉담읍", "기배동", "병점1동", "병점2동", "화산동", "반월동", "진안동"]   # 북부권
QUAL_OPTIONS = ["요양보호사 자격증 소지자", "노인맞춤돌봄서비스 생활지원사 경력 3년 이상"]
DAY_OPTIONS = ["월", "화", "수", "목", "금"]
SLOT_OPTIONS = ["09:00~13:00", "13:00~18:00", "종일 가능(시간 상관 없음)"]   # 구글 폼 7번 선택지
# 앱 근무 규정의 시간표(config region.yaml work.shift_slots) → 구글 폼 7번 칸에 적을 말
SLOT_TO_FORM = {"오전": SLOT_OPTIONS[0], "오후": SLOT_OPTIONS[1], "종일": SLOT_OPTIONS[2], "단축종일": SLOT_OPTIONS[2]}
CONSENT_TEXT = "위 내용을 모두 확인했으며 동의합니다."

# 구글 폼 8번 설명 그대로. 문구를 바꾸면 CONSENT_VERSION 도 바꾼다.
CONSENT_VERSION = "2026-12-09-form"
CONSENT_NOTICE = [
    ("수집하는 개인정보 항목", "성함, 연락처"),
    ("수집 및 이용 목적", "퇴원환자 단기집중 서비스 인력풀 등재 심사 및 자격 확인"),
    ("보유 및 이용기간", "동의자가 거부 요청이 있을 시 까지 유효함"),
]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS web_applications(
  id INTEGER PRIMARY KEY AUTOINCREMENT, submitted_at TEXT NOT NULL, answers_json TEXT NOT NULL,
  consent_version TEXT NOT NULL, consent_at TEXT NOT NULL);
"""


def inbox_path() -> Path:
    env = os.environ.get("SEORON_INBOX_PATH")
    return Path(env) if env else ROOT / "data" / "store" / "web_applications.db"


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=15, isolation_level=None)
    con.execute(_SCHEMA)
    return con


def form_timestamp(now: dt.datetime | None = None) -> str:
    """구글 폼 응답 시트와 같은 꼴: '2026. 12. 9 오전 10:50:12'."""
    t = (now or dt.datetime.now(KST)).astimezone(KST)
    ampm = "오전" if t.hour < 12 else "오후"
    h = t.hour % 12 or 12
    return f"{t.year}. {t.month}. {t.day} {ampm} {h}:{t.minute:02d}:{t.second:02d}"


def to_row(answers: dict, submitted_at: str = "") -> list[str]:
    """화면에서 고른 값 → 구글 폼 응답 한 줄(복수선택은 ', '로 잇는다)."""
    def join(v):
        return ", ".join(v) if isinstance(v, (list, tuple)) else str(v or "").strip()
    week = answers.get("week_slots") or {}             # {'월': '오전', '수': '단축종일'} — 요일마다 시간
    days = [d for d in DAY_OPTIONS if d in week] if week else answers.get("weekdays")
    time = list(dict.fromkeys(SLOT_TO_FORM[v] for v in week.values() if v in SLOT_TO_FORM)) if week else answers.get("time")
    return [submitted_at, join(answers.get("notice")), join(answers.get("quals")), join(answers.get("name")),
            join(answers.get("phone")), join(answers.get("area")), join(days), join(time),
            CONSENT_TEXT if answers.get("consent") else "",
            ", ".join(f"{d} {week[d]}" for d in DAY_OPTIONS if d in week)]


def check(answers: dict, known_dongs: list[str]) -> list[str]:
    """제출 전 확인 → 고칠 점 목록(비면 통과). 지원자 리스트가 읽는 규칙(parse_rows)을 그대로 쓴다."""
    errors = []
    if len(answers.get("notice") or []) < len(NOTICE_ITEMS):
        errors.append("모집공고 항목을 모두 확인해 주세요")
    t = parse_rows(HEADER, [to_row(answers, "x")], known_dongs)
    errors += t.rows[0].errors if t.rows else ["입력한 내용이 없습니다"]
    return errors


def submit(answers: dict, known_dongs: list[str], *, path: Path | None = None,
           now: dt.datetime | None = None) -> int:
    """확인을 통과한 신청을 수신함에 넣는다 → 번호. 통과하지 못하면 ValueError(고칠 점)."""
    errors = check(answers, known_dongs)
    if errors:
        raise ValueError(" / ".join(errors))
    now = now or dt.datetime.now(KST)
    stamp = form_timestamp(now)
    row = dict(zip(HEADER, to_row(answers, stamp)))
    con = _connect(path or inbox_path())
    try:
        if con.execute("SELECT COUNT(*) FROM web_applications").fetchone()[0] >= MAX_ROWS:
            raise ValueError("지금은 신청을 받을 수 없습니다. 담당 기관에 전화로 문의해 주세요")
        cur = con.execute("INSERT INTO web_applications(submitted_at, answers_json, consent_version, consent_at)"
                          " VALUES (?,?,?,?)", (stamp, json.dumps(row, ensure_ascii=False), CONSENT_VERSION,
                                                now.astimezone(KST).isoformat(timespec="seconds")))
        return int(cur.lastrowid)
    finally:
        con.close()


def read_values(path: Path | None = None) -> tuple[list[str], list[list[str]], str]:
    """구글 시트 읽기(adapters.google_sheet.read_values)와 같은 꼴 → (머리글, 응답 행들, 이름). 파일이 없으면 빈 표."""
    p = path or inbox_path()
    if not p.exists():
        return HEADER, [], SOURCE
    con = _connect(p)
    try:
        rows = con.execute("SELECT answers_json FROM web_applications ORDER BY id").fetchall()
    finally:
        con.close()
    out = []
    for (raw,) in rows:
        d = json.loads(raw)
        out.append([str(d.get(h, "")) for h in HEADER])
    return HEADER, out, SOURCE


def read_parsed(known_dongs: list[str], path: Path | None = None) -> ParsedTable:
    header, rows, _ = read_values(path)
    return parse_rows(header, rows, known_dongs)
