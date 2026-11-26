"""화면 공통 모양: 카드 스타일과 큰 숫자 카드.

숫자는 부르는 쪽이 계산해서 넘긴다. 여기서는 모양만 만든다.
"""
from __future__ import annotations

import html

import streamlit as st

# (꼬리표 배경, 꼬리표 글자, 숫자 색) — 밝은 모드 / 어두운 모드
TONES = {
    "teal": (("#e1f5ee", "#085041", "#0f6e56"), ("#0b3d31", "#9fe1cb", "#5dcaa5")),
    "blue": (("#e6f1fb", "#0c447c", "#185fa5"), ("#0c2c4f", "#b5d4f4", "#85b7eb")),
    "red": (("#fcebeb", "#791f1f", "#a32d2d"), ("#4a1717", "#f7c1c1", "#f09595")),
    "gray": (("#eef0f3", "#3d4350", "#1f2937"), ("#2a303b", "#d3d8e0", "#e6e9ef")),
}


def is_dark() -> bool:
    try:
        return (st.context.theme.type or "light") == "dark"
    except Exception:
        return False


def inject_css() -> None:
    """모든 화면의 숫자 카드(st.metric)와 테두리 상자를 흰 카드로. main.py 에서 한 번 부른다."""
    dark = is_dark()
    card, line = ("#1a2029", "#2c3441") if dark else ("#ffffff", "#dde2ea")
    st.markdown(f"""<style>
[data-testid="stMetric"] {{background:{card};border:1px solid {line};border-radius:10px;padding:10px 14px;}}
[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"]) {{background:{card};}}
.so-kpis {{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px;margin:4px 0 12px;}}
.so-kpi {{position:relative;background:{card};border:1px solid {line};border-radius:10px;padding:26px 16px 14px;
  display:flex;align-items:center;justify-content:space-between;gap:12px;}}
.so-tag {{position:absolute;top:0;left:16px;font-size:0.72rem;padding:2px 9px;border-radius:0 0 6px 6px;}}
.so-ic {{width:46px;height:46px;flex:none;border-radius:50%;display:flex;align-items:center;justify-content:center;
  background:{'#252d3a' if dark else '#eef1f6'};color:{'#9aa4b5' if dark else '#7b8597'};
  font-family:'Material Symbols Rounded';font-size:26px;line-height:1;}}
.so-val {{font-size:2rem;font-weight:600;line-height:1.1;text-align:right;}}
.so-val small {{font-size:1rem;font-weight:500;margin-left:2px;}}
.so-lb {{font-size:0.82rem;opacity:0.75;text-align:right;}}
.so-sub {{font-size:0.75rem;opacity:0.6;text-align:right;}}
</style>""", unsafe_allow_html=True)


def kpi_cards(cards: list[dict]) -> None:
    """cards: {tag, tone, icon(Material Symbols 이름), value, unit, label, sub?} 목록."""
    mode = 1 if is_dark() else 0
    parts = []
    for c in cards:
        tag_bg, tag_fg, num = TONES[c.get("tone", "gray")][mode]
        sub = f"<div class='so-sub'>{html.escape(c['sub'])}</div>" if c.get("sub") else ""
        parts.append(
            f"<div class='so-kpi'><span class='so-tag' style='background:{tag_bg};color:{tag_fg}'>{html.escape(c['tag'])}</span>"
            f"<div class='so-ic' aria-hidden='true'>{html.escape(c['icon'])}</div>"
            f"<div><div class='so-val' style='color:{num}'>{html.escape(str(c['value']))}<small>{html.escape(c.get('unit', ''))}</small></div>"
            f"<div class='so-lb'>{html.escape(c['label'])}</div>{sub}</div></div>")
    st.markdown(f"<div class='so-kpis'>{''.join(parts)}</div>", unsafe_allow_html=True)
