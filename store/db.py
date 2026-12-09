"""운영 데이터 저장소(SQLite) — PRD 7장(상태 전이·승인 트랜잭션), 8장(데이터 모델).

무엇을 저장하나
  - card_reviews : 요청 카드 처리 이력(AI 값 / 담당자 확정 값 / 처리자). 원문은 저장하지 않고 해시만 둔다.
  - requests     : 운영 중 추가된 요청(지금은 확인 완료 카드). 상태 draft → needs_review → ready → cancelled/closed.
                   f0 가상 권역의 기본 요청은 data/processed/requests.csv 에 그대로 두고 여기 복사하지 않는다.
  - planning_runs: 계산 실행 기록(입력 스냅샷 해시·엔진 버전·설정·상태). 같은 입력이면 같은 실행 ID.
  - assignments  : 담당자가 결정한 배정(confirmed / rejected / cancelled / superseded / released).
                   한 요청에 활성 확정은 하나만(부분 unique 색인).
  - schedule_versions, idempotency, audit_logs.

승인 규칙은 planner.approval.ApprovalGate 와 같다(멱등 키 → version 확인 → 재검증 → 잠금 → 반영).
다른 점은 version 을 날짜마다 따로 두고, 확정을 그날 확정끼리만 함께 검증한다는 것이다.

정직하게: 단일 기관·단일 담당자(M2 범위)용이다. 권한(JWT·RLS)은 없다. 배포 서버(Streamlit Cloud)의 파일은
앱을 다시 켜면 처음 상태로 돌아간다(가상 데이터 시연용).
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import re
import os
import sqlite3
import uuid
import zlib
from contextlib import contextmanager
from pathlib import Path
from zoneinfo import ZoneInfo

from planner.approval import (ACCEPT, PENDING, REJECT, STATUS_APPROVED, STATUS_COMPLETE,
                              STATUS_CONFLICT, STATUS_REJECTED_ALL, STATUS_STALE,
                              ApprovalError, ApprovalResult, Decision)

ROOT = Path(__file__).resolve().parent.parent
KST = ZoneInfo("Asia/Seoul")
SCHEMA_VERSION = 1

# 카드 처리 → 요청 상태 (PRD 7장)
CARD_ACTION_STATUS = {"확인 완료": "ready", "보류": "needs_review", "취소": "cancelled"}
# 못 맡은 요청의 처리 결정(2026-12-03, 2026-12-08 이름 바꿈). AI 는 정하지 않는다. 담당자가 고르고 기록만 남긴다.
# 화면에서 고르는 것은 UNASSIGNED_DECISIONS. 예전 이름(UNASSIGNED_LEGACY)도 이미 남은 기록이 있어 계속 받는다.
# '대기'·'보류'는 아직 해결되지 않은 것으로 센다(오늘의 현황 '놓치고 있는 일'에 계속 보인다).
UNASSIGNED_DECISIONS = ("보호자에게 연락", "연계 기관에 연락", "다른 날로 옮김", "대기")
UNASSIGNED_LEGACY = ("시간 조정 요청", "다른 기관·가족 연계", "근무 변경으로 해결", "보류")
UNASSIGNED_OPEN = ("대기", "보류")
# 배정 조건 비교에서 뺄 필드: 확인할 때마다 바뀌지만 배정 조건은 아니다
_NOT_CONDITION = {"requested_at"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS card_reviews(
  id INTEGER PRIMARY KEY AUTOINCREMENT, card_key TEXT NOT NULL, card_id TEXT NOT NULL,
  text_hash TEXT NOT NULL, extracted_json TEXT NOT NULL, final_json TEXT NOT NULL,
  action TEXT NOT NULL, reason TEXT NOT NULL, reviewer TEXT NOT NULL,
  request_id TEXT, reviewed_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_card_reviews_key ON card_reviews(card_key, id);
CREATE TABLE IF NOT EXISTS requests(
  request_id TEXT PRIMARY KEY, service_date TEXT NOT NULL, source TEXT NOT NULL,
  status TEXT NOT NULL, payload_json TEXT NOT NULL, version INTEGER NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_requests_date ON requests(service_date, status);
CREATE TABLE IF NOT EXISTS planning_runs(
  run_id TEXT PRIMARY KEY, service_date TEXT NOT NULL, algorithm TEXT NOT NULL,
  snapshot_hash TEXT NOT NULL, engine_version TEXT NOT NULL, config_json TEXT NOT NULL,
  status TEXT NOT NULL, solve_seconds REAL, metrics_json TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS assignments(
  assignment_id TEXT PRIMARY KEY, run_id TEXT, request_id TEXT NOT NULL, worker_id TEXT NOT NULL,
  service_date TEXT NOT NULL, arrive_min INTEGER NOT NULL, status TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '', approval_version INTEGER, actor TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS ux_assign_active ON assignments(request_id) WHERE status = 'confirmed';
CREATE INDEX IF NOT EXISTS ix_assign_date ON assignments(service_date, status);
CREATE TABLE IF NOT EXISTS schedule_versions(service_date TEXT PRIMARY KEY, version INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS idempotency(key TEXT PRIMARY KEY, result_json TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS imports(
  import_id TEXT PRIMARY KEY, file_hash TEXT NOT NULL, file_name TEXT NOT NULL, kind TEXT NOT NULL,
  status TEXT NOT NULL, n_rows INTEGER NOT NULL, n_new INTEGER NOT NULL, n_unchanged INTEGER NOT NULL,
  n_changed INTEGER NOT NULL, n_error INTEGER NOT NULL, errors_json TEXT NOT NULL, mapping_json TEXT NOT NULL,
  actor TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_imports_hash ON imports(file_hash);
CREATE TABLE IF NOT EXISTS import_changes(
  import_id TEXT NOT NULL, request_id TEXT NOT NULL, new_payload_json TEXT NOT NULL,
  applied INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(import_id, request_id));
CREATE TABLE IF NOT EXISTS service_events(
  event_id TEXT PRIMARY KEY, service_date TEXT NOT NULL, request_id TEXT NOT NULL, kind TEXT NOT NULL,
  occurred_min INTEGER NOT NULL, received_min INTEGER NOT NULL, minutes INTEGER NOT NULL,
  reason_code TEXT NOT NULL, actor TEXT NOT NULL, result_json TEXT NOT NULL, received_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_events_date ON service_events(service_date);
CREATE TABLE IF NOT EXISTS worker_profiles(
  worker_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL, version INTEGER NOT NULL,
  updated_at TEXT NOT NULL, actor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS worker_shifts(
  worker_id TEXT NOT NULL, service_date TEXT NOT NULL, payload_json TEXT NOT NULL, source TEXT NOT NULL,
  updated_at TEXT NOT NULL, actor TEXT NOT NULL, PRIMARY KEY(worker_id, service_date));
CREATE TABLE IF NOT EXISTS experiment_runs(
  experiment_id TEXT PRIMARY KEY, config_json TEXT NOT NULL, input_hash TEXT NOT NULL, engine_version TEXT NOT NULL,
  result_path TEXT NOT NULL, assumptions_path TEXT NOT NULL, n_rows INTEGER NOT NULL, actor TEXT NOT NULL,
  created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS places(
  node_id TEXT PRIMARY KEY, kind TEXT NOT NULL, item_id TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL,
  location_source TEXT NOT NULL, payload_json TEXT NOT NULL, created_at TEXT NOT NULL, actor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS unassigned_decisions(
  service_date TEXT NOT NULL, request_id TEXT NOT NULL, decision TEXT NOT NULL, memo TEXT NOT NULL,
  actor TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(service_date, request_id));
CREATE TABLE IF NOT EXISTS applicants(
  applicant_id TEXT PRIMARY KEY, phone TEXT NOT NULL UNIQUE, payload_json TEXT NOT NULL, source TEXT NOT NULL,
  status TEXT NOT NULL, worker_id TEXT, reason TEXT NOT NULL DEFAULT '', decided_by TEXT NOT NULL DEFAULT '',
  decided_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS elder_profiles(
  beneficiary_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL, version INTEGER NOT NULL,
  updated_at TEXT NOT NULL, actor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL, action TEXT NOT NULL,
  entity_type TEXT NOT NULL, entity_id TEXT NOT NULL, service_date TEXT,
  before_version INTEGER, after_version INTEGER, detail_json TEXT NOT NULL, at TEXT NOT NULL);
"""


_PATH_HOOK = None


def set_path_hook(fn) -> None:
    """화면이 접속한 아이디별 저장소 파일을 고르게 한다. fn() 이 경로를 주면 그 파일, None 이면 기본 파일.

    store 는 streamlit 을 모른다. 화면(app/_auth.py)이 세션을 보고 경로를 주는 함수를 등록한다.
    """
    global _PATH_HOOK
    _PATH_HOOK = fn


def default_store_path() -> Path:
    """SEORON_DB_PATH 가 있으면 그 파일, 다음은 아이디별 파일(로그인 시), 없으면 data/store/seoron.db (git 제외)."""
    env = os.environ.get("SEORON_DB_PATH")
    if env:
        return Path(env)
    if _PATH_HOOK is not None:
        p = _PATH_HOOK()
        if p:
            return Path(p)
    return ROOT / "data" / "store" / "seoron.db"


def _quota_cols(instance: dict, request_id: str) -> tuple:
    """확정 배정에 남길 (대상자, 서비스, 한도에서 쓴 분). 요청을 찾지 못하면 비워 둔다(0으로 채우지 않음)."""
    req = next((r for r in (instance or {}).get("requests", []) if r["request_id"] == request_id), None)
    if req is None:
        return (None, None, None)
    m = req.get("service_minutes")
    return (req["beneficiary_id"], req["service_type"], None if m is None else int(m))


def _now() -> str:
    return dt.datetime.now(KST).isoformat(timespec="seconds")


def _dumps(o) -> str:
    return json.dumps(o, ensure_ascii=False, sort_keys=True, default=str)


_ENGINE_VERSION: str | None = None


