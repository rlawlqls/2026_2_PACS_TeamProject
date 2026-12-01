"""로그인 화면과 비밀번호 변경 화면 (A 소유, TEAM_CONTRACT §7·§10.5). 외부에는 render()·render_password()만 내보낸다.

- 이메일·비밀번호 → auth.login() → st.session_state["auth_user"]에 {uid, role, display_name, id_token} 저장
- 실패 안내는 auth가 만든 메시지를 그대로 보여 준다 (없는 계정·틀린 비밀번호를 구분하지 않음).
- 비밀번호는 session_state에 키로 남기지 않고, 제출하면 입력칸을 비운다 (clear_on_submit).
- 로그아웃은 app.py 헤더 옆 버튼이 session_state를 비우는 방식으로 처리한다.
- 가입 신청은 없다 (v2.8): 계정은 관리자가 사용자 관리 화면에서 만든다.
- 비밀번호 변경 (v2.8): 헤더 [비밀번호 변경] 또는 임시 비밀번호로 첫 로그인 → render_password() → auth.change_password().
"""

import streamlit as st

from src.services import auth
from src.ui import style


def _try_login(email: str, password: str) -> bool:
    """로그인에 성공하면 세션에 사용자 정보를 넣고 True. 실패하면 안내를 보여 주고 False."""
    try:
        user = auth.login(email, password)
    except Exception as err:  # AppError는 메시지 그대로, 예상 못 한 오류는 일반 안내만 (상세는 로그)
        style.show_app_error(err)
        return False
    st.session_state["auth_user"] = user
    return True


def render() -> None:
    _, center, _ = st.columns([1, 1.3, 1])
    with center:
        st.markdown(
            f'<div class="pacs-header"><div class="pacs-logo">P</div>'
            f'<span class="pacs-title">{style.APP_NAME}</span>'
            f'<span class="pacs-pill">교육용 시연 · 실제 진료용 아님</span></div>',
            unsafe_allow_html=True,
        )
        style.page_header("로그인", "관리자가 만든 계정으로 로그인합니다. 역할에 따라 보이는 기능이 다릅니다.")

        with st.form("auth_login_form", clear_on_submit=True):
            email = st.text_input("이메일", placeholder="name@pacs.test")
            password = st.text_input("비밀번호", type="password")
            submitted = st.form_submit_button("로그인", type="primary", use_container_width=True)

        if submitted and _try_login(email, password):
            st.rerun()

        st.caption("계정은 관리자가 만들어 드려요. 처음 받은 임시 비밀번호로 로그인하면 비밀번호를 바꾸게 됩니다. "
                   "계정이 없거나 비밀번호를 잊었으면 관리자에게 문의하세요.")


# ---------------------------------------------------------------------------
# 비밀번호 변경 화면 (v2.8, #38·#78) — app.py가 nav_screen="password"일 때와 첫 로그인 때 부른다
# ---------------------------------------------------------------------------

PASSWORD_CHANGED = "비밀번호를 바꿨어요. 다음 로그인부터 새 비밀번호를 쓰세요."


def _back_to_list() -> None:
    st.session_state["nav_screen"] = "list"


def _try_change_password(uid: str, current: str, new: str, confirm: str) -> bool:
    """비밀번호를 바꾸면 True. 실패하면 안내를 보여 주고 False. 비밀번호는 어디에도 남기지 않는다."""
    if new != confirm:
        st.error("새 비밀번호와 새 비밀번호 확인이 서로 다릅니다.")
        return False
    try:
        auth.change_password(uid, current, new)
    except Exception as err:
        style.show_app_error(err)
        return False
    return True


def render_password(forced: bool = False) -> None:
    """비밀번호 변경. forced=True면 관리자가 준 임시 비밀번호로 처음 로그인한 경우라 돌아가기 버튼이 없다."""
    user = st.session_state.get("auth_user", {})
    if not forced:
        st.button("← 목록", key="auth_password_back", on_click=_back_to_list)
    _, center, _ = st.columns([1, 1.3, 1])
    with center:
        if forced:
            style.page_header("비밀번호 변경", "처음 로그인했어요. 관리자가 준 임시 비밀번호를 내 비밀번호로 바꿔야 계속할 수 있어요.")
        else:
            style.page_header("비밀번호 변경", "현재 비밀번호를 확인한 뒤 새 비밀번호로 바꿉니다.")
        with st.form("auth_password_form", clear_on_submit=True):
            current = st.text_input("현재 비밀번호" + (" (임시 비밀번호)" if forced else ""), type="password")
            new = st.text_input(f"새 비밀번호 ({auth.MIN_PASSWORD_LENGTH}자 이상)", type="password")
            confirm = st.text_input("새 비밀번호 확인", type="password")
            submitted = st.form_submit_button("비밀번호 바꾸기", type="primary", use_container_width=True)
        st.caption("입력칸 오른쪽 눈 아이콘을 누르면 입력한 글자를 확인할 수 있어요 (한/영 입력 상태를 확인하세요).")
    if submitted and _try_change_password(user.get("uid", ""), current, new, confirm):
        st.session_state["auth_user"] = {**user, "must_change_password": False}
        st.session_state["auth_flash"] = PASSWORD_CHANGED
        st.session_state["nav_screen"] = "list"
        st.rerun()
