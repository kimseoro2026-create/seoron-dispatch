"""돌봄 요청 › 요청 목록 (2026-12-08 사용자 요청)

- 위: 오늘 들어온 요청 · 자동 접수 · 수동 접수 · 자료 확인 필요 건수(모두 계산값). 칸을 누르면 아래 표가 그 조건으로 바뀐다.
- 왼쪽: 요청 목록. 보기(오늘 들어온 요청 / 내일 · 일주일 내 · 한 달 내 돌봄 / 자료 확인 필요) · 경로 · 정렬.
  매칭 전에 요청이 잘 들어갔는지 보는 곳이라 확정 · 매칭 불가 · 취소는 표에서 숨긴다(2026-12-09 사용자 요청).
- 오른쪽: 연계 복지관 실시간 요청. 한 건을 골라 자세히 본다.
지금 상태는 돌봄하는 날 현황(store.status.day_status)에서 그대로 가져온다(지어내지 않음).
연계 복지관과 실제 연결은 아직 없다. 자동 접수는 저장소 source 가 partner 인 요청이다.
"""
from __future__ import annotations

import datetime as dt
import html
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

from app._names import elder_label, elder_names
from app._request_card import CSS as CARD_CSS, card_html, request_fields
from app._received import CH_AUTO, PARTNERS, SERVICE_KO, _csv_requests, partner_counts, received_on, when_text
from app._today import today_str
from store import Store
from store.status import (STATUS_CANCELLED, STATUS_CONFIRMED, STATUS_NEEDS_REVIEW, STATUS_NOT_RUN,
                          STATUS_PROPOSED, STATUS_UNASSIGNED, day_status)

DATA = ROOT / "data" / "processed"
SHOW = {STATUS_CONFIRMED: "확정", STATUS_PROPOSED: "승인 기다림", STATUS_UNASSIGNED: "매칭 불가",
        STATUS_NEEDS_REVIEW: "자료 확인 필요", STATUS_NOT_RUN: "매칭 기다림", STATUS_CANCELLED: "취소"}
REVIEW = ("draft", "needs_review")
# 상태 배지 색(오늘의 현황과 같은 뜻 같은 색). 자세히 칸에서만 쓴다. 목록은 '자료 확인 필요'만 빨간 글자.
BADGE = {"확정": ("#e1f5ee", "#085041"), "승인 기다림": ("#e6f1fb", "#0c447c"), "매칭 불가": ("#fcebeb", "#791f1f"),
         "자료 확인 필요": ("#fcebeb", "#791f1f"), "매칭 기다림": ("#faeeda", "#633806"), "취소": ("#f1efe8", "#444441")}
VIEWS = ["오늘 들어온 요청", "내일 돌봄", "일주일 내 돌봄", "한 달 내 돌봄", "자료 확인 필요"]
# 돌봄하는 날 보기: 오늘에서 며칠 뒤부터 며칠 뒤까지
DAY_VIEWS = {"내일 돌봄": (1, 1), "일주일 내 돌봄": (0, 7), "한 달 내 돌봄": (0, 30)}
ROUTES = ["모든 경로", "자동", "수동"]
HIDE = ("확정", "매칭 불가", "취소")          # 요청 목록에서는 숨기는 상태(매칭 화면에서 본다)
SORTS = ["최근 들어온 순", "돌봄하는 날 순", "우선순위 높음 먼저"]
WEEK = "월화수목금토일"

store = Store()
_enames = elder_names(store)
today = today_str()
ss = st.session_state

# 다른 화면(오늘의 현황)에서 넘어오면 보기를 미리 고른다(한 번만).
_goto = ss.pop("req_list_goto", None)
if _goto:
    ss["rl_view"] = _goto.get("view") if _goto.get("view") in VIEWS else VIEWS[0]
    ss["rl_route"] = _goto.get("route", ROUTES[0])
    if _goto.get("focus"):           # 요청 접수에서 막 넣은 요청: 표에서 골라 두고 알림을 한 번 보여 준다
        ss["rl_focus"] = _goto["focus"]
        ss["rl_fresh"] = _goto["focus"]          # 목록에서 색으로 표시할 '방금 접수한' 요청
        ss["rl_notice"] = _goto.get("notice", "")
        ss["rl_sort"] = SORTS[0]                 # 최근 접수 순으로 두어 맨 위에 보이게 한다
        ss.pop(f"rl_table_{ss['rl_view']}", None)
