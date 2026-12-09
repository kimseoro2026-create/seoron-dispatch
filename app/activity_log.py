"""처리 기록 (2026-12-09 사용자 요청) — 기관 전체가 남긴 처리 기록을 날짜·종류로 걸러 본다.

- 기록은 저장소의 감사 기록(audit_logs)에서 읽기만 한다. 고치지 않는다(누가 언제 무엇을 했는지 남기는 장부).
- 줄을 누르면 아래에 그 건의 사유와 바뀐 내용(일정 버전 전 → 후, 돌보미·시각)이 보인다.
- '내가 한 것만'을 켜면 왼쪽 위 이름으로 여는 '내 활동 기록'과 같은 범위가 된다.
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

from store import Store
from app._auth import current_actor  # noqa: E402
from app._names import elder_label, elder_names, worker_label, worker_names  # noqa: E402
from app._today import today_str  # noqa: E402

DATA = ROOT / "data" / "processed"
_ss = st.session_state
store = Store()

# 기록 종류 → 화면의 묶음. 묶음에 없는 기록(인력·지원자·자료 등)은 '기타'
GROUP = {
    "accept": "승인", "reject": "거부", "unassigned:decision": "매칭 불가",
    "event:cancel": "취소·지연", "event:delay": "취소·지연", "event:extend": "취소·지연",
    "event:confirm": "일정 변경", "event:supersede": "일정 변경", "release": "일정 변경",
    "cancel": "일정 변경", "supersede": "일정 변경", "reset": "일정 변경",
}
KINDS = ["전체", "승인", "거부", "매칭 불가", "취소·지연", "일정 변경", "기타"]
TAG = {"승인": ("#e8f1ee", "#46705f"), "거부": ("#f5ecea", "#8f5f55"), "매칭 불가": ("#efeaf5", "#5d4a7a"),
       "취소·지연": ("#f4efe0", "#7a6a3a"), "일정 변경": ("#eef1f5", "#4a5870"), "기타": ("#f1f3f6", "#5b6475")}
ACTION_KO = {
    "accept": "배정 확정", "reject": "배정 거부", "release": "확정 풀기", "reset": "그날 배정 되돌리기",
    "cancel": "배정 취소", "supersede": "배정 바뀜", "unassigned:decision": "매칭 불가 처리",
    "event:cancel": "취소 등록", "event:delay": "지연 등록", "event:extend": "연장 등록",
    "event:confirm": "바뀐 일정 확정", "event:supersede": "앞 일정 바꿈",
    "worker:profile": "인력 정보 수정", "worker:register": "인력 등록", "worker:shift": "근무 입력",
    "worker:shift_delete": "근무 지움", "place:add": "출발 위치 등록", "applicant:import": "지원자 불러오기",
    "applicant:update": "지원자 정보 수정", "import": "자료 올리기", "import:apply_change": "올린 자료 반영",
    "experiment": "실험 실행", "elder:profile": "어르신 정보 수정",
}


def _hhmm(m) -> str:
    return "" if m in (None, "") else f"{int(m) // 60:02d}:{int(m) % 60:02d}"


@st.cache_data(show_spinner=False)
def _dates() -> list[str]:
    from planner.data import operating_dates
    return operating_dates(DATA)


@st.cache_data(show_spinner=False)
def _req_owner(path: str, mtime: float) -> dict[str, str]:
    """요청 번호 → 어르신 번호(기본 가상 요청)."""
    df = pd.read_csv(path, usecols=["request_id", "beneficiary_id"], encoding="utf-8-sig")
    return dict(zip(df["request_id"].astype(str), df["beneficiary_id"].astype(str)))


def _kind_ko(action: str) -> str:
    if action in ACTION_KO:
        return ACTION_KO[action]
    if action.startswith("applicant:"):
        return f"지원자 {action.split(':', 1)[1]}"
    if action.startswith("request:"):
        return f"요청 {action.split(':', 1)[1]}"
    if action.startswith("card:"):
        return f"요청 카드 {action.split(':', 1)[1]}"
    return action


# ── 기간 줄: 기본은 그동안의 모든 기록(최신순). 1주·1·3·6개월 또는 직접 지정(2026-12-09 사용자 요청) ──────
today = today_str()
PERIODS = ["전체", "오늘", "1주", "1개월", "3개월", "6개월", "직접 지정"]
_DAYS = {"오늘": 0, "1주": 6}
_MONTHS = {"1개월": 1, "3개월": 3, "6개월": 6}
_ss.setdefault("al_period", PERIODS[0])

st.title("처리 기록",
         help="승인·거부·매칭 불가·취소·지연·일정 변경·정보 수정처럼 화면에서 처리한 일이 누가 언제 했는지와 함께 남습니다. "
              "기록은 고칠 수 없고, 고친 일도 새 기록으로 남습니다.")
st.markdown("""<style>
.al-kp {border:1px solid #d8dbe2;border-radius:8px;background:#fff;padding:4px 12px;display:flex;align-items:baseline;gap:8px;
  white-space:nowrap;}
