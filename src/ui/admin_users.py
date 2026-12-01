"""사용자 관리 화면 (A 소유, TEAM_CONTRACT §7 v2.8). 외부에는 render()만 내보낸다.

관리자만 케이스 목록의 [사용자 관리] 버튼으로 들어온다 (nav_screen="users").
  - [계정 만들기]: 이메일·이름·역할·임시 비밀번호 → create_user (직원은 첫 로그인 때 비밀번호를 바꾼다)
  - 사용자: 역할 바꾸기 [역할 저장] · [비활성화]/[다시 사용] · [비밀번호 초기화](같은 UID, 임시 비밀번호)
    · [삭제](업무 기록이 없는 계정만, 한 번 더 확인)
권한은 auth의 함수들이 서버에서 다시 검사한다 (버튼 숨김만 믿지 않음, §6.1).
이 화면 전용 session_state 키는 admin_users_ 접두사를 쓴다.
"""

import html

import streamlit as st

from src.errors import AppError
from src.services import auth
from src.ui import style

PICK = "역할 선택"
ROLE_OPTIONS = {"접수 담당": "registrar", "검토 담당": "reviewer", "관리자": "admin"}  # 화면 문구 → 저장값
ROLE_LABELS = {role: label for label, role in ROLE_OPTIONS.items()}
ROW_WIDTHS = [2.3, 1.2, 0.9, 0.9, 1.2, 0.7]


def _back() -> None:
    st.session_state["nav_screen"] = "list"


def _run(action, done: str) -> None:
    """버튼 콜백에서 auth 함수를 실행하고 결과를 안내한다 (콜백은 화면을 그리기 전에 실행됨)."""
    try:
        action()
    except AppError as err:
        st.session_state["admin_users_flash"] = ("error", str(err) or "요청을 처리할 수 없습니다.")
        return
    except Exception:  # 예상 못 한 오류는 상세를 숨긴다 (§4)
        st.session_state["admin_users_flash"] = ("error", "예상하지 못한 오류가 발생했습니다. 관리자에게 알려 주세요.")
        return
    st.session_state["admin_users_flash"] = ("success", done)


def _set_access(uid: str, role_key: str, active: bool, actor_uid: str, done: str) -> None:
    role = ROLE_OPTIONS.get(st.session_state.get(role_key))
    _run(lambda: auth.set_user_access(uid, role, active, actor_uid=actor_uid), done)


def _ask_delete(uid: str) -> None:
    st.session_state.pop("admin_users_reset", None)
    st.session_state["admin_users_confirm_delete"] = uid


def _ask_reset(uid: str) -> None:
    st.session_state.pop("admin_users_confirm_delete", None)
    st.session_state["admin_users_reset"] = uid


def _cancel_reset() -> None:
    st.session_state.pop("admin_users_reset", None)


def _reset_form(uid: str, name: str, actor_uid: str) -> None:
    """[비밀번호 초기화] 폼: 같은 UID 그대로 임시 비밀번호를 준다 (계정을 지우고 다시 만들지 않는다)."""
    st.info(f"{name} 님에게 줄 임시 비밀번호를 입력하세요. 계정(UID)은 그대로라 등록·배정 케이스와 이력이 유지되고, "
            "다음 로그인 때 본인이 새 비밀번호로 바꿉니다.")
    with st.form(f"admin_users_reset_form_{uid}", clear_on_submit=True):
        temp = st.text_input(f"임시 비밀번호 ({auth.MIN_PASSWORD_LENGTH}자 이상)", type="password")
        submitted = st.form_submit_button("비밀번호 초기화", type="primary")
    st.button("취소", key="admin_users_reset_no", on_click=_cancel_reset)
    if submitted:
        try:
            auth.reset_password(uid, temp, actor_uid=actor_uid)
        except Exception as err:
            style.show_app_error(err)
            return
        st.session_state.pop("admin_users_reset", None)
        st.session_state["admin_users_flash"] = ("success", f"{name} 님의 비밀번호를 초기화했어요. "
                                                            "임시 비밀번호를 직접 알려 주세요.")
        st.rerun()


def _cancel_delete() -> None:
    st.session_state.pop("admin_users_confirm_delete", None)


def _delete(uid: str, name: str, actor_uid: str) -> None:
    st.session_state.pop("admin_users_confirm_delete", None)
    _run(lambda: auth.delete_user(uid, actor_uid=actor_uid), f"{name} 님의 계정을 삭제했어요.")