if ss.get("rl_view") not in VIEWS:
    ss["rl_view"] = VIEWS[0]
ss.setdefault("rl_route", ROUTES[0])
ss.setdefault("rl_sort", SORTS[0])


def route_of(r: dict) -> str:
    """접수 경로(요청 번호·저장소 출처로만 가린다)."""
    rid = r["request_id"]
    if r["channel"] == CH_AUTO:
        return "자동"
    if rid.startswith(("양식-", "카드-양식-")):      # 요청 접수 양식(요청 번호 '카드-양식-…')
        return "직접 입력"
    if rid.startswith("카드-"):
        return "메모"
    if rid.startswith("가져옴-"):
        return "CSV"
    return "기본 자료"


def _short(day: str) -> str:
    d = dt.date.fromisoformat(day)
    return f"{d.month}/{d.day}({WEEK[d.weekday()]})"


def _hhmm(m) -> str:
    try:
        m = int(m)
    except (TypeError, ValueError):
        return ""
    return f"{m // 60:02d}:{m % 60:02d}"


# ── 자료 모으기 ─────────────────────────────────────────────────────────────
recv_today = received_on(store, DATA, today)


def _upcoming() -> list[dict]:
    """돌봄하는 날이 오늘이거나 그 뒤인 요청 모두(받은 날마다 received_on 으로 모아 경로 표시를 맞춘다)."""
    f = DATA / "requests.csv"
    days = {r["requested_at"][:10] for r in (_csv_requests(str(f), f.stat().st_mtime) if f.exists() else [])
            if r["service_date"] >= today}
    days |= {str((q["payload"] or {}).get("requested_at") or "")[:10] for q in store.requests() if q["service_date"] >= today}
    out = {}
    for d in sorted(x for x in days if x):
        for r in received_on(store, DATA, d):
            if r["service_date"] >= today:
                out[r["request_id"]] = r
    return list(out.values())


review_all = [{"request_id": q["request_id"], "beneficiary_id": (q["payload"] or {}).get("beneficiary_id", ""),
               "service_type": (q["payload"] or {}).get("service_type", ""),
               "priority": int((q["payload"] or {}).get("priority") or 1), "service_date": q["service_date"],
               "requested_at": str((q["payload"] or {}).get("requested_at") or q["updated_at"] or ""),
               "start_min": (q["payload"] or {}).get("earliest_start_min"), "store_status": q["status"],
               "channel": CH_AUTO if q["source"] == "partner" else "수동 접수",
               "partner": ((q["payload"] or {}).get("partner") or PARTNERS[0]) if q["source"] == "partner" else ""}
              for q in store.requests() if q["status"] in REVIEW]

view = ss["rl_view"]
pool = {"오늘 들어온 요청": recv_today, "자료 확인 필요": review_all}.get(view)
if pool is None:
    _t = dt.date.fromisoformat(today)
    _lo, _hi = (str(_t + dt.timedelta(days=n)) for n in DAY_VIEWS[view])
    with st.spinner("요청을 모으는 중…"):
        pool = [r for r in _upcoming() if _lo <= r["service_date"] <= _hi]


def _day_rows(days: set[str]) -> dict[str, dict]:
    """요청 번호 → 그날 현황 한 줄(지금 상태·우선순위 이유). 돌봄하는 날마다 한 번씩 센다."""
    from planner.data import operating_dates
    ok = set(operating_dates(DATA))
    out = {}
    for d in sorted(days & ok):
        for row in day_status(store, DATA, d)["rows"]:
            out[row["request_id"]] = row
    return out


