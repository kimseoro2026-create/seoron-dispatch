"""두 화면을 한 메뉴 아래 묶는다. 위쪽 전환 버튼으로 고른 화면 하나만 실행한다.

각 화면은 st.stop() 을 쓰므로 탭에 함께 넣으면 한쪽이 멈출 때 다른 쪽도 멈춘다. 그래서 하나만 실행한다.
실행되는 화면에는 EMBEDDED=True 를 넘겨 자기 제목을 그리지 않게 한다(묶음 제목만 보인다).
"""
from __future__ import annotations

import runpy
from pathlib import Path

import streamlit as st

APP_DIR = Path(__file__).resolve().parent


def combined(title: str, caption: str, views: dict[str, str], key: str) -> None:
    """views: {버튼 이름: app/ 아래 파일 이름}."""
    st.title(title)
    if caption:
        st.caption(caption)
    names = list(views)
    pick = st.segmented_control("보기", names, default=names[0], key=key, label_visibility="collapsed")
    pick = pick or names[0]          # 같은 버튼을 다시 눌러 선택이 풀려도 첫 화면을 보여준다
    runpy.run_path(str(APP_DIR / views[pick]), init_globals={"EMBEDDED": True}, run_name="__main__")
