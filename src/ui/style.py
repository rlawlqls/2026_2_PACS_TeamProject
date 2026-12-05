"""공통 테마·공용 UI 헬퍼 (A만 수정, TEAM_CONTRACT §2·§7).

디자인 방향: "쓰기 쉬운 업무 시스템" — Pretendard 글꼴, 숫자는 고정폭, 알약형 버튼,
연회색 배경 위 흰 패널. 탭 담당자는 Streamlit 기본 위젯(st.button, st.image 등)을
그대로 쓰면 아래 CSS가 자동으로 적용된다. 필요한 헬퍼가 없으면 A에게 요청한다.

- 주 버튼: st.button("검토 완료", type="primary")  → 진한 파랑 알약
- 일반 버튼: st.button("취소")                     → 연한 파랑 알약
- 상태 배지: st.markdown(style.status_badge(case["status"]), unsafe_allow_html=True)
"""

import html
import logging
from pathlib import Path
from uuid import uuid4

import streamlit as st
import streamlit.components.v1 as components

from src.errors import (
    AppError,
    NotFoundError,
    PermissionDeniedError,
    StateConflictError,
    StorageError,
    ValidationError,
)

logger = logging.getLogger(__name__)

APP_NAME = "영상 품질 자동 점검"

_NAV_SCREENS = {"list", "case", "work", "register", "batch", "users", "password"}
_CASE_SCREENS = {"case", "work"}
_HISTORY = components.declare_component(
    "browser_history", path=str(Path(__file__).with_name("browser_history"))
)
_SELECTION_KEYS = ("selected_case_id", "selected_image_id")


def sync_navigation() -> str:
    """브라우저 기록을 현재 세션의 화면과 선택에 연결한다.

    URL에는 화면 이름만 쓴다. 케이스와 영상은 기존 조회 권한 검사를 거치며,
    기록에 대응하는 선택 값은 Python 세션 안에만 보관한다.
    """
    state = st.session_state
    if "_nav_history" not in state:
        state["_nav_history"] = {
            "scope": uuid4().hex, "entries": [], "current": None, "seen": None,
        }
    history = state["_nav_history"]
    screen = state.get("nav_screen", "list")
    if screen not in _NAV_SCREENS:
        screen = "list"
    selection = tuple(state.get(key) for key in _SELECTION_KEYS) if screen in _CASE_SCREENS else (None, None)
    snapshot = (screen, *selection)
    entries = history["entries"]
    current = history["current"]
    if current is None or entries[current] != snapshot:
        current = history["current"] = len(entries)
        entries.append(snapshot)

    event = _HISTORY(scope=history["scope"], entry=current, screen=screen, key="pacs_browser_history")
    if not isinstance(event, dict) or event.get("scope") != history["scope"]:
        return screen
    event_id, entry = event.get("id"), event.get("entry")
    if not isinstance(event_id, str) or event_id == history["seen"]:
        return screen
    history["seen"] = event_id
    if type(entry) is not int or not 0 <= entry < len(entries) or entry == current:
        return screen

    history["current"] = entry
    state["nav_screen"], *selection = entries[entry]
    for key, value in zip(_SELECTION_KEYS, selection):
        if value is None:
            state.pop(key, None)
        else:
            state[key] = value
    st.rerun()

# 예외 메시지가 비어 있을 때 보여 줄 기본 한국어 안내
_DEFAULT_ERROR_MESSAGES = {
    ValidationError: "입력값을 확인해 주세요.",
    NotFoundError: "요청한 케이스나 영상을 찾을 수 없습니다.",
    PermissionDeniedError: "권한이 없거나 로그인이 필요합니다.",
    StateConflictError: "현재 상태에서는 이 작업을 할 수 없습니다.",
    StorageError: "저장소 처리 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.",
}

_ROLE_LABELS = {"registrar": "접수 담당", "reviewer": "검토 담당", "admin": "관리자"}

# 업무 상태(§6.2) → (화면 표시, 배지 색). 자동 점검 결과(needs_check)와는 다른 값이다.
STATUS_LABELS = {
    "registered": ("접수", "gray"),
    "assigned": ("배정", "blue"),
    "reviewing": ("검토 중", "blue"),
    "needs_review": ("재검토 요청", "orange"),
    "completed": ("완료", "green"),
}

