"""작업 화면 머리 부분 (A 소유). 외부에는 render()만 내보낸다.

케이스 화면에서 [검토 시작]·[작업 화면 열기]를 누르면 온다 (nav_screen="work").
  ← 케이스 화면 · 케이스 제목·상태·진행 단계 (한 줄)
이 아래에 app.py가 그 케이스의 영상 뷰어·ROI(B), 자동 점검(C), 검토·이력(D) 탭을 붙인다.
등록 담당자에게는 영상 뷰어 탭만 붙인다 (visible_tabs, 계약 v2.7 §6.1).
"""

import html

import streamlit as st

from src.errors import AppError
from src.services.cases import load_case
from src.ui import case_view, style


#: 등록 담당자가 작업 화면에서 볼 수 있는 탭 (계약 v2.7 §6.1·§7: 영상 뷰어 탭만).
#: 자동 점검 결과는 등록 화면·케이스 화면에서 확인하고, 검토·이력은 검토자·관리자의 일이다.
REGISTRAR_TABS = ("영상 뷰어·ROI",)


def visible_tabs(role: str | None, tab_names: list[str]) -> list[str]:
    """이 역할이 작업 화면에서 볼 탭 이름 (순서 유지). 등록 담당자는 영상 뷰어 탭만, 나머지는 전부."""
    if role == "registrar":
        return [name for name in tab_names if name in REGISTRAR_TABS]
    return list(tab_names)


def _back() -> None:
    st.session_state["nav_screen"] = "case"


def _home() -> None:
    st.session_state["nav_screen"] = "list"


def render() -> bool:
    """작업 화면 머리를 그린다. 이 케이스로 작업할 수 있으면 True (app.py가 아래 탭을 붙인다)."""
    user = st.session_state.get("auth_user", {})
    back_col, home_col, _ = st.columns([1.2, 1, 6])
    back_col.button("← 케이스 화면", key="case_work_back", on_click=_back, use_container_width=True)
    home_col.button("케이스 목록", key="case_work_home", on_click=_home, use_container_width=True)
    flash = st.session_state.pop("case_view_flash", None)  # 방금 누른 검토 시작·재개 결과
    if flash:
        (st.success if flash[0] == "success" else st.error)(flash[1])

    case_id = st.session_state.get("selected_case_id")
    if not case_id:
        st.info("케이스 목록에서 케이스를 열어 주세요.")
        return False
    try:
        case = load_case(case_id, actor_uid=user.get("uid", ""))  # 조회 범위(§6.1)를 다시 확인한다
    except AppError as err:
        style.show_app_error(err)
        return False
    if not case_view.can_open_work(user.get("role"), user.get("uid", ""), case):
        st.info("아직 작업할 수 없는 케이스예요. 케이스 화면에서 검토를 시작해 주세요.")
        return False

    st.markdown(
        f'<div class="pacs-detail-head"><span class="pacs-detail-title">'
        f'{html.escape(str(case.get("case_label", "")))}</span>{style.status_badge(case["status"])}'
        f'<span class="pacs-caption">{html.escape(str(case.get("exam_type", "")))} · '
        f'{html.escape(str(case.get("description", "")))}</span></div>'
        f'{case_view.steps_html(case["status"])}',
        unsafe_allow_html=True,
    )
    return True
