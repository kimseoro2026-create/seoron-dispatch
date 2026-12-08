"""체험용 아이디 로그인: 비밀번호 확인, 아이디별 저장소, 되돌리기, 기록 내려받기, 로그인 화면 흐름."""
import json
import zipfile
from io import BytesIO
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
USERS = {"복지사A": {"password": "pw-a", "mode": "field"}, "대표": {"password": "pw-b", "mode": "full"},
         "빈칸": {"password": "", "mode": "field"}}


def test_check_password():
    from app._auth import check_password
    assert check_password(USERS, "복지사A", "pw-a")
    assert not check_password(USERS, "복지사A", "pw-b")
    assert not check_password(USERS, "없는사람", "pw-a")
    assert not check_password(USERS, "빈칸", "")          # 빈 비밀번호 아이디는 못 들어온다


def test_user_db_paths_are_separate_and_inside_users_dir():
    from app._auth import USERS_DIR, user_db_path
    a, b = user_db_path("복지사A"), user_db_path("복지사B")
    assert a != b and a.parent == USERS_DIR and b.parent == USERS_DIR
    assert a.name.startswith("user-") and "복지사" not in a.name


def test_store_uses_hook_unless_env_set(tmp_path, monkeypatch):
    from store import Store
    from store import db
    monkeypatch.delenv("SEORON_DB_PATH", raising=False)
    target = tmp_path / "u.db"
    db.set_path_hook(lambda: target)
    try:
        assert Store().path == target
        monkeypatch.setenv("SEORON_DB_PATH", str(tmp_path / "env.db"))
        assert Store().path == tmp_path / "env.db"           # 테스트용 환경변수가 먼저
        monkeypatch.delenv("SEORON_DB_PATH")
        db.set_path_hook(lambda: None)
        assert Store().path.name == "seoron.db"              # 로그인 안 했으면 기본 파일
    finally:
        db.set_path_hook(None)


def test_reset_removes_only_that_users_file(tmp_path, monkeypatch):
    import app._auth as auth
    monkeypatch.setattr(auth, "USERS_DIR", tmp_path)
    a, b = auth.user_db_path("복지사A"), auth.user_db_path("대표")
    a.write_text("x"), b.write_text("y")
    assert auth.reset_user_store("복지사A") is True
    assert not a.exists() and b.exists()
    assert auth.reset_user_store("복지사A") is False          # 이미 없으면 아무것도 안 함


def test_export_has_files_and_no_passwords(tmp_path, monkeypatch):
    import app._auth as auth
    monkeypatch.setattr(auth, "USERS_DIR", tmp_path)
    auth.user_db_path("복지사A").write_bytes(b"db")
    z = zipfile.ZipFile(BytesIO(auth.export_user_stores(USERS)))
    ids = json.loads(z.read("ids.json"))
    assert {i["id"] for i in ids} == set(USERS)
    assert auth.user_db_path("복지사A").name in z.namelist()
    assert b"pw-a" not in z.read("ids.json")


@pytest.mark.skipif(not (ROOT / "data" / "processed" / "requests.csv").exists(), reason="생성 데이터 없음")
def test_login_flow_field_user(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    import app._auth as auth
    monkeypatch.delenv("SEORON_DB_PATH", raising=False)
    monkeypatch.setattr(auth, "USERS_DIR", tmp_path)
    at = AppTest.from_file(str(ROOT / "app" / "main.py"), default_timeout=180)
    at.secrets["users"] = USERS
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert [t.value for t in at.title] == ["서로ON 돌봄배정 AI"]      # 로그인 화면만
    at.text_input[0].input("복지사A")
    at.text_input[1].input("틀림")
    at.button[0].click().run()
    assert any("맞지 않습니다" in e.value for e in at.error)
    at.text_input[1].input("pw-a")
    at.button[0].click().run()
    assert not at.exception, [e.message for e in at.exception]
    assert at.session_state["auth_user"] == "복지사A" and at.session_state["auth_mode"] == "field"
    assert any(b.key == "acct_name" and b.label == "복지사A" for b in at.sidebar.button)   # 왼쪽 위 로그인 카드
    assert at.session_state["auth_name"] == "복지사A"         # 이름·직함을 안 넣으면 아이디로 기록
    assert any(t.value == "오늘의 돌봄 현황" for t in at.title)
    assert auth.user_db_path("복지사A").exists()                    # 이 아이디 파일에 기록
