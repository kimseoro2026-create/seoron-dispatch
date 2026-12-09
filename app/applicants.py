"""지원자 리스트 (2026-12-03, 화면 정리 2026-12-07) — 퇴원환자 단기집중 서비스 돌봄 인력 지원자를 관리한다.

흐름: 지원자가 구글 폼 제출 → 구글 시트 자동 불러오기(화면이 열려 있는 동안 1분마다) 또는 CSV 올리기·예시 응답 → '대기'
      (2026-12-09) 웹 신청 페이지(app/apply.py)로 낸 지원서도 수신함(intake/web_inbox.py)에서 같은 방식으로 불러온다.
      → 복지사가 자격증(또는 경력)을 직접 확인 → 승인하면 인력·근무의 인력 목록에 등록(다음 계산부터 배정 후보).
AI 는 자격을 판정하지 않는다. 승인 전에는 배정에 쓰지 않는다. 출발 위치는 고른 동의 중심(대략 위치)이다.

화면 구성(12/7): 요약 숫자 → [시트 연동 상태 · 응답 불러오기] 한 줄 → 상태 필터 + 지원자 표 → 표에서 고른 지원자 카드(승인·보류·반려).
설명 문장은 ⓘ 도움말로 옮기고, 경고는 문제가 있을 때만 보인다. 계산·저장 방식은 바꾸지 않았다.
"""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

from adapters.google_sheet import SheetError, read_values, service_email, settings
from app._auth import current_user
from app._ui import info_strip, no_strike, page_css, stat_cards
from intake.applicants import (QUALS, SLOT_KO, WEEKDAY_KO, mask_phone, parse_csv, parse_rows,
                               worker_profile)
from intake import web_inbox
from intake.import_csv import file_hash
from planner import work_rules as wr
from store import Store

DATA = ROOT / "data" / "processed"
SAMPLE = ROOT / "fixtures" / "applicants" / "sample_responses.csv"
SKILL_KO = {"hospital_escort": "병원동행", "household_support": "가사지원"}
STATUS_ORDER = ["대기", "보류", "승인", "반려"]
STATUS_DOT = {"대기": "🟡", "보류": "⚪", "승인": "🟢", "반려": "🔴"}
STATUS_BADGE = {"대기": "orange", "보류": "gray", "승인": "green", "반려": "red"}
AUTO_ACTOR = "자동(구글 시트)"   # 자동 불러오기 기록의 처리자. 승인은 자동으로 하지 않는다.
WEB_ACTOR = "자동(웹 신청서)"
AUTO_EVERY_SEC = 60              # 화면이 열려 있는 동안 시트를 다시 읽는 간격
READ_TTL_SEC = 20                # 화면을 누를 때마다 시트를 다시 읽지 않도록 잠깐 기억
SRC_CSV, SRC_SAMPLE = "CSV 파일", "예시 응답"

store = Store()
page_css()


@st.cache_data(show_spinner=False)
def _ben() -> pd.DataFrame:
    return pd.read_csv(DATA / "beneficiaries.csv", dtype={"beneficiary_id": str})


@st.cache_data(show_spinner=False)
def _base_ids() -> set[str]:
    return set(pd.read_csv(DATA / "workers.csv", dtype={"worker_id": str})["worker_id"])


ben = _ben()
DONGS = sorted(ben["dong"].unique())
cfg = settings(st.secrets if hasattr(st, "secrets") else None)


def _days(ds: list[int]) -> str:
    return ", ".join(WEEKDAY_KO[d] for d in ds) or "-"


def _short_days(ds: list[int]) -> str:
    """월~금 연속이면 '월~금', 아니면 '월·수·금'."""
    ds = sorted(ds)
    if len(ds) >= 3 and ds == list(range(ds[0], ds[-1] + 1)):
        return f"{WEEKDAY_KO[ds[0]]}~{WEEKDAY_KO[ds[-1]]}"
    return "·".join(WEEKDAY_KO[d] for d in ds) or "-"


def _slot(s: str) -> str:
    return SLOT_KO.get(s, s)


