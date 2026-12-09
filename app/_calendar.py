"""달 달력(색: 따뜻한 미색 · 2026-12-09 사용자 선택): 날짜 칸마다 그날의 건수 표시(작은 칩)를 보이고, 칸을 누르면 그날로 바꾼다(2026-12-09 사용자 요청).

취소·지연 목록과 돌봄 진행 화면이 같이 쓴다. 숫자는 각 화면이 저장소 기록으로 세어 넘긴다(여기서 만들지 않는다).
칸 전체를 누를 수 있게, 칸 위에 투명한 단추를 겹친다.
"""
from __future__ import annotations

import calendar as _cal
import datetime as dt
import html
from typing import Callable

import streamlit as st

CHIP = {"pd": "border:1px solid #9aa6b8;color:#4a5870;background:#fff",
        "cx": "background:#f5ecea;color:#8f5f55",
        "dl": "background:#f4efe0;color:#7a6a3a",
        "ok": "background:#e8f1ee;color:#46705f",
        "mut": "color:#a9b1bd"}


def _css(key: str) -> str:
    d = f"[class*='st-key-{key}_d_']"
    return f"""<style>
div.st-key-{key} {{background:#f8f9fb;border:1px solid #e6e9ef;border-radius:10px;padding:10px 14px 12px;gap:6px;}}
div.st-key-{key}_head button {{min-height:30px;padding:0 10px;background:#fff;border-color:#dde2ea;}}
div.st-key-{key}_head button p {{font-size:0.82rem;color:#5b6475;}}
div.st-key-{key} [data-testid='stHorizontalBlock'] {{gap:6px;}}
div.st-key-{key} [data-testid='stColumn'] {{min-width:0;}}
div.st-key-{key} [data-testid='stMarkdownContainer'] {{margin-bottom:0;}}
{d} {{position:relative;gap:0;}}
{d} [data-testid='stElementContainer']:has(button) {{position:absolute;inset:0;z-index:2;}}
{d} [data-testid='stElementContainer']:has(button) * {{width:100%;height:100%;}}
{d} button {{opacity:0;min-height:0;cursor:pointer;}}
{d}:hover .mc-d {{border-color:#b8c2d1;}}
.mc-wk {{display:grid;grid-template-columns:repeat(7,1fr);gap:6px;text-align:center;font-size:0.78rem;color:#8a93a3;}}
.mc-d {{border:1px solid #fff;border-radius:7px;min-height:62px;padding:4px 6px;font-size:0.75rem;line-height:1.25;
        background:#fff;box-shadow:0 1px 2px rgba(0,0,0,0.04);box-sizing:border-box;}}
.mc-d .n {{color:#5b6475;font-size:0.78rem;}}
.mc-d.off {{background:#eef1f5;border-color:#eef1f5;box-shadow:none;}} .mc-d.off .n {{color:#c3c9d3;}}
.mc-d.today .n {{font-weight:800;color:#1f2a44;}}
.mc-d.sel {{border:1.5px solid #5b6b85;background:#fff;}}
.mc-d .c {{display:inline-block;border-radius:4px;padding:0 4px;margin:2px 2px 0 0;font-size:0.72rem;font-weight:700;
          white-space:nowrap;}}
.mc-lg {{display:flex;gap:8px;align-items:center;font-size:0.75rem;color:#5b6475;margin-top:2px;flex-wrap:wrap;}}
.mc-lg .c {{display:inline-block;border-radius:4px;padding:0 5px;font-weight:700;}}
</style>"""


def chip(text: str, kind: str) -> str:
    return f"<span class='c' style='{CHIP[kind]}'>{html.escape(text)}</span>"


def month_calendar(key: str, selected: str, dates: list[str], today: str,
                   marks: Callable[[str], list[tuple[str, str]]], on_pick: Callable[[str], None],
                   legend: list[tuple[str, str]] | None = None) -> None:
    """selected·dates·today 는 'YYYY-MM-DD'. marks(날짜) → [(글, 'pd'|'cx'|'dl'|'ok'|'mut')]. 운영일(dates)만 누를 수 있다."""
    ss = st.session_state
    sel = dt.date.fromisoformat(selected)
    if ss.get(f"{key}_sel") != selected:                     # 위 날짜 줄에서 날짜를 바꾸면 달력도 그달로
        ss[f"{key}_sel"] = selected
        ss[f"{key}_ym"] = (sel.year, sel.month)
    y, m = ss.get(f"{key}_ym", (sel.year, sel.month))
    first, last = dt.date.fromisoformat(dates[0]), dt.date.fromisoformat(dates[-1])
    days = set(dates)

    def _move(step: int) -> None:
        yy, mm = ss.get(f"{key}_ym", (y, m))
        mm += step
        ss[f"{key}_ym"] = (yy + (mm - 1) // 12, (mm - 1) % 12 + 1)

    st.markdown(_css(key), unsafe_allow_html=True)
    with st.container(key=key):
        with st.container(key=f"{key}_head", horizontal=True, vertical_alignment="center"):
            st.markdown(f"<b style='font-size:0.95rem;color:#1f2a44'>{y}년 {m}월</b>", unsafe_allow_html=True)
            st.space("stretch")
            st.button("‹ 이전 달", key=f"{key}_pm", on_click=_move, args=(-1,),
                      disabled=(y, m) <= (first.year, first.month))
            st.button("다음 달 ›", key=f"{key}_nm", on_click=_move, args=(1,),
                      disabled=(y, m) >= (last.year, last.month))
        st.markdown("<div class='mc-wk'>" + "".join(f"<div>{w}</div>" for w in "일월화수목금토") + "</div>",
                    unsafe_allow_html=True)
        for week in _cal.Calendar(firstweekday=6).monthdatescalendar(y, m):
            cols = st.columns(7)
            for col, d in zip(cols, week):
                iso = d.isoformat()
                inside = d.month == m
                cls = "mc-d" + ("" if inside and iso in days else " off") + (" today" if iso == today else "") \
                    + (" sel" if iso == selected and inside else "")
                body = "".join(chip(t, k) for t, k in marks(iso)) if inside and iso in days else ""
                cell = (f"<div class='{cls}'><span class='n'>{d.day}{' 오늘' if iso == today else ''}</span>"
                        f"<div>{body}</div></div>")
                with col:
                    with st.container(key=f"{key}_d_{iso}" if inside else None):
                        st.markdown(cell, unsafe_allow_html=True)
                        if inside and iso in days:
                            st.button(f"{d.month}월 {d.day}일 보기", key=f"{key}_b_{iso}", on_click=on_pick, args=(iso,),
                                      width="stretch")
        if legend:
            st.markdown("<div class='mc-lg'>" + "".join(chip(t, k) for t, k in legend) + "</div>",
                        unsafe_allow_html=True)