.al-kp .k {font-size:0.85rem;color:#5b6475;font-weight:600;}
.al-kp .v {font-size:1.15rem;font-weight:800;color:#1f2a44;line-height:1.5;}
.al-kp .v small {font-size:0.82rem;font-weight:700;color:#5b6475;margin-left:2px;}
.al-rg {font-size:0.85rem;color:#5b6475;white-space:nowrap;}
div.st-key-al_det {border:1px solid #d8dbe2;border-radius:10px;background:#fff;padding:12px 16px;margin-top:6px;}
.al-dt {display:grid;grid-template-columns:110px 1fr;gap:6px 12px;font-size:0.9rem;line-height:1.55;}
.al-dt span:nth-child(odd) {color:#8a93a3;}
.al-tag {border-radius:4px;padding:1px 8px;font-weight:700;font-size:0.8rem;}
.al-old {background:#f5ecea;color:#8f5f55;border-radius:4px;padding:0 6px;}
.al-new {background:#e8f1ee;color:#46705f;border-radius:4px;padding:0 6px;font-weight:700;}
</style>""", unsafe_allow_html=True)

_t = dt.date.fromisoformat(today)
with st.container(key="al_period_row", horizontal=True, vertical_alignment="center"):
    st.segmented_control("기간", PERIODS, key="al_period", label_visibility="collapsed")
    period = _ss.get("al_period") or PERIODS[0]
    if period == "직접 지정":
        _ss.setdefault("al_range", (_t - dt.timedelta(days=30), _t))
        with st.container(width=260):
            st.date_input("기간", key="al_range", format="YYYY-MM-DD", label_visibility="collapsed")
if period == "직접 지정":
    _r = _ss.get("al_range") or ()
    start, end = (_r[0], _r[1]) if len(_r) == 2 else ((_r[0], _r[0]) if _r else (None, None))
elif period in _DAYS:
    start, end = _t - dt.timedelta(days=_DAYS[period]), _t
elif period in _MONTHS:
    m = _t.month - _MONTHS[period]
    y, m = _t.year + (m - 1) // 12, (m - 1) % 12 + 1
    start, end = _t.replace(year=y, month=m, day=min(_t.day, 28)), _t
else:
    start, end = None, None

# ── 기록 읽기 ──────────────────────────────────────────────────────────
rows = store.audit_all()
if start:
    rows = [r for r in rows if start.isoformat() <= str(r["at"])[:10] <= end.isoformat()]
me = current_actor()
_rq = DATA / "requests.csv"
owner = _req_owner(str(_rq), _rq.stat().st_mtime) if _rq.exists() else {}
for q in store.requests():                                   # 화면에서 들어온 요청(연계·취소 등)도 어르신을 찾는다
    b = (q.get("payload") or {}).get("beneficiary_id")
    if b:
        owner.setdefault(q["request_id"], b)
en, wn = elder_names(store), worker_names(store)


def _target(r: dict) -> str:
    eid, et, d = str(r.get("entity_id") or ""), r.get("entity_type"), r.get("detail") or {}
    if et in ("assignment", "request"):
        who = f"{elder_label(owner[eid], en).split('(')[0]} 어르신" if eid in owner else eid
        w = d.get("worker_id")
        return f"{who} · {worker_label(w, wn).split('(')[0]} 돌보미" if w else who
    if et == "worker":
        return f"{worker_label(eid, wn).split('(')[0]} 돌보미"
    if et == "applicant":
        return "지원자"
    return eid


def _summary(r: dict) -> str:
    a, d = r["action"], r.get("detail") or {}
    if a == "accept":
        return f"{_hhmm(d.get('arrive_min'))} 도착으로 확정" + (" · 돌보미 바꿈" if d.get("modified_by_staff") else "")
    if a == "event:confirm":
        return f"{_hhmm(d.get('arrive_min'))} 도착으로 다시 확정"
    if a == "unassigned:decision":
        return " · ".join(x for x in (d.get("decision"), d.get("memo")) if x)
    return d.get("reason") or ""


table = []
for r in rows:
    g = GROUP.get(r["action"], "기타")
    _at = str(r["at"])
    table.append({"처리한 때": f"{_at[:10]} {_at[11:16]}", "운영일": r.get("service_date") or "", "종류": g,
                  "한 일": _kind_ko(r["action"]),
                  "요청": r["entity_id"] if r.get("entity_type") in ("assignment", "request") else "",
                  "대상": _target(r), "요약": _summary(r), "처리한 사람": r.get("actor") or ""})
df = pd.DataFrame(table, columns=["처리한 때", "운영일", "종류", "한 일", "요청", "대상", "요약", "처리한 사람"])
_rg = (f"{start.isoformat()} ~ {end.isoformat()}" if start else
       (f"{df['처리한 때'].iloc[-1][:10]} ~ {df['처리한 때'].iloc[0][:10]}" if len(df) else ""))

# ── 숫자 카드 ──────────────────────────────────────────────────────────
kc = st.columns(len(KINDS) - 1)
for col, k in zip(kc, KINDS[1:]):
    col.markdown(f"<div class='al-kp'><span class='k'>{k}</span><span class='v'>{int((df['종류'] == k).sum())}"
                 f"<small>건</small></span></div>", unsafe_allow_html=True)
st.space("small")

# ── 거르기 ─────────────────────────────────────────────────────────────
with st.container(key="al_filter", horizontal=True, vertical_alignment="center"):
    _ss.setdefault("al_kind", KINDS[0])
    st.segmented_control("종류", KINDS, key="al_kind", label_visibility="collapsed")
    st.toggle("내가 한 것만", key="al_mine")
    with st.container(width=240):
        q = st.text_input("찾기", key="al_q", placeholder="이름·요청번호 찾기", label_visibility="collapsed")

view = df
kind = _ss.get("al_kind") or KINDS[0]
if kind != "전체":
    view = view[view["종류"] == kind]
if _ss.get("al_mine"):
    view = view[view["처리한 사람"] == me]
if q and q.strip():
    t = q.strip()
    view = view[view.apply(lambda x: t in " ".join(map(str, x.values)), axis=1)]

st.markdown(f"<div class='al-rg'>{_rg} · {len(view)}건 · 최근 것부터</div>" if _rg else "", unsafe_allow_html=True)
if view.empty:
    st.info("고른 기간에 남은 처리 기록이 없습니다." if df.empty else "고른 조건에 맞는 기록이 없습니다.")
    st.stop()


def _color_kind(v: str) -> str:
    bg, fg = TAG.get(v, TAG["기타"])
    return f"background-color:{bg};color:{fg};font-weight:700"


ev = st.dataframe(view.style.map(_color_kind, subset=["종류"]), hide_index=True, width="stretch",
                  on_select="rerun", selection_mode="single-row", key=f"al_table|{period}|{kind}",
                  height=min(36 * (len(view) + 1) + 4, 560),
                  column_config={"처리한 때": st.column_config.TextColumn(width=130),
                                 "운영일": st.column_config.TextColumn(width=95),
                                 "종류": st.column_config.TextColumn(width="small"),
                                 "요청": st.column_config.TextColumn(width="small")})
sel = ev.selection.rows if ev and ev.selection else []

# ── 고른 줄의 자세한 내용 ──────────────────────────────────────────────
if sel:
    i = view.index[sel[0]]
    r, row = rows[i], table[i]
    d = r.get("detail") or {}
    bg, fg = TAG.get(row["종류"], TAG["기타"])
    items = [("한 일", f"<span class='al-tag' style='background:{bg};color:{fg}'>{html.escape(row['종류'])}</span> "
                       f"{html.escape(row['한 일'])}"),
             ("대상", html.escape(row["대상"] or "-"))]
    if row["요청"]:
        items.append(("요청", html.escape(row["요청"])))
    if d.get("reason"):
        items.append(("사유", html.escape(str(d["reason"]))))
    if d.get("decision"):
        items.append(("처리", html.escape(str(d["decision"]))))
    if d.get("memo"):
        items.append(("메모", html.escape(str(d["memo"]))))
    if d.get("arrive_min") not in (None, ""):
        items.append(("도착 시각", _hhmm(d["arrive_min"])))
    if r.get("before_version") is not None and r.get("after_version") is not None:
        items.append(("일정 버전", f"<span class='al-old'>{r['before_version']}</span> → "
                                  f"<span class='al-new'>{r['after_version']}</span>"))
    items.append(("처리한 사람", html.escape(row["처리한 사람"])))
    items.append(("처리한 때", html.escape(str(r["at"])[:16].replace("T", " "))))
    with st.container(key="al_det"):
        st.markdown("<div class='al-dt'>" + "".join(f"<span>{k}</span><span>{v}</span>" for k, v in items) + "</div>",
                    unsafe_allow_html=True)
