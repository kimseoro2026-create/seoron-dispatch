"""서로ON 돌봄배정 AI — 화면 진입점.

Streamlit Cloud 의 Main file 은 이 파일(app/main.py)이다. 메뉴는 네 묶음이다.
  오늘 운영   오늘의 현황(status_board) · 돌봄 요청(request_intake: 요청 목록 + 양식 + 메모 + CSV)
              · 돌봄·배정 승인(day_compare) · 취소·지연 대응(events)
  인력        인력·근무(people: workers + worker_schedule) · 지원자 리스트(applicants)
  효과·리포트 효과 요약(effect_summary) · 부족 자원·비용(shortage_report) · 실험실(lab)
  설정        데이터 연결·출처(sources)
모든 화면 제목 줄 오른쪽 끝의 기관 이름은 여기서 한 번만 그린다.
시연에서 실제 운영 화면처럼 보이도록 상단 '가상 데이터' 배너는 두지 않는다(가상 자료라는 점은 시연 영상에서 말한다).
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import html

import streamlit as st
import streamlit.components.v1 as components

# 탭 아이콘 = 서로ON 로고(app/assets/favicon.png). 탭 제목은 아래 nav.run() 앞에서 "화면 이름 · 서로ON" 으로 바꾼다.
FAVICON = str(Path(__file__).resolve().parent / "assets" / "favicon.png")
st.set_page_config(page_title="서로ON 돌봄배정", page_icon=FAVICON, layout="wide")

# 배포 서버가 push 전의 planner·intake 모듈을 붙잡고 있으면 다시 읽는다(app/_fresh.py 참고)
from app._fresh import reload_stale  # noqa: E402

reload_stale(ROOT)

APP_DIR = Path(__file__).resolve().parent


def _page(name: str, title: str, icon: str, **kw):
    return st.Page(str(APP_DIR / name), title=title, icon=icon, **kw)


from app._auth import FIELD_HIDDEN, account_card, require_login, sidebar_account  # noqa: E402
from app._ui import inject_css  # noqa: E402

inject_css()
user = require_login()          # Secrets 에 아이디가 있으면 로그인 화면(없으면 지금처럼 바로 열림)
hidden = FIELD_HIDDEN if (user and user["mode"] == "field") else ()

# 시연 준비: 12/9 시연일 아침 운영 화면처럼 저장소를 한 번 채운다(app/_demo.py). 접속 저장소마다 한 번.
from app import _demo  # noqa: E402

if _demo.enabled() and not st.session_state.get("_demo_ready"):
    from store import Store as _DemoStore
    with st.spinner("시연 화면을 준비하는 중…"):
        _demo.ensure(_DemoStore())
    st.session_state["_demo_ready"] = True

menu = {
    "오늘 운영": [
        ("status_board.py", "오늘의 현황", ":material/home:", {"default": True}),
        ("care_progress.py", "돌봄 진행", ":material/schedule:", {}),
        ("request_intake.py", "돌봄 요청·접수", ":material/inbox:", {}),
        ("day_compare.py", "돌봄·배정 승인", ":material/event_available:", {}),
        ("events.py", "취소·지연 대응", ":material/sync_problem:", {}),
        ("activity_log.py", "처리 기록", ":material/receipt_long:", {}),
        ("my_activity.py", "내 활동 기록", ":material/history:", {"visibility": "hidden"}),   # 왼쪽 위 이름을 눌러 연다
    ],
    "어르신": [("elders.py", "어르신 명단", ":material/elderly:", {})],
    "인력": [("people.py", "인력·근무", ":material/group:", {}),
             ("applicants.py", "지원자 리스트", ":material/person_add:", {})],
    "효과·리포트": [
        ("effect_summary.py", "효과 요약", ":material/insights:", {}),
        ("shortage_report.py", "부족 자원·비용", ":material/payments:", {}),
        ("lab.py", "실험실", ":material/science:", {}),
    ],
    "설정": [("sources.py", "데이터 연결·출처", ":material/cable:", {})],
}
# 2026-12-07 화면 개편: 왼쪽 메뉴에는 '오늘 운영'·'인력'만 둔다. 아래 묶음은 화면 파일은 그대로 두고 메뉴에서만 뺀다.
# 2026-12-09 사용자 결정: '어르신' 묶음(어르신 명단)도 보이는 정보가 많아 일단 메뉴에서 뺀다(파일·테스트는 남김).
MENU_OFF = ("어르신", "효과·리포트", "설정")
pages = {g: [_page(f, t, i, **kw) for f, t, i, kw in items if f not in hidden]
         for g, items in menu.items() if g not in MENU_OFF and any(f not in hidden for f, *_ in items)}
nav = st.navigation(pages, expanded=True)     # 메뉴를 늘 모두 펼쳐 둔다(접힌 묶음 없음)


@st.fragment(run_every="30s")
def _live_popups() -> None:
    """어느 화면이든 오른쪽 아래 작은 알림 카드(1건씩). '확인'을 누르면 그 건이 사라지고 다음 건이 뜬다.

    초록: 연계 복지관에서 자동 접수된 돌봄 요청. 보라: 홈페이지 온라인으로 들어온 돌봄인력 신청(아직 처리 전).
    30초마다 다시 본다. 확인한 것은 이 브라우저 창(세션)에서만 기억한다(새로 열면 다시 뜬다).
    """
    from app._names import elder_names
    from app._received import CH_AUTO, PARTNER_NAME, applicant_html, is_online, item_html, received_on
    from app._today import today_str
    from store import Store

    store = Store()
    seen_r = st.session_state.setdefault("partner_seen", set())
    seen_w = st.session_state.setdefault("applicant_seen", set())
    reqs = [r for r in received_on(store, ROOT / "data" / "processed", today_str())
            if r["channel"] == CH_AUTO and r["request_id"] not in seen_r]
    apps = [a for a in store.applicants("대기") if is_online(a) and a["applicant_id"] not in seen_w]
    if not reqs and not apps:
        return

    def _page_of(title: str):
        return next((p for ps in pages.values() for p in ps if p.title == title), None)

    with st.container(key="pop_stack"):
        if apps:
            a0 = sorted(apps, key=lambda a: str(a.get("created_at") or ""))[-1]   # 가장 최근 1건
            with st.container(key="worker_pop"):
                if st.button("✕", key="wp_x", type="tertiary", help="닫기 · 지금 쌓인 신청 알림을 모두 닫음"):
                    seen_w.update(a["applicant_id"] for a in apps)      # 새 신청이 오면 다시 뜬다
                    st.rerun(scope="fragment")
                st.markdown("<div class='pp-h'>실시간 돌봄인력 신청 알림</div>"
                            "<div class='pp-f'>홈페이지 온라인 신청"
                            + (f" · 남은 알림 {len(apps) - 1}건" if len(apps) > 1 else "") + "</div>"
                            + applicant_html(a0), unsafe_allow_html=True)
                x, y = st.columns([1.3, 1], vertical_alignment="center", gap="small")
                go = _page_of("지원자 리스트")
                if go is not None and x.button("지원자 리스트로", key="wp_go", width="stretch"):
                    seen_w.add(a0["applicant_id"])
                    st.switch_page(go)
                if y.button("확인", key="wp_ok", type="primary", width="stretch"):
                    seen_w.add(a0["applicant_id"])
                    st.rerun(scope="fragment")
        if reqs:
            r = reqs[-1]          # 가장 최근에 들어온 1건
            with st.container(key="partner_pop"):
                if st.button("✕", key="pp_x", type="tertiary", help="닫기 · 지금 쌓인 요청 알림을 모두 닫음"):
                    seen_r.update(x["request_id"] for x in reqs)       # 새 요청이 오면 다시 뜬다
                    st.rerun(scope="fragment")
                st.markdown(f"<div class='pp-h'>실시간 돌봄요청 접수 알림</div>"
                            f"<div class='pp-f'>{r.get('partner') or PARTNER_NAME} 자동 접수"
                            + (f" · 남은 알림 {len(reqs) - 1}건" if len(reqs) > 1 else "") + "</div>"
                            + item_html(r, elder_names(store)), unsafe_allow_html=True)
                x, y = st.columns([1.3, 1], vertical_alignment="center", gap="small")
                go = _page_of("돌봄 요청·접수")
                if go is not None and x.button("돌봄 요청으로", key="pp_go", width="stretch"):
                    seen_r.add(r["request_id"])
                    st.session_state["req_list_goto"] = {"route": "자동"}     # 요청 목록에서 자동 접수만 보이게
                    st.switch_page(go)
                if y.button("확인", key="pp_ok", type="primary", width="stretch"):
                    seen_r.add(r["request_id"])
                    st.rerun(scope="fragment")


# 이 프로그램을 쓰는 기관 이름. 모든 화면 제목 줄 오른쪽 끝에 늘 보인다(가상 데이터라 '예시'를 붙인다).
ORG_NAME = "정조효 노인복지관(예시)"
if user:
    with st.sidebar, st.container(key="acct_top"):   # 왼쪽 바 맨 위: 누가 들어와 있는지
        account_card(user)
        # 계정 카드 높이는 왼쪽 바 폭에 따라 달라진다(좁으면 로그아웃이 아래 줄로). 그 높이를 재서
        # 메뉴('오늘 운영')를 카드 아래로 내린다(간격 = 묶음 아래 여백 52px + 18px = 70px, 메뉴 한 줄만큼 더 내림).
        # 스크립트는 바깥 화면에 심는다(이 작은 틀은 화면을 옮길 때 사라져 그 안의 타이머도 멈추기 때문).
        components.html("<script>(function(){const d=window.parent.document;if(d.getElementById('acct-gap'))return;"
                        "const s=d.createElement('script');s.id='acct-gap';s.textContent=\""
                        "setInterval(function(){const t=document.querySelector('.st-key-acct_top');"
                        "const n=document.querySelector('[data-testid=stSidebarNav]');if(!t||!n)return;"
                        "const cur=parseFloat(n.style.marginTop)||parseFloat(getComputedStyle(n).marginTop)||0;"
                        "const m=Math.max(0,Math.round(cur+t.getBoundingClientRect().bottom+18-n.getBoundingClientRect().top));"
                        "if(Math.abs(m-cur)>0.5||!n.style.marginTop)n.style.setProperty('margin-top',m+'px','important');},200);\";"
                        "d.head.appendChild(s);})();</script>", height=0)
with st.sidebar, st.container(key="org_bottom"):     # 왼쪽 바 맨 아래: 어느 기관인지
    import base64 as _b64                      # 서로-ON 로고(흰 그림, 투명 바탕) + 이름
    _logo = _b64.b64encode((Path(__file__).parent / "assets" / "seoron_logo.png").read_bytes()).decode()
    st.markdown("<link rel='stylesheet' href='https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/static/pretendard.min.css'>"
                f"<div class='so-org'><img src='data:image/png;base64,{_logo}' alt=''><span>서로-ON</span></div>",
                unsafe_allow_html=True)
    if user:                                   # 로그인 없이 여는 경우(로컬·계정 미설정)는 user 가 None
        sidebar_account(user)
if _demo.enabled():                            # 왼쪽 바 맨 아래 '시연 초기화'(시연 뒤 처음 화면으로)
    def _demo_reset() -> None:
        from store import Store as _S
        _demo.reset(_S())
        st.cache_data.clear()
        keep = {k: v for k, v in st.session_state.items() if str(k).startswith("auth")}   # 로그인은 그대로
        st.session_state.clear()
        st.session_state.update(keep)
        st.session_state["_demo_ready"] = True
        st.toast("시연 처음 화면으로 되돌렸습니다.")

    with st.sidebar, st.container(key="demo_reset"):
        with st.popover("시연 초기화", width="stretch"):
            st.caption("시연 중에 바꾼 확정·취소·지원자 처리·새 요청을 지우고 처음 화면으로 돌아갑니다.")
            st.button("처음 화면으로 되돌리기", type="primary", width="stretch", key="demo_reset_go",
                      on_click=_demo_reset)
st.markdown("<style>"
    # 화면마다 왼쪽 바에 넣는 설정(배정·승인의 '보기 설정' 등)은 메뉴 아래에 그대로 두고, 이 묶음만 메뉴 위 빈자리에 고정한다.
    "[data-testid='stSidebarContent'] {position:relative;}"
    "[data-testid='stSidebarUserContent'] {padding-bottom:6rem;}"
    ".st-key-demo_reset {order:9999;margin-top:1.5rem;}"          # 시연 초기화: 화면별 설정보다 아래, 맨 끝
    ".st-key-demo_reset button {border:1px dashed #b4b2a9 !important;background:transparent !important;}"
    ".st-key-demo_reset button p {font-size:0.82rem !important;color:#5b6475 !important;}"
    ".st-key-worker_pop, .st-key-partner_pop {position:relative;}"
    ".st-key-wp_x, .st-key-pp_x {position:absolute;top:4px;right:6px;width:auto !important;z-index:2;}"
    ".st-key-wp_x button, .st-key-pp_x button {min-height:0 !important;padding:0 4px !important;color:#8a93a6 !important;}"
    ".st-key-wp_x button p, .st-key-pp_x button p {font-size:0.9rem !important;}"
    ".st-key-wp_x button:hover p, .st-key-pp_x button:hover p {color:#1f2937 !important;}"
    ".st-key-org_bottom {position:fixed;bottom:56px;width:auto !important;z-index:5;}"
    "[data-testid='stSidebar'][data-collapsed='true'] .st-key-org_bottom {display:none;}"
    ".st-key-acct_top {position:absolute;top:44px;left:16px;right:16px;width:auto !important;z-index:5;gap:0;container-type:inline-size;padding-bottom:52px;}"
    # 계정 카드와 '오늘 운영' 사이에 메뉴 아래 선과 같은 줄(2026-12-09 사용자 요청)
    # 메뉴 묶음 사이 줄: '오늘 운영' 다음 묶음(어르신) 위에 계정 칸 아래와 같은 줄(2026-12-09 사용자 요청)
    "[data-testid='stSidebarNavItems'] > div:nth-child(2) {border-top:1px solid rgb(52,68,106) !important;margin-top:10px !important;padding-top:6px !important;}"
    ".st-key-acct_top::after {content:'';position:absolute;left:-6px;right:-6px;bottom:17px;border-top:1px solid rgb(52,68,106);}"
    ".st-key-acct_top .element-container:has(iframe), .st-key-acct_top [data-testid='stElementContainer']:has(iframe) {display:none;}"
    "[data-testid='stSidebarContent']:has(.st-key-acct_card) [data-testid='stSidebarNav'] {margin-top:72px;}"
    ".so-org {display:flex;align-items:center;gap:9px;margin:0 0 0 2px;}"
    ".so-org img {height:26px;width:auto;display:block;}"
    ".so-org span {font-family:'Pretendard',sans-serif;color:#fff;font-size:1.25rem;font-weight:700;letter-spacing:-0.01em;line-height:1;}"
    # 계정 카드: 안쪽 여백은 사방 12px로 같게. Streamlit 이 감싸는 칸의 남는 여백은 모두 없앤다.
    ".st-key-acct_card {background:#2b3a5c;border-radius:10px;padding:12px !important;gap:10px !important;flex-wrap:nowrap;align-items:center !important;}"
    ".st-key-acct_card > div {margin:0 !important;}"
    ".st-key-acct_card > div:first-child {flex:none;width:auto !important;}"
    ".st-key-acct_card [data-testid='stMarkdownContainer'], .st-key-acct_card [data-testid='stMarkdown'] {margin:0 !important;padding:0 !important;}"
    ".st-key-acct_card .st-key-acct_me {flex:1 1 auto;min-width:0;}"
    ".st-key-acct_card > [data-testid='stLayoutWrapper'] {flex:1 1 0 !important;min-width:0 !important;width:auto !important;}"   # 이름 칸이 최소 폭 때문에 아래 줄로 떨어지지 않게
    ".st-key-acct_card > div:last-child {flex:none;width:auto !important;}"
    ".st-key-acct_me {gap:3px !important;min-width:0;height:auto !important;}"
    ".st-key-acct_me > div {height:auto !important;margin:0 !important;min-width:0;}"
    ".st-key-acct_me button {min-height:0 !important;line-height:1.3;max-width:100%;}"
    ".st-key-acct_me [data-testid='stButton'] {display:flex;line-height:0;}"   # 단추를 감싼 칸의 위아래 남는 3px 없앰
    ".st-key-acct_card .st-key-acct_me button {border:none !important;padding:0 !important;justify-content:flex-start;background:transparent !important;}"
    ".st-key-acct_me button p {font-size:0.98rem !important;font-weight:700 !important;color:#fff !important;"
    "white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}"
    ".st-key-acct_me button div {min-width:0;max-width:100%;}"
    ".st-key-acct_me button:hover p {text-decoration:underline;}"
    ".st-key-acct_card .ac-av {width:36px;height:36px;flex:none;border-radius:50%;background:#cecbf6;color:#26215c;"
    "display:flex;align-items:center;justify-content:center;font-weight:800;}"
    ".st-key-acct_card .ac-sub {color:#aab4c8;font-size:0.75rem;line-height:1.3;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}"
    ".st-key-acct_card .st-key-auth_logout_top button {border:1px solid #8a96b0 !important;border-radius:6px !important;padding:2px 10px !important;"
    "min-height:0 !important;color:#e8ecf5 !important;white-space:nowrap;}"
    ".st-key-acct_card .st-key-auth_logout_top button p {font-size:0.75rem !important;color:#e8ecf5 !important;white-space:nowrap;}"
    # 왼쪽 바를 좁히면: 사진·이름은 첫 줄, 로그아웃은 둘째 줄에 카드 폭 가득. 글자는 줄여 쓰지 않고 길면 … 로 끝낸다.
    "@container (max-width: 236px) {"
    ".st-key-acct_card {flex-wrap:wrap !important;}"
    ".st-key-acct_card .st-key-acct_me {flex:1 1 0;}"
    ".st-key-acct_card > div:last-child {flex:1 0 100% !important;width:100% !important;}"
    ".st-key-acct_card .st-key-auth_logout_top button {width:100%;justify-content:center;padding:4px 10px !important;}"
    "}"
    "</style>", unsafe_allow_html=True)


# 각 화면 제목(h1) 줄의 오른쪽 끝에 붙인다. 화면마다 제목은 하나라 CSS 로 한 번에 넣는다.
st.markdown(
    "<style>[data-testid='stMainBlockContainer'] {padding-top:3.6rem;}"     # 위쪽 빈칸 줄이기(제목 윗부분이 잘리지 않을 만큼)
    # 오른쪽 위 Deploy·⋮ 메뉴만 숨긴다(2026-12-07 사용자 요청). 같은 줄에 있는 '왼쪽 바 다시 열기' 단추는 남긴다.
    "[data-testid='stAppDeployButton'], [data-testid='stMainMenu'] {display:none !important;}"
    # 모양(<style>)만 담은 빈 칸이 줄마다 띄움을 만들어 제목이 내려간다. 칸만 숨기고 모양은 그대로 적용된다.
    "[data-testid='stMainBlockContainer'] [data-testid='stElementContainer']:has([data-testid='stMarkdownContainer'] > style:only-child)"
    " {display:none;}"
    # 왼쪽 메뉴 글씨를 키운다(바 너비는 그대로)
    "[data-testid='stSidebarNav'] [data-testid='stSidebarNavLink'] span, [data-testid='stSidebarNav'] [data-testid='stSidebarNavLink'] p {font-size:1.15rem !important;}"
    "[data-testid='stSidebarNav'] [data-testid='stNavSectionHeader'], [data-testid='stSidebarNav'] header,"
    " [data-testid='stSidebarNav'] [data-testid='stNavSectionHeader'] span, [data-testid='stSidebarNav'] [data-testid='stNavSectionHeader'] p {font-size:1.05rem !important;font-weight:700 !important;}"
    # 묶음 이름('오늘 운영'·'인력')은 메뉴 글자와 구분되게 차분한 금색(2026-12-08)
    "[data-testid='stSidebarNav'] [data-testid='stNavSectionHeader'], [data-testid='stSidebarNav'] [data-testid='stNavSectionHeader'] *,"
    " [data-testid='stSidebarNav'] header, [data-testid='stSidebarNav'] header * {color:#d6b76a !important;}"
    "[data-testid='stSidebarNav'] [data-testid='stSidebarNavLink'] {padding-top:6px;padding-bottom:6px;}"
    # 새 자동 접수 알림 카드: 화면 오른쪽 아래에 떠 있다
    ".st-key-pop_stack {position:fixed;right:24px;bottom:24px;width:270px;z-index:1000;gap:10px !important;}"
    ".st-key-partner_pop, .st-key-worker_pop {background:#fff;border:2px solid #1d9e75;border-radius:12px;padding:12px 12px;"
    "box-shadow:0 8px 24px rgba(15,110,86,.18);gap:10px !important;}"
    # 돌봄인력 신청 알림은 보라색(돌봄 요청 초록과 구분)
    ".st-key-worker_pop {border-color:#534ab7;box-shadow:0 8px 24px rgba(83,74,183,.18);}"
    ".st-key-worker_pop .pp-h {font-size:0.92rem;font-weight:700;color:#26215c;}"
    ".st-key-worker_pop .pp-f {font-size:0.74rem;color:#5f5e5a;margin-top:1px;}"
    ".st-key-worker_pop .it {background:#f6f5ff;border-left:3px solid #534ab7;padding:5px 9px;margin-top:6px;}"
    ".st-key-worker_pop .tm {font-size:0.76rem;color:#534ab7;}"
    ".st-key-worker_pop .dd {font-size:0.76rem;color:#5f5e5a;}"
    ".st-key-worker_pop .nm {font-size:0.88rem;font-weight:700;color:#26215c;}"
    ".st-key-worker_pop [data-testid='stMarkdownContainer'] {padding-bottom:20px;}"
    ".st-key-worker_pop button [data-testid='stMarkdownContainer'] {padding-bottom:0 !important;}"
    ".st-key-worker_pop button {height:2.1rem;min-height:2.1rem !important;padding:0 8px !important;margin:0 !important;}"
    ".st-key-worker_pop [data-testid='stHorizontalBlock'] {margin:0 !important;}"
    ".st-key-worker_pop button p {font-size:0.8rem !important;white-space:nowrap;}"
    ".st-key-worker_pop button[kind='primary'] {background:#534ab7;border-color:#534ab7;}"
    ".st-key-partner_pop .pp-h {font-size:0.92rem;font-weight:700;color:#04342c;}"
    ".st-key-partner_pop .pp-f {font-size:0.74rem;color:#5f5e5a;margin-top:1px;}"
    ".st-key-partner_pop .it {background:#f4fbf8;border-left:3px solid #1d9e75;padding:5px 9px;margin-top:6px;}"
    ".st-key-partner_pop .tm, .st-key-partner_pop .dd {font-size:0.76rem;color:#0f6e56;}"
    ".st-key-partner_pop .nm {font-size:0.88rem;font-weight:700;color:#04342c;}"
    ".st-key-partner_pop .pp-more {font-size:0.78rem;color:#5f5e5a;margin-top:4px;}"
    ".st-key-partner_pop [data-testid='stMarkdownContainer'] {padding-bottom:20px;}"
    ".st-key-partner_pop button [data-testid='stMarkdownContainer'] {padding-bottom:0 !important;}"
    ".st-key-partner_pop button {height:2.1rem;min-height:2.1rem !important;padding:0 8px !important;margin:0 !important;}"
    ".st-key-partner_pop [data-testid='stHorizontalBlock'] {margin:0 !important;}"
    ".st-key-partner_pop button p {font-size:0.8rem !important;white-space:nowrap;}"
    "[data-testid='stMainBlockContainer'] h1 {padding-top:0.25rem;display:flex;align-items:center;justify-content:flex-start;"
    "gap:12px;flex-wrap:wrap;}"
    f"[data-testid='stMainBlockContainer'] h1::after {{content:'{ORG_NAME}';font-size:1.08rem;font-weight:700;"
    "color:#1f2937;white-space:nowrap;letter-spacing:0;margin-right:1.5rem;margin-left:auto;}"     # 오른쪽 끝에서 조금 띄움
    # 제목 줄(화면 이름 + 기관 이름)은 스크롤해도 맨 위에 고정한다(2026-12-08 사용자 요청).
    # 위쪽 60px 은 Streamlit 머리줄(왼쪽 바 다시 열기 단추 자리)이라 그 바로 아래에 붙인다.
    "[data-testid='stMainBlockContainer'] > [data-testid='stVerticalBlock'] > [data-testid='stElementContainer']:has(h1)"
    " {position:sticky;top:60px;z-index:900;background:#f3f5f9;box-shadow:0 0 0 100vmax #f3f5f9;clip-path:inset(0 -100vmax);}"
    "</style>",
    unsafe_allow_html=True,
)
_live_popups()
st.set_page_config(page_title=f"{nav.title} · 서로ON", page_icon=FAVICON)   # 탭: 예) 오늘의 현황 · 서로ON
nav.run()
