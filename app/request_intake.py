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

combined("돌봄 요청", "",
         {"요청 목록": "request_list.py", "상담 메모 붙여넣기": "request_cards.py", "요청 접수": "request_form.py"},
         key="intake_view")
