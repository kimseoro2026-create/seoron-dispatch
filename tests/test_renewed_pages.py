"""리뉴얼한 화면(효과 요약, 묶음 화면)이 예외 없이 뜨는지, 메뉴가 네 묶음인지."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _app(name):
    from streamlit.testing.v1 import AppTest
    return AppTest.from_file(str(ROOT / "app" / name), default_timeout=120)


def test_effect_summary_renders_from_experiment_files():
    from simulator.real_summary import latest_real_files
    if not latest_real_files(ROOT / "data" / "experiments"):
        pytest.skip("실제 조건 실험 파일 없음")
    at = _app("effect_summary.py").run()
    assert not at.exception, [e.message for e in at.exception]
    labels = [m.label for m in at.metric]
    assert labels == ["지금 방식", "AI 최적화", "추가 인건비", "규칙 위반"]
    assert at.metric[3].value == "0건"
    # 12/02 전에 만든 실험 파일은 '맨 뒤에만 붙이기' 기준선이라 예전 기준이라고 알린다
    files = latest_real_files(ROOT / "data" / "experiments").values()
    if any(p.name.split("-")[-2] < "20261202" for p in files):
        assert any("예전 기준" in w.value for w in at.warning)
    # 2026-12-08: 시간 범위의 ~ 두 개가 취소선으로 보였다 → 화면 글의 ~ 는 모두 \~ 여야 한다
    import re
    texts = [c.value for c in at.caption] + [m.value for m in at.markdown]
    assert not [t for t in texts if re.search(r"(?<!\\)~", t)]


def test_no_strike_escapes_tilde_once():
    from app._ui import no_strike
    assert no_strike("09~18시 · 12~14시") == "09\\~18시 · 12\\~14시"
    assert no_strike("이미 12\\~14시") == "이미 12\\~14시"
    assert no_strike("물결 없음") == "물결 없음"


@pytest.mark.parametrize("page,second", [("request_intake.py", "상담 메모 붙여넣기")])
def test_combined_pages_switch_views(page, second):
    at = _app(page).run()
    assert not at.exception, [e.message for e in at.exception]
    assert len(at.title) == 1                      # 묶음 제목만(안쪽 화면 제목은 생략)
    at.session_state[{"request_intake.py": "intake_view"}[page]] = second
    at.run()
    assert not at.exception, [e.message for e in at.exception]


def test_people_page_runs_as_one_screen():
    at = _app("people.py").run()
    assert not at.exception, [e.message for e in at.exception]
    assert len(at.title) == 1 and at.title[0].value == "인력·근무"
    assert [t.label for t in at.tabs] == ["기본 정보", "주간 근무", "날짜별 변경", "일정"]


def test_main_menu_has_four_groups():
    src = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    for g in ("오늘 운영", "인력", "효과·리포트", "설정"):
        assert f'"{g}":' in src
    for f in ("status_board.py", "request_intake.py", "day_compare.py", "events.py", "people.py",
              "effect_summary.py", "shortage_report.py", "lab.py", "sources.py"):
        assert (ROOT / "app" / f).exists() and f in src


def test_main_opens_without_login():
    """2026-12-08: 로그인 계정이 없을 때(로컬) user=None 으로 sidebar_account 를 불러 첫 화면이 깨졌다."""
    at = _app("main.py").run()
    assert not at.exception, [e.message for e in at.exception]


def test_no_page_shadows_a_package():
    """app/ 아래 페이지 이름이 최상위 패키지와 같으면 import 가 페이지 파일을 잡는다(intake 충돌 재발 방지)."""
    pkgs = {p.name for p in ROOT.iterdir() if p.is_dir() and (p / "__init__.py").exists()}
    pages = {p.stem for p in (ROOT / "app").glob("*.py")}
    assert not (pkgs & pages), pkgs & pages
