"""내 활동 기록 (2026-12-07) — 로그인한 사람이 남긴 처리 기록을 최근 것부터 보여 준다.

기록 자체는 고치지 않는다(누가 언제 무엇을 했는지 남기는 장부). 고칠 일이 있으면 그 일을 한 화면으로 가서 고치고,
고친 것도 새 기록으로 남는다. 로그인이 없으면(로컬 개발) '담당자'로 남은 기록을 보여 준다.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

from app._auth import current_actor  # noqa: E402
from app._names import elder_label, elder_names, worker_label, worker_names  # noqa: E402
from app._ui import page_css  # noqa: E402
from store import Store  # noqa: E402

page_css()
st.title("내 활동 기록")

# 기록 종류 → (쉬운 말, 고치러 갈 화면)
ACTION_KO = {
    "accept": ("배정 확정", "day_compare.py"),
    "reject": ("배정안 반려", "day_compare.py"),
    "release": ("확정 풀기", "day_compare.py"),
    "reset": ("그날 배정 되돌리기", "day_compare.py"),
    "event:cancel": ("취소 등록", "events.py"),
    "event:delay": ("지연 등록", "events.py"),
    "event:extend": ("연장 등록", "events.py"),
    "event:confirm": ("바뀐 일정 확정", "events.py"),
    "event:supersede": ("앞 일정 바꿈", "events.py"),
    "worker:profile": ("인력 정보 수정", "people.py"),
    "worker:register": ("인력 등록", "people.py"),
    "worker:shift": ("근무 입력", "people.py"),
    "worker:shift_delete": ("근무 지움", "people.py"),
    "place:add": ("출발 위치 등록", "people.py"),
    "applicant:import": ("지원자 불러오기", "applicants.py"),
    "applicant:update": ("지원자 정보 수정", "applicants.py"),
    "applicant:승인": ("지원자 승인", "applicants.py"),
    "applicant:보류": ("지원자 보류", "applicants.py"),
    "applicant:반려": ("지원자 반려", "applicants.py"),
    "import": ("자료 올리기", "request_intake.py"),
    "import:apply_change": ("올린 자료 반영", "request_intake.py"),
    "experiment": ("실험 실행", None),
}


def _kind(action: str) -> tuple[str, str | None]:
    if action in ACTION_KO:
        return ACTION_KO[action]
    if action.startswith("request:"):
        return f"요청 확인({action.split(':', 1)[1]})", "request_intake.py"
    return action, None


@st.cache_data(show_spinner=False)
def _req_owner(path: str, mtime: float) -> dict[str, str]:
    """요청 번호 → 어르신 번호(기본 가상 요청)."""
    df = pd.read_csv(path, usecols=["request_id", "beneficiary_id"], encoding="utf-8-sig")
    return dict(zip(df["request_id"].astype(str), df["beneficiary_id"].astype(str)))


store = Store()
me = current_actor()
rows = store.audit_by(me)
if not rows:
    st.info(f"{me}(으)로 남은 기록이 아직 없습니다.")
    st.stop()

_rq = ROOT / "data" / "processed" / "requests.csv"
owner = _req_owner(str(_rq), _rq.stat().st_mtime) if _rq.exists() else {}
en, wn = elder_names(store), worker_names(store)


def _target(r: dict) -> str:
    eid, et, d = str(r.get("entity_id") or ""), r.get("entity_type"), r.get("detail") or {}
    if et in ("assignment", "request"):
        who = elder_label(owner[eid], en) if eid in owner else eid
        w = d.get("worker_id")
        return f"{who} ← {worker_label(w, wn)}" if w else who
    if et == "worker":
        return worker_label(eid, wn)
    if et == "applicant":
        return "지원자"
    return eid


table = []
for r in rows:
    ko, _ = _kind(r["action"])
    table.append({"시각": str(r["at"])[:16].replace("T", " "), "한 일": ko, "대상": _target(r),
                  "운영일": r.get("service_date") or ""})
df = pd.DataFrame(table)

f1, f2 = st.columns([1, 2])
kinds = ["전체"] + sorted(df["한 일"].unique())
pick = f1.selectbox("한 일", kinds, key="my_kind")
view = df if pick == "전체" else df[df["한 일"] == pick]
f2.markdown(f"<div style='padding-top:2.1rem;color:#5b6475'>{me} · 기록 {len(view)}건</div>",
            unsafe_allow_html=True)

ev = st.dataframe(view, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
                  key="my_table", height=min(36 * (len(view) + 1) + 4, 560))
sel = ev.selection.rows if ev and ev.selection else []
if sel:
    r = rows[view.index[sel[0]]]
    ko, page = _kind(r["action"])
    with st.container(border=True):
        st.markdown(f"**{ko}** · {_target(r)} · {table[view.index[sel[0]]]['시각']}")
        if page:
            if st.button("이 기록 고치러 가기 →", type="primary", key="my_fix"):
                st.switch_page(page)
        else:
            st.caption("화면에서 고칠 수 없는 기록입니다.")