def _week(a: dict) -> dict[int, str]:
    """요일별 시간(웹 신청서, 2026-12-09)이 있으면 그대로, 없으면 고른 요일마다 같은 시간."""
    ws = a.get("week_slots") or {}
    return {int(d): v for d, v in ws.items()} if ws else {d: a["time_slot"] for d in a["weekdays"]}


def _avail(a: dict, long: bool = False) -> str:
    """근무 가능 글: 요일마다 시간이 같으면 '월~금 오전', 다르면 '월 오전 · 수 종일'."""
    week = _week(a)
    if len(set(week.values())) <= 1:
        return (f"{_days(a['weekdays'])} · {_slot(a['time_slot'])}" if long
                else f"{_short_days(a['weekdays'])} {a['time_slot']}")
    return " · ".join(f"{WEEKDAY_KO[d]} {_slot(v) if long else v}" for d, v in sorted(week.items()))


def _quals(qs: list[str]) -> str:
    return ", ".join(QUALS.get(q, q) for q in qs) or "-"


def _quals_short(qs: list[str]) -> str:
    return " · ".join(q for q in qs) or "-"


def _area(a: dict) -> str:
    return a.get("area_text") or ("상관없음" if a.get("anywhere") else "-")


def _date(s: str | None) -> str:
    """'2026. 12. 1 오후 2:40:51'(구글 폼) 또는 '2026-12-01T14:40:51' → '12/1 14:40'."""
    t = str(s or "").strip()
    m = re.match(r"(\d{4})\D+(\d{1,2})\D+(\d{1,2})\D*?(오전|오후)?\s*(\d{1,2}):(\d{2})", t)
    if not m:
        return t[:16]
    _, mo, d, ampm, h, mi = m.groups()
    h = int(h) % 12 + (12 if ampm == "오후" else 0) if ampm else int(h)
    return f"{int(mo)}/{int(d)} {h:02d}:{mi}"


# ── 맨 위: 제목 + 요약 숫자 ───────────────────────────────────────────────
if not globals().get("EMBEDDED"):
    st.title("지원자 리스트", help="퇴원환자 단기집중 서비스 돌봄 인력 지원자입니다. 복지사가 자격을 확인해 승인하면 "
                                 "인력·근무 목록에 등록되고, 다음 배정 계산부터 후보에 들어갑니다.")

apps = store.applicants()
count = {s: sum(1 for a in apps if a["status"] == s) for s in STATUS_ORDER}
stat_cards([
    {"label": "확인 대기", "value": count["대기"], "unit": "명", "tone": "amber"},
    {"label": "보류", "value": count["보류"], "unit": "명", "tone": "gray"},
    {"label": "승인 · 인력 등록", "value": count["승인"], "unit": "명", "tone": "green"},
    {"label": "반려", "value": count["반려"], "unit": "명", "tone": "red"},
])


# ── 구글 시트 자동 불러오기 ───────────────────────────────────────────────
@st.cache_data(ttl=READ_TTL_SEC, show_spinner=False)
def _read_sheet(spreadsheet_id: str, sheet: str | None) -> tuple[list[str], list[list[str]], str]:
    """시트 읽기(잠깐 기억). 실패(SheetError)는 기억하지 않아 다음에 다시 읽는다. 키는 인자로 넘기지 않는다."""
    return read_values({**cfg, "spreadsheet_id": spreadsheet_id, "sheet": sheet})


