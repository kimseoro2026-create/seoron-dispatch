"""돌봄인력 웹 신청 페이지 (2026-12-09) — 로그인 없이, 한 화면에 질문 하나씩 넘기며 지원한다.

본 앱(app/main.py)과 따로 띄운다. 로그인 화면을 거치지 않게 하려는 것이다.
    로컬:   streamlit run app/apply.py --server.port 8502
    서버:   ... --server.port 8502 --server.baseUrlPath apply  (Caddy 가 /apply 를 이쪽으로 넘김, docs/naver_server_deploy.md)

순서는 실제 구글 폼과 같다: 시작(모집 안내) → 모집공고 확인 → 자격 → 이름 → 전화번호 → 활동 지역 → 요일 → 시간
→ 개인정보 동의·제출 → 접수 완료. 문구는 intake/web_inbox.py 에 구글 폼에서 그대로 옮겨 두었다.
답은 구글 폼 응답과 같은 꼴로 바꿔 공용 수신함(intake/web_inbox.py)에 쌓고, 지원자 리스트가 1분 안에 '확인 대기'로 불러온다.
자격 판정·승인은 하지 않는다(복지사가 직접 확인). 접수 뒤에는 입력한 내용을 다시 보여 주지 않는다.
"""
from __future__ import annotations

import html
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from intake import web_inbox as wi
from intake.applicants import normalize_phone
from planner import work_rules as wr

st.set_page_config(page_title="돌봄인력 지원 · 서로ON", page_icon=str(Path(__file__).resolve().parent / "assets" / "favicon.png"),
                   layout="centered")

