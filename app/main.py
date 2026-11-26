"""서로ON 돌봄배정 AI — 화면 진입점.

Streamlit Cloud 의 Main file 은 이 파일(app/main.py)이다. 메뉴는 네 묶음이다.
  오늘 운영   오늘의 현황(status_board) · 요청 접수(request_intake: request_cards + import_data)
              · 배정·승인(day_compare) · 취소·지연 대응(events)
  인력        인력·근무(people: workers + worker_schedule)
  효과·리포트 효과 요약(effect_summary) · 부족 자원·비용(shortage_report) · 실험실(lab)
  설정        데이터 연결·출처(sources)
'가상 데이터 기반 실험' 배너는 여기서 한 번만 그린다.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st

st.set_page_config(page_title="서로ON 돌봄배정 AI", layout="wide")

# 배포 서버가 push 전의 planner·intake 모듈을 붙잡고 있으면 다시 읽는다(app/_fresh.py 참고)
from app._fresh import reload_stale  # noqa: E402

reload_stale(ROOT)

APP_DIR = Path(__file__).resolve().parent


def _page(name: str, title: str, icon: str, **kw):
    return st.Page(str(APP_DIR / name), title=title, icon=icon, **kw)


nav = st.navigation({
    "오늘 운영": [
        _page("status_board.py", "오늘의 현황", ":material/home:", default=True),
        _page("request_intake.py", "요청 접수", ":material/inbox:"),
        _page("day_compare.py", "배정·승인", ":material/event_available:"),
        _page("events.py", "취소·지연 대응", ":material/sync_problem:"),
    ],
    "인력": [_page("people.py", "인력·근무", ":material/group:")],
    "효과·리포트": [
        _page("effect_summary.py", "효과 요약", ":material/insights:"),
        _page("shortage_report.py", "부족 자원·비용", ":material/payments:"),
        _page("lab.py", "실험실", ":material/science:"),
    ],
    "설정": [_page("sources.py", "데이터 연결·출처", ":material/cable:")],
})

from app._ui import inject_css  # noqa: E402

inject_css()
st.markdown(
    "<div style='display:flex;justify-content:flex-end;margin-bottom:4px'>"
    "<span style='font-size:0.78rem;background:#faeeda;color:#633806;padding:3px 12px;border-radius:6px'>"
    "<b>가상 데이터 기반 실험</b> · 어르신·인력·요청은 모두 가상입니다. 실제 개인정보를 넣지 마세요.</span></div>",
    unsafe_allow_html=True,
)
nav.run()
