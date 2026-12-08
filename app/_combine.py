"""두 화면을 한 메뉴 아래 묶는다. 위쪽 전환 버튼으로 고른 화면 하나만 실행한다.

각 화면은 st.stop() 을 쓰므로 탭에 함께 넣으면 한쪽이 멈출 때 다른 쪽도 멈춘다. 그래서 하나만 실행한다.
실행되는 화면에는 EMBEDDED=True 를 넘겨 자기 제목을 그리지 않게 한다(묶음 제목만 보인다).
"""
from __future__ import annotations

import runpy
from pathlib import Path

import streamlit as st

APP_DIR = Path(__file__).resolve().parent


def folder_tab_css(key: str) -> str:
    """key 단추 묶음(segmented_control)을 폴더 탭 모양으로: 고른 탭이 아래 흰 상자({key}_body)와 이어져
    그 아래 내용을 감싼다(2026-12-08 사용자 요청). 돌봄 요청·매칭 화면이 함께 쓴다."""
    return f"""<style>
div.st-key-{key} {{margin-bottom:-1rem;position:relative;z-index:2;}}
div.st-key-{key} [role='radiogroup'] {{gap:4px !important;flex-wrap:nowrap;}}
div.st-key-{key} button[role='radio'] {{border:1px solid #d8dbe2 !important;border-bottom:none !important;
  border-radius:10px 10px 0 0 !important;background:#eceff3 !important;padding:10px 26px !important;
  height:auto !important;min-height:0 !important;margin:0 !important;box-shadow:none !important;}}
div.st-key-{key} button[role='radio'] p {{font-size:1.02rem !important;color:#5b6475 !important;font-weight:500;}}
div.st-key-{key} button[role='radio']:hover {{background:#f6f7f9 !important;}}
div.st-key-{key} button[aria-checked='true'] {{background:#fff !important;border-top:3px solid #2f5d8a !important;
  padding-bottom:11px !important;transform:translateY(1px);}}
div.st-key-{key} button[aria-checked='true'] p {{color:#1f2a44 !important;font-weight:700;}}
div.st-key-{key}_body {{border:1px solid #d8dbe2 !important;border-radius:0 12px 12px 12px !important;
  background:#fff;padding:20px 22px !important;}}
</style>"""


def combined(title: str, caption: str, views: dict[str, str], key: str) -> None:
    """views: {버튼 이름: app/ 아래 파일 이름}."""
    st.title(title)
    if caption:
        st.caption(caption)
    names = list(views)
    st.markdown(folder_tab_css(key), unsafe_allow_html=True)
    pick = st.segmented_control("보기", names, default=names[0], key=key, label_visibility="collapsed")
    pick = pick or names[0]          # 같은 버튼을 다시 눌러 선택이 풀려도 첫 화면을 보여준다
    with st.container(border=True, key=f"{key}_body"):
        runpy.run_path(str(APP_DIR / views[pick]), init_globals={"EMBEDDED": True}, run_name="__main__")