def engine_version() -> str:
    """엔진·검증기 소스의 해시. 코드가 바뀌면 값이 바뀌어, 어떤 코드로 계산했는지 남는다."""
    global _ENGINE_VERSION
    if _ENGINE_VERSION is None:
        h = hashlib.sha256()
        for d in ("planner", "verifier"):
            for p in sorted((ROOT / d).glob("*.py")):
                h.update(p.name.encode())
                h.update(p.read_bytes().replace(b"\r\n", b"\n"))
        _ENGINE_VERSION = "src-" + h.hexdigest()[:12]
    return _ENGINE_VERSION


def _snapshot_body(instance: dict) -> dict:
    """해시·저장에 함께 쓰는 정리된 입력. 이동시간은 dict((from,to)→분)·list 어느 형태든 같은 값이 나오게 한다."""
    travel = instance.get("travel") or {}
    if isinstance(travel, dict):
        tl = sorted([str(a), str(b), float(m)] for (a, b), m in travel.items())
    else:
        tl = sorted([str(t["from_node"]), str(t["to_node"]), float(t["minutes"])] for t in travel)
    body = {"workers": sorted(instance.get("workers", []), key=lambda w: str(w.get("worker_id"))),
            "requests": sorted(instance.get("requests", []), key=lambda r: str(r.get("request_id"))),
            "travel": tl}
    # 인력별 이동수단 표(있을 때만 — 없으면 예전과 같은 해시)
    wt = instance.get("worker_travel") or {}
    if wt:
        body["worker_travel"] = {
            m: sorted([str(a), str(b), float(v)] for (a, b), v in t.items()) if isinstance(t, dict)
            else sorted([str(r["from_node"]), str(r["to_node"]), float(r["minutes"])] for r in t)
            for m, t in sorted(wt.items())}
    return body


def snapshot_hash(instance: dict) -> str:
    """입력 스냅샷 해시."""
    return hashlib.sha256(_dumps(_snapshot_body(instance)).encode("utf-8")).hexdigest()