BLUE = "#2a78d6"
st.markdown(f"""<style>
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="stToolbar"],
[data-testid="stHeader"], [data-testid="stDecoration"] {{display:none;}}
.stApp {{background:#ffffff; word-break:keep-all;}}
.block-container {{max-width:500px; padding-top:2.4rem; padding-bottom:3rem;}}
.st-key-hp {{position:absolute; left:-9999px; height:0; overflow:hidden;}}
.ap-bar {{height:6px; background:#edf1f7; border-radius:99px; overflow:hidden; margin:4px 0 6px;}}
.ap-bar > div {{height:100%; background:{BLUE}; border-radius:99px; transition:width .3s;}}
.ap-count {{font-size:.8rem; color:#8a94a6; text-align:right; margin-bottom:28px;}}
.ap-q {{font-size:1.6rem; font-weight:700; line-height:1.35; color:#191f28; letter-spacing:-0.02em; margin:0 0 8px;}}
.ap-sub {{font-size:.95rem; color:#6b7684; line-height:1.5; margin:0 0 22px;}}
.ap-hero {{font-size:2.5rem; margin:28px 0 10px;}}
.ap-chip {{display:inline-block; background:#eef4fc; color:{BLUE}; font-weight:600; font-size:.8rem;
  padding:4px 10px; border-radius:99px; margin-bottom:14px;}}
.ap-list {{background:#f7f9fc; border-radius:14px; padding:6px 16px; margin:4px 0 18px;}}
.ap-row {{display:flex; justify-content:space-between; gap:12px; padding:11px 0; border-bottom:1px solid #edf1f7;
  font-size:.95rem;}}
.ap-row:last-child {{border-bottom:none;}}
.ap-row span:first-child {{color:#8a94a6; flex:none;}}
.ap-row span:last-child {{color:#191f28; font-weight:600; text-align:right;}}
.ap-notice {{font-size:.85rem; color:#4e5968; line-height:1.6;}}
.ap-items {{background:#f7f9fc; border-radius:14px; padding:4px 16px; margin:0 0 18px;}}
.ap-items div {{display:flex; gap:10px; padding:11px 0; border-bottom:1px solid #edf1f7; font-size:.93rem;
  color:#333d4b; line-height:1.5;}}
.ap-items div:last-child {{border-bottom:none;}}
.ap-items b {{color:{BLUE}; flex:none;}}
.ap-intro {{font-size:.9rem; color:#4e5968; line-height:1.65; margin:0 0 18px;}}
.ap-box {{background:#f7f9fc; border-radius:14px; padding:16px 18px; margin:0 0 12px; font-size:.92rem;
  color:#4e5968; line-height:1.65;}}
.ap-box .t {{font-size:.8rem; font-weight:700; color:{BLUE}; margin-bottom:6px;}}
.ap-box.warn {{background:#fff8e6;}}
.ap-box.warn .t {{color:#b26a00;}}
.ap-org {{font-size:.95rem; font-weight:600; color:#333d4b; line-height:1.55; margin:0 0 18px;}}
[class*="st-key-nt_"] {{background:#f7f9fc; border:1.5px solid transparent; border-radius:12px; padding:12px 14px;
  margin-bottom:-6px;}}
[class*="st-key-nt_"]:has(input:checked) {{background:#e8f3ff; border-color:{BLUE};}}
[class*="st-key-nt_"] label p {{font-size:.95rem; line-height:1.55; color:#333d4b;}}
.ap-cnt {{font-size:.9rem; color:#6b7684; text-align:center; margin:14px 0 8px;}}
.ap-cnt b {{color:{BLUE};}}
.ap-group {{font-size:.85rem; font-weight:700; color:#6b7684; margin:14px 0 6px;}}
.ap-notice b {{color:#191f28;}}
.ap-done {{text-align:center; margin-top:12vh;}}
.ap-done .ic {{width:72px; height:72px; border-radius:50%; background:#e8f3ff; color:{BLUE}; font-size:2.2rem;
  display:flex; align-items:center; justify-content:center; margin:0 auto 22px;}}
.ap-foot {{font-size:.75rem; color:#b0b8c1; text-align:center; margin-top:26px;}}
/* 입력 칸·선택 단추를 손가락으로 누르기 좋게 크게 */
[data-testid="InputInstructions"] {{display:none;}}   /* 입력 칸 안 "Press Enter…" 글자 숨김 */
[data-testid="stTextInput"] input {{font-size:1.15rem; padding:14px 14px; background:#fff;}}
[data-testid="stTextInput"] > div > div {{border-radius:12px; background:#fff; border:1.5px solid #d1d6db;}}
[data-testid="stTextInput"] > div > div:focus-within {{border-color:{BLUE};}}
[data-testid="stButtonGroup"] button {{min-height:50px; min-width:58px; padding:0 18px; border-radius:12px;
  background:#f2f4f6; border:1.5px solid transparent; color:#333d4b;}}
[data-testid="stButtonGroup"] button p {{font-size:1rem; font-weight:500; white-space:normal; text-align:left;}}
[data-testid="stButtonGroup"] button {{height:auto; padding-top:12px; padding-bottom:12px;}}
[data-testid="stButtonGroup"] button div {{overflow:visible; text-overflow:clip;}}
.ap-list.stack .ap-row {{flex-direction:column; gap:2px;}}
.ap-list.stack .ap-row span:last-child {{text-align:left;}}
[data-testid="stButtonGroup"] button[data-testid="stBaseButton-pillsActive"] {{background:#e8f3ff;
  border-color:{BLUE}; color:{BLUE};}}
[data-testid="stButtonGroup"] button[data-testid="stBaseButton-pillsActive"] p {{font-weight:700;}}
/* 하나만 고르는 질문: 세로로 큰 카드, 누르면 바로 다음 */
[class*="st-key-opt_"] button {{justify-content:flex-start; min-height:64px; padding:0 20px; background:#f2f4f6;
  border:1.5px solid transparent; color:#191f28;}}
[class*="st-key-opt_"] button p {{font-size:1.05rem; font-weight:600;}}
[class*="st-key-opt_"] button[kind="primary"] {{background:#e8f3ff; border-color:{BLUE}; color:{BLUE};}}
.stButton button, [data-testid="stFormSubmitButton"] button {{min-height:52px; border-radius:12px; font-size:1.05rem;
  font-weight:600;}}
.st-key-back button {{min-height:32px; padding:0; color:#6b7684; font-weight:500;}}
</style>""", unsafe_allow_html=True)

