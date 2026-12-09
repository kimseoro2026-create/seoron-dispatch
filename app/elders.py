"""어르신 명단 (2026-12-09 사용자 요청) — 등록된 어르신을 한 화면에서 본다.

- 명단은 가상 권역 자료(beneficiaries.csv)와 요청 자료에서 온다. 모든 이름·번호는 가상이다.
- 이번 달 남은 시간 = 서비스별 월 한도(config) − 이번 달 확정 배정이 쓴 시간(저장소). 숫자는 계산에서만 나온다.
- 줄을 누르면 아래 카드에 보호자·연락처·최근 돌봄이 보인다. 연락처·보호자·이동·특이사항은 카드에서 고쳐 저장하고,
  마지막으로 고친 사람과 시각이 작게 남는다(저장소 elder_profiles · 처리 기록에도 남음).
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

from planner import work_rules as wr
from store import Store
from app._auth import current_actor  # noqa: E402
from app._contact import GUARDIAN, contact_popover, elder_info  # noqa: E402
from app._names import elder_label, elder_names, worker_label, worker_names  # noqa: E402
from app._today import today_str  # noqa: E402

DATA = ROOT / "data" / "processed"
SERVICE_KO = {"hospital_escort": "병원동행", "household_support": "가사지원"}
SHORT_KO = {"hospital_escort": "동행", "household_support": "가사"}
MOBILITY_KO = {"independent": "혼자 걸음", "walker": "보행 보조기", "wheelchair": "휠체어", "cane": "지팡이"}
KINDS = ["전체", "병원동행", "가사지원", "퇴원 2주 안", "남은 시간 적음"]
# 돌봄 때 주의할 점(담당자가 고름) — 자주 쓰는 것만 표시로 두고 나머지는 특이사항에 쓴다(2026-12-09 사용자 선택)
CAUTIONS = ["치매", "낙상 위험", "청력 약함", "복용 약 확인", "알레르기", "반려동물", "출입 방법 확인"]
CAUTION_COLOR = {"치매": ("#efeaf5", "#5d4a7a"), "낙상 위험": ("#f5ecea", "#8f5f55"), "알레르기": ("#f5ecea", "#8f5f55")}
LOW = 0.2                                  # 한도의 20% 미만이면 '남은 시간 적음'
_ss = st.session_state
store = Store()


@st.cache_data(show_spinner=False)
def _base(b_mtime: float, r_mtime: float, today: str) -> tuple[pd.DataFrame, dict[str, list[str]], dict[str, str]]:
    ben = pd.read_csv(DATA / "beneficiaries.csv", encoding="utf-8-sig", dtype={"beneficiary_id": str})
    req = pd.read_csv(DATA / "requests.csv", usecols=["beneficiary_id", "service", "service_date", "discharge_case",
                                                      "days_since_discharge"], encoding="utf-8-sig")
    svc = req.groupby("beneficiary_id")["service"].apply(lambda s: sorted(set(s))).to_dict()
    # 퇴원일 = 요청 날짜 − 퇴원 후 날수. 오늘까지 들어온 요청 중 가장 최근 퇴원(가상 자료)
    d = req[(req["discharge_case"] == True) & req["days_since_discharge"].notna()  # noqa: E712
            & (req["service_date"] <= today)].copy()
    d["dd"] = (pd.to_datetime(d["service_date"]) - pd.to_timedelta(d["days_since_discharge"], unit="D")).dt.strftime("%Y-%m-%d")
    dis = d.groupby("beneficiary_id")["dd"].max().to_dict()
    return ben, svc, dis


def _since(dd: str, today: str) -> int | None:
    try:
        return (pd.Timestamp(today) - pd.Timestamp(dd)).days
    except (ValueError, TypeError):
        return None


def _hours(m: int) -> str:
    h, mm = divmod(max(0, int(m)), 60)
    return f"{h}시간" + (f" {mm}분" if mm else "")


st.title("어르신 명단",
         help="등록된 어르신과 받는 서비스, 이번 달 남은 지원 시간, 최근·다음 돌봄을 봅니다. "
              "남은 시간은 서비스별 월 한도에서 이번 달 확정된 돌봄 시간을 뺀 값입니다.")
st.markdown("""<style>
.el-kp {border:1px solid #d8dbe2;border-radius:8px;background:#fff;padding:4px 12px;display:flex;align-items:baseline;gap:8px;
  white-space:nowrap;}
