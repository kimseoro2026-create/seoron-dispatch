"""돌봄 요청 목록에서 한 건을 펼쳤을 때 보이는 요청 카드(2026-12-08 사용자 요청).

서비스마다 칸이 다르다: 병원동행(병원·예약 시각·체류시간) / 가사지원(필요시간).
빈 필수 칸은 '확인 필요'로 표시한다(자료 확인 필요 요청).
값은 저장된 요청에서 그대로 가져온다. 상담 메모로 들어온 요청만 '원문 근거'가 있다(AI가 근거로 쓴 구간).
"""
from __future__ import annotations

import html
from pathlib import Path

import pandas as pd
import streamlit as st

from intake.schema import BLOCKING_BY_SERVICE, BLOCKING_COMMON, FIELD_LABELS, from_minutes

SERVICE_KO = {"hospital_escort": "병원동행", "household_support": "가사지원"}
CARD_PREFIX = "카드-"
ESCORT_ROWS = ("beneficiary_id", "service_type", "service_date", "earliest_start", "latest_start",
               "hospital_name", "appointment_time", "hospital_stay_minutes")
HOUSEHOLD_ROWS = ("beneficiary_id", "service_type", "service_date", "earliest_start", "latest_start",
                  "service_minutes")
# 값이 있을 때만. 진료과·이동 도구·귀가·요청한 사람·연락처는 요청 접수 양식에서 적는 기록용 칸(배정 계산에 안 씀).
EXTRA_ROWS = ("department", "mobility_aid", "return_trip", "mobility_note", "requester", "contact",
              "planned_discharge_date", "actual_discharge_date")
# 카드에서는 서비스에 맞는 짧은 이름으로 보여 준다(메모 검토 화면의 긴 설명 대신).
SHORT = {"beneficiary_id": "어르신", "service_type": "서비스", "service_date": "돌봄하는 날",
         "hospital_stay_minutes": "병원에 머무는 시간", "service_minutes": "필요한 시간", "appointment_time": "병원 예약 시각",
         "mobility_note": "이동할 때 알아 둘 점", "department": "진료과", "mobility_aid": "이동 도구",
         "return_trip": "귀가", "requester": "요청한 사람", "contact": "연락받을 번호",
         "planned_discharge_date": "퇴원 예정일", "actual_discharge_date": "실제 퇴원일",
         "earliest_start": "시작 가능 시각", "latest_start": "늦어도 시작할 시각"}
SHORT_BY_SERVICE = {"hospital_escort": {"earliest_start": "댁에서 나설 수 있는 시각", "latest_start": "늦어도 댁에서 나설 시각"},
                    "household_support": {"earliest_start": "시작 가능 시각", "latest_start": "늦어도 시작할 시각"}}


@st.cache_data(show_spinner=False)
def _base(path: str, mtime: float) -> dict[str, dict]:
    df = pd.read_csv(path, dtype={"request_id": str, "beneficiary_id": str, "hospital_id": str})
    return {r["request_id"]: r for r in df.to_dict("records")}


@st.cache_data(show_spinner=False)
def _hospital_names(data_dir: str) -> dict[str, str]:
    out = {}
    for name in ("hospitals_wide.csv", "hospitals.csv"):      # 권역 목록이 이긴다(뒤에 덮어씀)
        p = Path(data_dir) / name
        if p.exists():
            df = pd.read_csv(p, dtype={"hospital_id": str}, usecols=["hospital_id", "name"])
            out.update(dict(zip(df["hospital_id"], df["name"])))
    return out


def _num(v):
    try:
        if v is None or (isinstance(v, float) and pd.isna(v)) or str(v).strip() == "":
            return None
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _hm(v) -> str | None:
    m = _num(v)
    return None if m is None else from_minutes(m)


def _hospital(store, data_dir: Path, hid) -> str | None:
    if hid is None or (isinstance(hid, float) and pd.isna(hid)) or str(hid).strip() == "":
        return None
    hid = str(hid).removeprefix("HOSP:")
    for p in store.places():
        if p["kind"] == "hospital" and str(p["item_id"]) == hid:
            return p["name"]
    return _hospital_names(str(data_dir)).get(hid, hid)


