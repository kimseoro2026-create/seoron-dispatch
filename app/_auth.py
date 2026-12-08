"""체험용 아이디 로그인과 화면 범위.

아이디·비밀번호는 저장소에 넣지 않는다. Streamlit Cloud 앱 설정의 Secrets(로컬은 .streamlit/secrets.toml, git 제외)에
아래처럼 사용자가 직접 넣는다.

    [users.복지사A]
    password = "..."
    mode = "field"      # field = 현장 체험 화면만, full = 전체 화면
    name = "김복지"      # (선택) 화면 맨 위와 처리 기록에 남는 이름
    role = "복지사"      # (선택) 직함
    org = "서로ON 센터"  # (선택) 소속
    store = "shared"    # (선택) shared = 모두 같은 저장소(실제 운영처럼 서로의 처리 기록이 보임). 없으면 아이디별 저장소

Secrets 에 users 가 없으면 로그인 없이 지금처럼 전체 화면이 열린다(로컬 개발).
아이디마다 저장소 파일(data/store/users/user-<해시>.db)을 따로 써서, 한 사람의 승인·확인이 다른 사람 화면에 보이지 않는다.
가벼운 출입 관리이며 강한 보안이 아니다. 데이터는 모두 가상이다.
"""
from __future__ import annotations

import hashlib
import hmac
import unicodedata
import io
import json
import zipfile
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
USERS_DIR = ROOT / "data" / "store" / "users"
MODES = ("field", "full")
FIELD_HIDDEN = ("lab.py", "sources.py", "shortage_report.py")   # 현장 체험에서 숨기는 화면


def load_users() -> dict[str, dict]:
    """Secrets 의 users 표. 없거나 읽을 수 없으면 빈 dict(로그인 없음)."""
    try:
        raw = st.secrets.get("users")
    except Exception:            # secrets 파일 자체가 없을 때
        return {}
    if not raw:
        return {}
    out = {}
    for uid, v in dict(raw).items():
        v = dict(v)
        mode = v.get("mode", "field")
        out[str(uid)] = {"password": str(v.get("password", "")), "mode": mode if mode in MODES else "field",
                         "name": str(v.get("name") or uid), "role": str(v.get("role") or ""),
                         "org": str(v.get("org") or ""), "shared": str(v.get("store", "")) == "shared"}
    return out


def check_password(users: dict, uid: str, password: str) -> bool:
    u = users.get(uid)
    if not u or not u["password"]:      # 비밀번호가 비어 있는 아이디는 들어올 수 없다
        return False
    return hmac.compare_digest(u["password"].encode("utf-8"), password.encode("utf-8"))


def user_db_path(uid: str) -> Path:
    """아이디별 저장소 파일. 파일 이름에는 아이디 대신 해시를 쓴다(한글·특수문자 안전)."""
    return USERS_DIR / f"user-{hashlib.sha256(uid.encode('utf-8')).hexdigest()[:12]}.db"


_SESSION_KEYS = ("auth_user", "auth_mode", "auth_shared", "auth_name", "auth_login_at")


def _now_hm() -> str:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("Asia/Seoul")).strftime("%H:%M")


def logout() -> None:
    for k in _SESSION_KEYS:
        st.session_state.pop(k, None)


def account_card(user: dict) -> None:
    """왼쪽 바 맨 위: 누가 들어와 있는지(이름·직함·소속·로그인 시각)와 로그아웃."""
    import html as _h
    if True:                    # 부르는 쪽이 왼쪽 바 맨 위 묶음 안에서 부른다
        with st.container(key="acct_card", horizontal=True, vertical_alignment="center"):
            nm = user.get("name") or user["id"]
            sub_ = f"{user['login_at']} 로그인" if user.get("login_at") else ""   # 소속은 바로 위 기관 이름으로 보인다
            st.markdown(f"<div class='ac-av'>{_h.escape(nm[:1])}</div>", unsafe_allow_html=True)
            with st.container(key="acct_me"):      # 이름을 누르면 내 활동 기록
                if st.button(" ".join(x for x in (nm, user.get("role")) if x), key="acct_name", type="tertiary"):
                    st.switch_page("my_activity.py")
                if sub_:
                    st.markdown(f"<div class='ac-sub'>{_h.escape(sub_)}</div>", unsafe_allow_html=True)
            st.button("로그아웃", key="auth_logout_top", on_click=logout, type="tertiary")


def current_user() -> str | None:
    return st.session_state.get("auth_user")


def field_mode() -> bool:
    """현장 체험 모드면 외부 호출(AI 새로 호출, 대중교통 실제 조회)과 개발용 화면을 숨긴다."""
    return st.session_state.get("auth_mode") == "field"


def _session_db_path():
    uid = current_user()
    if not uid or st.session_state.get("auth_shared"):     # 공유 저장소 계정은 기본 파일을 함께 쓴다
        return None
    return user_db_path(uid)


def current_actor(default: str = "담당자") -> str:
    """처리 기록에 남길 이름: 로그인한 사람의 '이름 직함'. 로그인이 없으면(로컬 개발) default."""
    who = st.session_state.get("auth_name")
    return who or default


