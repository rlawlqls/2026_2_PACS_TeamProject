"""사용자 관리 화면 (A 소유, TEAM_CONTRACT §7 v2.6·v2.7). 외부에는 render()만 내보낸다.

관리자만 케이스 목록의 [사용자 관리] 버튼으로 들어온다 (nav_screen="users").
  - 승인 대기: 가입 신청한 직원에게 역할을 골라 [승인]
  - 사용자: 역할 바꾸기 [저장] · [비활성화] · [다시 사용]
권한은 auth.list_users·set_user_access가 서버에서 다시 검사한다 (버튼 숨김만 믿지 않음, §6.1).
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
ROW_WIDTHS = [2.2, 1.4, 1, 1]


def _back() -> None:
    st.session_state["nav_screen"] = "list"


def _apply(uid: str, role_key: str, active: bool, actor_uid: str, done: str) -> None:
    """버튼 콜백: 고른 역할로 set_user_access를 부르고 결과를 안내한다 (화면을 그리기 전에 실행됨)."""
    role = ROLE_OPTIONS.get(st.session_state.get(role_key))
    try:
        auth.set_user_access(uid, role, active, actor_uid=actor_uid)
    except AppError as err:
        st.session_state["admin_users_flash"] = ("error", str(err) or "요청을 처리할 수 없습니다.")
        return
    except Exception:  # 예상 못 한 오류는 상세를 숨긴다 (§4)
        st.session_state["admin_users_flash"] = ("error", "예상하지 못한 오류가 발생했습니다. 관리자에게 알려 주세요.")
        return
    st.session_state["admin_users_flash"] = ("success", done)


def _who(user: dict) -> str:
    created = user.get("created_at")
    when = f' · 신청 {created.strftime("%Y-%m-%d")}' if hasattr(created, "strftime") else ""
    return (f'<div class="pacs-row-cell"><b>{html.escape(user["display_name"] or "(이름 없음)")}</b><br>'
            f'<span class="pacs-caption">{html.escape(user["email"])}{when}</span></div>')


def _pending_rows(pending: list[dict], actor_uid: str) -> None:
    st.markdown(f"**승인 대기 {len(pending)}명**")
    if not pending:
        st.caption("가입 신청을 기다리는 사람이 없어요.")
        return
    for user in pending:
        uid = user["uid"]
        who, pick, approve, _ = st.columns(ROW_WIDTHS)
        who.markdown(_who(user), unsafe_allow_html=True)
        role_key = f"admin_users_role_{uid}"
        pick.selectbox("역할", [PICK, *ROLE_OPTIONS], key=role_key, label_visibility="collapsed")
        approve.button("승인", type="primary", key=f"admin_users_approve_{uid}", use_container_width=True,
                       on_click=_apply, args=(uid, role_key, True, actor_uid,
                                              f"{user['display_name']} 님을 승인했어요. 이제 로그인할 수 있어요."))


def _user_rows(users: list[dict], actor_uid: str) -> None:
    st.markdown(f"**사용자 {len(users)}명**")
    for user in users:
        uid = user["uid"]
        who, pick, save, toggle = st.columns(ROW_WIDTHS)
        state = "사용 중" if user["active"] else "비활성"
        me = " (나)" if uid == actor_uid else ""
        who.markdown(_who(user).replace("</b>", f"{me}</b> · {state}", 1), unsafe_allow_html=True)
        role_key = f"admin_users_role_{uid}"
        labels = list(ROLE_OPTIONS) if user["role"] else [PICK, *ROLE_OPTIONS]
        current = ROLE_LABELS.get(user["role"], PICK)
        pick.selectbox("역할", labels, index=labels.index(current), key=role_key, label_visibility="collapsed")
        save.button("역할 저장", key=f"admin_users_save_{uid}", use_container_width=True,
                    on_click=_apply, args=(uid, role_key, user["active"], actor_uid, "역할을 바꿨어요."))
        if user["active"]:
            toggle.button("비활성화", key=f"admin_users_off_{uid}", use_container_width=True,
                          on_click=_apply, args=(uid, role_key, False, actor_uid,
                                                 f"{user['display_name']} 님은 이제 로그인할 수 없어요."))
        else:
            toggle.button("다시 사용", key=f"admin_users_on_{uid}", use_container_width=True,
                          on_click=_apply, args=(uid, role_key, True, actor_uid,
                                                 f"{user['display_name']} 님이 다시 로그인할 수 있어요."))


def render() -> None:
    user = st.session_state.get("auth_user", {})
    actor_uid = user.get("uid", "")
    st.button("← 목록", key="admin_users_back", on_click=_back)
    style.page_header("사용자 관리", "가입 신청을 승인하고 직원의 역할과 사용 여부를 관리합니다. 관리자만 볼 수 있어요.")

    flash = st.session_state.pop("admin_users_flash", None)
    if flash:
        (st.success if flash[0] == "success" else st.error)(flash[1])

    try:
        users = auth.list_users(actor_uid=actor_uid)  # admin이 아니면 여기서 거절된다
    except Exception as err:
        style.show_app_error(err)
        return

    pending = [u for u in users if u["role"] is None and not u["active"]]
    others = [u for u in users if u not in pending]
    with style.card():
        _pending_rows(pending, actor_uid)
    with style.card():
        _user_rows(others, actor_uid)
    st.caption("비활성화한 계정은 로그인할 수 없고, 검토자 배정 목록에서도 빠집니다. 자기 자신은 비활성화할 수 없어요.")