_need = {r["service_date"] for r in pool + recv_today if r.get("store_status") not in REVIEW + ("cancelled",)}
with st.spinner("지금 상태를 확인하는 중…"):
    info = _day_rows(_need)


def status_of(r: dict) -> str:
    if r.get("store_status") in REVIEW:
        return SHOW[STATUS_NEEDS_REVIEW]
    if r.get("store_status") == "cancelled":
        return SHOW[STATUS_CANCELLED]
    row = info.get(r["request_id"])
    return SHOW.get(row["status"], "-") if row else "-"


# ── 숫자 카드 4개(왼쪽 색 띠) ─────────────────────────────────────────────────
n_auto = sum(1 for r in recv_today if r["channel"] == CH_AUTO)
_man = {}
for r in recv_today:
    if r["channel"] != CH_AUTO:
        k = route_of(r)
        _man[k] = _man.get(k, 0) + 1
_man_txt = " · ".join(f"{k} {v}" for k, v in sorted(_man.items(), key=lambda kv: -kv[1]))

st.markdown("""<style>
.rl-kp {border:1px solid #d8dbe2;border-left:4px solid;border-radius:10px;padding:8px 12px;background:#fff;min-height:92px;}
.rl-kp .k {font-size:0.85rem;color:#5b6475;}
.rl-kp .v {font-size:1.6rem;font-weight:600;color:#1f2937;line-height:1.3;}
.rl-kp .v small {font-size:0.95rem;font-weight:500;margin-left:2px;}
.rl-kp .s {font-size:0.78rem;color:#5b6475;}
.rl-kp .row {display:flex;justify-content:space-between;gap:10px;}
.rl-kp.on {outline:2px solid #185fa5;outline-offset:-1px;background:#f5f9fd;}
[class*='st-key-rlc_'] {position:relative;}
[class*='st-key-rlc_']:hover .rl-kp:not(.on) {border-color:#9aa1ad;}
[class*='st-key-rlb_'] {position:absolute !important;inset:0;z-index:3;margin:0 !important;width:100% !important;height:100% !important;}
[class*='st-key-rlb_'] > div, [class*='st-key-rlb_'] .stButton {width:100% !important;height:100% !important;}
[class*='st-key-rlb_'] button {width:100% !important;height:100% !important;opacity:0;cursor:pointer;}
.rl-pc {font-size:0.78rem;color:#5b6475;line-height:1.55;text-align:right;white-space:nowrap;}
.rl-pc b {color:#0f6e56;font-weight:700;margin-left:4px;}
.rl-pc .z b {color:#9aa1ad;}
.rl-from {display:inline-block;font-size:0.8rem;font-weight:600;color:#085041;background:#e1f5ee;
  border:1px solid #9fe1cb;border-radius:6px;padding:1px 8px;margin-left:8px;vertical-align:2px;}
.rl-pt {display:inline-block;font-size:0.72rem;color:#085041;background:#e1f5ee;border-radius:6px;padding:0 6px;margin-left:4px;}
.rl-dot {color:#0f6e56;}
.st-key-rl_live {border:1px solid #d8dbe2 !important;border-top:3px solid #1d9e75 !important;border-radius:0 0 12px 12px !important;background:#fff;}
.rl-lh {font-size:1rem;font-weight:700;color:#04342c;white-space:nowrap;}   /* 제목은 늘 한 줄 */
.rl-ln {font-size:0.82rem;color:#0f6e56;margin-bottom:4px;}
.rl-dt {background:#f4fbf8;border-radius:8px;padding:10px 12px;font-size:0.85rem;color:#1f2937;line-height:1.75;}
.rl-dt .tm {color:#0f6e56;font-size:0.8rem;}
.rl-dt .nm {font-weight:700;font-size:0.95rem;color:#04342c;}
.rl-bd {display:inline-block;font-size:0.75rem;border-radius:6px;padding:0 7px;line-height:1.6;}
[class*='st-key-rl_pick_'] button {justify-content:flex-start !important;border:none !important;border-top:1px solid #eceff3 !important;
  border-radius:0 !important;padding:6px 2px !important;min-height:0 !important;width:100%;background:transparent !important;}
[class*='st-key-rl_pick_'] button p {font-size:0.82rem !important;color:#1f2937 !important;text-align:left;}
[class*='st-key-rl_pick_'] button:hover {background:#f4fbf8 !important;}
div.st-key-rl_live [class*='st-key-rl_pick_']:first-child button {border-top:none !important;}
div.st-key-rl_detail [class*='st-key-rl_go'] {margin-top:22px;}   /* 초록 상자와 단추 사이 여유(글 상자가 아래로 16px 넘쳐 그만큼 더함) */
div.st-key-rl_live [data-testid='stColumn'] [data-testid='stVerticalBlock'] {gap:0;}
div.st-key-rl_live [data-testid='stHorizontalBlock'] {flex-wrap:wrap !important;row-gap:12px;}
div.st-key-rl_live [data-testid='stColumn']:has([class*='st-key-rl_go']) {flex:0 0 auto !important;min-width:0 !important;display:flex;justify-content:flex-end;}   /* 카드가 좁으면 위아래로 */
div.st-key-rl_live [data-testid='stColumn'] {flex:1 1 240px !important;min-width:240px !important;}
div.st-key-rl_live [data-testid='stColumn']:has(.rl-lh) {flex:1 0 auto !important;min-width:max-content !important;}
div.st-key-rl_live [data-testid='stHorizontalBlock']:has(.rl-lh) {flex-wrap:wrap !important;row-gap:6px;}   /* 자리가 모자라면 단추가 제목 아래로 */
div.st-key-rl_live [data-testid='stColumn']:first-child [data-testid='stVerticalBlock'] {gap:0.5rem;}
.st-key-rl_live [class*='st-key-rl_go'] button, .st-key-rl_detail [class*='st-key-rl_go'] button {background:#fff !important;border:1px solid #1f2a44 !important;}
.st-key-rl_live [class*='st-key-rl_go'] button p, .st-key-rl_detail [class*='st-key-rl_go'] button p {color:#1f2a44 !important;font-size:0.82rem !important;}
.st-key-rl_detail {border:1px solid #d8dbe2 !important;background:#fff;}
</style>""", unsafe_allow_html=True)