SLOT_NAMES = list(wr.SLOT_ORDER)                         # 앱 근무 규정: 오전·오후·종일·단축종일 (config region.yaml)


def _slot_text(name: str) -> str:
    """'단축종일' → '단축종일 09:00~16:30'."""
    a, b = wr.slots()[name]
    return f"{name} {a // 60:02d}:{a % 60:02d}~{b // 60:02d}:{b % 60:02d}"
QUAL_CHOICES = {q: q for q in wi.QUAL_OPTIONS}          # 구글 폼 선택지 그대로
ANYWHERE = "상관없음"
STEPS = ["notice", "quals", "name", "phone", "area", "days", "slot", "confirm"]
TOTAL = len(STEPS)


@st.cache_data(show_spinner=False)
def _dongs() -> list[str]:
    return sorted(pd.read_csv(ROOT / "data" / "processed" / "beneficiaries.csv", usecols=["dong"])["dong"].unique())


ss = st.session_state
ss.setdefault("ap_step", -1)            # -1 = 시작 화면, 0~7 = 질문, 8 = 접수 완료
ap = ss.setdefault("ap", {})


def go(step: int) -> None:
    ss["ap_step"] = step
    ss.pop("ap_err", None)
    if step == -1:
        ss.pop("w_start", None)


ALL = "전체"


def all_pills(label: str, options: list[str], key: str, default: list[str]) -> list[str]:
    """여러 개 고르는 단추 맨 앞에 '전체'를 둔다. '전체'를 누르면 모두 고르고, 다시 누르면 모두 푼다.
    하나씩 다 고르면 '전체'도 저절로 켜지고, 하나라도 빼면 꺼진다. 돌려주는 값에 '전체'는 없다."""
    prev_key = f"{key}__prev"

    def _sync() -> None:
        cur, prev = ss.get(key) or [], ss.get(prev_key) or []
        if ALL in cur and ALL not in prev:
            new = [ALL, *options]
        elif ALL in prev and ALL not in cur:
            new = []
        else:
            picked = [x for x in options if x in cur]
            new = ([ALL] if len(picked) == len(options) else []) + picked
        ss[key] = new

    kw = {}
    if key not in ss:
        d = [x for x in options if x in default]
        kw["default"] = ([ALL] if d and len(d) == len(options) else []) + d
    v = st.pills(label, [ALL, *options], selection_mode="multi", key=key, on_change=_sync,
                 label_visibility="collapsed", **kw)
    ss[prev_key] = list(v or [])
    return [x for x in (v or []) if x != ALL]


def header(i: int, q: str, sub: str = "") -> None:
    if st.button("‹ 이전", key="back", type="tertiary"):
        go(i - 1)
        st.rerun()
    st.markdown(f"<div class='ap-bar'><div style='width:{(i + 1) / TOTAL * 100:.0f}%'></div></div>"
                f"<div class='ap-count'>{i + 1} / {TOTAL}</div><div class='ap-q'>{q}</div>"
                + (f"<div class='ap-sub'>{sub}</div>" if sub else "<div style='height:14px'></div>"),
                unsafe_allow_html=True)


def error_line() -> None:
    if msg := ss.get("ap_err"):
        st.markdown(f"<div style='color:#e5484d;font-size:.9rem;margin:-4px 0 10px'>{html.escape(msg)}</div>",
                    unsafe_allow_html=True)


def next_button(label: str = "다음") -> bool:
    return st.button(label, key="next", type="primary", width="stretch")