_PRETENDARD_CSS = (
    "https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/"
    "dist/web/variable/pretendardvariable-dynamic-subset.min.css"
)

_GLOBAL_CSS = f"""
<style>
@import url("{_PRETENDARD_CSS}");

:root {{
  --pacs-blue: #1264A3;
  --pacs-blue-dark: #075287;
  --pacs-blue-bg: #E9F3FC;
  --pacs-text: #192B3B;
  --pacs-muted: #657789;
  --pacs-border: #DCE4EB;
  --pacs-orange: #A85D10;
  --pacs-orange-bg: #FFF3DF;
  --pacs-green: #19744C;
  --pacs-green-bg: #E5F6ED;
  --pacs-image-bg: #131B24;
  --pacs-action-w: 170px;   /* 오른쪽 버튼 한 칸 폭 (헤더·목록·진행 단계 줄 공통) */
}}

/* 글꼴: Pretendard (연결 안 되면 시스템 글꼴), 숫자는 고정폭으로 자리 맞춤 */
html, body, .stApp, .stApp *:not(code):not(pre):not(svg):not(path) {{
  font-family: "Pretendard Variable", Pretendard, -apple-system, BlinkMacSystemFont,
               "Apple SD Gothic Neo", "Malgun Gothic", sans-serif;
}}
.stApp {{ font-variant-numeric: tabular-nums; }}

/* 화면 폭을 꽉 채운다 (영상을 크게 보기 위해 최대 폭 제한 없음) */
/* 위·양옆 여백을 같은 2rem으로 맞춘다. Streamlit 기본 상단 바(메뉴가 빠져 비어 있음)는 숨긴다. */
.block-container {{ padding: 2rem 2rem 3rem; max-width: 100%; }}
[data-testid="stHeader"], [data-testid="stDecoration"] {{ display: none; }}
/* 이 CSS를 넣는 빈 칸이 맨 위 자리를 차지하지 않게 한다 */
.element-container:has(> .stMarkdown style) {{ display: none; }}

/* 브라우저 뒤로 가기 기록 컴포넌트(#114, sync_navigation)는 보이지 않는 칸이다. Streamlit 1.32가 처음 보낸
   높이 0을 무시해 iframe이 150px로 남으므로(#118), 칸을 흐름에서 빼서 헤더 아래에 빈 자리가 생기지 않게 한다.
   (display:none이 아니라 크기 0이라 iframe 안의 스크립트는 그대로 동작한다) */
.element-container:has(> iframe[title="src.ui.style.browser_history"]) {{
  position: absolute !important; width: 0 !important; height: 0 !important; overflow: hidden; margin: 0; padding: 0;
}}

/* 상단 헤더 바 */
.pacs-header {{
  display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
  background: #FFFFFF; border: 1px solid var(--pacs-border); border-radius: 12px;
  padding: 12px 18px; margin-bottom: 14px;
}}
.pacs-logo {{
  width: 34px; height: 34px; border-radius: 9px; background: var(--pacs-blue);
  color: #FFFFFF; display: grid; place-items: center; font-weight: 700; font-size: 18px;
}}
.pacs-title {{ font-size: 17px; font-weight: 700; letter-spacing: -0.3px; }}
.pacs-pill {{
  font-size: 11px; background: #EEF1F4; color: #536271; border-radius: 999px; padding: 3px 10px;
}}
.pacs-pill.dev {{ background: var(--pacs-orange-bg); color: var(--pacs-orange); font-weight: 600; }}
.pacs-grow {{ flex: 1; }}
.pacs-user {{ font-weight: 650; }}
.pacs-role {{ color: var(--pacs-muted); font-size: 13px; margin-left: 4px; }}
.pacs-who {{ white-space: nowrap; }}
.pacs-row-head {{ font-size: 12px; color: #697B8D; font-weight: 600; }}
/* 흰 카드 패널 (style.card()): 표시용 빈 칸으로 그 카드만 골라 흰 바탕을 준다 */
.element-container:has(.pacs-card-mark) {{ display: none; }}
.stApp [data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"] > .element-container .pacs-card-mark) {{
  background: #FFFFFF; border-color: var(--pacs-border) !important; border-radius: 12px;
}}
/* 목록 한 줄: 아래 구분선, 세로 가운데 정렬 */
[data-testid="stHorizontalBlock"]:has(.pacs-row-cell) {{
  align-items: center; border-top: 1px solid #EDF1F4; padding-top: 8px; margin-top: -4px;
}}
.pacs-row-cell {{ line-height: 1.45; }}
/* 목록 칸의 글자 상자: Streamlit 마크다운의 아래 여백(-16px) 때문에 글자가 줄 높이 밖으로 삐져나가
   줄 가운데보다 13px 아래에 그려진다 → 여백을 0으로 해 글자·배지·[열기]가 모두 줄 가운데에 오게 한다 */
[data-testid="stHorizontalBlock"]:has(.pacs-row-cell) [data-testid="stMarkdownContainer"],
[data-testid="stHorizontalBlock"]:has(.pacs-row-cell) [data-testid="stMarkdownContainer"] p {{ margin-bottom: 0 !important; }}
/* 케이스 상세: 제목 줄과 진행 단계 */
.pacs-detail-head {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }}
.pacs-detail-title {{ font-size: 20px; font-weight: 700; }}
.stApp ol.pacs-steps {{ list-style: none; margin: 4px 0 8px; padding: 0 !important; display: flex; gap: 8px;
                      flex-wrap: wrap; }}
.stApp ol.pacs-steps li.pacs-step {{ margin: 0 !important; padding: 6px 14px !important; white-space: nowrap; width: auto;
             border-radius: 8px; font-size: 13px; border: 1px solid #BECBD7; background: #FFFFFF; color: var(--pacs-muted); }}
.stApp ol.pacs-steps li.pacs-step.now {{ border-color: var(--pacs-blue); background: var(--pacs-blue-bg); color: var(--pacs-blue-dark); }}
.stApp ol.pacs-steps li.pacs-step.done {{ border-color: var(--pacs-green); background: var(--pacs-green-bg); color: var(--pacs-green); }}
/* 오른쪽 버튼 줄 (앱 헤더·목록 제목·진행 단계 줄): 버튼 칸을 같은 폭으로 고정해 위아래 줄의 버튼이 줄을 맞춘다.
   첫 칸(제목·단계)이 남는 폭을 모두 쓴다. 표시: app_header()의 .pacs-app-header 또는 action_row()의 .pacs-actions-mark.
   (로그인 화면의 로고 줄 .pacs-header에는 적용하지 않는다) */
[data-testid="stHorizontalBlock"]:has(.pacs-app-header),
[data-testid="stHorizontalBlock"]:has(> [data-testid="column"] .pacs-actions-mark) {{ align-items: center; }}
[data-testid="stHorizontalBlock"]:has(.pacs-app-header) > [data-testid="column"]:first-child,
[data-testid="stHorizontalBlock"]:has(> [data-testid="column"] .pacs-actions-mark) > [data-testid="column"]:first-child {{
  flex: 1 1 0 !important; width: auto !important; min-width: 0;
}}
[data-testid="stHorizontalBlock"]:has(.pacs-app-header) > [data-testid="column"]:not(:first-child),
[data-testid="stHorizontalBlock"]:has(> [data-testid="column"] .pacs-actions-mark) > [data-testid="column"]:not(:first-child) {{
  flex: 0 0 var(--pacs-action-w) !important; width: var(--pacs-action-w) !important; min-width: var(--pacs-action-w);
}}
[data-testid="stHorizontalBlock"]:has(.pacs-app-header) button p,
[data-testid="stHorizontalBlock"]:has(> [data-testid="column"] .pacs-actions-mark) button p {{ white-space: nowrap; }}
.element-container:has(.pacs-actions-mark) {{ display: none; }}
/* 진행 단계 줄: 단계 칸의 위아래 여백을 없애 오른쪽 버튼과 세로 가운데를 맞춘다 */
[data-testid="stHorizontalBlock"]:has(> [data-testid="column"] .pacs-actions-mark) ol.pacs-steps {{ margin: 0 !important; }}
[data-testid="stHorizontalBlock"]:has(> [data-testid="column"] .pacs-actions-mark):has(ol.pacs-steps) > [data-testid="column"]:not(:first-child) button {{
  margin-top: 16px;   /* 단계 칸(마크다운)의 아래 여백만큼 내려 가운데를 맞춘다 (Chrome에서 측정) */
}}
/* 헤더 옆 비밀번호 변경·로그아웃: 헤더 블록과 같은 흰 바탕·테두리·높이 */
[data-testid="stHorizontalBlock"]:has(.pacs-app-header) .pacs-header {{ margin-bottom: 0; min-height: 60px; box-sizing: border-box; }}
/* 헤더 블록의 마크다운 칸에 붙는 아래 여백(-16px)을 없애 칸 높이가 60px이 되게 한다 → 버튼(60px)과 위·아래 선이 맞는다 */
[data-testid="stHorizontalBlock"]:has(.pacs-app-header) [data-testid="stMarkdownContainer"] {{ margin-bottom: 0 !important; }}
[data-testid="stHorizontalBlock"]:has(.pacs-app-header) > [data-testid="column"]:not(:first-child) button {{
  height: 60px;
  background: #FFFFFF; border: 1px solid var(--pacs-border); border-radius: 12px;
  color: var(--pacs-text); font-weight: 600;
}}
[data-testid="stHorizontalBlock"]:has(.pacs-app-header) > [data-testid="column"]:not(:first-child) button:hover {{
  border-color: var(--pacs-blue); color: var(--pacs-blue);
}}
/* 나란한 흰 카드 두 개(케이스 화면: 영상과 정보 · 할 수 있는 작업)는 높이를 맞춘다.
   칸(column)은 이미 같은 높이로 늘어나므로, 칸 안의 블록들이 그 높이를 채우고 카드가 남는 높이를 가져간다. */
[data-testid="stHorizontalBlock"]:has(> [data-testid="column"] > [data-testid="stVerticalBlockBorderWrapper"] > div > [data-testid="stVerticalBlock"] > [data-testid="stVerticalBlockBorderWrapper"] > div > [data-testid="stVerticalBlock"] > .element-container .pacs-card-mark) > [data-testid="column"] {{
  & > [data-testid="stVerticalBlockBorderWrapper"],
  & > [data-testid="stVerticalBlockBorderWrapper"] > div,
  & > [data-testid="stVerticalBlockBorderWrapper"] > div > [data-testid="stVerticalBlock"] {{ height: 100%; }}
  & > [data-testid="stVerticalBlockBorderWrapper"] > div > [data-testid="stVerticalBlock"] > [data-testid="stVerticalBlockBorderWrapper"] {{
    flex: 1 1 auto;
  }}
}}

/* 케이스 화면: 두 카드가 화면 아래까지 내려오고(아래 여백 = 양옆 여백 2rem), 안의 영상·글자도 그만큼 크게 */
/* 주의: 카드 안에만 적용한다 — 표시를 '바로 그 카드의 칸'에서 찾는다 (바깥 화면 전체에 걸리지 않게) */
.block-container:has(.pacs-case-page) {{
  padding-bottom: 2rem;
  /* 바깥 칸들의 배치 방식은 그대로 두고(바꾸면 맨 위 여백이 달라짐), 원래 세로 칸(flex)인 본문 블록에만 최소 높이를 준다 */
  & > [data-testid="stVerticalBlockBorderWrapper"] > div > [data-testid="stVerticalBlock"] {{ min-height: calc(100vh - 4rem); }}
  /* Streamlit의 가로 줄은 기본이 flex: 1 1 auto라 남는 높이를 헤더·단계 줄까지 나눠 가진다 → 두 카드 줄만 늘린다 */
  & > [data-testid="stVerticalBlockBorderWrapper"] > div > [data-testid="stVerticalBlock"] > [data-testid="stHorizontalBlock"] {{ flex: 0 0 auto; }}
  & > [data-testid="stVerticalBlockBorderWrapper"] > div > [data-testid="stVerticalBlock"] > [data-testid="stHorizontalBlock"]:has(.pacs-case-info) {{ flex: 1 1 auto; }}
}}
.pacs-card-title {{ font-size: 1.2rem; font-weight: 700; margin-bottom: 4px; }}
/* 영상은 칸 폭과 화면 높이 중 작은 쪽에 맞춘다 (카드 밖으로 넘치지 않게) */
/* 검은 틀(stImage, 안쪽 여백 8px)의 폭을 정하고 영상은 그 틀을 채운다 → 틀과 영상 크기가 같다 */
[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"] > .element-container .pacs-case-info) [data-testid="stImage"] {{
  flex: 0 0 auto !important; box-sizing: border-box; width: min(100%, calc(100vh - 396px)) !important; min-width: 200px;   /* 396 = 헤더·제목·단계 줄·카드 여백 (#118 반영 후 측정) */
}}
/* 카드 위에 안내 줄(재검토 요청 경고, 배정·검토 시작 결과)이 있으면 그 높이(약 70px)만큼 영상을 줄인다 */
.block-container:has(.pacs-case-page):has(> [data-testid="stVerticalBlockBorderWrapper"] > div > [data-testid="stVerticalBlock"] > .element-container [data-testid="stAlert"])
  [data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"] > .element-container .pacs-case-info) [data-testid="stImage"] {{
  width: min(100%, calc(100vh - 466px)) !important;
}}
[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"] > .element-container .pacs-case-info) [data-testid="stImage"] img {{
  width: 100% !important; height: auto;
}}
[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"] > .element-container .pacs-case-info) [data-testid="stImageCaption"] {{
  width: 100% !important; box-sizing: border-box; text-align: center;   /* 캡션이 원래 영상 폭으로 남아 오른쪽으로 밀리지 않게 */
}}
.pacs-case-meta {{ font-size: 1.1rem; line-height: 1.5; color: var(--pacs-muted); }}
.pacs-case-meta b {{ display: inline-block; margin-top: 2px; font-size: 1.3rem; color: var(--pacs-text); }}
.pacs-case-meta .pacs-badge {{ font-size: 0.95rem; padding: 4px 12px; }}
@media (max-height: 760px) {{   /* 낮은 창: 검사 정보 글자가 카드 밖으로 넘치지 않게 조금 줄인다 */
  .pacs-case-meta {{ font-size: 0.95rem; line-height: 1.35; }}
  .pacs-case-meta b {{ font-size: 1.1rem; }}
}}
[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"] > .element-container .pacs-case-actions) button {{ min-height: 48px !important; }}
[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"] > .element-container .pacs-case-actions) button p {{ font-size: 1.1rem; }}
[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"] > .element-container .pacs-case-actions) [data-testid="stCaptionContainer"] p {{ font-size: 1rem; }}

/* 좁은 화면(노트북 창을 줄였을 때·태블릿): 여백을 줄여 내용 영역을 넓힌다 */
@media (max-width: 900px) {{
  .block-container {{ padding: 1rem 1rem 2rem; }}
  [data-testid="stHorizontalBlock"]:has(.pacs-app-header),
  [data-testid="stHorizontalBlock"]:has(> [data-testid="column"] .pacs-actions-mark) {{ flex-wrap: wrap; row-gap: 8px; }}
  [data-testid="stHorizontalBlock"]:has(.pacs-app-header) > [data-testid="column"]:first-child,
  [data-testid="stHorizontalBlock"]:has(> [data-testid="column"] .pacs-actions-mark) > [data-testid="column"]:first-child {{
    flex: 1 1 100% !important; width: 100% !important;
  }}
  [data-testid="stHorizontalBlock"]:has(.pacs-app-header) > [data-testid="column"]:not(:first-child),
  [data-testid="stHorizontalBlock"]:has(> [data-testid="column"] .pacs-actions-mark) > [data-testid="column"]:not(:first-child) {{
    flex: 1 1 0 !important; width: auto !important; min-width: 0;
  }}
  [data-testid="stHorizontalBlock"]:has(> [data-testid="column"] .pacs-actions-mark):has(ol.pacs-steps) > [data-testid="column"]:not(:first-child) button {{
    margin-top: 0;
  }}
  .stTabs [data-baseweb="tab-panel"] {{ padding: 16px; }}
  .pacs-pill {{ display: none; }}
}}

/* 탭: 선택된 탭은 연한 파랑 알약 */
.stTabs [data-baseweb="tab-list"] {{ gap: 6px; }}
.stTabs [data-baseweb="tab"] {{
  height: 40px; padding: 0 16px; border-radius: 999px; color: #526779;
}}
.stTabs [data-baseweb="tab"][aria-selected="true"] {{
  background: var(--pacs-blue-bg); color: var(--pacs-blue-dark); font-weight: 700;
}}
.stTabs [data-baseweb="tab-highlight"], .stTabs [data-baseweb="tab-border"] {{ display: none; }}

/* 탭 내용 영역 = 흰 패널 */
.stTabs [data-baseweb="tab-panel"] {{
  background: #FFFFFF; border: 1px solid var(--pacs-border); border-radius: 12px;
  padding: 22px 24px; margin-top: 8px;
}}

/* 버튼: 알약형. 주 버튼은 진한 파랑, 일반 버튼은 연한 파랑 배경 */
.stApp button[data-testid^="baseButton-primary"],
.stApp button[data-testid^="baseButton-secondary"] {{
  border-radius: 999px; min-height: 40px; padding: 6px 20px; font-weight: 600;
  transition: background-color .15s ease;
}}
.stApp button[data-testid^="baseButton-primary"] {{
  background: var(--pacs-blue); border: 1px solid var(--pacs-blue); color: #FFFFFF;
}}
.stApp button[data-testid^="baseButton-primary"]:hover {{
  background: var(--pacs-blue-dark); border-color: var(--pacs-blue-dark); color: #FFFFFF;
}}
.stApp button[data-testid^="baseButton-secondary"] {{
  background: var(--pacs-blue-bg); border: 1px solid transparent; color: var(--pacs-blue-dark);
}}
.stApp button[data-testid^="baseButton-secondary"]:hover {{
  background: #D6E9F8; border-color: transparent; color: var(--pacs-blue-dark);
}}
.stApp button:disabled {{ opacity: .5; }}

/* 입력칸: 흰 바탕 + 얇은 테두리, 안내 박스 모서리 */
.stApp [data-baseweb="input"], .stApp [data-baseweb="select"] > div,
.stApp [data-baseweb="textarea"] {{
  border-radius: 8px; background: #FFFFFF; border: 1px solid #BECBD7;
}}
.stApp [data-baseweb="input"] input, .stApp [data-baseweb="textarea"] textarea {{ background: #FFFFFF; }}
.stApp [data-testid="stAlert"] > div {{ border-radius: 10px; }}

/* markdown 표: 헤더 연회색, 가로줄만 */
.stApp [data-testid="stMarkdownContainer"] table {{ width: 100%; border-collapse: collapse; }}
.stApp [data-testid="stMarkdownContainer"] th {{
  text-align: left; font-size: 12px; color: #697B8D; background: #F8FAFC;
  border: none; border-bottom: 1px solid var(--pacs-border); padding: 10px 12px;
}}
.stApp [data-testid="stMarkdownContainer"] td {{
  border: none; border-bottom: 1px solid #EDF1F4; padding: 12px;
}}
.stApp [data-testid="stMarkdownContainer"] tr:last-child td {{ border-bottom: none; }}

/* 영상: 짙은 남색 배경 위에 표시 */
[data-testid="stImage"] {{
  background: var(--pacs-image-bg); border-radius: 10px; padding: 8px;
}}
[data-testid="stImageCaption"] {{ color: #C9D3DC; }}

/* 제목 아래 설명 */
.pacs-caption {{ color: var(--pacs-muted); font-size: 0.9rem; margin-top: -0.5rem; }}

/* 화면 맨 아래 데이터·AI 모델 출처 (data_attribution(), #124). 접거나 숨기지 않는다 (CC BY 3.0 출처 표시) */
.pacs-attribution {{
  color: var(--pacs-muted); font-size: 12px; line-height: 1.6; word-break: keep-all; overflow-wrap: anywhere;
  border-top: 1px solid var(--pacs-border); padding-top: 10px; margin: 24px 0 0;
}}
.pacs-attribution a {{ color: var(--pacs-muted); text-decoration: underline; }}
.pacs-attribution a:hover {{ color: var(--pacs-blue); }}

/* 상태 배지 */
.pacs-badge {{
  display: inline-block; font-weight: 650; font-size: 12px; border-radius: 999px; padding: 4px 10px;
}}
.pacs-badge.gray {{ background: #EEF2F5; color: #536573; }}
.pacs-badge.blue {{ background: var(--pacs-blue-bg); color: #135E95; }}
.pacs-badge.green {{ background: var(--pacs-green-bg); color: var(--pacs-green); }}
.pacs-badge.orange {{ background: var(--pacs-orange-bg); color: var(--pacs-orange); }}
</style>
"""