def sync_sheet(force: bool = False) -> dict | None:
    """구글 시트의 응답을 읽어 바른 행을 '대기'로 넣는다 → {result, rows, bad, tab, at} (실패하면 SheetError).

    넣기만 한다: 같은 연락처는 store 규칙대로(대기면 내용 갱신, 처리한 사람은 그대로). 승인은 복지사가 한다.
    오류 행(동의·연락처 없음 등)은 넣지 않고 돌려준다.
    """
    if force:
        _read_sheet.clear()
    header, rows, tab = _read_sheet(cfg["spreadsheet_id"], cfg.get("sheet"))
    parsed_ = parse_rows(header, rows, DONGS)
    if parsed_.error:
        raise SheetError(parsed_.error)
    ok_ = [r.data for r in parsed_.rows if r.data]
    res = (store.import_applicants(ok_, actor=AUTO_ACTOR, source=f"구글 시트 '{tab}'") if ok_
           else {"new": 0, "updated": 0, "unchanged": 0, "decided": 0, "duplicates": 0, "new_ids": []})
    return {"result": res, "rows": len(parsed_.rows), "bad": [r for r in parsed_.rows if r.errors], "tab": tab,
            "at": time.strftime("%H:%M", time.localtime())}


def _sheet_panel() -> None:
    l, r = st.columns([6, 1], vertical_alignment="center")
    force = r.button("", key="ap_sheet_now", icon=":material/refresh:", help="지금 불러오기")
    try:
        out = sync_sheet(force=force)
    except SheetError as e:
        st.error(f"구글 시트를 읽지 못했습니다: {e}")
        return
    res = out["result"]
    l.caption(f":green[●] 구글 폼 연동 · 마지막 확인 {out['at']}",
              help=f"시트 '{out['tab']}' 응답 {out['rows']}줄. 이 화면이 열려 있으면 {AUTO_EVERY_SEC}초마다 확인합니다. "
                   f"승인은 자동으로 하지 않습니다. 시트 공유 대상: {service_email(cfg) or '서비스 계정'}"
                   + (f" · 같은 연락처로 여러 번 낸 응답 {res['duplicates']}줄은 마지막 것만 씀" if res.get("duplicates") else ""))
    _after_sync(out, "구글 시트", "ap_sync_sig", "시트 줄")


def _after_sync(out: dict, label: str, sig_key: str, line_label: str) -> None:
    """불러온 뒤: 확인이 필요한 응답을 보여 주고, 새로 들어온 사람이 있으면 화면 전체를 한 번 다시 그린다."""
    res = out["result"]
    if out["bad"]:
        st.warning(f"{label}: 확인이 필요한 응답 {len(out['bad'])}줄은 목록에 넣지 않았습니다.")
        with st.expander("어떤 응답인지 보기"):
            st.dataframe(pd.DataFrame([{line_label: b.line, "내용": " / ".join(b.errors)} for b in out["bad"]]),
                         hide_index=True, width="stretch")
    # 바뀐 것이 있을 때만, 그리고 같은 결과로는 한 번만 화면 전체를 다시 그린다(다시 그리기가 되풀이되지 않게).
    sig = (out["tab"], out["rows"], tuple(res["new_ids"]), res["new"], res["updated"])
    if (res["new"] or res["updated"]) and st.session_state.get(sig_key) != sig:
        st.session_state[sig_key] = sig
        st.session_state["ap_flash"] = (f"{label}에서 새 지원자 {res['new']}명이 들어왔습니다"
                                        + (f" (내용 갱신 {res['updated']}명)" if res["updated"] else "") + ".")
        st.rerun()                     # 목록·숫자 카드까지 새로 그린다


# ── 웹 신청서 수신함 자동 불러오기 (2026-12-09) ───────────────────────────
def sync_web() -> dict:
    """웹 신청 페이지(app/apply.py)가 쌓은 수신함을 읽어 바른 행을 '대기'로 넣는다. 구글 시트와 같은 규칙."""
    parsed_ = web_inbox.read_parsed(DONGS)
    ok_ = [r.data for r in parsed_.rows if r.data]
    res = (store.import_applicants(ok_, actor=WEB_ACTOR, source=web_inbox.SOURCE) if ok_
           else {"new": 0, "updated": 0, "unchanged": 0, "decided": 0, "duplicates": 0, "new_ids": []})
    return {"result": res, "rows": len(parsed_.rows), "bad": [r for r in parsed_.rows if r.errors],
            "tab": web_inbox.SOURCE, "at": time.strftime("%H:%M", time.localtime())}