def text_step(i: int, field: str, q: str, sub: str, placeholder: str, check, max_chars: int) -> None:
    """글자를 적는 질문. Enter 로도 넘어간다(form)."""
    header(i, q, sub)
    with st.form(f"f_{field}", border=False):
        v = st.text_input(q, value=ap.get(field, ""), placeholder=placeholder, max_chars=max_chars,
                          key=f"w_{field}", label_visibility="collapsed")
        error_line()
        ok = st.form_submit_button("다음", type="primary", width="stretch")
    if ok:
        v, err = check(v)
        if err:
            ss["ap_err"] = err
        else:
            ap[field] = v
            go(i + 1)
        st.rerun()


def _check_name(v: str):
    v = " ".join(v.split())
    return v, ("성함을 적어 주세요" if not v else None)


def _check_phone(v: str):
    p = normalize_phone(v)
    return (p or v), (None if p else "010으로 시작하는 휴대폰 번호를 적어 주세요")


def choice_step(i: int, field: str, q: str, sub: str, options: list[str], multi: bool, empty_msg: str) -> None:
    header(i, q, sub)
    v = st.pills(q, options, selection_mode="multi" if multi else "single", default=ap.get(field),
                 key=f"w_{field}", label_visibility="collapsed")
    if field == "area" and v and ANYWHERE in v and len(v) > 1:     # '어디든'과 동을 같이 고르면 '어디든'만
        v = [ANYWHERE]
    st.markdown("<div style='height:18px'></div>", unsafe_allow_html=True)
    error_line()
    if next_button():
        if not v:
            ss["ap_err"] = empty_msg
        else:
            ap[field] = v
            go(i + 1)
        st.rerun()


def answers() -> dict:
    area = ap.get("area") or []
    return {"notice": [t for t in wi.NOTICE_ITEMS if t in (ap.get("notice_items") or [])] if ap.get("notice") else [],
            "quals": [QUAL_CHOICES[q] for q in ap.get("quals") or []],
            "name": ap.get("name", ""), "phone": ap.get("phone", ""),
            "area": ANYWHERE if ANYWHERE in area else ", ".join(area),
            "week_slots": {d: v for d, v in (ap.get("week") or {}).items() if d in (ap.get("days") or [])},
            "consent": bool(ap.get("consent"))}


step = ss["ap_step"]

# ── 시작: 구글 폼 머리 안내 그대로 ─────────────────────────────────────
if step == -1:
    st.markdown(
        "<div class='ap-hero'>🤝</div><div class='ap-chip'>돌봄제공인력 인력풀 등재 모집</div>"
        f"<div class='ap-q'>{wi.FORM_TITLE}</div>"
        f"<div class='ap-org'>{html.escape(wi.FORM_INTRO[0])}</div>"
        f"<div class='ap-box'><div class='t'>모집 안내</div>{html.escape(wi.FORM_INTRO[1])}</div>"
        f"<div class='ap-box warn'><div class='t'>인력풀 등록은 채용이 아니에요</div>{html.escape(wi.FORM_INTRO[2])}</div>"
        f"<div class='ap-sub' style='margin:6px 0 0'>{html.escape(wi.FORM_INTRO[3])}</div>",
        unsafe_allow_html=True)
    st.markdown("<div class='ap-sub' style='margin:14px 0 8px'>내용을 확인 하셨다면, 체크해 주세요. "
                "체크하면 다음으로 넘어가요.</div>", unsafe_allow_html=True)
    with st.container(key="nt_start"):
        st.checkbox("모집 안내를 확인했어요", key="w_start", on_change=lambda: go(0) if ss.get("w_start") else None)
    st.markdown("<div class='ap-foot'>서로ON · 시연용 페이지예요. 실제 개인정보를 넣지 마세요.</div>",
                unsafe_allow_html=True)

