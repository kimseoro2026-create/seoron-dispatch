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
    # 2026-12-07: 브라우저 자동 번역이 한국어 화면을 다시 번역해 뜻이 망가졌다(심사 화면 캡처). 번역하지 않게 표시.
    st.html("<script>(function(){var d=document.documentElement;d.setAttribute('translate','no');"
            "d.classList.add('notranslate');if(!document.querySelector('meta[name=google]')){"
            "var m=document.createElement('meta');m.name='google';m.content='notranslate';"
            "document.head.appendChild(m);}})();</script>", unsafe_allow_javascript=True)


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


# ── 왼쪽 색 띠 카드(오늘의 현황) ─────────────────────────────────────────────
BAR = {"blue": "#2a78d6", "green": "#1d9e75", "amber": "#d98a1c", "red": "#d64545", "gray": "#8a93a3"}


def page_css() -> None:
    """색 띠 숫자 카드·알림 카드·기준 정보 줄·상태 배지 모양."""
    st.markdown("""<style>
.so-eyebrow {font-size:0.78rem;font-weight:600;color:#2a78d6;letter-spacing:0.02em;margin-bottom:-6px;}
.so-strip {display:flex;flex-wrap:wrap;gap:0;background:#fff;border:1px solid #dde2ea;border-radius:10px;
  padding:12px 6px;margin:6px 0 14px;}
.so-strip > div {padding:0 14px;border-right:1px solid #e6e9ef;}
.so-strip > div:last-child {border-right:none;}
.so-strip .k {font-size:0.72rem;color:#6b7383;}
.so-strip .v {font-size:0.92rem;font-weight:600;color:#1f2937;}
.so-stats {display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin:0 0 14px;}
.so-stat {background:#fff;border:1px solid #dde2ea;border-left-width:4px;border-radius:10px;padding:14px 18px;}
.so-stat .k {font-size:0.8rem;color:#5b6475;}
.so-stat .v {font-size:2.1rem;font-weight:700;line-height:1.2;color:#1f2937;}
.so-stat .v small {font-size:0.95rem;font-weight:500;margin-left:3px;color:#5b6475;}
.so-stat .s {font-size:0.78rem;color:#6b7383;}
.so-al-eb {font-size:0.75rem;font-weight:700;}
.so-al-t {font-size:1.02rem;font-weight:700;color:#1f2937;margin:2px 0;}
.so-al-d {font-size:0.82rem;color:#6b7383;}
</style>""", unsafe_allow_html=True)
    rules = "".join(f"[class*='st-key-alert_{t}_'] {{border-left:4px solid {c} !important;background:#fff;}}\n"
                    f"[class*='st-key-alert_{t}_'] .so-al-eb {{color:{c};}}\n" for t, c in BAR.items())
    st.markdown(f"<style>{rules}</style>", unsafe_allow_html=True)


def no_strike(text: str) -> str:
    """마크다운이 ~ 두 개 사이를 취소선으로 읽지 않게 ~ 를 \\~ 로 바꾼다(이미 바꾼 것은 그대로)."""
    out, prev = [], ""
    for ch in text:
        out.append("\\~" if ch == "~" and prev != "\\" else ch)
        prev = ch
    return "".join(out)


def info_strip(items: list[tuple[str, str]]) -> None:
    """[(이름, 값)] → 한 줄 기준 정보."""
    cells = "".join(f"<div><div class='k'>{html.escape(k)}</div><div class='v'>{html.escape(v)}</div></div>"
                    for k, v in items)
    st.markdown(f"<div class='so-strip'>{cells}</div>", unsafe_allow_html=True)


def stat_cards(cards: list[dict]) -> None:
    """cards: {label, value, unit, sub, tone(BAR 키)} — 숫자는 부르는 쪽이 계산해 넘긴다."""
    parts = []
    for c in cards:
        sub = f"<div class='s'>{html.escape(c['sub'])}</div>" if c.get("sub") else ""
        parts.append(f"<div class='so-stat' style='border-left-color:{BAR[c.get('tone', 'gray')]}'>"
                     f"<div class='k'>{html.escape(c['label'])}</div>"
                     f"<div class='v'>{html.escape(str(c['value']))}<small>{html.escape(c.get('unit', ''))}</small></div>"
                     f"{sub}</div>")
    st.markdown(f"<div class='so-stats'>{''.join(parts)}</div>", unsafe_allow_html=True)


def alert_card(key: str, tone: str, eyebrow: str, title: str, desc: str, button: str | None = None,
               on_click=None, args: tuple = (), primary: bool = False) -> None:
    """할 일 한 가지를 한 문장 + 단추 하나로. key 는 화면 안에서 겹치지 않게."""
    with st.container(border=True, key=f"alert_{tone}_{key}"):
        left, right = st.columns([3, 1.3], vertical_alignment="center")
        left.markdown(f"<div class='so-al-eb'>{html.escape(eyebrow)}</div><div class='so-al-t'>{html.escape(title)}</div>"
                      f"<div class='so-al-d'>{html.escape(desc)}</div>", unsafe_allow_html=True)
        if button:
            right.button(button, key=f"btn_{key}", on_click=on_click, args=args, width="stretch",
                         type="primary" if primary else "secondary")


# 규칙 위반 표 — 검증기 코드를 담당자가 읽을 수 있는 말로 바꿔 보여준다(코드는 맨 끝 칸에 남긴다).
VIOLATION_KO = {
    "ONE_WORKER_PER_REQUEST": "한 요청에 인력 여러 명", "UNKNOWN_REQUEST": "없는 요청", "UNKNOWN_WORKER": "없는 인력",
    "NO_SKILL_MATCH": "자격 안 맞음", "TIME_WINDOW_CONFLICT": "희망 시간 밖", "APPOINTMENT_ARRIVAL": "병원 예약에 늦음",
    "ROUTE_UNKNOWN": "이동 경로 모름", "SHIFT_VIOLATION": "근무시간 밖", "BREAK_VIOLATION": "휴게 못 지킴",
    "OVERLAP": "인력 일정 겹침", "OVERTIME": "초과근무", "MISSING_REQUIRED": "필수 정보 빠짐",
    "DATA_INCONSISTENT": "자료 서로 안 맞음", "BENEFICIARY_OVERLAP": "같은 어르신 일정 겹침",
    "QUOTA_EXCEEDED": "어르신 월 지원 시간 넘음", "BREAK_RULE": "휴게 규정(4시간 이상 30분) 안 지킴",
}


def violation_frame(rows: list[dict]):
    import pandas as pd
    return pd.DataFrame([{"무엇이 문제인가": VIOLATION_KO.get(v["code"], v["code"]), "요청": v.get("request_id") or "—",
                          "인력": v.get("worker_id") or "—", "자세히": v.get("detail") or "", "검사 코드": v["code"]}
                         for v in rows])
