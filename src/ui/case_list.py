"""케이스 목록 화면 (A 소유, TEAM_CONTRACT §7). 외부에는 render()만 내보낸다.

여기서 고른 케이스가 st.session_state["selected_case_id"], ["selected_image_id"]에 저장되고,
다른 탭은 이 두 키로 선택된 케이스·영상을 알 수 있다.
"""

import html

import streamlit as st

from src.errors import AppError
from src.services import auth
from src.services.cases import search_cases
from src.ui import style


def render() -> None:
    style.page_header("케이스 목록", "선택한 케이스는 뷰어·자동 점검·검토 탭에서 함께 사용됩니다.")

    try:
        # 로그인한 사용자의 uid로 조회 범위를 검사한다 (§6.1). app.py가 로그인 후에만 탭을 그린다.
        actor_uid = st.session_state.get("auth_user", {}).get("uid", "")
        cases = search_cases(actor_uid=actor_uid)
    except AppError as err:
        style.show_app_error(err)
        return

    if not cases:
        st.info("표시할 케이스가 없습니다.")
        return

    labels = {case["case_id"]: f'{case["case_label"]} · {case["description"]}' for case in cases}
    options = list(labels)
    # 다른 탭(예: 영상 등록)에서 고른 케이스가 있으면 그것을 기본 선택으로 둔다.
    current = st.session_state.get("selected_case_id")
    selected_case_id = st.selectbox(
        "케이스 선택",
        options=options,
        index=options.index(current) if current in options else 0,
        format_func=labels.get,
    )
    selected = next(case for case in cases if case["case_id"] == selected_case_id)
    st.session_state["selected_case_id"] = selected["case_id"]
    st.session_state["selected_image_id"] = selected["image_id"]

    # TODO(A): 처리할 업무/완료된 업무 필터 (§7)
    st.markdown(_cases_table(cases, auth.display_names(c.get("assigned_reviewer_uid") for c in cases)),
                unsafe_allow_html=True)


def _cases_table(cases: list[dict], names: dict) -> str:
    """§7 목록 필수 정보(케이스 ID·검사 종류·담당자·업무 상태·자동 점검 상태)를 markdown 표로.

    Streamlit을 쓰지 않아 테스트에서 바로 부를 수 있다. 값은 모두 HTML 이스케이프한다.
    (st.dataframe 대신 markdown 표: 상태를 색 배지로 보여 주기 위해)
    """
    rows = ["| 케이스 | 검사 종류 | 담당 검토자 | 업무 상태 | 자동 점검 |", "|---|---|---|---|---|"]
    for c in cases:
        reviewer = c.get("assigned_reviewer_uid")
        who = html.escape(names.get(reviewer, "(알 수 없음)")) if reviewer else "배정 전"
        rows.append(
            f'| {html.escape(str(c.get("case_label", "")))} | {html.escape(str(c.get("exam_type", "")))} '
            f'| {who} | {style.status_badge(c["status"])} | {style.quality_badge(c.get("latest_quality_status"))} |'
        )
    return "\n".join(rows)