_pc = partner_counts(recv_today)
_pc_html = "".join(f"<div class='{'' if v else 'z'}'>{html.escape(p.replace('노인복지관', ''))}<b>{v}</b></div>"
                   for p, v in _pc.items())
# (보기, 경로, 왼쪽 띠 색, 안쪽 글)
_cards = [
    ("오늘 들어온 요청", "모든 경로", "#1f2a44",
     f"<div class='k'>오늘 들어온 요청</div><div class='v'>{len(recv_today)}<small>건</small></div>"),
    ("오늘 들어온 요청", "자동", "#1d9e75",
     f"<div class='row'><div><div class='k'><span class='rl-dot'>●</span> 자동 접수</div>"
     f"<div class='v'>{n_auto}<small>건</small></div></div><div class='rl-pc'>{_pc_html}</div></div>"),
    ("오늘 들어온 요청", "수동", "#b4b2a9",
     f"<div class='k'>수동 접수</div><div class='v'>{len(recv_today) - n_auto}<small>건</small></div>"
     f"<div class='s'>{html.escape(_man_txt)}</div>"),
    ("자료 확인 필요", "모든 경로", "#e24b4a",
     f"<div class='k'>자료 확인 필요</div><div class='v' style='color:#a32d2d'>{len(review_all)}<small>건</small></div>"
     "<div class='s'>&nbsp;</div>"),
]


def _pick_card(v: str, r: str) -> None:
    ss["rl_view"], ss["rl_route"] = v, r