.el-kp .k {font-size:0.85rem;color:#5b6475;font-weight:600;}
.el-kp .v {font-size:1.15rem;font-weight:800;color:#1f2a44;line-height:1.5;}
.el-kp .v small {font-size:0.82rem;font-weight:700;color:#5b6475;margin-left:2px;}
div.st-key-el_card {border:1px solid #d8dbe2;border-radius:10px;background:#fff;padding:12px 16px;margin-top:6px;}
.el-dt {display:grid;grid-template-columns:96px 1fr 96px 1fr;gap:6px 12px;font-size:0.9rem;line-height:1.55;}
.el-dt span:nth-child(odd) {color:#8a93a3;white-space:nowrap;}
div.st-key-el_ct {gap:8px;}
div.st-key-el_ct button {min-height:0 !important;padding:2px 12px !important;}
.el-cl {display:flex;align-items:center;gap:6px;font-size:0.9rem;margin:2px 0 10px;flex-wrap:wrap;}
.el-cl > span:not(.el-cau) {color:#8a93a3;margin-right:2px;}
.el-cl i {color:#a9b1bd;font-style:normal;}
.el-cl b {color:#1f2a44;font-weight:600;}
.el-cau {border-radius:5px;padding:1px 8px;font-weight:700;font-size:0.8rem;}
.el-stamp {font-size:0.75rem;color:#8a93a3;text-align:right;margin-top:6px;}
</style>""", unsafe_allow_html=True)

b_path, r_path = DATA / "beneficiaries.csv", DATA / "requests.csv"
today = today_str()
ben, svc_of, dis_of = _base(b_path.stat().st_mtime, r_path.stat().st_mtime, today)
month = today[:7]
en, wn = elder_names(store), worker_names(store)
quota = wr.quota_minutes()
saved_all = store.elder_profiles()

conf = store.confirmed_all()
used: dict[tuple[str, str], int] = {}
last: dict[str, dict] = {}
nxt: dict[str, dict] = {}
hist: dict[str, list[dict]] = {}
for c in conf:
    b = c.get("beneficiary_id")
    if not b:
        continue
    if c["service_date"][:7] == month and c.get("quota_minutes"):
        used[(b, c["service_type"])] = used.get((b, c["service_type"]), 0) + int(c["quota_minutes"])
    if c["service_date"] <= today:
        last[b] = c
        hist.setdefault(b, []).append(c)
    elif b not in nxt:
        nxt[b] = c

rows, low_ids = [], set()
for _, x in ben.iterrows():
    b = x["beneficiary_id"]
    svcs = [s for s in svc_of.get(b, []) if s in quota]
    left = {s: quota[s] - used.get((b, s), 0) for s in svcs}
    if any(v < quota[s] * LOW for s, v in left.items()):
        low_ids.add(b)
    lc, nc = last.get(b), nxt.get(b)
    info = elder_info(b, saved_all.get(b) or {})
    dd = info["discharge_date"] or dis_of.get(b, "")
    ds = _since(dd, today) if dd else None
    rows.append({
        "어르신": elder_label(b, en),
        "본인 전화": info["phone"],
        "보호자": info["guardian_relation"],
        "보호자 전화": info["guardian_phone"],
        "주의": " · ".join(info["cautions"]),
        "퇴원": (f"{dd[5:].replace('-', '/')} · {ds}일째" if ds is not None and ds >= 0 else
               f"{dd[5:].replace('-', '/')} 예정" if dd else "-"),
        "받는 서비스": " · ".join(SERVICE_KO[s] for s in svcs) or "-",
        "이번 달 남은 시간": " · ".join(f"{SHORT_KO[s]} {_hours(v)}" for s, v in left.items()) or "-",
        "최근 돌봄": f"{lc['service_date'][5:].replace('-', '/')} {SERVICE_KO.get(lc['service_type'], '')}" if lc else "-",
        "다음 돌봄": nc["service_date"][5:].replace("-", "/") if nc else "-",
        "특이사항": info["note"] or "",
        "_id": b, "_svcs": svcs, "_since": ds if ds is not None else 9999, "_dd": dd,
    })
df = pd.DataFrame(rows)

# ── 숫자 카드 ──────────────────────────────────────────────────────────
month_ids = {c["beneficiary_id"] for c in conf if c["service_date"][:7] == month and c.get("beneficiary_id")}
today_ids = {c["beneficiary_id"] for c in conf if c["service_date"] == today and c.get("beneficiary_id")}
k = st.columns(5)
n_dis = int(((df["_since"] >= 0) & (df["_since"] <= 14)).sum())
for col, (lab, v) in zip(k, [("등록", len(df)), ("이번 달 돌봄 받음", len(month_ids)), ("오늘 돌봄", len(today_ids)),
                             ("퇴원 2주 안", n_dis), ("남은 시간 적음", len(low_ids))]):
    col.markdown(f"<div class='el-kp'><span class='k'>{lab}</span><span class='v'>{v}<small>명</small></span></div>",
                 unsafe_allow_html=True)
st.space("small")

# ── 거르기 ─────────────────────────────────────────────────────────────
with st.container(key="el_filter", horizontal=True, vertical_alignment="center"):
    _ss.setdefault("el_kind", KINDS[0])
    st.segmented_control("보기", KINDS, key="el_kind", label_visibility="collapsed")
    with st.container(width=240):
        q = st.text_input("찾기", key="el_q", placeholder="이름·번호·전화 찾기", label_visibility="collapsed")

view = df
kind = _ss.get("el_kind") or KINDS[0]
if kind in ("병원동행", "가사지원"):
    view = view[view["받는 서비스"].str.contains(kind)]
elif kind == "퇴원 2주 안":
    view = view[(view["_since"] >= 0) & (view["_since"] <= 14)].sort_values("_since")
elif kind == "남은 시간 적음":
    view = view[view["_id"].isin(low_ids)]
if q and q.strip():
    t = q.strip()
    view = view[view["어르신"].str.contains(t, regex=False) | view["_id"].str.contains(t, regex=False)
                | view["본인 전화"].str.contains(t, regex=False) | view["보호자 전화"].str.contains(t, regex=False)]
if view.empty:
    st.info("고른 조건에 맞는 어르신이 없습니다.")
    st.stop()

show = view.drop(columns=["_id", "_svcs", "_since", "_dd"])
ev = st.dataframe(show, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
                  key=f"el_table|{kind}", height=min(36 * (len(show) + 1) + 4, 520),
                  column_config={"어르신": st.column_config.TextColumn(width=130),
                                 "본인 전화": st.column_config.TextColumn(width=120),
                                 "보호자": st.column_config.TextColumn(width=70),
                                 "보호자 전화": st.column_config.TextColumn(width=120),
                                 "주의": st.column_config.TextColumn(width=150),
                                 "퇴원": st.column_config.TextColumn(width=110),
                                 "받는 서비스": st.column_config.TextColumn(width=140),
                                 "이번 달 남은 시간": st.column_config.TextColumn(width=180),
                                 "최근 돌봄": st.column_config.TextColumn(width=120),
                                 "다음 돌봄": st.column_config.TextColumn(width=80),
                                 "특이사항": st.column_config.TextColumn(width=220)})
sel = ev.selection.rows if ev and ev.selection else []

# ── 고른 어르신 카드: 보기 / 수정·저장 ────────────────────────────────
def _edit_on(bid: str) -> None:
    _ss["el_edit"] = bid


def _edit_off() -> None:
    _ss.pop("el_edit", None)


if sel:
    row = view.iloc[sel[0]]
    b = row["_id"]
    x = ben[ben["beneficiary_id"] == b].iloc[0]
    name = elder_label(b, en).split("(")[0]
    sv = saved_all.get(b) or {}
    info = elder_info(b, sv)
    mob = info["mobility"] or str(x["mobility"])
    recent = [f"{c['service_date'][5:].replace('-', '/')} {worker_label(c['worker_id'], wn).split('(')[0]} 돌보미"
              for c in reversed(hist.get(b, [])[-3:])]
    use_txt = " · ".join(f"{SERVICE_KO[s_]} {_hours(quota[s_])} 중 {_hours(used.get((b, s_), 0))} 씀"
                         for s_ in row["_svcs"]) or "-"
    stamp = (f"마지막 수정 {html.escape(sv['_actor'])} · {sv['_updated_at'][5:16].replace('-', '/').replace('T', ' ')}"
             if sv else "수정 기록 없음 · 처음 등록된 값")
    editing = _ss.get("el_edit") == b
    with st.container(key="el_card"):
        with st.container(key="el_ct", horizontal=True, vertical_alignment="center"):
            st.markdown(f"**{html.escape(name)} 어르신** <span style='color:#8a93a3'>{html.escape(b)}</span>",
                        unsafe_allow_html=True)
            contact_popover(f"{name} 어르신", "elder", b, elder_label(b, en), key=f"el_ct_{b}")
            st.space("stretch")
            if not editing:
                st.button("수정", key="el_edit_btn", on_click=_edit_on, args=(b,))
        if editing:
            with st.form(key=f"el_form_{b}", border=False):
                c1, c2, c3 = st.columns(3)
                ph = c1.text_input("본인 전화", info["phone"])
                rels = GUARDIAN + ([info["guardian_relation"]] if info["guardian_relation"] not in GUARDIAN else [])
                rel = c2.selectbox("보호자", rels, index=rels.index(info["guardian_relation"]))
                gph = c3.text_input("보호자 전화", info["guardian_phone"])
                mobs = list(MOBILITY_KO)
                mo = c1.selectbox("이동", mobs, index=mobs.index(mob) if mob in mobs else 0,
                                  format_func=lambda m: MOBILITY_KO[m])
                cau = c2.multiselect("주의", CAUTIONS, default=[c for c in info["cautions"] if c in CAUTIONS],
                                     placeholder="고르기")
                try:
                    _dd0 = dt.date.fromisoformat(row["_dd"]) if row["_dd"] else None
                except ValueError:
                    _dd0 = None
                ddv = c3.date_input("퇴원일", value=_dd0, format="YYYY-MM-DD")
                note = st.text_area("특이사항", info["note"], height="content",
                                    placeholder="집 출입 방법, 반려동물, 복용 약, 연락 잘 되는 시간 등")
                f1, f2, _ = st.columns([1, 1, 6])
                ok = f1.form_submit_button("저장", type="primary", width="stretch")
                f2.form_submit_button("취소", on_click=_edit_off, width="stretch")
            if ok:
                try:
                    store.save_elder_profile(b, {"phone": ph, "guardian_relation": rel, "guardian_phone": gph,
                                                 "mobility": mo, "note": note, "cautions": "·".join(cau),
                                                 "discharge_date": ddv.isoformat() if ddv else ""},
                                           actor=current_actor())
                except ValueError as e:
                    st.error(str(e))
                else:
                    _edit_off()
                    st.rerun()
        else:
            chips = "".join(f"<span class='el-cau' style='background:{CAUTION_COLOR.get(c, ('#eef1f5', '#4a5870'))[0]};"
                            f"color:{CAUTION_COLOR.get(c, ('#eef1f5', '#4a5870'))[1]}'>{html.escape(c)}</span>"
                            for c in info["cautions"])
            st.markdown(f"<div class='el-cl'><span>주의</span>{chips or '<i>없음</i>'}"
                        f"<span style='margin-left:18px'>퇴원</span><b>{html.escape(row['퇴원'])}</b></div>",
                        unsafe_allow_html=True)
            items = [("본인 전화", info["phone"]), ("보호자", f"{info['guardian_relation']} · {info['guardian_phone']}"),
                     ("사는 곳", f"{x['dong']} (가상)"), ("이동", MOBILITY_KO.get(mob, mob)),
                     ("받는 서비스", row["받는 서비스"]), ("이번 달", use_txt),
                     ("주 담당", f"{worker_label(x['primary_worker_id'], wn).split('(')[0]} 돌보미"
                                if isinstance(x["primary_worker_id"], str) else "-"),
                     ("최근 돌봄", " · ".join(recent) or "-"), ("다음 돌봄", row["다음 돌봄"]),
                     ("특이사항", info["note"] or "-")]
            st.markdown("<div class='el-dt'>" + "".join(f"<span>{k_}</span><span>{html.escape(str(v))}</span>"
                                                       for k_, v in items) + "</div>", unsafe_allow_html=True)
        st.markdown(f"<div class='el-stamp'>{stamp}</div>", unsafe_allow_html=True)