# ── 1. 모집공고 확인: 8가지를 하나씩 체크, 모두 체크해야 다음 ─────────────
elif step == 0:
    header(0, "모집공고 내용을<br>확인해 주세요", "하나씩 읽고 체크해 주세요. 모두 체크하면 다음으로 넘어가요.")
    prev = set(ap.get("notice_items") or [])
    checked = []
    for i, item in enumerate(wi.NOTICE_ITEMS):
        with st.container(key=f"nt_{i}"):
            if st.checkbox(item, value=item in prev, key=f"w_nt_{i}"):
                checked.append(item)
    done = len(checked) == len(wi.NOTICE_ITEMS)
    st.markdown(f"<div class='ap-cnt'><b>{len(checked)}</b> / {len(wi.NOTICE_ITEMS)} 확인</div>", unsafe_allow_html=True)
    ap["notice_items"] = checked
    if st.button("다음", key="next", type="primary", width="stretch", disabled=not done):
        ap["notice"] = True
        go(1)
        st.rerun()

elif step == 1:
    choice_step(1, "quals", "자격조건을 골라 주세요", "해당하는 것을 모두 골라 주세요.",
                list(QUAL_CHOICES), True, "하나 이상 골라 주세요")

elif step == 2:
    text_step(2, "name", "성함을 알려 주세요", "", "성함", _check_name, 30)

elif step == 3:
    text_step(3, "phone", "전화번호를 알려 주세요", "숫자만 누르면 '-'는 저절로 들어가요.", "010-0000-0000", _check_phone, 13)
    # 입력 칸에 숫자를 칠 때마다 010-1234-5678 꼴로 바꾼다. 휴대폰에서는 숫자 자판이 뜬다.
    # (Streamlit 입력 칸은 React 가 값을 들고 있어서, 값을 바꾼 뒤 input 이벤트를 다시 보내야 제출 값에도 반영된다.)
    components.html("""<script>(function(){
const w=window.parent, document=w.document, HTMLInputElement=w.HTMLInputElement, Event=w.Event;
function fmt(v){const n=v.replace(/\\D/g,'').slice(0,11);
  if(n.length<4)return n; if(n.length<8)return n.slice(0,3)+'-'+n.slice(3);
  return n.slice(0,3)+'-'+n.slice(3,n.length-4)+'-'+n.slice(-4);}
const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;
function apply(el){const f=fmt(el.value); if(f!==el.value){set.call(el,f); el.dispatchEvent(new Event('input',{bubbles:true}));}}
setInterval(function(){const el=document.querySelector('.st-key-w_phone input'); if(!el||el.dataset.hy)return;
  el.dataset.hy='1'; el.setAttribute('inputmode','numeric'); el.setAttribute('autocomplete','tel');
  el.addEventListener('input',function(){apply(el);}); apply(el);},200);
})();</script>""", height=0)   # main.py 와 같은 방식(바깥 화면에 심는다)

# ── 5. 활동가능지역: 근무지역(북부권·동부권)에서 고르기 ─────────────────
elif step == 4:
    header(4, "어디에서<br>활동할 수 있나요?", "행정동을 모두 골라 주세요. '전체'를 누르면 한 번에 골라져요.")
    prev = ap.get("area") or []
    any_ = st.pills("상관없음", [ANYWHERE], selection_mode="multi", default=[x for x in prev if x == ANYWHERE],
                    key="w_any", label_visibility="collapsed")
    st.markdown("<div class='ap-group'>동부권</div>", unsafe_allow_html=True)
    east = all_pills("동부권", wi.AREA_EAST, "w_east", prev)
    st.markdown("<div class='ap-group'>북부권</div>", unsafe_allow_html=True)
    north = all_pills("북부권", wi.AREA_NORTH, "w_north", prev)
    st.markdown("<div style='height:18px'></div>", unsafe_allow_html=True)
    error_line()
    if next_button():
        v = [ANYWHERE] if any_ else [*east, *north]
        if not v:
            ss["ap_err"] = "활동할 수 있는 곳을 골라 주세요"
        else:
            ap["area"] = v
            go(5)
        st.rerun()

