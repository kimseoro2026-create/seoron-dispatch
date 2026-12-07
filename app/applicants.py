"""지원자 리스트 (2026-12-03) — 퇴원환자 단기집중 서비스 돌봄 인력 지원자를 관리한다.

흐름: 지원자가 구글 폼 제출 → 구글 시트 자동 불러오기(화면이 열려 있는 동안 1분마다) 또는 CSV 올리기·예시 응답 → '대기'
      → 복지사가 자격증(또는 경력)을 직접 확인 → 승인하면 인력·근무의 인력 목록에 등록(다음 계산부터 배정 후보).
AI 는 자격을 판정하지 않는다. 승인 전에는 배정에 쓰지 않는다. 출발 위치는 고른 동의 중심(대략 위치)이다.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

from adapters.google_sheet import SheetError, read_values, service_email, settings
from app._ui import page_css, stat_cards
from intake.applicants import (QUALS, SLOT_KO, WEEKDAY_KO, mask_phone, parse_csv, parse_rows,
                               worker_profile)
from intake.import_csv import file_hash
from store import Store

DATA = ROOT / "data" / "processed"
SAMPLE = ROOT / "fixtures" / "applicants" / "sample_responses.csv"
SKILL_KO = {"hospital_escort": "병원동행", "household_support": "가사지원"}
STATUS_ORDER = ["대기", "보류", "승인", "반려"]
AUTO_ACTOR = "자동(구글 시트)"   # 자동 불러오기 기록의 처리자. 승인은 자동으로 하지 않는다.
AUTO_EVERY_SEC = 60              # 화면이 열려 있는 동안 시트를 다시 읽는 간격
READ_TTL_SEC = 20                # 화면을 누를 때마다 시트를 다시 읽지 않도록 잠깐 기억

store = Store()
page_css()

if not globals().get("EMBEDDED"):
    st.title("지원자 리스트")
st.caption("퇴원환자 단기집중 서비스 돌봄 인력 지원자를 확인하고 승인합니다. 승인하면 인력·근무의 인력 목록에 등록되고 "
           "다음 배정 계산부터 후보에 들어갑니다. 자격은 복지사가 자격증·경력을 직접 확인해 주세요.")


@st.cache_data(show_spinner=False)
def _ben() -> pd.DataFrame:
    return pd.read_csv(DATA / "beneficiaries.csv", dtype={"beneficiary_id": str})


@st.cache_data(show_spinner=False)
def _base_ids() -> set[str]:
    return set(pd.read_csv(DATA / "workers.csv", dtype={"worker_id": str})["worker_id"])


ben = _ben()
DONGS = sorted(ben["dong"].unique())


def _days(ds: list[int]) -> str:
    return ", ".join(WEEKDAY_KO[d] for d in ds) or "-"


def _quals(qs: list[str]) -> str:
    return ", ".join(QUALS.get(q, q) for q in qs) or "-"


def _area(a: dict) -> str:
    return a.get("area_text") or ("상관없음" if a.get("anywhere") else "-")


# ── 새 응답 불러오기 ─────────────────────────────────────────────────────
st.subheader("새 응답 불러오기")
cfg = settings(st.secrets if hasattr(st, "secrets") else None)
sources = (["구글 시트(폼 응답)"] if cfg else []) + ["CSV 파일 올리기", "예시 응답(가상)"]
src = st.radio("가져올 곳", sources, horizontal=True, key="ap_src")
who = st.text_input("처리자", key="ap_actor", placeholder="담당자 이름 (불러오기·승인 기록에 남습니다)")
if not cfg:
    st.caption("구글 시트 자동 불러오기가 아직 연결되지 않았습니다. 연결 방법은 docs/applicant_form_guide.md 를 봐 주세요. "
               "그전에는 구글 폼의 '응답 → CSV 다운로드' 파일을 올리면 됩니다.")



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
            "at": time.strftime("%H:%M:%S", time.localtime())}


def _sheet_panel() -> None:
    l, r = st.columns([3, 1], vertical_alignment="center")
    force = r.button("지금 불러오기", key="ap_sheet_now", icon=":material/refresh:")
    try:
        out = sync_sheet(force=force)
    except SheetError as e:
        st.error(f"구글 시트를 읽지 못했습니다: {e} — 지원자 목록은 바뀌지 않았습니다.")
        return
    res = out["result"]
    l.caption(f"마지막 확인 {out['at']} · 시트 '{out['tab']}' 응답 {out['rows']}줄 · "
              f"화면이 열려 있으면 {AUTO_EVERY_SEC}초마다 다시 확인합니다.")
    if out["bad"]:
        st.warning(f"확인이 필요한 응답 {len(out['bad'])}줄은 목록에 넣지 않았습니다. 지원자에게 다시 제출을 부탁하거나 "
                   "시트에서 내용을 확인해 주세요.")
        st.dataframe(pd.DataFrame([{"시트 줄": b.line, "내용": " / ".join(b.errors)} for b in out["bad"]]),
                     hide_index=True, width="stretch")
    if res.get("duplicates"):
        st.caption(f"같은 연락처로 여러 번 낸 응답 {res['duplicates']}줄은 건너뛰고, 마지막에 낸 응답만 썼습니다.")
    # 바뀐 것이 있을 때만, 그리고 같은 결과로는 한 번만 화면 전체를 다시 그린다(다시 그리기가 되풀이되지 않게).
    sig = (out["tab"], out["rows"], tuple(res["new_ids"]), res["new"], res["updated"])
    if (res["new"] or res["updated"]) and st.session_state.get("ap_sync_sig") != sig:
        st.session_state["ap_sync_sig"] = sig
        st.session_state["ap_flash"] = (f"구글 시트에서 새 지원자 {res['new']}명을 '대기'로 넣었습니다"
                                        + (f"(내용이 바뀐 대기 지원자 {res['updated']}명 갱신)" if res["updated"] else "")
                                        + ". 자격을 확인한 뒤 승인해 주세요.")
        st.rerun()                     # 목록·숫자 카드까지 새로 그린다


parsed, src_name = None, None
if src == "구글 시트(폼 응답)":
    st.caption(f"폼 응답이 자동으로 '확인 대기'에 들어옵니다. 승인은 자동으로 하지 않습니다. "
               f"시트 공유 대상: {service_email(cfg) or '서비스 계정'}")
    auto = st.toggle("자동 불러오기", value=True, key="ap_auto",
                     help=f"켜 두면 이 화면이 열려 있는 동안 {AUTO_EVERY_SEC}초마다 시트를 확인합니다.")
    st.fragment(_sheet_panel, run_every=AUTO_EVERY_SEC if auto else None)()
elif src == "CSV 파일 올리기":
    up = st.file_uploader("구글 폼 응답 CSV", type=["csv"], key="ap_up")
    if up is not None:
        parsed, src_name = parse_csv(up.getvalue(), DONGS), f"CSV {up.name}"
else:
    parsed, src_name = parse_csv(SAMPLE.read_bytes(), DONGS), "예시 응답(가상)"
    st.caption("가상 지원자 3명입니다. 실제 이름·연락처가 아닙니다.")

if parsed is not None:
    if parsed.error:
        st.error(parsed.error)
    else:
        ok = [r.data for r in parsed.rows if r.data]
        have = {a["phone"]: a["status"] for a in store.applicants()}
        st.dataframe(pd.DataFrame([{
            "줄": r.line,
            "결과": ("오류" if r.errors else ("새 지원자" if r.data["phone"] not in have
                                            else f"이미 있음({have[r.data['phone']]})")),
            "성함": r.data["name"] if r.data else "", "연락처": mask_phone(r.data["phone"]) if r.data else "",
            "제출": r.data["submitted_at"] if r.data else "", "내용": " / ".join(r.errors),
        } for r in parsed.rows]), hide_index=True, width="stretch")
        n_new = len({d["phone"] for d in ok if d["phone"] not in have})   # 같은 연락처 여러 줄은 한 명
        key = f"ap_import_{file_hash(repr(ok).encode('utf-8'))[:8]}"
        if st.button(f"목록에 넣기 (새 지원자 {n_new}명)", disabled=not ok or not who.strip(), key=key,
                     type="primary" if n_new else "secondary"):
            res = store.import_applicants(ok, actor=who.strip(), source=src_name)
            st.session_state["ap_flash"] = (f"새 지원자 {res['new']}명을 '대기'로 넣었습니다. 내용이 바뀐 대기 지원자 "
                                            f"{res['updated']}명, 같은 내용 {res['unchanged']}명, 이미 처리한 지원자 "
                                            f"{res['decided']}명은 그대로 두었습니다."
                                            + (f" 같은 연락처로 여러 번 낸 응답 {res['duplicates']}줄은 마지막 것만 썼습니다."
                                               if res["duplicates"] else ""))
            st.rerun()
        if not who.strip():
            st.caption("처리자 이름을 적으면 넣을 수 있습니다.")
if msg := st.session_state.pop("ap_flash", None):
    st.success(msg)

# ── 지원자 목록 ──────────────────────────────────────────────────────────
apps = store.applicants()
count = {s: sum(1 for a in apps if a["status"] == s) for s in STATUS_ORDER}
stat_cards([
    {"label": "확인 대기", "value": count["대기"], "unit": "명", "tone": "amber", "sub": "자격 확인 후 승인할 지원자"},
    {"label": "보류", "value": count["보류"], "unit": "명", "tone": "gray", "sub": "면접·서류 확인 중"},
    {"label": "승인 · 인력 등록", "value": count["승인"], "unit": "명", "tone": "green", "sub": "배정 후보에 들어감"},
    {"label": "반려", "value": count["반려"], "unit": "명", "tone": "red", "sub": "사유를 남김"},
])

st.subheader(f"지원자 {len(apps)}명")
if not apps:
    st.info("아직 지원자가 없습니다. 위에서 새 응답을 불러와 주세요.")
    st.stop()
pick = st.segmented_control("상태", ["전체"] + STATUS_ORDER, default="대기" if count["대기"] else "전체",
                            key="ap_filter", format_func=lambda s: f"{s} {len(apps) if s == '전체' else count[s]}")
shown = [a for a in apps if pick in (None, "전체") or a["status"] == pick]
shown.sort(key=lambda a: (STATUS_ORDER.index(a["status"]), a["applicant_id"]))
st.dataframe(pd.DataFrame([{
    "지원자": a["applicant_id"], "상태": a["status"] + (f" → {a['worker_id']}" if a.get("worker_id") else ""),
    "성함": a["name"], "연락처": mask_phone(a["phone"]), "자격(본인 선택)": _quals(a["quals"]),
    "활동 지역": _area(a), "요일": _days(a["weekdays"]), "시간": SLOT_KO.get(a["time_slot"], a["time_slot"]),
    "제출": a.get("submitted_at") or "",
} for a in shown]), hide_index=True, width="stretch")

# ── 지원자 확인·처리 ─────────────────────────────────────────────────────
st.subheader("지원자 확인·처리")
ids = [a["applicant_id"] for a in shown] or [a["applicant_id"] for a in apps]
by_id = {a["applicant_id"]: a for a in apps}
aid = st.selectbox("지원자", ids, key="ap_pick",
                   format_func=lambda i: f"{i} · {by_id[i]['name']} · {by_id[i]['status']}")
a = by_id[aid]
c1, c2, c3 = st.columns(3)
c1.markdown(f"**성함** {a['name']}  \n**연락처** {a['phone']}")
c2.markdown(f"**자격(본인 선택)** {_quals(a['quals'])}  \n**활동 지역** {_area(a)}")
c3.markdown(f"**근무 가능** {_days(a['weekdays'])} · {SLOT_KO.get(a['time_slot'], a['time_slot'])}  \n"
            f"**개인정보 동의** {'동의함' if a.get('consent') else '없음'} · 공고 확인 {a.get('notice_checked', 0)}항목")

if a["status"] == "승인":
    st.success(f"승인해 인력 **{a['worker_id']}**로 등록했습니다 ({a['decided_by']}, {str(a['decided_at'])[:16]}). "
               "근무·휴게를 바꾸거나 활동을 멈추려면 인력·근무에서 고쳐 주세요.")
    st.page_link(str(ROOT / "app" / "people.py"), label="인력·근무로 가기", icon=":material/group:")
    st.stop()
if a["status"] in ("보류", "반려"):
    st.info(f"지금 상태: {a['status']} — {a['reason'] or '사유 없음'} ({a['decided_by']})")

decision = st.radio("결정", ["승인", "보류", "반려"], horizontal=True, key=f"ap_dec_{aid}")
with st.form(f"ap_form_{aid}"):
    approve = None
    if decision == "승인":
        st.markdown("**인력 등록 내용** — 지원서 내용으로 채워 두었습니다. 면접에서 바뀐 것이 있으면 고쳐 주세요.")
        qual_ok = st.checkbox("자격증(또는 생활지원사 경력)을 직접 확인했습니다", key=f"ap_q_{aid}",
                              help="AI 가 자격을 판정하지 않습니다. 확인하지 않으면 승인할 수 없습니다.")
        f1, f2 = st.columns(2)
        skills = f1.multiselect("맡길 서비스", list(SKILL_KO), default=list(SKILL_KO), format_func=SKILL_KO.get,
                                key=f"ap_sk_{aid}", help="공고 업무: 영양·가사·동행지원. 맡기지 않을 서비스는 빼 주세요.")
        default_dong = a["dongs"][0] if a.get("dongs") else None
        dong = f2.selectbox("출발 위치(동)", DONGS, index=DONGS.index(default_dong) if default_dong in DONGS else None,
                            placeholder="동을 고르세요", key=f"ap_dong_{aid}",
                            help="주소 대신 동의 중심으로 대략 잡습니다. 이동시간도 그만큼 대략값입니다.")
        from planner import work_rules as wr
        st.markdown((f"**요일별 근무** — 지원서: {_days(a['weekdays'])} · {SLOT_KO.get(a['time_slot'], a['time_slot'])}. "
                     f"주 {wr.weekly_max_minutes() // 60}시간(휴게 제외)을 넘으면 승인되지 않으니 면접에서 정한 대로 골라 주세요.")
                    .replace("~", r"\~"))
        day_cols = st.columns(5)
        week = {}
        for d in range(5):
            opts = ["쉼", *wr.SLOT_ORDER]
            dflt = a["time_slot"] if d in a["weekdays"] and a["time_slot"] in opts else "쉼"
            v = day_cols[d].selectbox(WEEKDAY_KO[d], opts, index=opts.index(dflt), key=f"ap_wk_{aid}_{d}")
            if v != "쉼":
                week[d] = v
        days, slot = sorted(week), a["time_slot"]
        _wm = wr.week_minutes({d: a['time_slot'] for d in a['weekdays'] if d < 5})
        st.caption(f"지원서대로면 주 {_wm // 60}시간" + (f" {_wm % 60}분" if _wm % 60 else "") + "(휴게 제외)입니다. "
                   f"{wr.break_after_minutes() // 60}시간 이상 근무하는 날은 휴게 {wr.rule_break_minutes()}분, "
                   f"종일은 {wr.long_break_minutes()}분을 자동으로 넣습니다.")
        if not a.get("dongs") and not a.get("anywhere"):
            st.caption(f"지원서의 활동 지역('{_area(a)}')이 권역의 동과 맞지 않습니다. 출발 위치를 직접 골라 주세요.")
    else:
        qual_ok, skills, dong, days, slot, week = False, [], None, [], a["time_slot"], {}
    reason = st.text_input("사유" + (" (반려는 꼭 적어 주세요)" if decision == "반려" else " (선택)"), key=f"ap_rs_{aid}")
    submitted = st.form_submit_button(f"{decision} 저장", type="primary")
if submitted:
    try:
        if not who.strip():
            raise ValueError("위의 '처리자'에 이름을 적어 주세요")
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
        st.session_state["ap_flash"] = (f"{a['name']} 님을 승인해 인력 {wid}로 등록했습니다. 다음 배정 계산부터 후보에 들어갑니다."
                                        if wid else f"{a['name']} 님을 '{decision}'으로 저장했습니다.")
        st.rerun()