def _web_panel() -> None:
    out = sync_web()
    res = out["result"]
    st.caption(f":green[●] 웹 신청서 연동 · 마지막 확인 {out['at']}",
               help=f"웹 신청 페이지로 받은 지원서 {out['rows']}건. 이 화면이 열려 있으면 {AUTO_EVERY_SEC}초마다 확인합니다. "
                    "승인은 자동으로 하지 않습니다."
                    + (f" · 같은 연락처로 여러 번 낸 신청 {res['duplicates']}건은 마지막 것만 씀" if res.get("duplicates") else ""))
    _after_sync(out, web_inbox.SOURCE, "ap_web_sig", "신청 번호")


# ── 응답 불러오기 한 줄 ──────────────────────────────────────────────────
# 처리자 칸은 두지 않는다(12/7, 복지관에서 접속해 쓰므로). 기록에는 로그인 아이디, 없으면 '복지관'을 남긴다.
who = current_user() or "복지관"
bar_sync, bar_imp = st.columns([5, 1.2], vertical_alignment="center")
has_web = web_inbox.inbox_path().exists()     # 웹 신청 페이지를 띄운 서버에서만 수신함 파일이 생긴다
with bar_sync:
    every = AUTO_EVERY_SEC if st.session_state.get("ap_auto", True) else None
    if has_web:
        st.fragment(_web_panel, run_every=every)()
    if cfg:
        st.fragment(_sheet_panel, run_every=every)()

with bar_imp.popover("응답 불러오기", icon=":material/download:", width="stretch"):
    if cfg or has_web:
        st.toggle("자동 불러오기", value=True, key="ap_auto",
                  help=f"켜 두면 이 화면이 열려 있는 동안 {AUTO_EVERY_SEC}초마다 "
                       + " · ".join(x for x, on in (("웹 신청서", has_web), ("구글 시트", cfg)) if on) + "를 확인합니다.")
    src = st.radio("가져올 곳", [SRC_CSV, SRC_SAMPLE], horizontal=True, key="ap_src",
                   help="구글 폼의 '응답 → CSV 다운로드' 파일을 올리거나, 예시 응답으로 화면을 확인할 수 있습니다. "
                        "구글 시트 연결 방법은 docs/applicant_form_guide.md 를 봐 주세요.")
    parsed, src_name = None, None
    if src == SRC_CSV:
        up = st.file_uploader("구글 폼 응답 CSV", type=["csv"], key="ap_up", label_visibility="collapsed")
        if up is not None:
            parsed, src_name = parse_csv(up.getvalue(), DONGS), f"CSV {up.name}"
    else:
        parsed, src_name = parse_csv(SAMPLE.read_bytes(), DONGS), SRC_SAMPLE

    if parsed is not None:
        if parsed.error:
            st.error(parsed.error)
        else:
            ok = [r.data for r in parsed.rows if r.data]
            have = {a["phone"]: a["status"] for a in apps}
            preview = pd.DataFrame([{
                "이름": r.data["name"] if r.data else f"{r.line}줄",
                "결과": ("⚠️ 오류" if r.errors else ("새 지원자" if r.data["phone"] not in have
                                                  else f"이미 있음({have[r.data['phone']]})")),
                "확인할 내용": " / ".join(r.errors),
            } for r in parsed.rows])
            if not preview["확인할 내용"].any():
                preview = preview.drop(columns="확인할 내용")      # 오류가 없으면 칸을 숨긴다
            st.dataframe(preview, hide_index=True, width="stretch")
            n_new = len({d["phone"] for d in ok if d["phone"] not in have})   # 같은 연락처 여러 줄은 한 명
            key = f"ap_import_{file_hash(repr(ok).encode('utf-8'))[:8]}"
            if st.button(f"목록에 넣기 (새 지원자 {n_new}명)", disabled=not ok, key=key,
                         type="primary" if n_new else "secondary", width="stretch"):
                res = store.import_applicants(ok, actor=who.strip(), source=src_name)
                st.session_state["ap_flash"] = (f"새 지원자 {res['new']}명을 목록에 넣었습니다"
                                                + (f" (내용 갱신 {res['updated']}명)" if res["updated"] else "") + ".")
                st.rerun()

