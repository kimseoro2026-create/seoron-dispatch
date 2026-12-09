"""인력·근무 (W04) — 요약 숫자 → 검색·필터 → 인력 표(주간 근무 색 칸) → 고른 사람 카드(기본 정보·주간 근무·날짜별 변경·일정).

PRD FR-16(인력 ID·수행 서비스·자격 유효기간·이동수단·권역·근무·휴게), FR-17(근무표 가져오기·변경분,
동행 가능을 가사 가능으로 자동 확장 금지). 검수: 자격 만료·근무시간 밖 요청은 후보 제외(planner.data.apply_worker_settings).
바뀐 설정이 이미 확정된 일정과 맞지 않으면 조용히 바꾸지 않고 보여준다.

2026-12-07 화면 개편(UX만, 계산·저장 방식은 그대로): 설명 글을 줄이고 ⓘ 도움말로 옮김, 처리자 입력 없음(기록은 '복지관' 또는 로그인 아이디),
근무표 CSV는 '근무표 가져오기' 창으로, '한 사람 일정 보기'는 사람 카드의 '일정' 탭으로. 이름은 화면용 가상 이름(app/_names.py).
"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

from app import _contracts as ct
from app._names import label as name_label
from app._ui import kpi_cards, no_strike
from intake.import_csv import file_hash
from intake.import_shifts import convert_shift_rows, parse_shifts_csv
from planner import work_rules as wr
from store import Store
from store.impact import confirmed_conflicts

DATA = ROOT / "data" / "processed"
SAMPLE = ROOT / "fixtures" / "import" / "sample_shifts.csv"
SKILL_KO = {"hospital_escort": "병원동행", "household_support": "가사지원"}
TRANSPORT = ["대중교통", "자동차", "도보"]
OFF = "쉼"
DAY_CHOICES = ["휴무", *wr.SLOT_ORDER, "직접 입력"]
SHORT = {"병원동행": "동행", "가사지원": "가사"}
DAYS = range(5)                     # 월~금
EXPIRY_SOON_DAYS = 30
DEFAULT_ACTOR = "복지관"
SEL_KEY = "sel_worker"

store = Store()


# ── 작은 도우미 ──────────────────────────────────────────────────────────
def _hhmm(m) -> str:
    return "" if m is None else f"{int(m) // 60:02d}:{int(m) % 60:02d}"


def _t(m: int) -> dt.time:
    return dt.time(int(m) // 60, int(m) % 60)


def _mins(t: dt.time) -> int:
    return t.hour * 60 + t.minute


def _hours(m: int) -> str:
    return f"{m // 60}시간" + (f" {m % 60}분" if m % 60 else "")


@st.cache_data(show_spinner=False)
def _base_workers() -> pd.DataFrame:
    return pd.read_csv(DATA / "workers.csv", dtype={"worker_id": str})


@st.cache_data(show_spinner=False)
def _dates() -> list[str]:
    from planner.data import operating_dates
    return operating_dates(DATA)


def _profile_of(row, profiles: dict) -> dict:
    """저장된 설정이 있으면 그것, 없으면 기본 자료에서 만든 설정."""
    if row.worker_id in profiles:
        return {k: v for k, v in profiles[row.worker_id].items() if not k.startswith("_")}
    out = {"skills": [{"code": s.strip(), "valid_to": None} for s in str(row.skills).split(",") if s.strip()],
           "shift_start_min": int(row.shift_start_min), "shift_end_min": int(row.shift_end_min),
           "break_start_min": int(row.break_start_min), "break_minutes": int(row.break_minutes),
           "max_work_minutes": int(row.max_work_minutes), "active": True, "transport_modes": ["대중교통"], "region": ""}
    week_raw = getattr(row, "week_slots", "")
    week = wr.parse_week_slots("" if week_raw is None or pd.isna(week_raw) else str(week_raw))
    if week:
        out["week_slots"] = {str(d): v for d, v in week.items()}
    return out


def _week_of(p: dict) -> dict[int, str]:
    """요일 → 시간표 이름. 예전 설정(한 가지 근무 + 요일)은 시간표와 같으면 그 이름, 아니면 시각으로."""
    if p.get("week_slots"):
        return wr.normalize_week(p["week_slots"])
    same = next((k for k, v in wr.slots().items() if v == (p["shift_start_min"], p["shift_end_min"])), None)
    name = same or f"{_hhmm(p['shift_start_min'])}~{_hhmm(p['shift_end_min'])}"
    return {int(d): name for d in (p.get("weekdays") or range(5))}


def _week_base(p: dict) -> dict[int, int]:
    return wr.day_minutes_by_weekday(p)


def _break_text(start, minutes, s_start, s_end) -> str:
    from planner.breaks import setting_label
    return setting_label(int(start), int(minutes), int(s_start), int(s_end))


def _expiring(p: dict, today: dt.date) -> list[str]:
    """자격 기한이 지났거나 곧 끝나는 서비스 이름."""
    out = []
    for s in p["skills"]:
        if s.get("valid_to") and dt.date.fromisoformat(s["valid_to"]) <= today + dt.timedelta(days=EXPIRY_SOON_DAYS):
            out.append(SKILL_KO.get(s["code"], s["code"]))
    return out


def _actor() -> str:
    """기록용 처리자. 복지관에서 접속해 쓰므로 이름을 따로 받지 않는다(2026-12-07 사용자 결정).
    로그인한 경우 그 아이디, 아니면 '복지관'."""
    return str(st.session_state.get("auth_user") or DEFAULT_ACTOR)


def _show_conflicts(dates: list[str]) -> None:
    if not dates:
        return
    bad = confirmed_conflicts(store, DATA, dates)
    if bad:
        st.warning(f"바뀐 조건과 맞지 않는 확정 일정 {len(bad)}건이 있어요. '취소·지연 대응'에서 처리해 주세요.")
        st.dataframe(pd.DataFrame([{"날짜": b["service_date"], "요청": b["request_id"], "인력": b["worker_id"],
                                    "내용": b["message"]} for b in bad]), hide_index=True, width="stretch")


# ── 자료 ─────────────────────────────────────────────────────────────────
profiles = store.worker_profiles()
registered = {w["worker_id"]: w for w in store.registered_workers()}   # 지원자 리스트에서 승인해 등록한 인력
base = _base_workers()
if registered:
    base = pd.concat([base, pd.DataFrame([{
        "worker_id": wid, "role": "registered", "skills": ",".join(w["base"]["skills"]),
        **{k: w["base"][k] for k in ("shift_start_min", "shift_end_min", "break_start_min", "break_minutes",
                                     "max_work_minutes")}} for wid, w in registered.items()
        if wid not in set(base["worker_id"])])], ignore_index=True)
rows_by_id = {r.worker_id: r for r in base.itertuples()}
prof = {wid: _profile_of(r, profiles) for wid, r in rows_by_id.items()}


def _name(wid: str) -> str:
    return name_label(wid, (registered.get(wid) or {}).get("name") or prof[wid].get("name"))


today = dt.date.today()
week_max = wr.weekly_max_minutes()
approved_on = {a["worker_id"]: a["decided_at"] for a in store.applicants("승인") if a.get("worker_id")}
contracts = {wid: ct.of(p, wid, today, approved_on.get(wid), _week_of(p).keys()) for wid, p in prof.items()}


# ── 근무표 가져오기 창 ───────────────────────────────────────────────────
def _close_import():
    st.session_state["import_open"] = False


@st.dialog("근무표 가져오기", width="large", on_dismiss=_close_import)
def _import_dialog():
    st.caption("CSV 열: worker_external_id, date, start_time, end_time, break_start, break_end · 시작·끝이 비면 휴무")
    src = st.radio("가져올 방법", ["CSV 파일 올리기", "예시 근무표"], horizontal=True, key="shift_src",
                   label_visibility="collapsed")
    data, fname = None, None
    if src == "CSV 파일 올리기":
        up = st.file_uploader("근무표 CSV", type=["csv"], key="shift_up", label_visibility="collapsed")
        if up is not None:
            data, fname = up.getvalue(), up.name
    else:
        data, fname = SAMPLE.read_bytes(), SAMPLE.name
    if data is None:
        return
    parsed = parse_shifts_csv(data, fname)
    if parsed.error:
        st.error(parsed.error)
        return
    res = convert_shift_rows(parsed.rows, DATA)
    ok = [r.row for r in res if r.row]
    st.dataframe(pd.DataFrame([{
        "줄": r.line, "결과": "오류" if r.errors else "정상",
        "인력": _name(r.row["worker_id"]) if r.row and r.row["worker_id"] in prof else (r.row["worker_id"] if r.row else ""),
        "날짜": r.row["service_date"] if r.row else "",
        "근무": ("휴무" if r.row["off"] else f"{_hhmm(r.row['start_min'])}~{_hhmm(r.row['end_min'])}") if r.row else "",
        "내용": " / ".join(r.errors),
    } for r in res]), hide_index=True, width="stretch")
    if st.button(f"정상 {len(ok)}행 가져오기", type="primary", disabled=not ok,
                 key=f"apply_shifts_{file_hash(data)[:8]}"):
        actor = _actor()
        if not actor:
            return
        try:
            wb = {wid: _week_base(p) for wid, p in prof.items()}
            sm = store.upsert_shifts(ok, actor=actor, source=f"CSV {fname}", week_base=wb)
        except ValueError as e:
            st.error(f"가져오지 않았어요: {e}")
            return
        st.success(f"가져왔어요: 새로 {sm['new']}건, 변경 {sm['changed']}건, 같음 {sm['unchanged']}건 · "
                   f"오류 {len(res) - len(ok)}행 제외")
        _show_conflicts(sorted({r["service_date"] for r in ok}))


# ── 머리줄: 제목 · 담당자 · 근무표 가져오기 · 근무 규정 ──────────────────
h1, h3, h4 = st.columns([4.8, 1.8, 1.5], vertical_alignment="bottom")
if not globals().get("EMBEDDED"):
    h1.title("인력·근무")
if h3.button("근무표 가져오기", icon=":material/upload_file:", width="stretch"):
    st.session_state["import_open"] = True
if st.session_state.get("import_open"):      # 창 안에서 고른 값으로 다시 그려도 창이 열린 채 남게
    _import_dialog()
with h4.popover("근무 규정", icon=":material/info:", width="stretch"):
    st.markdown(no_strike("\n".join([
        *(f"- {wr.slot_label(k)}" for k in wr.SLOT_ORDER),
        f"- 휴게: {wr.break_after_minutes() // 60}시간 이상 {wr.rule_break_minutes()}분, "
        f"{wr.long_break_after_minutes() // 60}시간 이상 {wr.long_break_minutes()}분 (12~14시 중 자동)",
        f"- 주 근무는 휴게 제외 {week_max // 60}시간 이하",
        "- 이동시간은 모두 대중교통 기준으로 계산",
    ])))

# ── 요약 숫자 ────────────────────────────────────────────────────────────
active_ids = [w for w, p in prof.items() if p.get("active", True)]
wd = today.weekday()
working_today = [w for w in active_ids if wd in _week_of(prof[w])] if wd < 5 else []
escort_ok = [w for w in active_ids if any(s["code"] == "hospital_escort" for s in prof[w]["skills"])]
over = {w for w in active_ids if wr.profile_week_minutes(prof[w]) > week_max}
expiring = {w: _expiring(prof[w], today) for w in active_ids if _expiring(prof[w], today)}
contract_soon = {w for w in active_ids if ct.status(contracts[w], today)[0] != "계약 중"}
need_check = over | set(expiring) | contract_soon
kpi_cards([
    {"tag": "인력", "tone": "blue", "icon": "group", "value": len(active_ids), "unit": "명", "label": "활동 중",
     "sub": f"전체 {len(prof)}명"},
    {"tag": "오늘", "tone": "teal", "icon": "event_available", "value": len(working_today), "unit": "명",
     "label": f"오늘({wr.WEEKDAY_KO[wd]}) 근무"},
    {"tag": "서비스", "tone": "gray", "icon": "local_hospital", "value": len(escort_ok), "unit": "명",
     "label": "병원동행 가능"},
    {"tag": "확인", "tone": "red" if need_check else "gray", "icon": "error", "value": len(need_check), "unit": "명",
     "label": "확인 필요", "sub": "주 한도 · 자격 · 계약"},
])

# ── 검색·필터 ────────────────────────────────────────────────────────────
f1, f2, f3 = st.columns([2.2, 1.8, 3], vertical_alignment="bottom")
q = f1.text_input("검색", placeholder="이름 또는 ID로 찾기", label_visibility="collapsed", key="people_q")
svc = f2.segmented_control("서비스", ["전체", "병원동행", "가사지원"], default="전체", key="people_svc",
                           label_visibility="collapsed") or "전체"
stat = f3.segmented_control("상태", ["전체", "활동", "중지", "계약 임박", "확인 필요"], default="전체", key="people_stat",
                            label_visibility="collapsed") or "전체"

shown = []
for wid, p in prof.items():
    skills = [SKILL_KO.get(s["code"], s["code"]) for s in p["skills"]]
    act = p.get("active", True)
    if q and q.strip().lower() not in _name(wid).lower():
        continue
    if svc != "전체" and svc not in skills:
        continue
    if ((stat == "활동" and not act) or (stat == "중지" and act) or (stat == "확인 필요" and wid not in need_check)
            or (stat == "계약 임박" and wid not in contract_soon)):
        continue
    week = _week_of(p)
    c_state = ct.status(contracts[wid], today)[0]
    status = ("중지" if not act else "주 한도 넘음" if wid in over else ("계약 임박" if c_state == "만료 임박" else "계약 만료") if wid in contract_soon
              else "자격 만료 임박" if wid in expiring else "활동")
    shown.append({"id": wid, "인력": _name(wid), "서비스": "·".join(SHORT.get(k, k) for k in skills) or "-",
                  **{wr.WEEKDAY_KO[d]: week.get(d, "") for d in DAYS},
                  "주 근무": _hours(wr.profile_week_minutes(p)), "계약": ct.short(contracts[wid], today),
                  "상태": status})

# ── 인력 표 ──────────────────────────────────────────────────────────────
CELL = {"오전": "background-color:#d9f2e8;color:#085041", "오후": "background-color:#dbe9f8;color:#0c447c",
        "종일": "background-color:#0f6e56;color:#ffffff", "단축종일": "background-color:#5dcaa5;color:#06382c"}
STATUS = {"중지": "color:#8a919e", "주 한도 넘음": "color:#a32d2d;font-weight:600",
          "자격 만료 임박": "color:#a35a00;font-weight:600", "계약 임박": "color:#a35a00;font-weight:600",
          "계약 만료": "color:#8a919e;font-weight:600", "활동": "color:#0f6e56"}


def _contract_style(v: str) -> str:
    if "만료" in v:
        return "color:#8a919e"
    left = int(v.split("D-")[1].split(" ")[0]) if "D-" in v and "D-day" not in v else 0
    return "color:#a35a00;font-weight:600" if left <= ct.SOON_DAYS else ""
if not shown:
    st.info("조건에 맞는 인력이 없어요.")
    st.stop()
table = pd.DataFrame(shown)
day_cols = [wr.WEEKDAY_KO[d] for d in DAYS]
styled = (table.drop(columns=["id"]).style
          .map(lambda v: CELL.get(v, "color:#b8bec8") if v else "", subset=day_cols)
          .map(lambda v: STATUS.get(v, ""), subset=["상태"])
          .map(_contract_style, subset=["계약"]))
event = st.dataframe(
    styled, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row", key="people_table",
    height=(len(table) + 1) * 35 + 3,
    column_config={"인력": st.column_config.TextColumn("☏ 인력", width="medium",
                                                     help="돌보미에게 미리 전화해 일정·이동·주의할 점을 알리고, 갈 수 있는지 확인함"),
                   **{c: st.column_config.TextColumn(width="small") for c in day_cols},
                   "주 근무": st.column_config.TextColumn(width="small")},
)
picked = (event.selection.rows if event is not None and hasattr(event, "selection") else []) or []
if picked:
    st.session_state[SEL_KEY] = table.iloc[picked[0]]["id"]
wid = st.session_state.get(SEL_KEY)
if wid not in prof:
    wid = table.iloc[0]["id"]
p = prof[wid]
st.caption("표에서 사람을 누르면 아래에서 자세히 보고 고칠 수 있어요.")

# ── 고른 사람 카드 ───────────────────────────────────────────────────────
if st.session_state.get("people_flash"):
    st.toast(st.session_state.pop("people_flash"), icon=":material/check_circle:")
with st.container(border=True):
    with st.container(horizontal=True, vertical_alignment="center", key="people_head"):
        st.subheader(_name(wid))
        from app._contact import contact_popover          # 연락처: 누르면 번호와 복사 단추(2026-12-09)
        contact_popover("연락처", "worker", wid, _name(wid), key=f"people_ct_{wid}")
    badges = [("활동 중", "green") if p.get("active", True) else ("중지", "gray")]
    if wid in over:
        badges.append(("주 한도 넘음", "red"))
    if wid in expiring:
        badges.append((f"자격 만료 임박: {', '.join(expiring[wid])}", "orange"))
    c_now = contracts[wid]
    c_state, c_left = ct.status(c_now, today)
    badges.append(("계약 만료", "gray") if c_state == "만료" else
                  (f"계약 {'만료 임박' if c_state == '만료 임박' else '중'} D-{c_left}",
                   "orange" if c_state == "만료 임박" else "blue"))
    if c_now.get("extended"):
        badges.append(("연장됨", "violet"))
    if wid in registered:
        badges.append(("지원자 등록", "blue"))
    st.markdown(" ".join(f":{color}-badge[{text}]" for text, color in badges))
    t_info, t_week, t_day, t_sched = st.tabs(["기본 정보", "주간 근무", "날짜별 변경", "일정"])

    def _save(new_fields: dict, week: dict[str, str]) -> bool:
        """기본 정보·주간 근무 저장. 저장 형식은 개편 전과 같다."""
        actor = _actor()
        if not actor:
            return False
        first = wr.slot_shift(next(iter(week.values()))) if week else wr.slot_shift("종일")
        new = {"skills": p["skills"], "max_work_minutes": int(p["max_work_minutes"]), "active": p.get("active", True),
               "contract": contracts[wid],
               "transport_modes": p.get("transport_modes") or [], "region": p.get("region") or "",
               **new_fields, **first, "weekdays": sorted(int(d) for d in week), "week_slots": week,
               **{k: p[k] for k in ("name", "applicant_id") if p.get(k) is not None}}
        try:
            if new["active"] and not week:
                raise ValueError("활동 중인 인력은 근무 요일이 하루 이상 있어야 해요")
            store.save_worker_profile(wid, new, actor=actor)
        except ValueError as e:
            st.error(str(e))
            return False
        st.success("저장했어요. 다음 배정 계산부터 반영돼요.")
        _show_conflicts(store.confirmed_dates(wid))
        return True

    cur_week = {str(d): v for d, v in _week_of(p).items() if v in wr.slots()}

    # 기본 정보
    with t_info:
        st.markdown("**계약** · 첫 근무일부터 1개월, 1회(1개월) 연장 가능")
        a, b, c = st.columns([1.3, 1.3, 1.6], vertical_alignment="bottom")
        c_start = a.date_input("시작일(첫 근무일)", value=dt.date.fromisoformat(c_now["start"]), key=f"cs_{wid}",
                               format="YYYY.MM.DD")
        c_end = ct.end_of(c_start, c_now.get("extended", False))
        b.text_input("종료일", value=f"{c_end:%Y.%m.%d}", disabled=True, key=f"ce_{wid}_{c_end}")
        if ct.can_extend(c_now):
            if c.button("1개월 연장", icon=":material/event_repeat:", key=f"ext_{wid}", width="stretch",
                        help=f"종료일이 {ct.end_of(c_start, True):%Y.%m.%d}로 늘어나요. 연장은 한 번만 할 수 있어요."):
                if _save({"contract": ct.make(c_start, True, extended_by=_actor(),
                                              extended_at=dt.datetime.now().isoformat(timespec="minutes"))}, cur_week):
                    st.session_state["people_flash"] = f"계약을 {ct.end_of(c_start, True):%Y.%m.%d}까지 연장했어요."
                    st.rerun()
        else:
            c.button("연장 완료 (1/1)", key=f"ext_{wid}", disabled=True, width="stretch")
        st.divider()
        have = {s["code"]: s for s in p["skills"]}
        st.markdown("**맡는 서비스**")
        new_skills = []
        for code, lbl in SKILL_KO.items():
            a, b, c = st.columns([1.2, 1, 1.6], vertical_alignment="center")
            on = a.checkbox(lbl, value=code in have, key=f"sk_{wid}_{code}")
            vt = have.get(code, {}).get("valid_to")
            limited = b.toggle("자격 기한", value=bool(vt), key=f"lim_{wid}_{code}", disabled=not on)
            until = None
            if on and limited:
                until = c.date_input("기한", value=dt.date.fromisoformat(vt) if vt else dt.date(2026, 12, 31),
                                     key=f"until_{wid}_{code}", label_visibility="collapsed", format="YYYY.MM.DD")
            if on:
                new_skills.append({"code": code, "valid_to": until.isoformat() if until else None})
        st.divider()
        a, b, c = st.columns(3)
        max_h = a.number_input("하루 최대 근무(시간)", min_value=1.0, max_value=12.0, step=0.5,
                               value=float(int(p["max_work_minutes"]) / 60), key=f"max_{wid}", format="%.1f")
        transport = b.multiselect("이동수단", TRANSPORT, key=f"tr_{wid}",
                                  default=[t for t in p.get("transport_modes") or [] if t in TRANSPORT],
                                  help="기록용이에요. 이동시간은 대중교통 기준으로 계산해요.")
        region = c.text_input("권역", value=p.get("region") or "", key=f"rg_{wid}", help="기록용이에요.")
        active = st.toggle("활동 중", value=p.get("active", True), key=f"act_{wid}",
                           help="끄면 모든 날짜의 배정 후보에서 빠져요.")
        if st.button("저장", type="primary", key=f"save_info_{wid}"):
            _save({"skills": new_skills, "max_work_minutes": int(round(max_h * 60)), "active": active,
                   "transport_modes": transport, "region": region.strip(),
                   "contract": {**c_now, **ct.make(c_start, c_now.get("extended", False))}}, cur_week)

    # 주간 근무
    with t_week:
        picks = {}
        for d in DAYS:
            a, b = st.columns([0.4, 5], vertical_alignment="center")
            a.markdown(f"**{wr.WEEKDAY_KO[d]}**")
            picks[d] = b.segmented_control(wr.WEEKDAY_KO[d], [OFF, *wr.SLOT_ORDER], key=f"wk_{wid}_{d}",
                                           default=cur_week.get(str(d), OFF), label_visibility="collapsed") or OFF
        week = {str(d): v for d, v in picks.items() if v != OFF}
        total = wr.week_minutes(week)
        st.markdown(f"주 합계 **{_hours(total)}** / 최대 {week_max // 60}시간 "
                    + ("" if total <= week_max else ":red-badge[넘음]"))
        if st.button("근무 저장", type="primary", key=f"save_week_{wid}"):
            _save({}, week)

    # 날짜별 변경
    with t_day:
        dates = _dates()
        a, b = st.columns(2)
        s_date = a.selectbox("날짜", dates, key=f"shift_date_{wid}")
        cur = store.day_shifts(s_date).get(wid) or {}
        choice = b.selectbox("이날 근무", DAY_CHOICES, key=f"dc_{wid}_{s_date}")
        ds = de = None
        if choice == "직접 입력":
            a2, b2 = st.columns(2)
            ds = a2.time_input("시작", value=_t(cur.get("start_min", p["shift_start_min"])), step=600,
                               key=f"ds_{wid}_{s_date}")
            de = b2.time_input("끝", value=_t(cur.get("end_min", p["shift_end_min"])), step=600,
                               key=f"de_{wid}_{s_date}")
        if st.button("이날 근무 저장", type="primary", key=f"save_day_{wid}"):
            actor = _actor()
            if actor:
                row_in = {"worker_id": wid, "service_date": s_date, "off": choice == "휴무"}
                if choice in wr.SLOT_ORDER:
                    sh = wr.slot_shift(choice)
                    row_in.update(start_min=sh["shift_start_min"], end_min=sh["shift_end_min"],
                                  break_start_min=sh["break_start_min"], break_minutes=sh["break_minutes"])
                elif choice == "직접 입력":
                    s0, e0 = _mins(ds), _mins(de)
                    bm = wr.required_break(s0, e0)
                    row_in.update(start_min=s0, end_min=e0, break_start_min=wr.default_break_start(s0, e0, bm),
                                  break_minutes=bm)
                try:
                    store.upsert_shifts([row_in], actor=actor, source="화면", week_base={wid: _week_base(p)})
                except ValueError as e:
                    st.error(str(e))
                else:
                    st.success(f"{s_date} 근무를 저장했어요.")
                    _show_conflicts([s_date])
        mine = [x for x in store.all_shifts() if x["worker_id"] == wid]
        if mine:
            st.markdown("**바뀐 날짜**")
            st.dataframe(pd.DataFrame([{
                "날짜": x["service_date"],
                "근무": "휴무" if x["off"] else f"{_hhmm(x['start_min'])}~{_hhmm(x['end_min'])}",
                "휴게": "" if x["off"] else _break_text(x["break_start_min"], x["break_minutes"], x["start_min"], x["end_min"]),
                "처리자": x["actor"],
            } for x in mine]), hide_index=True, width="stretch")
            a, b = st.columns([3, 1], vertical_alignment="bottom")
            pick = a.selectbox("되돌릴 날짜", [x["service_date"] for x in mine], key=f"del_{wid}")
            if b.button("기본 근무로 되돌리기", key=f"del_btn_{wid}", width="stretch"):
                actor = _actor()
                if actor:
                    store.delete_shift(wid, pick, actor=actor)
                    st.rerun()

    # 일정(확정된 것만)
    with t_sched:
        conf_dates = [d for d in store.confirmed_dates() if any(c["worker_id"] == wid for c in store.confirmed(d))]
        if not conf_dates:
            st.info("아직 확정된 일정이 없어요. '돌봄·배정 승인'에서 승인하면 여기에 보여요.")
        else:
            from planner.baseline import _occupancy
            from planner.breaks import label as break_label
            from planner.data import load_day

            sd = st.selectbox("날짜", conf_dates, key=f"sched_date_{wid}")
            inst = load_day(DATA, sd, **store.day_inputs(sd))
            by_id = {r["request_id"]: r for r in inst.requests}
            wk = next((w for w in inst.workers if w["worker_id"] == wid), None)
            if wk is not None:
                st.caption(no_strike(f"근무 {_hhmm(wk['shift_start_min'])}~{_hhmm(wk['shift_end_min'])} · 휴게 {break_label(wk)}"))
            svc_ko = {"hospital_escort": "병원동행", "household_support": "가사지원"}
            out, missing = [], []
            for j in sorted((c for c in store.confirmed(sd) if c["worker_id"] == wid), key=lambda c: c["arrive_min"]):
                r = by_id.get(j["request_id"])
                if r is None:
                    missing.append(j["request_id"])
                    continue
                end, _ = _occupancy(r, inst.travel, int(j["arrive_min"]))
                out.append({"시간": f"{_hhmm(j['arrive_min'])}~{_hhmm(end) if end is not None else '?'}",
                            "서비스": svc_ko.get(r["service_type"], r["service_type"]),
                            "어르신": r["beneficiary_id"],
                            "병원 예약": _hhmm(r.get("appointment_min")) if r["service_type"] == "hospital_escort" else ""})
            st.dataframe(pd.DataFrame(out), hide_index=True, width="stretch")
            if missing:
                st.warning("요청 목록에 없는 확정 일정이 있어요(취소·변경 확인): " + ", ".join(missing))