def apply_global_style() -> None:
    """app.py에서 한 번 호출한다. 탭 파일에서는 호출하지 않는다."""
    st.markdown(_GLOBAL_CSS, unsafe_allow_html=True)


def app_header(user: dict, dev_mode: bool = False) -> None:
    """상단 헤더 바: 로고·앱 이름·교육용 표시·사용자와 역할. app.py에서만 호출한다."""
    name = html.escape(str(user.get("display_name", "")))
    role = str(user.get("role", ""))
    role_label = html.escape(_ROLE_LABELS.get(role, role))
    dev_pill = '<span class="pacs-pill dev">개발 모드</span>' if dev_mode else ""
    st.markdown(
        f"""
<div class="pacs-header pacs-app-header">
  <div class="pacs-logo">P</div>
  <span class="pacs-title">{APP_NAME}</span>
  <span class="pacs-pill">교육용 시연 · 실제 진료용 아님</span>
  {dev_pill}
  <div class="pacs-grow"></div>
  <span class="pacs-who"><span class="pacs-user">{name}</span> <span class="pacs-role">{role_label}</span></span>
</div>
""",
        unsafe_allow_html=True,
    )


def card():
    """흰 카드 패널 (테두리 + 흰 바탕). 사용: ``with style.card(): ...``"""
    box = st.container(border=True)
    box.markdown('<span class="pacs-card-mark"></span>', unsafe_allow_html=True)
    return box


