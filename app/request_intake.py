"""돌봄 요청 — 요청 목록(먼저) · 상담 메모 · 요청 접수(양식, 맨 뒤)를 한 메뉴로 묶는다(2026-12-08 이름·순서 바꿈, CSV 자료 불러오기 탭은 뺌)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from app._combine import combined  # noqa: E402

# 요청 접수에서 '이대로 접수하기'를 누르면 요청 목록으로 바로 넘어간다(전환 버튼을 그리기 전에 한 번만 바꾼다).
_to = st.session_state.pop("intake_goto", None)
if _to:
    st.session_state["intake_view"] = _to

# 탭 줄(요청 목록 · 상담 메모 붙여넣기 · 요청 접수)도 제목 줄 바로 아래에 고정한다(2026-12-08 사용자 요청).
# 탭 안 화면이 중간에 멈춰도(st.stop) 적용되게 탭을 그리기 전에 넣는다.
# 제목 줄은 main.py 에서 위 60px 아래에 고정되고 높이가 약 57px 이라 그 아래(117px)에 붙인다.
st.markdown("<style>[data-testid='stMainBlockContainer'] > [data-testid='stVerticalBlock'] > div.st-key-intake_view"
            " {position:sticky;top:117px;z-index:899;padding-top:16px;margin-top:-16px;background:#f3f5f9;box-shadow:0 0 0 100vmax #f3f5f9;"
            "clip-path:inset(-20px -100vmax 0 -100vmax);}</style>", unsafe_allow_html=True)

combined("돌봄 요청·접수", "",
         {"요청 목록": "request_list.py", "상담 메모 붙여넣기": "request_cards.py", "요청 접수": "request_form.py"},
         key="intake_view")
