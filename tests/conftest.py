"""모든 테스트가 각자 임시 저장소(SQLite)를 쓰게 한다. 실제 data/store/seoron.db 를 건드리지 않는다."""
import pytest


@pytest.fixture(autouse=True)
def _temp_store(tmp_path, monkeypatch):
    path = tmp_path / "store.db"
    monkeypatch.setenv("SEORON_DB_PATH", str(path))
    # 웹 신청서 수신함(intake/web_inbox.py)도 테스트마다 임시 파일. 실제 data/store/web_applications.db 를 건드리지 않는다.
    monkeypatch.setenv("SEORON_INBOX_PATH", str(tmp_path / "web_applications.db"))
    # 화면의 '오늘'을 실험 시작일로 고정한다(배정·승인은 오늘부터 보이므로, 실험 날짜를 쓰는 기존 테스트가 그대로 돈다).
    monkeypatch.setenv("SEORON_TODAY", "2026-11-02")
    # 화면이 저절로 외부 API(기상청 예보 새로 받기)를 부르지 않게 한다. 테스트는 실제 네트워크를 쓰지 않는다.
    monkeypatch.setenv("SEORON_NO_LIVE_API", "1")
    # 시연 첫 화면 준비(app/_demo.py)는 기존 테스트에서 끈다. 시연 테스트(test_demo_mode)만 켠다.
    monkeypatch.setenv("SEORON_DEMO", "0")
    return path