def action_row(button_count: int):
    """오른쪽에 같은 폭 버튼 칸을 둔 한 줄: (내용 칸, [버튼 칸…]). 헤더의 비밀번호 변경·로그아웃과 폭이 같다.

    사용: ``main, (back,) = style.action_row(1)`` → ``with main: …`` / ``back.button(…, use_container_width=True)``
    """
    cols = st.columns([4] + [1] * button_count)
    cols[0].markdown('<span class="pacs-actions-mark"></span>', unsafe_allow_html=True)
    return cols[0], cols[1:]


def page_header(title: str, caption: str = "") -> None:
    """탭 맨 위 제목과 한 줄 설명."""
    st.subheader(title)
    if caption:
        st.markdown(f'<p class="pacs-caption">{html.escape(caption)}</p>', unsafe_allow_html=True)


def status_badge(status: str) -> str:
    """업무 상태 코드(§6.2)를 색 배지 HTML로 바꾼다.

    사용: st.markdown(style.status_badge("reviewing"), unsafe_allow_html=True)
    모르는 상태 코드면 ValidationError.
    """
    if status not in STATUS_LABELS:
        raise ValidationError(f"알 수 없는 업무 상태입니다: {status}")
    label, color = STATUS_LABELS[status]
    return f'<span class="pacs-badge {color}">{label}</span>'