if msg := st.session_state.pop("ap_flash", None):
    st.success(msg, icon=":material/check_circle:")

# ── 지원자 표 ────────────────────────────────────────────────────────────
if not apps:
    st.info("아직 지원자가 없습니다. 오른쪽 위 '응답 불러오기'에서 응답을 가져와 주세요.")
    st.stop()

f1, f2 = st.columns([3, 2], vertical_alignment="bottom")
with f1:
    pick = st.segmented_control("상태", ["전체"] + STATUS_ORDER, default="대기" if count["대기"] else "전체",
                                key="ap_filter", label_visibility="collapsed",
                                format_func=lambda s: f"{s} {len(apps) if s == '전체' else count[s]}")
q = f2.text_input("이름 검색", key="ap_q", placeholder="이름 검색", label_visibility="collapsed",
                  icon=":material/search:")
shown = [a for a in apps if (pick in (None, "전체") or a["status"] == pick)
         and (not q.strip() or q.strip() in a["name"])]
shown.sort(key=lambda a: (STATUS_ORDER.index(a["status"]), a["applicant_id"]))
if not shown:
    st.caption("조건에 맞는 지원자가 없습니다.")
    st.stop()

ev = st.dataframe(pd.DataFrame([{
    "이름": a["name"],
    "상태": f"{STATUS_DOT[a['status']]} {a['status']}" + (f" · {a['worker_id']}" if a.get("worker_id") else ""),
    "자격": _quals_short(a["quals"]),
    "활동 지역": _area(a),
    "근무 가능": _avail(a),
    "제출": _date(a.get("submitted_at")),
} for a in shown]), hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
    key="ap_table")
rows = ev.selection.rows if ev is not None and hasattr(ev, "selection") else []
by_id = {a["applicant_id"]: a for a in apps}
# 표에서 누른 사람. 아직 누르지 않았으면 맨 위(먼저 처리할) 지원자를 연다.
aid = shown[rows[0]]["applicant_id"] if rows and rows[0] < len(shown) else st.session_state.get("ap_pick")
if aid not in {a["applicant_id"] for a in shown}:
    aid = shown[0]["applicant_id"]
st.session_state["ap_pick"] = aid
a = by_id[aid]

