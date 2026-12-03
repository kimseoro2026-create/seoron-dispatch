"""구글 시트 읽기 — 구글 폼 응답 시트를 서비스 계정으로 읽는다(2026-12-03, 지원자 리스트).

설정(값은 사용자가 직접 넣는다. 저장소에 넣지 않는다):
  Streamlit Secrets
    [google_sheet]
    spreadsheet_id = "시트 주소의 /d/ 와 /edit 사이 글자"
    # sheet = "설문지 응답 시트1"     # 비우면 첫 번째 탭
    [gcp_service_account]
    type = "service_account" ... (구글 클라우드에서 내려받은 JSON 키의 항목 그대로)
  또는 로컬 .env
    GOOGLE_SHEET_ID=...
    GOOGLE_SHEET_TAB=...               # 선택
    GOOGLE_SERVICE_ACCOUNT_FILE=경로   # JSON 키 파일(git 제외 폴더)

시트는 서비스 계정 이메일에 '뷰어'로 공유해야 읽힌다. 읽기 권한(spreadsheets.readonly)만 쓴다.
실패하면 빈 표로 바꾸지 않고 SheetError 로 알린다. 오류 글에 키 값을 넣지 않는다.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import quote

SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"
API = "https://sheets.googleapis.com/v4/spreadsheets"


class SheetError(RuntimeError):
    pass


def settings(secrets=None) -> dict | None:
    """→ {spreadsheet_id, sheet, credentials(dict)} 또는 None(설정 없음). secrets 는 st.secrets 같은 매핑."""
    sid, tab, cred = None, None, None
    try:
        if secrets is not None and "google_sheet" in secrets:
            gs = secrets["google_sheet"]
            sid, tab = gs.get("spreadsheet_id"), gs.get("sheet")
        if secrets is not None and "gcp_service_account" in secrets:
            cred = dict(secrets["gcp_service_account"])
    except Exception:            # secrets 파일이 없을 때 st.secrets 가 예외를 낸다
        pass
    sid = sid or os.environ.get("GOOGLE_SHEET_ID")
    tab = tab or os.environ.get("GOOGLE_SHEET_TAB")
    if cred is None and os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE"):
        f = Path(os.environ["GOOGLE_SERVICE_ACCOUNT_FILE"])
        if f.exists():
            cred = json.loads(f.read_text(encoding="utf-8"))
    if not sid or not cred:
        return None
    return {"spreadsheet_id": str(sid).strip(), "sheet": (str(tab).strip() or None) if tab else None,
            "credentials": cred}


def _session(credentials: dict):
    try:
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2 import service_account
    except ImportError as e:                       # pragma: no cover - requirements 에 있음
        raise SheetError("google-auth 패키지가 없습니다(requirements.txt 설치)") from e
    try:
        cred = service_account.Credentials.from_service_account_info(credentials, scopes=[SCOPE])
    except Exception as e:
        raise SheetError("서비스 계정 키 형식이 맞지 않습니다(JSON 키 항목을 그대로 넣었는지 확인)") from e
    return AuthorizedSession(cred), cred.service_account_email


def _get(session, url: str) -> dict:
    try:
        r = session.get(url, timeout=20)
    except Exception as e:
        raise SheetError(f"구글 시트에 연결하지 못했습니다({type(e).__name__})") from e
    if r.status_code == 403:
        raise SheetError("시트를 읽을 권한이 없습니다. 시트를 서비스 계정 이메일에 '뷰어'로 공유했는지 확인해 주세요.")
    if r.status_code == 404:
        raise SheetError("시트를 찾지 못했습니다. spreadsheet_id(시트 주소의 /d/ 와 /edit 사이)를 확인해 주세요.")
    if r.status_code != 200:
        raise SheetError(f"구글 시트 응답 오류(HTTP {r.status_code})")
    return r.json()


def read_values(cfg: dict, session=None) -> tuple[list[str], list[list[str]], str]:
    """→ (머리글, 응답 행들, 읽은 탭 이름). 탭을 정하지 않았으면 첫 번째 탭."""
    if session is None:
        session, _email = _session(cfg["credentials"])
    sid = quote(cfg["spreadsheet_id"], safe="")
    tab = cfg.get("sheet")
    if not tab:
        meta = _get(session, f"{API}/{sid}?fields=sheets.properties.title")
        sheets = meta.get("sheets") or []
        if not sheets:
            raise SheetError("시트에 탭이 없습니다")
        tab = sheets[0]["properties"]["title"]
    data = _get(session, f"{API}/{sid}/values/{quote(tab, safe='')}?valueRenderOption=FORMATTED_VALUE")
    values = data.get("values") or []
    if not values:
        return [], [], tab
    return [str(h) for h in values[0]], [[str(c) for c in row] for row in values[1:]], tab


def service_email(cfg: dict) -> str | None:
    """화면 안내용: 시트를 공유할 서비스 계정 이메일(키 값이 아니다)."""
    return (cfg.get("credentials") or {}).get("client_email")
