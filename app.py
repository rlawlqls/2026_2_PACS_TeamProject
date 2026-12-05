"""앱 진입점: 로그인 확인 → 케이스 목록 / 케이스 화면 / 작업 화면 / 등록 화면 (A 소유, TEAM_CONTRACT §2·§7).

실행: streamlit run app.py
각 탭의 내용은 src/ui/*.py의 render()가 그린다. 탭 담당자는 이 파일을 고치지 않는다.
"""

import streamlit as st

from src.config import DEV_USER, is_dev_mode
from src.ui import (admin_users, batch_check, case_list, case_view, case_work, login, quality_panel, register, style,
                    viewer, workflow_panel)

st.set_page_config(page_title="영상 품질 자동 점검", page_icon="🩻", layout="wide")
style.apply_global_style()

dev_mode = is_dev_mode()

# 개발 모드(§7.1): 로그인을 건너뛰고 가상 관리자를 세션에 넣는다. production에서는 실행되지 않는다.
if dev_mode and "auth_user" not in st.session_state:
    st.session_state["auth_user"] = dict(DEV_USER)

user = st.session_state.get("auth_user")
if user is None:
    login.render()
    style.data_attribution()   # 데이터·AI 모델 출처는 로그인 화면에도 보인다 (#124)
    st.stop()

if dev_mode:
    style.app_header(user, dev_mode=True)
else:
    header_col, password_col, logout_col = st.columns([8, 1.3, 1])
    with header_col:
        style.app_header(user)
    if not user.get("must_change_password"):
        password_col.button("비밀번호 변경", key="auth_password_open", use_container_width=True,
                            on_click=lambda: st.session_state.update(nav_screen="password"))
    with logout_col:
        # 로그아웃: 로그인 정보와 선택한 케이스·탭 입력값을 모두 비우고 로그인 화면으로 (§7).
        if st.button("로그아웃", key="auth_logout", use_container_width=True):
            st.session_state.clear()
            st.rerun()

if dev_mode:
    style.dev_mode_banner()

flash = st.session_state.pop("auth_flash", None)  # 비밀번호 변경 직후 안내
if flash:
    st.success(flash)

# 관리자가 만든 임시 비밀번호로 처음 로그인하면 비밀번호부터 바꾼다 (§7 v2.8). 다른 화면은 보이지 않는다.
if user.get("must_change_password") and not dev_mode:
    login.render_password(forced=True)
    style.data_attribution()
    st.stop()


# ── 화면 흐름 (아림 HTML 설계) ────────────────────────────────────────────────
# 케이스 목록 ─[열기]→ 케이스 화면(진행 단계·영상·작업) ─[검토 시작 / 작업 화면 열기]→ 작업 화면
# 작업 화면 = 그 케이스의 영상 뷰어·ROI(B) · 자동 점검(C) · 검토·이력(D) 탭
# [+ 케이스 등록] → 등록 화면 → [이 케이스 열기] → 케이스 화면
# [사용자 관리] (관리자만) → 사용자 관리 화면 (가입 승인·역할·비활성화)
# [영상 일괄 점검] (접수 담당·관리자) → 일괄 점검 화면 (C, 여러 장 → 화질·AI 촬영 점검, 저장하지 않음)
# 화면 상태는 session_state["nav_screen"]에 두고, style.sync_navigation()이 URL의 route와 맞춘다.
# 뒤로·앞으로 가기는 현재 로그인 세션 안에서 화면을 복원한다 (#111).
# 헤더 [비밀번호 변경] → 비밀번호 변경 화면 (임시 비밀번호로 처음 로그인하면 이 화면만 보인다)

WORK_TABS = [
    ("영상 뷰어·ROI", viewer.render),        # B
    ("자동 점검", quality_panel.render),     # C
    ("검토·이력", workflow_panel.render),    # D
]

screen = style.sync_navigation()
if screen == "register" and user.get("role") in ("registrar", "admin"):
    register.render()
elif screen == "batch" and user.get("role") in batch_check.BATCH_ROLES:  # 계약 v2.9 §6.1·§7
    batch_check.render()
elif screen == "users" and user.get("role") == "admin":
    admin_users.render()
elif screen == "password" and not dev_mode:
    login.render_password(forced=False)
elif screen == "case":
    case_view.render()
elif screen == "work":
    if case_work.render():
        shown = case_work.visible_tabs(user.get("role"), [name for name, _ in WORK_TABS])  # 등록 담당: 뷰어만
        renders = dict(WORK_TABS)
        for tab, name in zip(st.tabs(shown), shown):
            with tab:
                renders[name]()
else:
    case_list.render()

# 모든 화면 맨 아래: 공개 데이터(LIDC-IDRI, CC BY 3.0)·AI 모델 출처 (#124). 화면이 중간에 return해도 여기까지 온다.
style.data_attribution()