# 자동 점검 결과(latest_quality_status, C의 check_quality) → (화면 표시, 배지 색). 업무 상태와는 다른 값이다 (§5).
QUALITY_LABELS = {
    None: ("점검 전", "gray"),
    "pass": ("경고 없음", "green"),
    "needs_check": ("확인 필요", "orange"),
}


def quality_badge(quality_status: str | None) -> str:
    """자동 점검 상태를 색 배지 HTML로 바꾼다. None은 아직 점검 결과가 없는 케이스.

    사용: st.markdown(style.quality_badge(case["latest_quality_status"]), unsafe_allow_html=True)
    모르는 값이면 ValidationError.
    """
    if quality_status not in QUALITY_LABELS:
        raise ValidationError(f"알 수 없는 자동 점검 상태입니다: {quality_status}")
    label, color = QUALITY_LABELS[quality_status]
    return f'<span class="pacs-badge {color}">{label}</span>'


# AI 촬영 점검 결과(latest_ai_status, C의 check_capture) → (화면 표시, 배지 색). 화질 점검·업무 상태와 다른 값이다 (§5 v2.10).
AI_LABELS = {
    None: ("AI 점검 전", "gray"),
    "pass": ("경고 없음", "green"),
    "review": ("확인 필요", "orange"),
    "unavailable": ("AI 점검 불가", "gray"),
}