for _i, (_col, (_v, _r, _c, _body)) in enumerate(zip(st.columns(4), _cards)):
    _on = ss["rl_view"] == _v and (ss.get("rl_route") or ROUTES[0]) == _r
    with _col.container(key=f"rlc_{_i}"):
        st.markdown(f"<div class='rl-kp{' on' if _on else ''}' style='border-left-color:{_c}'>{_body}</div>",
                    unsafe_allow_html=True)
        st.button(_v if _r == "모든 경로" else f"{_r} 접수", key=f"rlb_{_i}", on_click=_pick_card, args=(_v, _r))

# ── 목록 | 실시간 요청 ─────────────────────────────────────────────────────────
_note = ss.pop("rl_notice", None)
if _note:
    st.markdown("<div style='border-left:4px solid #1d9e75;background:#fff;border-top:1px solid #d8dbe2;"
                "border-right:1px solid #d8dbe2;border-bottom:1px solid #d8dbe2;padding:9px 14px;margin-bottom:6px;"
                f"font-size:0.95rem;color:#1f2937'><b style='color:#0f6e56'>접수했습니다</b> · {html.escape(_note)}</div>",
                unsafe_allow_html=True)
st.segmented_control("보기", VIEWS, key="rl_view", label_visibility="collapsed",
                     help="일주일 내·한 달 내 돌봄은 오늘부터 셈")
_has_live = any(r["channel"] == CH_AUTO for r in recv_today)
# 실시간 요청이 없으면 오른쪽 상자는 제목만 보이므로 좁게, 남는 자리는 목록에 준다.
left, right = st.columns([1.65, 1] if _has_live else [2.7, 1], gap="medium")