class Store:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else default_store_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        con = self._connect()          # executescript 는 스스로 커밋하므로 트랜잭션 밖에서 실행
        try:
            con.executescript(_SCHEMA)
            con.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)",
                        (str(SCHEMA_VERSION),))
            # 열 추가(예전 파일 DB 도 그대로 쓰도록)
            if "ops_json" not in {r["name"] for r in con.execute("PRAGMA table_info(card_reviews)")}:
                con.execute("ALTER TABLE card_reviews ADD COLUMN ops_json TEXT")
            cols = {r["name"] for r in con.execute("PRAGMA table_info(planning_runs)")}
            for c in ("assignments_json", "unassigned_json"):
                if c not in cols:
                    con.execute(f"ALTER TABLE planning_runs ADD COLUMN {c} TEXT")
            if "snapshot_gz" not in cols:          # AT-20: 입력 스냅샷 자체(압축)를 남겨 다시 계산할 수 있게
                con.execute("ALTER TABLE planning_runs ADD COLUMN snapshot_gz BLOB")
            # 어르신 월 한도(2026-12-05): 확정 배정마다 누구의 어떤 서비스에 몇 분을 썼는지 남긴다
            acols = {r["name"] for r in con.execute("PRAGMA table_info(assignments)")}
            for c, t in (("beneficiary_id", "TEXT"), ("service_type", "TEXT"), ("quota_minutes", "INTEGER")):
                if c not in acols:
                    con.execute(f"ALTER TABLE assignments ADD COLUMN {c} {t}")
        finally:
            con.close()

    # ── 연결 ──────────────────────────────────────────────────────────────
    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        con.row_factory = sqlite3.Row
        return con

    @contextmanager
    def _tx(self, immediate: bool = False):
        """한 트랜잭션. immediate=True 면 시작할 때 쓰기 잠금을 잡아 승인 경합을 줄 세운다."""
        con = self._connect()
        try:
            con.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            yield con
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def _audit(self, con, actor, action, entity_type, entity_id, service_date=None,
               before=None, after=None, detail=None) -> None:
        con.execute("INSERT INTO audit_logs(actor, action, entity_type, entity_id, service_date,"
                    " before_version, after_version, detail_json, at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (actor, action, entity_type, entity_id, service_date, before, after,
                     _dumps(detail or {}), _now()))

    def _version(self, con, service_date: str) -> int:
        row = con.execute("SELECT version FROM schedule_versions WHERE service_date=?",
                          (service_date,)).fetchone()
        return int(row["version"]) if row else 0

    def _bump(self, con, service_date: str) -> int:
        v = self._version(con, service_date) + 1
        con.execute("INSERT INTO schedule_versions(service_date, version) VALUES (?, ?) "
                    "ON CONFLICT(service_date) DO UPDATE SET version=excluded.version", (service_date, v))
        return v

    def _end_active(self, con, request_id: str, new_status: str, actor: str, reason: str) -> None:
        """요청의 활성 확정을 끝낸다(무효화·취소). 그 날짜 version 을 올려 오래된 화면의 승인을 막는다."""
        row = con.execute("SELECT * FROM assignments WHERE request_id=? AND status='confirmed'",
                          (request_id,)).fetchone()
        if row is None:
            return
        con.execute("UPDATE assignments SET status=?, reason=?, updated_at=? WHERE assignment_id=?",
                    (new_status, reason, _now(), row["assignment_id"]))
        before = self._version(con, row["service_date"])
        after = self._bump(con, row["service_date"])
        action = {"superseded": "supersede", "cancelled": "cancel"}.get(new_status, new_status)
        self._audit(con, actor, action, "assignment", request_id, row["service_date"], before, after,
                    {"worker_id": row["worker_id"], "reason": reason})

    # ── 요청 카드 ──────────────────────────────────────────────────────────
    def save_card_review(self, card_key: str, *, card_id: str, text_hash: str, extracted: dict,
                         final: dict, action: str, reason: str, reviewer: str,
                         request: dict | None, ops: dict | None = None) -> None:
        """카드 처리 한 번을 기록한다. 원문은 받지 않는다(해시만).

        확인 완료 → 요청 ready(배정 계산 대상). 보류 → needs_review. 취소 → cancelled.
        ready 요청의 배정 조건이 바뀌거나 보류·취소되면 관련 확정을 무효화한다(PRD 7장).
        """
        if action not in CARD_ACTION_STATUS:
            raise ValueError(f"알 수 없는 처리: {action}")
        if action != "확인 완료" and not reason.strip():
            raise ValueError("보류·취소 사유가 필요합니다")
        if action == "확인 완료" and not request:
            raise ValueError("확인 완료에는 변환된 요청이 필요합니다")
        now = _now()
        with self._tx(immediate=True) as con:
            prev = con.execute("SELECT request_id FROM card_reviews WHERE card_key=? AND request_id IS NOT NULL"
                               " ORDER BY id DESC LIMIT 1", (card_key,)).fetchone()
            rid = request["request_id"] if request else (prev["request_id"] if prev else None)
            con.execute("INSERT INTO card_reviews(card_key, card_id, text_hash, extracted_json, final_json,"
                        " action, reason, reviewer, request_id, reviewed_at, ops_json) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (card_key, card_id, text_hash, _dumps(extracted), _dumps(final), action,
                         reason, reviewer, rid, now, None if ops is None else _dumps(ops)))
            self._audit(con, reviewer, f"card:{action}", "card", card_key, request.get("service_date")
                        if request else None, detail={"card_id": card_id, "request_id": rid, "reason": reason})
            if rid is None:
                return
            status = CARD_ACTION_STATUS[action]
            old = con.execute("SELECT * FROM requests WHERE request_id=?", (rid,)).fetchone()
            if request is not None:
                if old is None:
                    con.execute("INSERT INTO requests(request_id, service_date, source, status, payload_json,"
                                " version, created_at, updated_at) VALUES (?,?,?,?,?,1,?,?)",
                                (rid, request["service_date"], request.get("source", "card"), status,
                                 _dumps(request), now, now))
                    return
                old_payload = json.loads(old["payload_json"])
                changed = ({k: v for k, v in old_payload.items() if k not in _NOT_CONDITION}
                           != {k: v for k, v in json.loads(_dumps(request)).items() if k not in _NOT_CONDITION})
                con.execute("UPDATE requests SET service_date=?, status=?, payload_json=?, version=version+?,"
                            " updated_at=? WHERE request_id=?",
                            (request["service_date"], status, _dumps(request), 1 if changed or
                             old["status"] != status else 0, now, rid))
                if changed:
                    self._end_active(con, rid, "superseded", reviewer, "요청 내용이 바뀌어 다시 승인이 필요합니다")
            elif old is not None:
                con.execute("UPDATE requests SET status=?, version=version+1, updated_at=? WHERE request_id=?",
                            (status, now, rid))
                self._end_active(con, rid, "cancelled" if status == "cancelled" else "superseded",
                                 reviewer, reason)

    def card_review(self, card_key: str) -> dict | None:
        h = self.card_history(card_key)
        return h[-1] if h else None

    def card_history(self, card_key: str) -> list[dict]:
        con = self._connect()
        try:
            rows = con.execute("SELECT * FROM card_reviews WHERE card_key=? ORDER BY id", (card_key,)).fetchall()
        finally:
            con.close()
        return [{"card_id": r["card_id"], "text_hash": r["text_hash"], "action": r["action"],
                 "reason": r["reason"], "reviewer": r["reviewer"], "request_id": r["request_id"],
                 "reviewed_at": r["reviewed_at"], "extracted": json.loads(r["extracted_json"]),
                 "final": json.loads(r["final_json"]),
                 "ops": json.loads(r["ops_json"]) if r["ops_json"] else None} for r in rows]

    def review_ops_summary(self) -> dict:
        """검토 조작 수(FR-57): 카드마다 마지막 '확인 완료' 처리의 조작 수 → 건수·평균·최대."""
        vals = []
        for key in self.card_review_keys():
            done = [h for h in self.card_history(key) if h["action"] == "확인 완료" and h["ops"]]
            if done:
                vals.append(int(done[-1]["ops"]["total"]))
        return {"cards": len(vals), "avg": round(sum(vals) / len(vals), 2) if vals else None,
                "max": max(vals) if vals else None}

    def card_review_keys(self) -> list[str]:
        """처리 기록이 있는 카드 키(최근 처리 순)."""
        con = self._connect()
        try:
            rows = con.execute("SELECT card_key, MAX(id) AS m FROM card_reviews GROUP BY card_key"
                               " ORDER BY m DESC").fetchall()
        finally:
            con.close()
        return [r["card_key"] for r in rows]

    def ready_requests(self, service_date: str | None = None) -> list[dict]:
        con = self._connect()
        try:
            if service_date is None:
                rows = con.execute("SELECT payload_json FROM requests WHERE status='ready'"
                                   " ORDER BY service_date, request_id").fetchall()
            else:
                rows = con.execute("SELECT payload_json FROM requests WHERE status='ready' AND service_date=?"
                                   " ORDER BY request_id", (service_date,)).fetchall()
        finally:
            con.close()
        return [json.loads(r["payload_json"]) for r in rows]

    def ready_request_dates(self) -> list[str]:
        con = self._connect()
        try:
            rows = con.execute("SELECT DISTINCT service_date FROM requests WHERE status='ready'"
                               " ORDER BY service_date").fetchall()
        finally:
            con.close()
        return [r["service_date"] for r in rows]

    def request_status(self, request_id: str) -> str | None:
        con = self._connect()
        try:
            row = con.execute("SELECT status FROM requests WHERE request_id=?", (request_id,)).fetchone()
        finally:
            con.close()
        return row["status"] if row else None

    # ── 자료 불러오기 (W02, FR-08·09) ──────────────────────────────────────
    def find_import_by_hash(self, file_hash: str) -> dict | None:
        """같은 파일을 전에 가져온 기록(가장 최근). 없으면 None."""
        con = self._connect()
        try:
            r = con.execute("SELECT * FROM imports WHERE file_hash=? ORDER BY created_at DESC LIMIT 1",
                            (file_hash,)).fetchone()
        finally:
            con.close()
        return self._import_row(r) if r else None

    @staticmethod
    def _import_row(r) -> dict:
        d = dict(r)
        d["errors"] = json.loads(d.pop("errors_json"))
        d["mapping"] = json.loads(d.pop("mapping_json"))
        return d

    def imports(self, limit: int = 50) -> list[dict]:
        con = self._connect()
        try:
            rows = con.execute("SELECT * FROM imports ORDER BY created_at DESC, rowid DESC LIMIT ?",
                               (limit,)).fetchall()
        finally:
            con.close()
        return [self._import_row(r) for r in rows]

    def import_requests(self, *, file_hash: str, file_name: str, kind: str, actor: str,
                        mapping: dict, rows: list[dict]) -> dict:
        """변환된 행을 draft 요청으로 넣는다. 파일 원문은 받지 않는다.

        rows: [{line, external_id, request|None, errors, warnings}]
        - 새 요청 → draft 로 추가
        - 같은 ID·같은 내용 → 그대로(중복 없음, AT-01)
        - 같은 ID·다른 내용 → 바로 덮어쓰지 않고 '변경 대기'로 남긴다(담당자 확인 뒤 apply_import_changes)
        - 다른 출처(요청 카드 등)의 같은 ID → 오류
        """
        import_id = "imp-" + uuid.uuid4().hex[:12]
        now = _now()
        new, unchanged, changed, errors = [], [], [], []
        with self._tx(immediate=True) as con:
            for row in rows:
                req = row.get("request")
                if req is None:
                    errors.append({"line": row["line"], "external_id": row.get("external_id", ""),
                                   "errors": list(row.get("errors", []))})
                    continue
                rid = req["request_id"]
                old = con.execute("SELECT * FROM requests WHERE request_id=?", (rid,)).fetchone()
                if old is None:
                    con.execute("INSERT INTO requests(request_id, service_date, source, status, payload_json,"
                                " version, created_at, updated_at) VALUES (?,?,?,'draft',?,1,?,?)",
                                (rid, req["service_date"], "import", _dumps(req), now, now))
                    new.append(rid)
                elif old["source"] != "import":
                    errors.append({"line": row["line"], "external_id": row.get("external_id", ""),
                                   "errors": [f"요청번호 {rid}: 다른 경로(요청 카드 등)로 이미 있는 요청이라 덮어쓰지 않았습니다"]})
                else:
                    old_p = {k: v for k, v in json.loads(old["payload_json"]).items() if k not in _NOT_CONDITION}
                    new_p = {k: v for k, v in json.loads(_dumps(req)).items() if k not in _NOT_CONDITION}
                    if old_p == new_p:
                        unchanged.append(rid)
                    else:
                        con.execute("INSERT OR REPLACE INTO import_changes(import_id, request_id, new_payload_json,"
                                    " applied) VALUES (?,?,?,0)", (import_id, rid, _dumps(req)))
                        diff = sorted(k for k in set(old_p) | set(new_p) if old_p.get(k) != new_p.get(k))
                        changed.append({"request_id": rid, "fields": diff, "status": old["status"]})
            n_ok = len(new) + len(unchanged) + len(changed)
            status = "failed" if n_ok == 0 else ("partial" if errors else "succeeded")
            con.execute("INSERT INTO imports(import_id, file_hash, file_name, kind, status, n_rows, n_new,"
                        " n_unchanged, n_changed, n_error, errors_json, mapping_json, actor, created_at)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (import_id, file_hash, file_name, kind, status, len(rows), len(new), len(unchanged),
                         len(changed), len(errors), _dumps(errors), _dumps(mapping), actor, now))
            self._audit(con, actor, "import", "import", import_id,
                        detail={"file_name": file_name, "status": status, "new": len(new),
                                "unchanged": len(unchanged), "changed": len(changed), "errors": len(errors)})
        return {"import_id": import_id, "status": status, "n_rows": len(rows), "n_new": len(new),
                "n_unchanged": len(unchanged), "n_changed": len(changed), "n_error": len(errors),
                "new": new, "changed": changed, "errors": errors}

    def apply_import_changes(self, import_id: str, request_ids: list[str], *, actor: str) -> int:
        """담당자가 확인한 변경만 반영한다. 반영된 요청은 다시 draft(재검토), 관련 확정은 무효화."""
        n = 0
        with self._tx(immediate=True) as con:
            for rid in request_ids:
                ch = con.execute("SELECT * FROM import_changes WHERE import_id=? AND request_id=? AND applied=0",
                                 (import_id, rid)).fetchone()
                if ch is None:
                    continue
                payload = json.loads(ch["new_payload_json"])
                con.execute("UPDATE requests SET service_date=?, status='draft', payload_json=?, version=version+1,"
                            " updated_at=? WHERE request_id=?", (payload["service_date"], ch["new_payload_json"],
                                                                 _now(), rid))
                con.execute("UPDATE import_changes SET applied=1 WHERE import_id=? AND request_id=?", (import_id, rid))
                self._audit(con, actor, "import:apply_change", "request", rid, payload["service_date"],
                            detail={"import_id": import_id})
                self._end_active(con, rid, "superseded", actor, "가져온 자료로 요청 내용이 바뀌어 다시 승인이 필요합니다")
                n += 1
        return n

    def requests(self, *, status: str | None = None, source: str | None = None) -> list[dict]:
        q, args = "SELECT * FROM requests WHERE 1=1", []
        if status:
            q += " AND status=?"
            args.append(status)
        if source:
            q += " AND source=?"
            args.append(source)
        con = self._connect()
        try:
            rows = con.execute(q + " ORDER BY service_date, request_id", args).fetchall()
        finally:
            con.close()
        return [{"request_id": r["request_id"], "service_date": r["service_date"], "source": r["source"],
                 "status": r["status"], "version": r["version"], "updated_at": r["updated_at"],
                 "payload": json.loads(r["payload_json"])} for r in rows]

    def review_requests(self, request_ids: list[str], action: str, *, actor: str, reason: str = "") -> int:
        """draft·검토 필요 요청을 확인 완료(ready) / 보류(needs_review) / 취소(cancelled)로 바꾼다."""
        if action not in CARD_ACTION_STATUS:
            raise ValueError(f"알 수 없는 처리: {action}")
        if action != "확인 완료" and not reason.strip():
            raise ValueError("보류·취소 사유가 필요합니다")
        if not actor.strip():
            raise ValueError("처리자가 필요합니다")
        status = CARD_ACTION_STATUS[action]
        n = 0
        with self._tx(immediate=True) as con:
            for rid in request_ids:
                old = con.execute("SELECT * FROM requests WHERE request_id=?", (rid,)).fetchone()
                if old is None or old["status"] == status:
                    continue
                con.execute("UPDATE requests SET status=?, version=version+1, updated_at=? WHERE request_id=?",
                            (status, _now(), rid))
                self._audit(con, actor, f"request:{action}", "request", rid, old["service_date"],
                            detail={"from": old["status"], "to": status, "reason": reason})
                if status != "ready":
                    self._end_active(con, rid, "cancelled" if status == "cancelled" else "superseded", actor, reason)
                n += 1
        return n

    # ── 인력·근무 (W04, FR-16·17) ──────────────────────────────────────────
    @staticmethod
    def _check_times(start, end, brk, brk_len, what: str) -> None:
        if not (0 <= int(start) < int(end) <= 24 * 60):
            raise ValueError(f"{what}: 근무 시작이 끝보다 빨라야 합니다")
        if int(brk_len) < 0 or not (int(start) <= int(brk) and int(brk) + int(brk_len) <= int(end)):
            raise ValueError(f"{what}: 휴게가 근무시간 안에 있어야 합니다")
        from planner.work_rules import check_shift
        check_shift(int(start), int(end), int(brk_len), what)       # 4시간 이상이면 휴게 30분(2026-12-05)

    @staticmethod
    def _check_week_profile(profile: dict, what: str) -> None:
        """요일별 시간표·주 15시간(휴게 포함) 검사(2026-12-05). 활동 중지 인력은 보지 않는다."""
        from planner.work_rules import check_week, normalize_week, profile_week_minutes
        if not profile.get("active", True):
            return
        if profile.get("week_slots"):
            normalize_week(profile["week_slots"])
        check_week(profile_week_minutes(profile), what)

    def save_worker_profile(self, worker_id: str, profile: dict, *, actor: str) -> None:
        """인력 설정을 저장한다(기본 자료 위에 덮어씀). 출발지는 받지 않는다."""
        if not actor.strip():
            raise ValueError("처리자가 필요합니다")
        self._check_times(profile["shift_start_min"], profile["shift_end_min"], profile["break_start_min"],
                          profile["break_minutes"], worker_id)
        if profile.get("active", True) and not profile.get("skills"):
            raise ValueError(f"{worker_id}: 활동 중인 인력은 수행 서비스가 하나 이상 있어야 합니다")
        if int(profile.get("max_work_minutes") or 0) <= 0:
            raise ValueError(f"{worker_id}: 하루 최대 근무(분)는 1분 이상이어야 합니다")
        self._check_week_profile(profile, worker_id)
        now = _now()
        with self._tx(immediate=True) as con:
            old = con.execute("SELECT payload_json, version FROM worker_profiles WHERE worker_id=?",
                              (worker_id,)).fetchone()
            if old is None:
                con.execute("INSERT INTO worker_profiles(worker_id, payload_json, version, updated_at, actor)"
                            " VALUES (?,?,1,?,?)", (worker_id, _dumps(profile), now, actor))
                before, after = 0, 1
            else:
                before, after = int(old["version"]), int(old["version"]) + 1
                con.execute("UPDATE worker_profiles SET payload_json=?, version=?, updated_at=?, actor=?"
                            " WHERE worker_id=?", (_dumps(profile), after, now, actor, worker_id))
            self._audit(con, actor, "worker:profile", "worker", worker_id, None, before, after,
                        {"before": json.loads(old["payload_json"]) if old else None, "after": profile})

    # ── 새로 등록한 장소(어르신 집·병원) ─────────────────────────────────────
    # 가상 권역 파일(beneficiaries.csv·hospitals.csv)에 없는 어르신·병원을 담당자가 더한 것.
    # location_source: 위치를 어떻게 정했는지(dong_center=동 중심 대략 위치 / hira_api=심평원 병원 좌표).
    PLACE_KINDS = ("beneficiary", "hospital", "worker")

    def add_place(self, *, kind: str, item_id: str, node_id: str, lat: float, lon: float,
                  location_source: str, payload: dict, actor: str) -> None:
        if kind not in self.PLACE_KINDS:
            raise ValueError(f"알 수 없는 장소 종류: {kind}")
        if not actor.strip():
            raise ValueError("처리자가 필요합니다")
        lat, lon = float(lat), float(lon)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("좌표가 올바르지 않습니다")
        with self._tx(immediate=True) as con:
            if con.execute("SELECT 1 FROM places WHERE node_id=?", (node_id,)).fetchone():
                return                      # 같은 장소를 두 번 넣지 않는다
            con.execute("INSERT INTO places(node_id, kind, item_id, lat, lon, location_source, payload_json,"
                        " created_at, actor) VALUES (?,?,?,?,?,?,?,?,?)",
                        (node_id, kind, item_id, lat, lon, location_source, _dumps(payload), _now(), actor))
            self._audit(con, actor, f"place:add", kind, item_id, detail={"node_id": node_id,
                                                                         "location_source": location_source})

    def places(self, kind: str | None = None) -> list[dict]:
        con = self._connect()
        try:
            rows = con.execute("SELECT * FROM places" + (" WHERE kind=?" if kind else "") + " ORDER BY created_at",
                               (kind,) if kind else ()).fetchall()
        finally:
            con.close()
        return [{"node_id": r["node_id"], "kind": r["kind"], "item_id": r["item_id"], "lat": r["lat"],
                 "lon": r["lon"], "location_source": r["location_source"], **json.loads(r["payload_json"])}
                for r in rows]

    # ── 어르신 정보(담당자가 고친 값) (2026-12-09) ─────────────────────────
    ELDER_FIELDS = ("phone", "guardian_relation", "guardian_phone", "mobility", "note", "cautions", "discharge_date")

    def save_elder_profile(self, beneficiary_id: str, profile: dict, *, actor: str) -> None:
        """어르신 연락처·보호자·이동·특이사항을 저장한다(가상 기본값 위에 덮어씀). 바뀐 칸만 감사 기록에 남긴다."""
        if not actor.strip():
            raise ValueError("처리자가 필요합니다")
        data = {k: str(profile.get(k) or "").strip() for k in self.ELDER_FIELDS}
        now = _now()
        with self._tx(immediate=True) as con:
            old = con.execute("SELECT payload_json, version FROM elder_profiles WHERE beneficiary_id=?",
                              (beneficiary_id,)).fetchone()
            prev = json.loads(old["payload_json"]) if old else {}
            changed = sorted(k for k in data if data[k] != prev.get(k, None if old is None else ""))
            if old is not None and not changed:
                return
            before, after = (0, 1) if old is None else (int(old["version"]), int(old["version"]) + 1)
            con.execute("INSERT INTO elder_profiles(beneficiary_id, payload_json, version, updated_at, actor)"
                        " VALUES (?,?,?,?,?) ON CONFLICT(beneficiary_id) DO UPDATE SET payload_json=excluded.payload_json,"
                        " version=excluded.version, updated_at=excluded.updated_at, actor=excluded.actor",
                        (beneficiary_id, _dumps(data), after, now, actor))
            self._audit(con, actor, "elder:profile", "elder", beneficiary_id, None, before, after,
                        {"changed": changed})

    def elder_profiles(self) -> dict[str, dict]:
        con = self._connect()
        try:
            rows = con.execute("SELECT * FROM elder_profiles").fetchall()
        finally:
            con.close()
        return {r["beneficiary_id"]: {**json.loads(r["payload_json"]), "_version": r["version"],
                                      "_updated_at": r["updated_at"], "_actor": r["actor"]} for r in rows}

    def worker_profiles(self) -> dict[str, dict]:
        con = self._connect()
        try:
            rows = con.execute("SELECT * FROM worker_profiles").fetchall()
        finally:
            con.close()
        return {r["worker_id"]: {**json.loads(r["payload_json"]), "_version": r["version"],
                                 "_updated_at": r["updated_at"], "_actor": r["actor"]} for r in rows}

    # ── 돌봄 인력 지원자 (2026-12-03) ─────────────────────────────────────
    # 구글 폼 응답을 불러와 '대기'로 쌓고, 복지사가 자격을 확인해 승인하면 인력으로 등록한다.
    # 같은 연락처는 한 사람으로 본다. 아직 대기 중이면 새 응답으로 내용을 바꾸고, 이미 처리했으면 그대로 둔다.
    APPLICANT_STATUSES = ("대기", "승인", "보류", "반려")

    def import_applicants(self, rows: list[dict], *, actor: str, source: str) -> dict:
        """지원자 행(intake.applicants 의 data)을 넣는다 → {new, updated, unchanged, decided, duplicates, new_ids}.

        같은 연락처로 여러 번 낸 응답은 마지막 줄(가장 늦게 낸 응답)만 쓴다(duplicates = 건너뛴 줄 수).
        그러지 않으면 두 응답이 번갈아 '내용 바뀜'이 되어 불러올 때마다 고친 것으로 잡힌다.
        """
        if not actor.strip():
            raise ValueError("처리자가 필요합니다")
        latest = {r["phone"]: r for r in rows}           # 뒤의 줄이 앞의 줄을 덮는다(순서는 처음 나온 자리)
        out = {"new": 0, "updated": 0, "unchanged": 0, "decided": 0, "duplicates": len(rows) - len(latest),
               "new_ids": []}
        rows = list(latest.values())
        now = _now()
        with self._tx(immediate=True) as con:
            n = con.execute("SELECT COUNT(*) FROM applicants").fetchone()[0]
            for r in rows:
                old = con.execute("SELECT * FROM applicants WHERE phone=?", (r["phone"],)).fetchone()
                if old is None:
                    n += 1
                    aid = f"AP{n:04d}"
                    while con.execute("SELECT 1 FROM applicants WHERE applicant_id=?", (aid,)).fetchone():
                        n += 1
                        aid = f"AP{n:04d}"
                    con.execute("INSERT INTO applicants(applicant_id, phone, payload_json, source, status, created_at,"
                                " updated_at) VALUES (?,?,?,?,'대기',?,?)", (aid, r["phone"], _dumps(r), source, now, now))
                    self._audit(con, actor, "applicant:import", "applicant", aid, detail={"source": source})
                    out["new"] += 1
                    out["new_ids"].append(aid)
                elif old["status"] != "대기":
                    out["decided"] += 1
                elif json.loads(old["payload_json"]) == json.loads(_dumps(r)):
                    out["unchanged"] += 1
                else:
                    con.execute("UPDATE applicants SET payload_json=?, source=?, updated_at=? WHERE applicant_id=?",
                                (_dumps(r), source, now, old["applicant_id"]))
                    self._audit(con, actor, "applicant:update", "applicant", old["applicant_id"],
                                detail={"source": source})
                    out["updated"] += 1
        return out

    def applicants(self, status: str | None = None) -> list[dict]:
        con = self._connect()
        try:
            rows = con.execute("SELECT * FROM applicants" + (" WHERE status=?" if status else "")
                               + " ORDER BY applicant_id", (status,) if status else ()).fetchall()
        finally:
            con.close()
        return [{**json.loads(r["payload_json"]), "applicant_id": r["applicant_id"], "status": r["status"],
                 "worker_id": r["worker_id"], "reason": r["reason"], "decided_by": r["decided_by"],
                 "decided_at": r["decided_at"], "source": r["source"], "created_at": r["created_at"]} for r in rows]

    def decide_applicant(self, applicant_id: str, decision: str, *, actor: str, reason: str = "",
                         qual_checked: bool = False, approve: dict | None = None,
                         taken_worker_ids: set[str] | frozenset = frozenset()) -> str | None:
        """승인·보류·반려. 승인이면 인력으로 등록하고 새 인력 ID 를 돌려준다.

        approve: {profile(intake.applicants.worker_profile), dong, lat, lon} — 출발 위치는 고른 동의 중심(대략 위치).
        승인은 복지사가 자격증(또는 경력)을 직접 확인했을 때만(qual_checked). AI 는 자격을 판정하지 않는다.
        이미 승인한 사람은 다시 바꾸지 않는다(인력 쪽에서 '활동 중'을 끄면 된다).
        taken_worker_ids: 기본 자료(workers.csv)의 인력 ID — 새 ID 가 겹치지 않게.
        """
        if decision not in self.APPLICANT_STATUSES[1:]:
            raise ValueError(f"알 수 없는 결정: {decision}")
        if not actor.strip():
            raise ValueError("처리자가 필요합니다")
        if decision == "반려" and not reason.strip():
            raise ValueError("반려 사유를 적어 주세요")
        if decision == "승인":
            if not qual_checked:
                raise ValueError("자격증(또는 경력)을 직접 확인했는지 체크해 주세요")
            if not approve:
                raise ValueError("인력 등록 내용이 없습니다")
            prof = approve["profile"]
            if not prof.get("skills"):
                raise ValueError("맡길 서비스를 하나 이상 골라 주세요")
            if not prof.get("weekdays") and not prof.get("week_slots"):
                raise ValueError("근무 요일을 하나 이상 골라 주세요")
            self._check_times(prof["shift_start_min"], prof["shift_end_min"], prof["break_start_min"],
                              prof["break_minutes"], applicant_id)
            self._check_week_profile(prof, applicant_id)
        now = _now()
        with self._tx(immediate=True) as con:
            row = con.execute("SELECT * FROM applicants WHERE applicant_id=?", (applicant_id,)).fetchone()
            if row is None:
                raise ValueError(f"없는 지원자: {applicant_id}")
            if row["status"] == "승인":
                raise ValueError(f"{applicant_id}는 이미 승인해 인력 {row['worker_id']}로 등록했습니다")
            wid = None
            if decision == "승인":
                used = (set(taken_worker_ids)
                        | {r[0] for r in con.execute("SELECT worker_id FROM worker_profiles")}
                        | {r[0] for r in con.execute("SELECT item_id FROM places WHERE kind='worker'")})
                nums = [int(m.group(1)) for x in used if (m := re.fullmatch(r"W(\d+)", str(x)))]
                wid = f"W{(max(nums) if nums else 0) + 1:02d}"
                info = json.loads(row["payload_json"])
                prof = {**approve["profile"], "name": info["name"], "applicant_id": applicant_id}
                base = {"worker_id": wid, "base_node": f"WORKER:{wid}",
                        "skills": [s["code"] for s in prof["skills"]],
                        **{k: int(prof[k]) for k in ("shift_start_min", "shift_end_min", "break_start_min",
                                                     "break_minutes", "max_work_minutes")}}
                con.execute("INSERT INTO places(node_id, kind, item_id, lat, lon, location_source, payload_json,"
                            " created_at, actor) VALUES (?,?,?,?,?,?,?,?,?)",
                            (f"WORKER:{wid}", "worker", wid, float(approve["lat"]), float(approve["lon"]),
                             "dong_center", _dumps({"name": info["name"], "dong": approve["dong"],
                                                    "applicant_id": applicant_id, "base": base}), now, actor))
                con.execute("INSERT INTO worker_profiles(worker_id, payload_json, version, updated_at, actor)"
                            " VALUES (?,?,1,?,?)", (wid, _dumps(prof), now, actor))
                self._audit(con, actor, "worker:register", "worker", wid, None, 0, 1,
                            {"applicant_id": applicant_id, "after": prof, "dong": approve["dong"]})
            con.execute("UPDATE applicants SET status=?, worker_id=?, reason=?, decided_by=?, decided_at=?, updated_at=?"
                        " WHERE applicant_id=?", (decision, wid, reason.strip(), actor, now, now, applicant_id))
            self._audit(con, actor, f"applicant:{decision}", "applicant", applicant_id,
                        detail={"reason": reason.strip(), "worker_id": wid, "qual_checked": bool(qual_checked)})
        return wid

    def registered_workers(self) -> list[dict]:
        """지원자 승인으로 등록한 인력 [{worker_id, name, dong, applicant_id, base(계산 입력용 기본값)}]."""
        return [{"worker_id": p["item_id"], "name": p.get("name", ""), "dong": p.get("dong", ""),
                 "applicant_id": p.get("applicant_id"), "base": p["base"]}
                for p in self.places("worker") if p.get("base")]

    def upsert_shifts(self, rows: list[dict], *, actor: str, source: str,
                      week_base: dict[str, dict[int, int]] | None = None) -> dict:
        """날짜별 근무(휴무·근무 변경)를 넣거나 바꾼다. → {new, changed, unchanged}

        주 15시간(휴게 포함) 검사: 그 주의 기본 근무(요일별 분) + 이미 넣은 날짜별 근무 + 이번 행으로 합계를 낸다.
        기본 근무는 저장된 인력 설정에서 찾고, 없으면 week_base[인력](가상 인력 기본 자료)을 쓴다. 둘 다 없으면 주 검사는 건너뛴다.
        """
        if not actor.strip():
            raise ValueError("처리자가 필요합니다")
        for r in rows:
            if not r.get("off"):
                self._check_times(r["start_min"], r["end_min"], r["break_start_min"], r["break_minutes"],
                                  f"{r['worker_id']} {r['service_date']}")
        self._check_week_shifts(rows, week_base or {})
        out = {"new": 0, "changed": 0, "unchanged": 0}
        now = _now()
        with self._tx(immediate=True) as con:
            for r in rows:
                payload = {"off": bool(r.get("off"))}
                if not payload["off"]:
                    payload.update({k: int(r[k]) for k in ("start_min", "end_min", "break_start_min", "break_minutes")})
                old = con.execute("SELECT payload_json FROM worker_shifts WHERE worker_id=? AND service_date=?",
                                  (r["worker_id"], r["service_date"])).fetchone()
                if old and json.loads(old["payload_json"]) == payload:
                    out["unchanged"] += 1
                    continue
                out["changed" if old else "new"] += 1
                con.execute("INSERT INTO worker_shifts(worker_id, service_date, payload_json, source, updated_at, actor)"
                            " VALUES (?,?,?,?,?,?) ON CONFLICT(worker_id, service_date) DO UPDATE SET"
                            " payload_json=excluded.payload_json, source=excluded.source,"
                            " updated_at=excluded.updated_at, actor=excluded.actor",
                            (r["worker_id"], r["service_date"], _dumps(payload), source, now, actor))
                self._audit(con, actor, "worker:shift", "worker", r["worker_id"], r["service_date"],
                            detail={"before": json.loads(old["payload_json"]) if old else None,
                                    "after": payload, "source": source})
        return out

    def delete_shift(self, worker_id: str, service_date: str, *, actor: str) -> None:
        with self._tx(immediate=True) as con:
            con.execute("DELETE FROM worker_shifts WHERE worker_id=? AND service_date=?", (worker_id, service_date))
            self._audit(con, actor, "worker:shift_delete", "worker", worker_id, service_date)

    def _check_week_shifts(self, rows: list[dict], week_base: dict[str, dict[int, int]]) -> None:
        from planner.work_rules import check_week, day_minutes_by_weekday, net_minutes, week_total_with_changes
        if not rows:
            return
        profiles = self.worker_profiles()
        changes: dict[str, dict[str, int]] = {}
        # 주 한도는 휴게 제외 시간으로 센다(2026-12-08 기관 확인).
        for r in self.all_shifts():
            changes.setdefault(r["worker_id"], {})[r["service_date"]] = 0 if r.get("off") else \
                net_minutes(r["start_min"], r["end_min"], r.get("break_minutes"))
        for r in rows:
            changes.setdefault(r["worker_id"], {})[r["service_date"]] = 0 if r.get("off") else \
                net_minutes(r["start_min"], r["end_min"], r.get("break_minutes"))
        for r in rows:
            wid = r["worker_id"]
            prof = profiles.get(wid)
            if prof is not None and not prof.get("active", True):
                continue
            if prof is not None and (prof.get("week_slots") or prof.get("weekdays")):
                base = day_minutes_by_weekday(prof)
            elif wid in week_base:
                base = {int(k): int(v) for k, v in week_base[wid].items()}
            else:
                continue
            check_week(week_total_with_changes(r["service_date"], base, changes.get(wid, {})),
                       f"{wid} {r['service_date']}이 든 주")

    def day_shifts(self, service_date: str) -> dict[str, dict]:
        con = self._connect()
        try:
            rows = con.execute("SELECT * FROM worker_shifts WHERE service_date=?", (service_date,)).fetchall()
        finally:
            con.close()
        return {r["worker_id"]: {**json.loads(r["payload_json"]), "_source": r["source"], "_actor": r["actor"],
                                 "_updated_at": r["updated_at"]} for r in rows}

    def all_shifts(self) -> list[dict]:
        con = self._connect()
        try:
            rows = con.execute("SELECT * FROM worker_shifts ORDER BY service_date, worker_id").fetchall()
        finally:
            con.close()
        return [{"worker_id": r["worker_id"], "service_date": r["service_date"], **json.loads(r["payload_json"]),
                 "source": r["source"], "actor": r["actor"]} for r in rows]

    def day_inputs(self, service_date: str) -> dict:
        """planner.data.load_day 에 넘길 저장소 값(확인된 추가 요청·취소·인력 설정·그날 근무)."""
        profiles = {k: {kk: vv for kk, vv in v.items() if not kk.startswith("_")}
                    for k, v in self.worker_profiles().items()}
        shifts = {k: {kk: vv for kk, vv in v.items() if not kk.startswith("_")}
                  for k, v in self.day_shifts(service_date).items()}
        return {"extra_requests": self.ready_requests(service_date),
                "exclude_ids": sorted(self.cancelled_ids(service_date)),
                "worker_profiles": profiles, "day_shifts": shifts,
                "extra_places": [{k: p[k] for k in ("node_id", "lat", "lon")} for p in self.places()],
                "extra_workers": [w["base"] for w in self.registered_workers()],
                "quota_used": self.month_quota_used(service_date)}

    def month_quota_used(self, service_date: str) -> dict[str, int]:
        """그달(service_date 의 연-월) 다른 날 확정된 배정이 쓴 어르신 지원 시간 {"대상자|서비스": 분}.

        그날 확정분은 넣지 않는다(그날 계산이 확정 일정을 잠가 다시 센다). 한도 기록 전(2026-12-05 이전) 확정은 빠진다."""
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT beneficiary_id, service_type, SUM(quota_minutes) AS m FROM assignments"
                " WHERE status='confirmed' AND substr(service_date,1,7)=? AND service_date<>?"
                " AND quota_minutes IS NOT NULL GROUP BY beneficiary_id, service_type",
                (service_date[:7], service_date)).fetchall()
        finally:
            con.close()
        return {f"{r['beneficiary_id']}|{r['service_type']}": int(r["m"]) for r in rows}

    def confirmed_all(self) -> list[dict]:
        """모든 날의 확정 배정(어르신 명단의 최근·다음 돌봄, 이번 달 쓴 시간 계산용)."""
        con = self._connect()
        try:
            rows = con.execute("SELECT request_id, worker_id, service_date, arrive_min, beneficiary_id, service_type,"
                               " quota_minutes FROM assignments WHERE status='confirmed'"
                               " ORDER BY service_date, arrive_min").fetchall()
        finally:
            con.close()
        return [dict(r) for r in rows]

    def confirmed_dates(self, worker_id: str | None = None) -> list[str]:
        con = self._connect()
        try:
            if worker_id:
                rows = con.execute("SELECT DISTINCT service_date FROM assignments WHERE status='confirmed' AND worker_id=?"
                                   " ORDER BY service_date", (worker_id,)).fetchall()
            else:
                rows = con.execute("SELECT DISTINCT service_date FROM assignments WHERE status='confirmed'"
                                   " ORDER BY service_date").fetchall()
        finally:
            con.close()
        return [r["service_date"] for r in rows]

    # ── 취소·지연 이벤트 (W07, FR-29·30, AT-09) ────────────────────────────
    def cancelled_assignments(self, service_date: str) -> list[dict]:
        """그날 취소된 배정(누가 몇 시에 가기로 했던 건지). 시간표에 빈 자리로 보여 줄 때 쓴다."""
        con = self._connect()
        try:
            rows = con.execute("SELECT request_id, worker_id, arrive_min FROM assignments"
                               " WHERE service_date=? AND status='cancelled' ORDER BY arrive_min",
                               (service_date,)).fetchall()
        finally:
            con.close()
        return [dict(r) for r in rows]

    def cancelled_ids(self, service_date: str) -> list[str]:
        con = self._connect()
        try:
            rows = con.execute("SELECT request_id FROM requests WHERE service_date=? AND status='cancelled'",
                               (service_date,)).fetchall()
        finally:
            con.close()
        return [r["request_id"] for r in rows]

    def events(self, service_date: str | None = None) -> list[dict]:
        con = self._connect()
        try:
            if service_date:
                rows = con.execute("SELECT * FROM service_events WHERE service_date=? ORDER BY received_at",
                                   (service_date,)).fetchall()
            else:
                rows = con.execute("SELECT * FROM service_events ORDER BY received_at").fetchall()
        finally:
            con.close()
        out = []
        for r in rows:
            d = dict(r)
            d["result"] = json.loads(d.pop("result_json"))
            out.append(d)
        return out

    def apply_event(self, service_date: str, ev: dict, proposal, *, original_requests: dict[str, dict],
                    expected_version: int, actor: str) -> dict:
        """담당자가 확인한 취소·지연 대응을 한 트랜잭션으로 반영한다.

        - 같은 이벤트(같은 event_id)는 한 번만 반영한다(AT-09).
        - 화면에서 본 일정 버전·확정 일정이 지금과 다르면 반영하지 않는다(다시 계산 안내).
        - 바뀐 일정은 검증기로 다시 확인한다. 위반이 있으면 반영하지 않는다.
        - 확정 일정 차이만 바꾼다: 빠진 건은 취소/무효화, 새로 들어가거나 바뀐 건은 새 확정으로.
        - 취소한 요청·지연/연장으로 값이 바뀐 요청은 requests 에 남겨 이후 계산에 쓰인다.
        original_requests: {요청 ID: 이벤트 전 요청 값} — 취소한 기본 요청을 기록하는 데 쓴다.
        """
        from planner.replan import event_id
        from verifier import verify

        if not actor.strip():
            raise ValueError("처리자가 필요합니다")
        if not proposal.ok:
            return {"status": "blocked", "message": proposal.message}
        eid = event_id(service_date, ev)
        now = _now()
        with self._tx(immediate=True) as con:
            if con.execute("SELECT 1 FROM service_events WHERE event_id=?", (eid,)).fetchone():
                return {"status": "duplicate", "event_id": eid, "message": "이미 반영된 이벤트입니다. 다시 반영하지 않았습니다."}
            current = self._version(con, service_date)
            cur = sorted((dict(r) for r in con.execute(
                "SELECT request_id, worker_id, arrive_min FROM assignments WHERE service_date=? AND status='confirmed'",
                (service_date,)).fetchall()), key=lambda a: (a["worker_id"], a["arrive_min"], a["request_id"]))
            if expected_version != current or cur != proposal.before:
                return {"status": "stale", "event_id": eid,
                        "message": "계산한 뒤에 확정 일정이 바뀌었습니다. 다시 계산해 주세요."}
            if proposal.after:
                rep = verify(proposal.instance_after, proposal.after)
                if rep.violations:
                    return {"status": "conflict", "event_id": eid,
                            "message": "바뀐 일정이 규칙 검사를 통과하지 못했습니다. 반영하지 않았습니다."}
            after = current + 1
            b_map = {a["request_id"]: a for a in proposal.before}
            a_map = {a["request_id"]: a for a in proposal.after}
            for rid, b in b_map.items():
                a = a_map.get(rid)
                if a == b:
                    continue
                status = "cancelled" if rid in proposal.cancelled else "superseded"
                con.execute("UPDATE assignments SET status=?, reason=?, updated_at=? WHERE request_id=? AND status='confirmed'",
                            (status, f"취소·지연 대응 {eid}", now, rid))
                self._audit(con, actor, "event:" + ("cancel" if status == "cancelled" else "supersede"), "assignment",
                            rid, service_date, current, after, {"event_id": eid, "worker_id": b["worker_id"]})
            for rid, a in a_map.items():
                if b_map.get(rid) == a:
                    continue
                con.execute("INSERT INTO assignments(assignment_id, run_id, request_id, worker_id, service_date,"
                            " arrive_min, status, approval_version, actor, created_at, updated_at,"
                            " beneficiary_id, service_type, quota_minutes)"
                            " VALUES (?,?,?,?,?,?,'confirmed',?,?,?,?,?,?,?)",
                            (uuid.uuid4().hex, eid, rid, a["worker_id"], service_date, int(a["arrive_min"]),
                             after, actor, now, now, *_quota_cols(proposal.instance_after, rid)))
                self._audit(con, actor, "event:confirm", "assignment", rid, service_date, current, after,
                            {"event_id": eid, "worker_id": a["worker_id"], "arrive_min": a["arrive_min"]})
            # 요청 값 남기기: 취소 → cancelled, 지연·연장 → 바뀐 값으로 ready
            changed_reqs = [(rid, "cancelled", original_requests[rid]) for rid in proposal.cancelled]
            changed_reqs += [(r["request_id"], "ready", r) for r in proposal.updated_requests]
            for rid, status, payload in changed_reqs:
                old = con.execute("SELECT 1 FROM requests WHERE request_id=?", (rid,)).fetchone()
                if old:
                    con.execute("UPDATE requests SET status=?, payload_json=?, version=version+1, updated_at=?"
                                " WHERE request_id=?", (status, _dumps(payload), now, rid))
                else:
                    con.execute("INSERT INTO requests(request_id, service_date, source, status, payload_json, version,"
                                " created_at, updated_at) VALUES (?,?,'event',?,?,1,?,?)",
                                (rid, service_date, status, _dumps(payload), now, now))
            result = {"changes": proposal.changes, "refill_reason": proposal.refill_reason, "notes": proposal.notes}
            con.execute("INSERT INTO service_events(event_id, service_date, request_id, kind, occurred_min, received_min,"
                        " minutes, reason_code, actor, result_json, received_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (eid, service_date, ev["request_id"], ev["kind"], int(ev["occurred_min"]),
                         int(ev["received_min"]), int(ev.get("minutes") or 0), ev.get("reason_code") or "",
                         actor, _dumps(result), now))
            self._audit(con, actor, f"event:{ev['kind']}", "request", ev["request_id"], service_date, current, after,
                        {"event_id": eid, "reason": ev.get("reason_code") or ""})
            self._bump(con, service_date)
        return {"status": "applied", "event_id": eid,
                "message": f"반영했습니다. 바뀐 일정 {len(proposal.changes)}건(일정 버전 {after})."}

    # ── 계산 실행 기록 (FR-23) ─────────────────────────────────────────────
    def record_run(self, service_date: str, algorithm: str, instance: dict, *, config: dict,
                   status: str, solve_seconds: float | None, metrics: dict,
                   assignments: list[dict] | None = None, unassigned: list[dict] | None = None) -> str:
        """실행을 기록하고 실행 ID 를 돌려준다. 같은 날짜·방식·입력·설정·엔진이면 같은 ID(처음 기록 유지).

        assignments·unassigned 는 '오늘의 현황'에서 제안·미배정을 보여주려고 함께 남긴다(검증을 통과한 결과만 넣을 것).
        """
        body = _snapshot_body(instance)
        snap = hashlib.sha256(_dumps(body).encode("utf-8")).hexdigest()
        snap_gz = zlib.compress(_dumps(dict(body, service_date=service_date)).encode("utf-8"), 6)
        eng = engine_version()
        run_id = "run-" + hashlib.sha256(_dumps([service_date, algorithm, snap, eng, config]).encode()).hexdigest()[:16]
        with self._tx() as con:
            con.execute("INSERT INTO planning_runs(run_id, service_date, algorithm, snapshot_hash,"
                        " engine_version, config_json, status, solve_seconds, metrics_json, created_at,"
                        " assignments_json, unassigned_json, snapshot_gz) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"
                        " ON CONFLICT(run_id) DO UPDATE SET"
                        " assignments_json=COALESCE(planning_runs.assignments_json, excluded.assignments_json),"
                        " unassigned_json=COALESCE(planning_runs.unassigned_json, excluded.unassigned_json),"
                        " snapshot_gz=COALESCE(planning_runs.snapshot_gz, excluded.snapshot_gz)",
                        (run_id, service_date, algorithm, snap, eng, _dumps(config), status,
                         solve_seconds, _dumps(metrics), _now(),
                         None if assignments is None else _dumps(assignments),
                         None if unassigned is None else _dumps(unassigned), snap_gz))
        return run_id

    def find_run(self, service_date: str, algorithm: str, instance: dict) -> dict | None:
        """지금 입력(스냅샷)·지금 엔진으로 계산한 기록. 자료가 바뀌었으면 None — 예전 결과를 지금 것처럼 보이지 않는다."""
        con = self._connect()
        try:
            r = con.execute("SELECT run_id FROM planning_runs WHERE service_date=? AND algorithm=? AND snapshot_hash=?"
                            " AND engine_version=? AND assignments_json IS NOT NULL ORDER BY created_at DESC LIMIT 1",
                            (service_date, algorithm, snapshot_hash(instance), engine_version())).fetchone()
        finally:
            con.close()
        return self.run(r["run_id"]) if r else None

    def previous_run(self, service_date: str, algorithm: str, exclude_run_id: str) -> dict | None:
        """같은 날짜·방식의 바로 앞 계산 기록(배정안 비교용, W06 '기존 대비 변경')."""
        con = self._connect()
        try:
            r = con.execute("SELECT run_id FROM planning_runs WHERE service_date=? AND algorithm=? AND run_id<>?"
                            " AND assignments_json IS NOT NULL ORDER BY created_at DESC, rowid DESC LIMIT 1",
                            (service_date, algorithm, exclude_run_id)).fetchone()
        finally:
            con.close()
        return self.run(r["run_id"]) if r else None

    # ── 실험 기록 (W09, 8장 experiment_runs) ───────────────────────────────
    def record_experiment(self, *, config: dict, input_hash: str, result_path: str, assumptions_path: str,
                          n_rows: int, actor: str) -> str:
        eid = "exp-" + uuid.uuid4().hex[:12]
        with self._tx() as con:
            con.execute("INSERT INTO experiment_runs(experiment_id, config_json, input_hash, engine_version,"
                        " result_path, assumptions_path, n_rows, actor, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                        (eid, _dumps(config), input_hash, engine_version(), result_path, assumptions_path,
                         int(n_rows), actor, _now()))
            self._audit(con, actor, "experiment", "experiment", eid, detail={"result_path": result_path})
        return eid

    def experiments(self) -> list[dict]:
        con = self._connect()
        try:
            rows = con.execute("SELECT * FROM experiment_runs ORDER BY created_at DESC, rowid DESC").fetchall()
        finally:
            con.close()
        out = []
        for r in rows:
            d = dict(r)
            d["config"] = json.loads(d.pop("config_json"))
            out.append(d)
        return out

    def latest_activity(self) -> dict:
        """마지막 가져오기·카드 처리·계산·승인 시각(현황 화면의 '자료 동기화 상태')."""
        con = self._connect()
        try:
            q = lambda sql: (con.execute(sql).fetchone() or [None])[0]
            return {"가져오기": q("SELECT MAX(created_at) FROM imports"),
                    "요청 카드 처리": q("SELECT MAX(reviewed_at) FROM card_reviews"),
                    "배정 계산": q("SELECT MAX(created_at) FROM planning_runs"),
                    "승인·해제": q("SELECT MAX(at) FROM audit_logs WHERE action IN ('accept','reject','release','reset')")}
        finally:
            con.close()

    def run_snapshot(self, run_id: str) -> dict | None:
        """그 실행에 들어간 입력(요청·인력·이동시간)을 계산할 수 있는 형태로 돌려준다(AT-20).

        저장된 해시와 다시 계산한 해시가 다르면 손상된 것으로 보고 ValueError(다른 입력으로 재현했다고 보이지 않게).
        예전 버전으로 기록돼 스냅샷이 없으면 None.
        """
        con = self._connect()
        try:
            r = con.execute("SELECT snapshot_hash, snapshot_gz FROM planning_runs WHERE run_id=?",
                            (run_id,)).fetchone()
        finally:
            con.close()
        if r is None or r["snapshot_gz"] is None:
            return None
        body = json.loads(zlib.decompress(r["snapshot_gz"]).decode("utf-8"))
        inst = {"service_date": body.pop("service_date", None), "workers": body["workers"],
                "requests": body["requests"],
                "travel": [{"from_node": a, "to_node": b, "minutes": m} for a, b, m in body["travel"]]}
        if snapshot_hash(inst) != r["snapshot_hash"]:
            raise ValueError(f"실행 {run_id} 의 저장된 입력이 해시와 맞지 않습니다")
        return inst

    def run(self, run_id: str) -> dict | None:
        con = self._connect()
        try:
            r = con.execute("SELECT * FROM planning_runs WHERE run_id=?", (run_id,)).fetchone()
        finally:
            con.close()
        if r is None:
            return None
        d = dict(r)
        d.pop("snapshot_gz", None)              # 큰 입력은 run_snapshot() 으로 따로 꺼낸다
        d["config"] = json.loads(d.pop("config_json"))
        d["metrics"] = json.loads(d.pop("metrics_json"))
        a, u = d.pop("assignments_json", None), d.pop("unassigned_json", None)
        d["assignments"] = None if a is None else json.loads(a)
        d["unassigned"] = None if u is None else json.loads(u)
        return d

    # ── 승인 (PRD 7장 승인 트랜잭션) ───────────────────────────────────────
    def schedule_version(self, service_date: str) -> int:
        con = self._connect()
        try:
            return self._version(con, service_date)
        finally:
            con.close()

    def confirmed(self, service_date: str) -> list[dict]:
        con = self._connect()
        try:
            rows = con.execute("SELECT * FROM assignments WHERE service_date=? AND status='confirmed'"
                               " ORDER BY worker_id, arrive_min", (service_date,)).fetchall()
        finally:
            con.close()
        return [{"request_id": r["request_id"], "worker_id": r["worker_id"], "arrive_min": r["arrive_min"],
                 "service_date": r["service_date"], "run_id": r["run_id"], "actor": r["actor"],
                 "locked": True} for r in rows]

    def approve(self, service_date: str, instance: dict, proposal: list[dict],
                decisions: list[Decision], *, expected_version: int, actor: str = "담당자",
                idempotency_key: str | None = None, run_id: str | None = None,
                basis: str | None = None) -> ApprovalResult:
        """basis: 이 제안의 시각이 무엇을 근거로 하는지(예: 'transit_actual' = 대중교통 연결 구간 실제 조회 반영).
        감사 기록에 남긴다. 재검증은 넘겨받은 instance 로 하므로, 실제 조회 반영안은 실제 값이 든 instance 와 함께 넘긴다."""
        by_pid = {a["request_id"]: a for a in proposal}
        decided: dict[str, Decision] = {}
        for d in decisions:
            if d.request_id not in by_pid:
                raise ApprovalError(f"제안에 없는 요청입니다: {d.request_id}")
            if d.action == REJECT and not d.reason.strip():
                raise ApprovalError(f"거부 사유가 비어 있습니다: {d.request_id}")
            decided[d.request_id] = d

        with self._tx(immediate=True) as con:
            # 2. 멱등 키 — 같은 키면 처음 결과를 그대로 돌려준다
            if idempotency_key:
                row = con.execute("SELECT result_json FROM idempotency WHERE key=?",
                                  (idempotency_key,)).fetchone()
                if row:
                    return ApprovalResult(**json.loads(row["result_json"]))

            def remember(res: ApprovalResult) -> ApprovalResult:
                if idempotency_key:
                    con.execute("INSERT INTO idempotency(key, result_json, created_at) VALUES (?,?,?)",
                                (idempotency_key, _dumps(dataclasses.asdict(res)), _now()))
                return res

            # 3. version 확인
            current = self._version(con, service_date)
            if expected_version != current:
                return remember(ApprovalResult(
                    status=STATUS_STALE, schedule_version=current,
                    message=f"화면의 일정 버전({expected_version})이 최신({current})과 다릅니다. "
                            "새로 계산된 화면에서 다시 결정해 주세요."))

            before = [dict(r) for r in con.execute(
                "SELECT request_id, worker_id, arrive_min FROM assignments WHERE service_date=?"
                " AND status='confirmed'", (service_date,)).fetchall()]
            locked_ids = {r["request_id"] for r in before}
            accepted = [{"request_id": a["request_id"], "worker_id": a["worker_id"],
                         "arrive_min": int(a["arrive_min"]), "modified": bool(a.get("modified"))}
                        for a in proposal
                        if a["request_id"] in decided and decided[a["request_id"]].action == ACCEPT]

            # 잠금 — 이미 확정된 요청은 덮어쓰지 않는다
            for a in accepted:
                if a["request_id"] in locked_ids:
                    return remember(ApprovalResult(
                        status=STATUS_CONFLICT, schedule_version=current,
                        confirmed=self._confirmed_con(con, service_date),
                        message=f"{a['request_id']} 는 이미 확정된 일정입니다(잠금). "
                                "바꾸려면 먼저 확정을 해제해 주세요."))

            # 4. 재검증 — 그날 확정 + 이번 수락을 함께
            from verifier import verify
            merged = before + [{k: a[k] for k in ("request_id", "worker_id", "arrive_min")} for a in accepted]
            rep = verify(instance, merged) if merged else None
            if rep is not None and rep.violations:
                return remember(ApprovalResult(
                    status=STATUS_CONFLICT, schedule_version=current,
                    confirmed=self._confirmed_con(con, service_date),
                    violations=[v.as_dict() for v in rep.violations],
                    message="확정된 일정과 충돌합니다. 반영하지 않았습니다."))

            # 5. 반영
            after = current + 1
            now = _now()
            for a in accepted:
                con.execute("INSERT INTO assignments(assignment_id, run_id, request_id, worker_id, service_date,"
                            " arrive_min, status, approval_version, actor, created_at, updated_at,"
                            " beneficiary_id, service_type, quota_minutes)"
                            " VALUES (?,?,?,?,?,?,'confirmed',?,?,?,?,?,?,?)",
                            (uuid.uuid4().hex, run_id, a["request_id"], a["worker_id"], service_date,
                             a["arrive_min"], after, actor, now, now, *_quota_cols(instance, a["request_id"])))
                self._audit(con, actor, ACCEPT, "assignment", a["request_id"], service_date, current, after,
                            {"worker_id": a["worker_id"], "arrive_min": a["arrive_min"], "run_id": run_id,
                             "modified_by_staff": a["modified"], **({"basis": basis} if basis else {})})
            rejected, pending = [], []
            for a in proposal:
                d = decided.get(a["request_id"])
                if d is None or d.action == PENDING:
                    pending.append(dict(a))
                elif d.action == REJECT:
                    rejected.append({**a, "reason": d.reason})
                    con.execute("INSERT INTO assignments(assignment_id, run_id, request_id, worker_id,"
                                " service_date, arrive_min, status, reason, approval_version, actor,"
                                " created_at, updated_at) VALUES (?,?,?,?,?,?,'rejected',?,?,?,?,?)",
                                (uuid.uuid4().hex, run_id, a["request_id"], a["worker_id"], service_date,
                                 int(a["arrive_min"]), d.reason, after, actor, now, now))
                    self._audit(con, actor, REJECT, "assignment", a["request_id"], service_date, current,
                                after, {"worker_id": a["worker_id"], "reason": d.reason, "run_id": run_id})
            self._bump(con, service_date)

            if not accepted and rejected and not pending:
                status, msg = STATUS_REJECTED_ALL, "모든 제안을 거부했습니다. 배정은 확정되지 않았습니다."
            elif pending:
                status, msg = STATUS_APPROVED, f"{len(accepted)}건 확정, {len(pending)}건 대기. 대기 건은 아직 확정이 아닙니다."
            else:
                status, msg = STATUS_COMPLETE, f"{len(accepted)}건 확정, {len(rejected)}건 거부."
            return remember(ApprovalResult(status=status, schedule_version=after,
                                           confirmed=self._confirmed_con(con, service_date),
                                           rejected=rejected, pending=pending, message=msg))

    def _confirmed_con(self, con, service_date: str) -> list[dict]:
        rows = con.execute("SELECT request_id, worker_id, arrive_min FROM assignments WHERE service_date=?"
                           " AND status='confirmed' ORDER BY worker_id, arrive_min", (service_date,)).fetchall()
        return [dict(r) for r in rows]

    def release(self, service_date: str, request_id: str, *, actor: str = "담당자", reason: str = "") -> None:
        """확정을 해제한다. 자동으로 풀리지 않고, 사유가 있어야 한다(PRD 6.3-6)."""
        if not reason.strip():
            raise ApprovalError("확정 해제 사유가 필요합니다")
        with self._tx(immediate=True) as con:
            row = con.execute("SELECT 1 FROM assignments WHERE request_id=? AND service_date=? AND status='confirmed'",
                              (request_id, service_date)).fetchone()
            if row is None:
                raise ApprovalError(f"확정된 일정이 없습니다: {request_id}")
            self._end_active(con, request_id, "released", actor, reason)

    def reset_date(self, service_date: str, *, actor: str = "담당자") -> None:
        """실험용: 그날 확정을 모두 해제한다. 기록은 지우지 않고 '초기화'로 남긴다."""
        with self._tx(immediate=True) as con:
            n = con.execute("UPDATE assignments SET status='released', reason='확정 초기화', updated_at=?"
                            " WHERE service_date=? AND status='confirmed'", (_now(), service_date)).rowcount
            before = self._version(con, service_date)
            after = self._bump(con, service_date)
            self._audit(con, actor, "reset", "schedule", service_date, service_date, before, after,
                        {"released": n})

    # ── 못 맡은 요청 처리 결정 ─────────────────────────────────────────────
    def set_unassigned_decision(self, service_date: str, request_id: str, decision: str | None, *,
                                actor: str, memo: str = "") -> None:
        """못 맡은 요청을 어떻게 처리할지 담당자 결정을 남긴다. decision=None 이면 결정을 지운다. 모든 변경은 감사 기록."""
        if decision is not None and decision not in UNASSIGNED_DECISIONS + UNASSIGNED_LEGACY:
            raise ValueError(f"알 수 없는 처리 결정: {decision}")
        if not actor.strip():
            raise ValueError("처리자가 필요합니다")
        with self._tx(immediate=True) as con:
            if decision is None:
                con.execute("DELETE FROM unassigned_decisions WHERE service_date=? AND request_id=?",
                            (service_date, request_id))
            else:
                con.execute("INSERT INTO unassigned_decisions(service_date, request_id, decision, memo, actor, updated_at)"
                            " VALUES (?,?,?,?,?,?) ON CONFLICT(service_date, request_id) DO UPDATE SET"
                            " decision=excluded.decision, memo=excluded.memo, actor=excluded.actor,"
                            " updated_at=excluded.updated_at",
                            (service_date, request_id, decision, memo.strip(), actor.strip(), _now()))
            self._audit(con, actor.strip(), "unassigned:decision", "request", request_id, service_date,
                        detail={"decision": decision, "memo": memo.strip()})

    def unassigned_decisions(self, service_date: str) -> dict[str, dict]:
        """그날 못 맡은 요청별 마지막 처리 결정 {request_id: {decision, memo, actor, updated_at}}."""
        con = self._connect()
        try:
            rows = con.execute("SELECT * FROM unassigned_decisions WHERE service_date=?", (service_date,)).fetchall()
        finally:
            con.close()
        return {r["request_id"]: {"decision": r["decision"], "memo": r["memo"], "actor": r["actor"],
                                  "updated_at": r["updated_at"]} for r in rows}

    def decision_log(self, limit: int = 5000) -> list[dict]:
        """못 맡은 요청 처리 결정의 모든 기록, 최근 것부터(감사 기록에서 읽음 · 마지막 결정만 남는 표와 다름)."""
        con = self._connect()
        try:
            rows = con.execute("SELECT * FROM audit_logs WHERE action='unassigned:decision' ORDER BY id DESC LIMIT ?",
                               (limit,)).fetchall()
        finally:
            con.close()
        out = []
        for r in rows:
            d = dict(r)
            d["detail"] = json.loads(d.pop("detail_json"))
            out.append(d)
        return out

    # ── 감사 기록 ──────────────────────────────────────────────────────────
    def audit_by(self, actor: str, limit: int = 300) -> list[dict]:
        """한 사람이 남긴 처리 기록, 최근 것부터(내 활동 기록 화면용). 기록은 고치지 않는다."""
        con = self._connect()
        try:
            rows = con.execute("SELECT * FROM audit_logs WHERE actor=? ORDER BY id DESC LIMIT ?",
                               (actor, limit)).fetchall()
        finally:
            con.close()
        out = []
        for r in rows:
            d = dict(r)
            d["detail"] = json.loads(d.pop("detail_json"))
            out.append(d)
        return out

    def audit_all(self, limit: int = 50000) -> list[dict]:
        """그동안의 모든 처리 기록, 최근 것부터(처리 기록 화면용)."""
        con = self._connect()
        try:
            rows = con.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        finally:
            con.close()
        out = []
        for r in rows:
            x = dict(r)
            x["detail"] = json.loads(x.pop("detail_json"))
            out.append(x)
        return out

    def audit_for(self, service_date: str, limit: int = 2000) -> list[dict]:
        """그날 처리 기록, 최근 것부터(처리 기록 화면용). 운영일이 없는 기록(인력 정보 등)은 그날 한 것만."""
        con = self._connect()
        try:
            rows = con.execute("SELECT * FROM audit_logs WHERE service_date=? OR"
                               " ((service_date IS NULL OR service_date='') AND substr(at,1,10)=?)"
                               " ORDER BY id DESC LIMIT ?", (service_date, service_date, limit)).fetchall()
        finally:
            con.close()
        out = []
        for r in rows:
            d = dict(r)
            d["detail"] = json.loads(d.pop("detail_json"))
            out.append(d)
        return out

    def audit(self, limit: int = 200) -> list[dict]:
        con = self._connect()
        try:
            rows = con.execute("SELECT * FROM audit_logs ORDER BY id LIMIT ?", (limit,)).fetchall()
        finally:
            con.close()
        out = []
        for r in rows:
            d = dict(r)
            d["detail"] = json.loads(d.pop("detail_json"))
            out.append(d)
        return out