# ── 지원자 카드 ──────────────────────────────────────────────────────────
with st.container(border=True, key="ap_card"):
    h1, h2 = st.columns([4, 1], vertical_alignment="center")
    h1.markdown(f"#### {a['name']} &nbsp; :{STATUS_BADGE[a['status']]}-badge[{a['status']}]"
                + (f" :gray-badge[{a['worker_id']}]" if a.get("worker_id") else ""))
    h2.caption(f"{aid} · 제출 {_date(a.get('submitted_at'))}")
    info_strip([("연락처", a["phone"]), ("자격(본인 선택)", _quals(a["quals"])), ("활동 지역", _area(a)),
                ("근무 가능", _avail(a, long=True))])
    if not a.get("consent"):
        st.markdown(":red-badge[개인정보 동의 없음]")

    if a["status"] == "승인":
        st.success(f"인력 **{a['worker_id']}**로 등록됨 · {a['decided_by']} · {_date(a['decided_at'])}",
                   icon=":material/how_to_reg:")
        st.page_link(str(ROOT / "app" / "people.py"), label="인력·근무에서 보기", icon=":material/group:")
        st.stop()
    if a["status"] in ("보류", "반려"):
        st.caption(f"{a['status']} · {a['reason'] or '사유 없음'} · {a['decided_by']}")

    decision = st.segmented_control("결정", ["승인", "보류", "반려"], default="승인", key=f"ap_dec_{aid}",
                                    label_visibility="collapsed") or "승인"
    approve = None
    if decision == "승인":
        qual_ok = st.checkbox("자격증·경력 직접 확인함", key=f"ap_q_{aid}",
                              help="요양보호사 자격증 또는 생활지원사 경력을 복지사가 직접 확인합니다. "
                                   "AI 는 자격을 판정하지 않으며, 확인하지 않으면 승인할 수 없습니다.")
        c1, c2 = st.columns(2)
        skills = c1.multiselect("맡길 서비스", list(SKILL_KO), default=list(SKILL_KO), format_func=SKILL_KO.get,
                                key=f"ap_sk_{aid}", help="공고 업무: 영양·가사·동행지원. 맡기지 않을 서비스는 빼 주세요.")
        default_dong = a["dongs"][0] if a.get("dongs") else None
        dong = c2.selectbox("출발 위치", DONGS, index=DONGS.index(default_dong) if default_dong in DONGS else None,
                            placeholder="동 선택", key=f"ap_dong_{aid}",
                            help="주소 대신 동의 중심으로 대략 잡습니다. 이동시간도 그만큼 대략값입니다.")
        if not a.get("dongs") and not a.get("anywhere"):
            st.markdown(":orange-badge[활동 지역이 권역과 맞지 않음 · 출발 위치를 골라 주세요]")
        # 요일·시간은 지원자가 폼에 적은 근무가능요일·시간으로 미리 채운다. 면접에서 바뀐 것만 고치면 된다.
        st.markdown(no_strike(f"**근무 요일·시간** &nbsp; :blue-badge[지원서: {_avail(a, long=True)}]"),
                    help="지원자가 구글 폼에 적은 근무가능요일·시간으로 채워 두었습니다. 면접에서 바뀐 것만 고쳐 주세요.")
        day_cols = st.columns(5)
        asked = _week(a)                                   # 지원서에 적은 요일별 시간
        week = {}
        for d in range(5):
            opts = ["쉼", *wr.SLOT_ORDER]
            dflt = asked[d] if asked.get(d) in opts else "쉼"
            v = day_cols[d].selectbox(WEEKDAY_KO[d], opts, index=opts.index(dflt), key=f"ap_wk_{aid}_{d}")
            if v != "쉼":
                week[d] = v
        total_m, max_m = wr.week_minutes(week), wr.weekly_max_minutes()
        hm = lambda m: f"{m // 60}시간" + (f" {m % 60}분" if m % 60 else "")  # noqa: E731
        st.markdown(f"주 **{hm(total_m)}** / 최대 {hm(max_m)}"
                    + (" &nbsp; :red-badge[주 한도 넘음]" if total_m > max_m else ""),
                    help=f"휴게를 뺀 근무 시간입니다. {wr.break_after_minutes() // 60}시간 이상 근무하는 날은 휴게 "
                         f"{wr.rule_break_minutes()}분, 종일은 {wr.long_break_minutes()}분이 자동으로 들어갑니다. "
                         "면접에서 정한 대로 골라 주세요.")
    else:
        qual_ok, skills, dong, week = False, [], None, {}
    reason = st.text_input("사유", key=f"ap_rs_{aid}", placeholder="반려는 사유 필수" if decision == "반려" else "선택")
    submitted = st.button(f"{decision} 저장", type="primary", key=f"ap_save_{aid}")

if submitted:
    try:
        if decision == "승인":
            if not dong:
                raise ValueError("출발 위치(동)를 골라 주세요")
            inside = ben[ben["dong"] == dong]
            if not week:
                raise ValueError("근무 요일을 하나 이상 골라 주세요")
            approve = {"profile": worker_profile(skills=skills, week_slots=week), "dong": dong,
                       "lat": float(inside["lat"].mean()), "lon": float(inside["lon"].mean())}
        wid = store.decide_applicant(aid, decision, actor=who.strip(), reason=reason, qual_checked=qual_ok,
                                     approve=approve, taken_worker_ids=_base_ids())
    except ValueError as e:
        st.error(str(e))
    else:
        st.session_state["ap_flash"] = (f"{a['name']} 님을 승인해 인력 {wid}로 등록했습니다."
                                        if wid else f"{a['name']} 님을 '{decision}'으로 저장했습니다.")
        st.rerun()