def _create_form(actor_uid: str) -> None:
    """[계정 만들기] 폼. 임시 비밀번호는 session_state에 키로 남기지 않는다 (clear_on_submit)."""
    with st.expander("＋ 계정 만들기", expanded=False):
        with st.form("admin_users_create_form", clear_on_submit=True):
            left, right = st.columns(2)
            email = left.text_input("이메일", placeholder="name@hospital.test")
            name = right.text_input("이름", max_chars=auth.MAX_NAME_LENGTH)
            role_label = left.selectbox("역할", [PICK, *ROLE_OPTIONS])
            temp = right.text_input(f"임시 비밀번호 ({auth.MIN_PASSWORD_LENGTH}자 이상)", type="password")
            submitted = st.form_submit_button("계정 만들기", type="primary", use_container_width=True)
        st.caption("임시 비밀번호는 직원에게 직접 알려 주세요. 직원은 처음 로그인할 때 자기 비밀번호로 바꿉니다. "
                   "눈 아이콘으로 입력한 글자를 확인할 수 있어요.")
    if submitted:
        try:
            auth.create_user(email, name, ROLE_OPTIONS.get(role_label), temp, actor_uid=actor_uid)
        except Exception as err:
            style.show_app_error(err)
            return
        st.success(f"{name.strip()} 님의 계정을 만들었어요. 임시 비밀번호를 알려 주면 로그인할 수 있어요.")


def _who(user: dict, actor_uid: str) -> str:
    me = " (나)" if user["uid"] == actor_uid else ""
    if not user["active"]:
        state = "비활성"
    elif user["must_change_password"]:
        state = "임시 비밀번호 (첫 로그인 전)"
    else:
        state = "사용 중"
    return (f'<div class="pacs-row-cell"><b>{html.escape(user["display_name"] or "(이름 없음)")}{me}</b> · {state}<br>'
            f'<span class="pacs-caption">{html.escape(user["email"])}</span></div>')


def _user_rows(users: list[dict], actor_uid: str) -> None:
    st.markdown(f"**사용자 {len(users)}명**")
    confirm_uid = st.session_state.get("admin_users_confirm_delete")
    reset_uid = st.session_state.get("admin_users_reset")
    for user in users:
        uid, name = user["uid"], user["display_name"]
        who, pick, save, toggle, reset, delete = st.columns(ROW_WIDTHS)
        who.markdown(_who(user, actor_uid), unsafe_allow_html=True)
        role_key = f"admin_users_role_{uid}"
        labels = list(ROLE_OPTIONS) if user["role"] else [PICK, *ROLE_OPTIONS]
        current = ROLE_LABELS.get(user["role"], PICK)
        pick.selectbox("역할", labels, index=labels.index(current), key=role_key, label_visibility="collapsed")
        save.button("역할 저장", key=f"admin_users_save_{uid}", use_container_width=True,
                    on_click=_set_access, args=(uid, role_key, user["active"], actor_uid, "역할을 바꿨어요."))
        if uid == actor_uid:
            continue  # 자기 자신은 비활성화·삭제할 수 없다 (서버도 막는다)
        if user["active"]:
            toggle.button("비활성화", key=f"admin_users_off_{uid}", use_container_width=True,
                          on_click=_set_access, args=(uid, role_key, False, actor_uid,
                                                      f"{name} 님은 이제 로그인할 수 없어요."))
        else:
            toggle.button("다시 사용", key=f"admin_users_on_{uid}", use_container_width=True,
                          on_click=_set_access, args=(uid, role_key, True, actor_uid,
                                                      f"{name} 님이 다시 로그인할 수 있어요."))
        reset.button("비밀번호 초기화", key=f"admin_users_reset_{uid}", use_container_width=True,
                     on_click=_ask_reset, args=(uid,))
        delete.button("삭제", key=f"admin_users_delete_{uid}", use_container_width=True,
                      on_click=_ask_delete, args=(uid,))
        if reset_uid == uid:
            _reset_form(uid, name, actor_uid)
        if confirm_uid == uid:
            st.warning(f"{name} 님의 계정을 삭제할까요? 되돌릴 수 없어요. 잘못 만든 계정처럼 업무 기록이 없는 계정만 "
                       "지울 수 있어요. 퇴사자는 [비활성화], 비밀번호를 잊었으면 [비밀번호 초기화]를 쓰세요.")
            yes, no, _ = st.columns([1, 1, 3])
            yes.button("정말 삭제", type="primary", key=f"admin_users_delete_yes_{uid}", use_container_width=True,
                       on_click=_delete, args=(uid, name, actor_uid))
            no.button("취소", key="admin_users_delete_no", use_container_width=True, on_click=_cancel_delete)


def render() -> None:
    user = st.session_state.get("auth_user", {})
    actor_uid = user.get("uid", "")
    st.button("← 목록", key="admin_users_back", on_click=_back)
    style.page_header("사용자 관리", "직원 계정을 만들고 역할과 사용 여부를 관리합니다. 관리자만 볼 수 있어요.")

    flash = st.session_state.pop("admin_users_flash", None)
    if flash:
        (st.success if flash[0] == "success" else st.error)(flash[1])

    _create_form(actor_uid)

    try:
        users = auth.list_users(actor_uid=actor_uid)  # admin이 아니면 여기서 거절된다
    except Exception as err:
        style.show_app_error(err)
        return

    with style.card():
        _user_rows(users, actor_uid)
    st.caption("비활성화한 계정은 로그인할 수 없고 검토자 배정 목록에서도 빠집니다. 자기 자신은 비활성화·삭제할 수 없어요. "
               "내 비밀번호는 헤더의 [비밀번호 변경]으로 바꿔요.")
