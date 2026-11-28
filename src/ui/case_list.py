"""케이스 목록 화면 (A 소유, TEAM_CONTRACT §7). 외부에는 render()만 내보낸다.

여기서 고른 케이스가 st.session_state["selected_case_id"], ["selected_image_id"]에 저장되고,
다른 탭은 이 두 키로 선택된 케이스·영상을 알 수 있다.
이 탭 전용 session_state 키는 case_list_ 접두사를 쓴다 (업무 구분·검색어).
"""

import hashlib
import html

import streamlit as st

from src.errors import AppError
from src.services import auth
from src.services.cases import search_cases
from src.ui import style


# 처리할 업무 / 완료된 업무 구분 (§7). 업무 상태(§6.2) 기준이며 자동 점검 결과와는 무관하다.
WORK_GROUPS = ["처리할 업무", "완료된 업무", "전체"]
DONE_STATUSES = ("completed",)


def _filter_by_work(cases: list[dict], group: str) -> list[dict]:
    """처리할 업무 = 완료 전 상태 전부, 완료된 업무 = completed. 모르는 구분이면 전체."""
    if group == "처리할 업무":
        return [c for c in cases if c.get("status") not in DONE_STATUSES]
    if group == "완료된 업무":
        return [c for c in cases if c.get("status") in DONE_STATUSES]
    return list(cases)


def _option_labels(cases: list[dict]) -> dict:
    """선택 상자에 보일 문구 → 케이스. 표시명·설명이 같은 케이스가 있으면 뒤에 번호를 붙여 구분한다."""
    by_label = {}
    for case in cases:
        base = f'{case.get("case_label", "")} · {case.get("description", "")}'
        label, n = base, 2
        while label in by_label:
            label, n = f"{base} ({n})", n + 1
        by_label[label] = case
    return by_label


def render() -> None:
    style.page_header("케이스 목록", "선택한 케이스는 뷰어·자동 점검·검토 탭에서 함께 사용됩니다.")

    group_col, query_col = st.columns([1, 2])
    with group_col:
        group = st.radio("업무 구분", WORK_GROUPS, horizontal=True, key="case_list_group")
    with query_col:
        query = st.text_input("검색", key="case_list_query", placeholder="케이스 표시명 또는 검사 설명 (예: LIDC, CHEST)")

    try:
        # 로그인한 사용자의 uid로 조회 범위를 검사한다 (§6.1). app.py가 로그인 후에만 탭을 그린다.
        actor_uid = st.session_state.get("auth_user", {}).get("uid", "")
        cases = _filter_by_work(search_cases(query, actor_uid=actor_uid), group)
    except AppError as err:
        style.show_app_error(err)
        return

    if not cases:
        st.info("조건에 맞는 케이스가 없습니다. 업무 구분이나 검색어를 바꿔 보세요.")
        return

    by_label = _option_labels(cases)  # 화면 문구 → 케이스
    options = list(by_label)
    # 다른 탭(예: 영상 등록)에서 고른 케이스가 있으면 그것을 기본 선택으로 둔다.
    current = st.session_state.get("selected_case_id")
    current_index = next((i for i, label in enumerate(options) if by_label[label]["case_id"] == current), 0)
    # 검색·업무 구분으로 목록이 바뀌면 이전 선택값이 새 목록에 없을 수 있다. 목록 구성마다 다른 키를 써서
    # 선택 상자를 새로 만들고(기본값 = 현재 선택 또는 첫 줄), 목록이 그대로면 사용자의 선택을 유지한다.
    list_key = hashlib.md5("|".join(options).encode()).hexdigest()[:12]
    picked = st.selectbox("케이스 선택", options=options, index=current_index, key=f"case_list_pick_{list_key}")
    selected = by_label[picked]
    st.session_state["selected_case_id"] = selected["case_id"]
    st.session_state["selected_image_id"] = selected["image_id"]

    st.caption(f"{group} {len(cases)}건")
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