def actor_input(label: str = "처리자", *, where=None, **kw) -> str:
    """로그인했으면 칸 없이 로그인한 사람 이름을, 아니면 지금처럼 이름 칸을 보여 주고 적은 값을 돌려준다."""
    if st.session_state.get("auth_name"):
        return st.session_state["auth_name"]
    return (where or st).text_input(label, **kw)


def require_login() -> dict | None:
    """로그인이 설정돼 있으면 로그인 화면을 보여 주고, 통과할 때까지 멈춘다. 통과하면 {id, mode}."""
    from store.db import set_path_hook

    set_path_hook(_session_db_path)
    users = load_users()
    if not users:
        for k in _SESSION_KEYS:
            st.session_state.pop(k, None)
        return None
    uid = current_user()
    if uid in users:
        u = users[uid]
        st.session_state["auth_mode"] = u["mode"]      # Secrets 에서 범위를 바꾸면 바로 반영
        st.session_state["auth_shared"] = u["shared"]
        st.session_state["auth_name"] = " ".join(x for x in (u["name"], u["role"]) if x)
        return {"id": uid, "mode": u["mode"], "name": u["name"], "role": u["role"], "org": u["org"],
                "login_at": st.session_state.get("auth_login_at", "")}
    st.session_state.pop("auth_user", None)

    _, mid, _ = st.columns([1, 1.2, 1])
    with mid:
        st.markdown("<div style='height:8vh'></div>", unsafe_allow_html=True)
        st.title("서로ON 돌봄배정 AI")
        st.caption("가상 데이터 기반 체험판 · 받은 아이디와 비밀번호로 들어오세요.")
        with st.form("login"):
            uid_in = st.text_input("아이디")
            pw_in = st.text_input("비밀번호", type="password")
            ok = st.form_submit_button("들어가기", type="primary", width="stretch")
        if ok:
            uid_in = unicodedata.normalize("NFC", uid_in).strip()   # 한글 아이디: 자모가 나뉘어 들어와도 같은 글자로
            if check_password(users, uid_in, pw_in):
                st.session_state["auth_user"] = uid_in
                st.session_state["auth_mode"] = users[uid_in]["mode"]
                st.session_state["auth_login_at"] = _now_hm()
                st.rerun()
            st.error("아이디 또는 비밀번호가 맞지 않습니다.")
        st.caption("어르신·인력·요청은 모두 가상입니다. 실제 개인정보를 넣지 마세요.")
    st.stop()


def sidebar_account(user: dict) -> None:
    """왼쪽 아래: 누구로 들어왔는지, 나가기, 처음 상태로 되돌리기(자기 데이터만), 관리자 기록 내려받기."""
    if st.session_state.get("auth_shared"):      # 함께 쓰는 저장소: 혼자 지우기·아이디별 내려받기 없음
        return
    with st.sidebar:
        st.divider()
        if True:    # 함께 쓰는 저장소는 한 사람이 지우지 못하게
            with st.expander("처음 상태로 되돌리기"):
                st.caption("이 아이디로 확인한 요청, 승인, 처리 기록을 모두 지우고 처음 상태로 돌아갑니다. 다른 사람 기록은 그대로입니다.")
                sure = st.checkbox("지우는 데 동의합니다", key="auth_reset_ok")
                if st.button("되돌리기", key="auth_reset", disabled=not sure):
                    reset_user_store(user["id"])
                    st.session_state.pop("auth_reset_ok", None)
                    st.success("처음 상태로 되돌렸습니다.")
                    st.rerun()
        if user["mode"] == "full":
            data = export_user_stores(load_users())
            st.download_button("체험 기록 내려받기 (모든 아이디, zip)", data, file_name="seoron-trial-records.zip",
                               mime="application/zip", key="auth_export",
                               help="아이디별 저장소 파일과 아이디 목록입니다. 비밀번호는 넣지 않습니다.")


def reset_user_store(uid: str) -> bool:
    """그 아이디의 저장소 파일만 지운다. 아이디별 폴더 밖의 파일은 지우지 않는다."""
    p = user_db_path(uid).resolve()
    if p.parent != USERS_DIR.resolve() or not p.name.startswith("user-"):
        raise ValueError("아이디별 저장소가 아닌 파일은 지우지 않습니다")
    removed = False
    for f in (p, p.with_name(p.name + "-wal"), p.with_name(p.name + "-shm")):
        if f.exists():
            f.unlink()
            removed = True
    return removed


def export_user_stores(users: dict) -> bytes:
    """모든 아이디의 저장소 파일 + 아이디↔파일 목록(비밀번호 제외)을 zip 으로."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        manifest = []
        for uid, u in sorted(users.items()):
            p = user_db_path(uid)
            manifest.append({"id": uid, "mode": u["mode"], "file": p.name, "exists": p.exists()})
            if p.exists():
                z.write(p, p.name)
        z.writestr("ids.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return buf.getvalue()