with left:
    f2, f3 = st.columns([1.6, 1.4], vertical_alignment="bottom")
    f2.segmented_control("경로", ROUTES, key="rl_route", label_visibility="collapsed")
    f3.selectbox("정렬", SORTS, key="rl_sort", label_visibility="collapsed")
    route = ss.get("rl_route") or ROUTES[0]
    rows = [r for r in pool if route == "모든 경로" or (route == "자동") == (r["channel"] == CH_AUTO)]
    n_hidden = sum(1 for r in rows if status_of(r) in HIDE)
    rows = [r for r in rows if status_of(r) not in HIDE]
    sort = ss.get("rl_sort") or SORTS[0]
    if sort == "돌봄하는 날 순":
        rows.sort(key=lambda r: (r["service_date"], r.get("start_min") or 0, r["request_id"]))
    elif sort == "우선순위 높음 먼저":
        rows.sort(key=lambda r: (-r["priority"], r["requested_at"]), reverse=False)
    else:
        rows.sort(key=lambda r: (r["requested_at"], r["request_id"]), reverse=True)
    # 방금 접수한 요청은 정렬과 관계없이 맨 위에 둔다(잘 쌓였는지 바로 보이게)
    rows.sort(key=lambda r: r["request_id"] != ss.get("rl_fresh"))

    picked = None
    if not rows:
        st.info({"자료 확인 필요": "확인을 기다리는 요청이 없습니다."}.get(view, "보여 줄 요청이 없습니다."))
    else:
        df = pd.DataFrame([{
            "접수시간": ("방금 · " if r["request_id"] == ss.get("rl_fresh") else "")
                        + f"{_short(r['requested_at'][:10])} {r['requested_at'][11:16]}",
            "경로": ("● 자동" if r["channel"] == CH_AUTO else route_of(r)),
            "어르신 · 서비스": f"{elder_label(r['beneficiary_id'], _enames)} · "
                          + SERVICE_KO.get(r["service_type"], r["service_type"]),
            "돌봄하는 날": f"{_short(r['service_date'])} {_hhmm(r.get('start_min'))}".strip(),
            "상태": status_of(r),
        } for r in rows])

        def _color(col: pd.Series) -> list[str]:
            if col.name == "상태":
                return ["color:#a32d2d" if v == "자료 확인 필요" else "color:#5b6475" for v in col]
            if col.name == "경로":
                return ["color:#0f6e56" if v.startswith("●") else "color:#5b6475" for v in col]
            return [""] * len(col)

        _fresh = [i for i, r in enumerate(rows) if r["request_id"] == ss.get("rl_fresh")]

        def _mark(row: pd.Series) -> list[str]:
            # 방금 접수한 줄: 연한 초록 바탕 + 굵은 글씨(표 안에서는 테두리를 그릴 수 없어 바탕색으로 표시)
            on = row.name in _fresh
            return ["background-color:#e1f5ee;font-weight:700;color:#0f3d30" if on else "" for _ in row]

        ev = st.dataframe(df.style.apply(_color).apply(_mark, axis=1), hide_index=True, width="stretch", on_select="rerun",
                          selection_mode=["single-row", "single-cell"], key=f"rl_table_{view}",
                          height=min(35 * (len(df) + 1) + 3, 460))
        # 체크칸(줄 고르기)과 줄의 글자(칸 고르기) 둘 다 펼친다. 둘 다 남아 있으면 방금 바뀐 쪽을 따른다.
        _rows = list(ev.selection.rows) if ev and ev.selection else []
        _cells = [c[0] if isinstance(c, (list, tuple)) else c["row"]
                  for c in ((ev.selection.get("cells") or []) if ev and ev.selection else [])]
        _prev = ss.get("rl_prev_sel", ([], []))
        if _cells and (_cells != _prev[1] or not _rows):
            sel = _cells[:1]
        else:
            sel = _rows[:1] or _cells[:1]
        if _rows and _rows != _prev[0]:
            sel = _rows[:1]
        ss["rl_prev_sel"] = (_rows, _cells)
        if sel:
            ss.pop("rl_focus", None)
            if rows[sel[0]]["request_id"] != ss.get("rl_fresh"):
                ss.pop("rl_fresh", None)          # 다른 줄을 고르면 '방금 접수' 표시를 거둔다(다음 그림부터)
        elif ss.get("rl_focus"):
            hit = [i for i, r in enumerate(rows) if r["request_id"] == ss["rl_focus"]]
            sel = hit[:1]
        if sel:
            picked = rows[sel[0]]
            if picked["channel"] == CH_AUTO:
                ss["rl_live_pick"] = picked["request_id"]
    if n_hidden:
        st.caption(f"확정 · 매칭 불가 · 취소 {n_hidden}건은 이 표에서 숨김")


def _go_day(day: str) -> None:
    ss["goto_date"] = day
    st.switch_page("day_compare.py")


def _go_tab(name: str) -> None:
    ss["intake_view"] = name


def _detail_html(r: dict) -> str:
    row = info.get(r["request_id"]) or {}
    s = status_of(r)
    bg, fg = BADGE.get(s, ("#f1efe8", "#444441"))
    pr = "높음" if r["priority"] >= 2 else "일반"
    why = row.get("priority_reason") or ""
    span = ""
    if row.get("earliest_start_min") is not None and row.get("latest_start_min") is not None:
        span = f" · {_hhmm(row['earliest_start_min'])}~{_hhmm(row['latest_start_min'])} 사이 시작"
    return (f"<div class='rl-dt'><div class='tm'>{html.escape(r['requested_at'][11:16])} 받음 · {html.escape(r['request_id'])}"
            + (f"<span class='rl-pt'>{html.escape(r['partner'])}</span>" if r.get("partner") else "") + "</div>"
            f"<div class='nm'>{html.escape(elder_label(r['beneficiary_id'], _enames))} · "
            f"{SERVICE_KO.get(r['service_type'], r['service_type'])}</div>"
            f"<div>돌봄하는 날 {html.escape(when_text(r).split(' ')[0])}{span}</div>"
            f"<div>우선순위 <b style='color:{'#a32d2d' if pr == '높음' else '#1f2937'}'>{pr}</b>"
            + (f" · {html.escape(why)}" if why else "") + "</div>"
            f"<div>지금 상태 <span class='rl-bd' style='background:{bg};color:{fg}'>{s}</span></div></div>")