def request_fields(store, data_dir: Path, request_id: str) -> tuple[dict, dict]:
    """(값, 원문 근거). 값은 FIELD 이름 → 화면 글자(없으면 None)."""
    vals: dict[str, str | None] = {}
    ev: dict[str, str] = {}
    if request_id.startswith(CARD_PREFIX):            # 상담 메모·요청 접수 양식으로 넣은 요청
        cid = request_id[len(CARD_PREFIX):]
        for key in store.card_review_keys():
            h = store.card_review(key)
            if str(h["card_id"]) != cid:
                continue
            for f, v in (h["final"] or {}).items():
                vals[f] = None if v in (None, "") else str(v)
            for f, x in (h["extracted"] or {}).items():
                if isinstance(x, dict) and x.get("evidence_span"):
                    ev[f] = str(x["evidence_span"])
            break
        if vals.get("hospital_stay_minutes"):
            vals["hospital_stay_minutes"] = f"{vals['hospital_stay_minutes']}분"
        if vals.get("service_minutes"):
            vals["service_minutes"] = f"{vals['service_minutes']}분"
        if vals:
            return vals, ev

    q = next((x for x in store.requests() if x["request_id"] == request_id), None)
    if q is not None:                                  # 저장소 요청(CSV 가져오기·연계 복지관·취소 지연 등)
        p = q["payload"] or {}
        vals = {"beneficiary_id": p.get("beneficiary_id"), "service_type": p.get("service_type"),
                "service_date": q["service_date"], "earliest_start": _hm(p.get("earliest_start_min")),
                "latest_start": _hm(p.get("latest_start_min")),
                "hospital_name": _hospital(store, data_dir, p.get("hospital_node") or p.get("hospital_id")),
                "appointment_time": _hm(p.get("appointment_min")),
                "hospital_stay_minutes": f"{_num(p.get('hospital_stay_min'))}분" if _num(p.get("hospital_stay_min")) else None,
                "service_minutes": f"{_num(p.get('service_minutes'))}분" if _num(p.get("service_minutes")) else None,
                "mobility_note": p.get("mobility_note"),
                "actual_discharge_date": p.get("actual_discharge_date"),
                "planned_discharge_date": p.get("planned_discharge_date")}
        return vals, ev

    f = Path(data_dir) / "requests.csv"
    r = _base(str(f), f.stat().st_mtime).get(request_id) if f.exists() else None
    if r is not None:                                  # 기본 가상 요청 자료
        vals = {"beneficiary_id": r["beneficiary_id"], "service_type": r["service"], "service_date": r["service_date"],
                "earliest_start": _hm(r.get("time_window_start_min")), "latest_start": _hm(r.get("time_window_end_min")),
                "hospital_name": _hospital(store, data_dir, r.get("hospital_id")),
                "appointment_time": _hm(r.get("appointment_min")),
                "hospital_stay_minutes": f"{_num(r.get('hospital_stay_min'))}분" if _num(r.get("hospital_stay_min")) else None,
                "service_minutes": f"{_num(r.get('service_duration_min'))}분" if _num(r.get("service_duration_min")) else None}
    return vals, ev


def card_html(vals: dict, ev: dict, *, elder: str | None = None) -> str:
    """서비스에 맞는 칸만 담은 표. 필수 칸이 비면 '확인 필요'."""
    service = vals.get("service_type")
    rows = ESCORT_ROWS if service == "hospital_escort" else HOUSEHOLD_ROWS if service == "household_support" \
        else BLOCKING_COMMON
    rows = list(rows) + [f for f in EXTRA_ROWS if vals.get(f)]
    need = set(BLOCKING_BY_SERVICE.get(service, BLOCKING_COMMON))
    has_ev = bool(ev)
    head = "<tr><th>항목</th><th>값</th><th>상태</th>" + ("<th>원문 근거</th>" if has_ev else "") + "</tr>"
    body = []
    for f in rows:
        v = vals.get(f)
        if f == "beneficiary_id" and v and elder:
            v = elder
        elif f == "service_type" and v:
            v = SERVICE_KO.get(v, v)
        ok = bool(v)
        state = ("<span class='rc-ok'>정상</span>" if ok
                 else ("<span class='rc-chk'>확인 필요</span>" if f in need else "<span class='rc-ok'>-</span>"))
        label = (SHORT_BY_SERVICE.get(service, {}).get(f) or SHORT.get(f) or FIELD_LABELS.get(f, f))             + (" *" if f in need else "")
        body.append(f"<tr><td class='lb'>{html.escape(label)}</td><td class='v'>{html.escape(str(v)) if v else ''}</td>"
                    f"<td>{state}</td>" + (f"<td class='ev'>{html.escape(ev.get(f, ''))}</td>" if has_ev else "")
                    + "</tr>")
    return f"<table class='rc-tb'>{head}{''.join(body)}</table>"


CSS = """<style>
.rc-tb {width:100%;border-collapse:collapse;font-size:0.88rem;margin-top:6px;}
.rc-tb th {text-align:left;font-weight:600;color:#5b6475;background:#f6f7f9;padding:7px 10px;border-bottom:1px solid #e6e8ee;}
.rc-tb td {padding:7px 10px;border-bottom:1px solid #eef0f3;color:#1f2937;vertical-align:top;}
.rc-tb td.lb {color:#374151;width:34%;white-space:nowrap;}
.rc-tb td.v {font-weight:600;}
.rc-tb td.ev {color:#5b6475;}
.rc-ok {color:#1f2937;}
.rc-chk {background:#faeeda;color:#633806;border-radius:6px;padding:1px 7px;font-weight:600;}
.rc-hd {display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:0.95rem;}
.rc-hd .id {color:#5b6475;font-size:0.82rem;}
.rc-hd .nm {font-weight:700;color:#1f2937;}
.rc-foot {font-size:0.78rem;color:#6b7383;margin-top:6px;}
</style>"""