def ai_badge(ai_status: str | None) -> str:
    """AI 촬영 점검 상태를 색 배지 HTML로 바꾼다. None은 아직 AI 점검 결과가 없는 케이스. 모르는 값이면 ValidationError."""
    if ai_status not in AI_LABELS:
        raise ValidationError(f"알 수 없는 AI 점검 상태입니다: {ai_status}")
    label, color = AI_LABELS[ai_status]
    return f'<span class="pacs-badge {color}">{label}</span>'


def todo_placeholder(owner: str, description: str) -> None:
    """아직 구현되지 않은 탭에 표시하는 안내 (담당자가 구현하면서 지운다)."""
    st.info(f"🚧 구현 예정 ({owner} 담당): {description}")


def show_app_error(err: Exception) -> None:
    """예외를 사용자용 한국어 안내로 보여 준다.

    AppError 계열은 메시지를 그대로 보여 주고, 예상 못 한 오류는
    로그에만 상세히 남기고 화면에는 민감정보 없는 일반 메시지를 보여 준다 (§4).
    """
    if isinstance(err, AppError):
        message = str(err) or _DEFAULT_ERROR_MESSAGES.get(type(err), "요청을 처리할 수 없습니다.")
        st.error(message)
        return
    logger.exception("예상하지 못한 오류", exc_info=err)
    st.error("예상하지 못한 오류가 발생했습니다. 문제가 계속되면 관리자에게 알려 주세요.")


