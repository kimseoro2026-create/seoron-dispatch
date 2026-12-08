"""시연 준비(2026-12-08): 12/9 규모로 맞춘 요청 파일·접수 경로·첫 화면 준비·시연 초기화."""
from __future__ import annotations

import collections
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "processed"


def test_requests_fit_demo_scale_and_have_channels():
    df = pd.read_csv(DATA / "requests.csv")
    assert set(df["channel"]) <= {"partner", "phone", "visit"}
    for day in ("2026-12-09", "2026-12-10", "2026-12-11"):
        assert 12 <= (df["service_date"] == day).sum() <= 25
    assert (df["requested_at"].str[:10] <= "2026-12-09").all()       # 시연일 뒤에 받은 요청 없음


def test_received_on_uses_channel_and_hides_future(monkeypatch, tmp_path):
    monkeypatch.setenv("SEORON_DEMO", "1")
    monkeypatch.setenv("SEORON_TODAY", "2026-12-09")
    from app import _received
    from store import Store
    _received._csv_requests.clear()
    s = Store(tmp_path / "s.db")
    rows = _received.received_on(s, DATA, "2026-12-08")          # 어제: 시각 거르지 않음
    assert rows and all(r["channel"] in (_received.CH_AUTO, _received.CH_MANUAL) for r in rows)
    monkeypatch.setattr(_received, "_not_yet", lambda at, day: at[11:16] > "09:00")
    today = _received.received_on(s, DATA, "2026-12-09")
    assert today and all(r["requested_at"][11:16] <= "09:00" for r in today)
    assert any(r["channel"] == _received.CH_AUTO for r in today)


def test_clock_reads_google_form_timestamp():
    from app._received import _clock
    assert _clock("2026. 12. 9 오전 8:17:40") == "08:17"
    assert _clock("2026. 12. 8 오후 7:42:15") == "19:42"
    assert _clock("2026-12-01T14:40:51") == "14:40"


def test_demo_ensure_fills_morning_screen(monkeypatch, tmp_path):
    monkeypatch.setenv("SEORON_DEMO", "1")
    from app import _demo
    from store import Store
    from store.status import day_status
    s = Store(tmp_path / "s.db")
    _demo.ensure(s)
    c = collections.Counter(r["status"] for r in day_status(s, DATA, _demo.DEMO_DAY)["rows"])
    assert c["확정"] >= 10 and c["제안"] >= 1 and c["미배정"] <= 3
    assert len(s.applicants("대기")) == 3
    n = len(s.confirmed(_demo.DEMO_DAY))
    _demo.ensure(s)                                    # 두 번 불러도 그대로
    assert len(s.confirmed(_demo.DEMO_DAY)) == n


def test_demo_reset_restores_morning_screen(monkeypatch, tmp_path):
    monkeypatch.setenv("SEORON_DEMO", "1")
    from app import _demo
    from store import Store
    s = Store(tmp_path / "s.db")
    _demo.ensure(s)
    n = len(s.confirmed(_demo.DEMO_DAY))
    s.release(_demo.DEMO_DAY, s.confirmed(_demo.DEMO_DAY)[0]["request_id"], actor="복지관", reason="시연")
    assert len(s.confirmed(_demo.DEMO_DAY)) == n - 1
    _demo.reset(s)
    s2 = Store(tmp_path / "s.db")
    assert len(s2.confirmed(_demo.DEMO_DAY)) == n
    assert len(s2.applicants("대기")) == 3


def test_demo_reset_does_nothing_when_off(monkeypatch, tmp_path):
    monkeypatch.setenv("SEORON_DEMO", "0")
    from app import _demo
    from store import Store
    s = Store(tmp_path / "s.db")
    _demo.reset(s)
    assert (tmp_path / "s.db").exists()