def _detail_buttons(r: dict, where: str) -> None:
    if r.get("store_status") in REVIEW:
        if not r["request_id"].startswith("가져옴-"):      # CSV 자료 불러오기 탭은 뺐다(2026-12-08)
            st.button("확인하러 가기", key=f"rl_go_fix_{where}", on_click=_go_tab, args=("상담 메모 붙여넣기",))
    elif status_of(r) not in ("-", SHOW[STATUS_CANCELLED]):
        st.button("매칭/돌봄·배정으로", key=f"rl_go_day_{where}", on_click=_go_day, args=(r["service_date"],))


with left:
    if picked is not None:
        with st.container(border=True, key="rl_detail"):
            _s = status_of(picked)
            _bg, _fg = BADGE.get(_s, ("#f1efe8", "#444441"))
            _vals, _ev = request_fields(store, DATA, picked["request_id"])
            st.markdown(CARD_CSS + "<div class='rc-hd'><span class='nm'>요청 카드 · "
                        f"{SERVICE_KO.get(picked['service_type'], picked['service_type'])}</span>"
                        f"<span class='rl-bd' style='background:{_bg};color:{_fg}'>{_s}</span>"
                        f"<span class='id'>{html.escape(picked['request_id'])} · {route_of(picked)} 접수"
                        f" · {html.escape(picked['requested_at'][:16].replace('T', ' '))} 받음</span></div>"
                        + card_html(_vals, _ev, elder=elder_label(picked["beneficiary_id"], _enames))
                        + "<div class='rc-foot'>* 배정에 꼭 필요한 항목</div>", unsafe_allow_html=True)
            _detail_buttons(picked, "list")

with right:
    autos = sorted((r for r in recv_today if r["channel"] == CH_AUTO), key=lambda r: r["requested_at"], reverse=True)
    with st.container(border=True, key="rl_live"):
        ids = [r["request_id"] for r in autos]
        cur = (ss.get("rl_live_pick") if ss.get("rl_live_pick") in ids else ids[0]) if ids else None
        one = autos[ids.index(cur)] if cur else None
        h_l, h_r = st.columns([3, 1.3], vertical_alignment="center", gap="small")   # 제목 | 고른 요청 단추(오른쪽)
        # 어느 연계 복지관인지 제목 옆에 적는다: 보고 있는 요청의 복지관, 요청이 없으면 기본 연계 복지관(동탄)
        _pname = (one.get("partner") if one is not None else "") or PARTNERS[0]
        _from = f"<span class='rl-from'>{html.escape(_pname)}</span>"
        h_l.markdown(f"<div class='rl-lh'>연계 복지관 실시간 요청{_from}</div>"
                     f"<div class='rl-ln'>오늘 자동 접수 {len(autos)}건"
                     + (f" · 마지막 {autos[0]['requested_at'][11:16]}" if autos else "") + "</div>", unsafe_allow_html=True)
        if one is not None:
            with h_r:
                _detail_buttons(one, "live")
        if not autos:
            st.caption("오늘 자동으로 들어온 요청이 없습니다.")
        else:
            d_col, l_col = st.columns([1.1, 1], gap="medium")     # 왼쪽: 고른 요청 자세히 · 오른쪽: 나머지 목록
            with d_col:
                st.markdown(_detail_html(one), unsafe_allow_html=True)
            with l_col:
                for r in autos:
                    if r["request_id"] == cur:
                        continue
                    label = (f"{r['requested_at'][11:16]}  {(r.get('partner') or '').replace('노인복지관', '')} · "
                             f"{elder_label(r['beneficiary_id'], _enames)} · "
                             f"{SERVICE_KO.get(r['service_type'], r['service_type'])} · {_short(r['service_date'])}")
                    st.button(label, key=f"rl_pick_{r['request_id']}", on_click=ss.__setitem__, width="stretch",
                              args=("rl_live_pick", r["request_id"]))