elif step == 5:
    header(5, "근무가능요일을<br>모두 골라 주세요", "평일 모두 되면 '전체'를 눌러 주세요.")
    v = all_pills("근무가능요일", list(wi.DAY_OPTIONS), "w_days", ap.get("days") or [])
    st.markdown("<div style='height:18px'></div>", unsafe_allow_html=True)
    error_line()
    if next_button():
        if not v:
            ss["ap_err"] = "하루 이상 골라 주세요"
        else:
            ap["days"] = v
            go(6)
        st.rerun()

elif step == 6:
    header(6, "요일마다 가능한 시간을<br>골라 주세요", "요일별로 달라도 괜찮아요.")
    week = dict(ap.get("week") or {})
    days = [d for d in wi.DAY_OPTIONS if d in (ap.get("days") or [])]
    for d in days:
        st.markdown(f"<div class='ap-group'>{d}요일</div>", unsafe_allow_html=True)
        v = st.pills(f"{d}요일", SLOT_NAMES, selection_mode="single", default=week.get(d), format_func=_slot_text,
                     key=f"w_slot_{d}", label_visibility="collapsed")
        if v:
            week[d] = v
        else:
            week.pop(d, None)
    week = {d: week[d] for d in days if d in week}
    ap["week"] = week
    st.markdown("<div style='height:18px'></div>", unsafe_allow_html=True)
    error_line()
    if next_button():
        missing = [d for d in days if d not in week]
        if missing:
            ss["ap_err"] = f"{'·'.join(missing)}요일 시간을 골라 주세요"
        else:
            go(7)
        st.rerun()

# ── 8. 개인정보 동의·제출 ───────────────────────────────────────────────
elif step == 7:
    header(7, "개인정보 수집 및 이용에<br>동의해 주세요", "미동의 시 지원할 수 없어요.")
    st.markdown("<div class='ap-list stack'>" + "".join(
        f"<div class='ap-row'><span>{k}</span><span>{html.escape(v)}</span></div>" for k, v in wi.CONSENT_NOTICE)
        + "</div>", unsafe_allow_html=True)
    consent = st.checkbox(wi.CONSENT_TEXT, value=ap.get("consent", False), key="w_consent")
    a = answers()
    with st.expander("내가 쓴 답 확인하기"):
        rows = [("자격", " · ".join(ap.get("quals") or [])), ("성함", ap.get("name", "")),
                ("전화번호", ap.get("phone", "")), ("활동 지역", a["area"]),
                *[(f"{d}요일", _slot_text(v)) for d, v in a["week_slots"].items()]]
        st.markdown("<div class='ap-list'>" + "".join(
            f"<div class='ap-row'><span>{k}</span><span>{html.escape(v)}</span></div>" for k, v in rows) + "</div>",
            unsafe_allow_html=True)
    with st.container(key="hp"):          # 사람 눈에는 안 보이는 칸. 채워져 있으면 자동 제출로 보고 버린다.
        trap = st.text_input("홈페이지", key="hp_url", label_visibility="collapsed")
    error_line()
    if st.button("제출", key="submit", type="primary", width="stretch"):
        ap["consent"] = consent
        if not consent:
            ss["ap_err"] = "개인정보 수집 및 이용에 동의해야 지원할 수 있어요"
            st.rerun()
        if not trap.strip():               # 자동 제출은 저장하지 않고 접수된 것처럼만 보인다
            try:
                wi.submit(answers(), _dongs())
            except ValueError as e:
                ss["ap_err"] = str(e).split(" / ")[0]
                st.rerun()
        ss["ap"] = {}
        go(8)
        st.rerun()

# ── 접수 완료 ───────────────────────────────────────────────────────────
else:
    st.markdown("<div class='ap-done'><div class='ic'>✓</div><div class='ap-q'>지원서를 받았어요</div>"
                "<div class='ap-sub'>담당자가 자격을 확인한 뒤<br>연락드릴게요. 감사합니다.</div></div>",
                unsafe_allow_html=True)
    if st.button("처음으로", key="again", type="secondary", width="stretch"):
        go(-1)
        st.rerun()