# 화면 맨 아래 출처 문구 (#124). 공개 데이터 LIDC-IDRI(CC BY 3.0)와 TCIA 이용 정책이 요구하는 데이터 이름·만든 곳·DOI·
# 라이선스·변경 사실과, 과제에서 밝히라고 한 AI 모델 출처. 사용자 입력이 섞이지 않는 고정 문자열만 쓴다.
DATA_DOI_URL = "https://doi.org/10.7937/K9/TCIA.2015.LO9QL9SX"
CC_BY_URL = "https://creativecommons.org/licenses/by/3.0/"
ATTRIBUTION_TEXT = (
    f"영상 데이터: LIDC-IDRI (Armato et al., The Cancer Imaging Archive, 2015, {DATA_DOI_URL}), CC BY 3.0. "
    "화면의 영상은 표시용으로 변환하거나 처리한 것입니다. "
    "AI 모델: TorchXRayVision chestx_det PSPNet (Cohen et al., MIDL 2022; Lian et al., IEEE TMI 2021)."
)
_LINK = '<a href="{url}" target="_blank" rel="noopener noreferrer">{text}</a>'
ATTRIBUTION_HTML = (
    '<p class="pacs-attribution">'
    + html.escape(ATTRIBUTION_TEXT)
    .replace(DATA_DOI_URL, _LINK.format(url=DATA_DOI_URL, text=DATA_DOI_URL), 1)
    .replace("CC BY 3.0", _LINK.format(url=CC_BY_URL, text="CC BY 3.0"), 1)
    + "</p>"
)


def data_attribution() -> None:
    """화면 맨 아래 데이터·AI 모델 출처 한 줄 (작은 회색 글씨, 항상 펼쳐 둠). app.py에서만 호출한다."""
    st.markdown(ATTRIBUTION_HTML, unsafe_allow_html=True)


def dev_mode_banner() -> None:
    """개발 모드가 켜져 있음을 눈에 띄게 알린다 (배포 환경에서 보이면 안 됨)."""
    st.warning("개발 모드입니다: 로그인 없이 가상 관리자와 샘플 영상으로 동작합니다. 배포 환경에서는 꺼져야 합니다.")
