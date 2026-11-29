"""검토·이력 탭 (D 소유, TEAM_CONTRACT §7). 외부에는 render()만 내보낸다.

선택된 케이스와 로그인 사용자를 서비스 함수에 전달하고, 화면에서 Firestore를 직접
읽거나 쓰지 않는다. 탭 상태는 ``workflow_`` 접두사만 사용한다.
"""

import html
from datetime import datetime, timedelta, timezone

import streamlit as st

from src.errors import AppError, StorageError
from src.services import cases, reports
from src.ui import style


ACTION_LABELS = {
    "assign_case": "검토자 배정",
    "start_review": "검토 시작",
    "request_recheck": "재검토 요청",
    "resume_review": "재검토 시작",
    "complete_review": "검토 완료",
}

_ACTIONS_BY_STATUS = {
    "assigned": ["start_review"],
    "reviewing": ["request_recheck", "complete_review"],
    "needs_review": ["resume_review"],
}

_KST = timezone(timedelta(hours=9))


def available_actions(status: str, role: str,
                      is_assigned_reviewer: bool) -> list[str]:
    """현재 사용자에게 화면에 보여 줄 상태 변경 작업을 계약 §6.2에서 고른다.

    실제 권한 검사는 서비스가 다시 수행한다. 이 함수는 불가능한 버튼을 숨겨
    사용자가 실수하지 않도록 돕는 화면용 규칙이다.
    """
    if role == "admin":
        return list(_ACTIONS_BY_STATUS.get(status, []))
    if role == "reviewer" and is_assigned_reviewer:
        return list(_ACTIONS_BY_STATUS.get(status, []))
    return []


def _format_created_at(value) -> str:
    if not isinstance(value, datetime):
        return "시간 기록 없음"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(_KST).strftime("%Y-%m-%d %H:%M KST")


def _format_params(params) -> str:
    if not isinstance(params, dict) or not params:
        return "설정 없음"
    return ", ".join(f"{key}={value}" for key, value in sorted(params.items()))


def format_history_record(record: dict) -> dict[str, str]:
    """서비스 이력 한 건을 화면에 표시할 공통 형식으로 바꾼다."""
    record_type = record.get("record_type")
    if record_type == "case_event":
        kind = "상태 변경"
        action = record.get("action")
        summary = ACTION_LABELS.get(action, str(action or "알 수 없는 작업"))
        actor = record.get("actor_uid")
    elif record_type == "review_note":
        kind = "검토 메모"
        summary = str(record.get("content") or "내용 없음")
        actor = record.get("author_uid")
    elif record_type == "processing_run":
        kind = "영상 처리"
        algorithm = str(record.get("algorithm") or "알 수 없는 알고리즘")
        summary = f"{algorithm} · {_format_params(record.get('params'))}"
        actor = record.get("actor_uid")
    else:
        kind = "기타 기록"
        summary = str(record.get("record_id") or "상세 정보 없음")
        actor = record.get("actor_uid") or record.get("author_uid")
    return {
        "kind": kind,
        "summary": summary,
        "actor": str(actor or "기록 없음"),
        "created_at": _format_created_at(record.get("created_at")),
    }


def _render_history(history: list[dict]) -> None:
    st.markdown("### 통합 이력")
    if not history:
        st.info("저장된 업무 이벤트·메모·처리 기록이 없습니다.")
        return
    for record in history:
        row = format_history_record(record)
        st.markdown(
            f"**{html.escape(row['kind'])}** · {html.escape(row['summary'])}  \n"
            f"작성자 `{html.escape(row['actor'])}` · {html.escape(row['created_at'])}"
        )


def render() -> None:
    style.page_header("검토·이력", "업무 상태 변경, 메모, 처리·검토 이력")

    case_id = st.session_state.get("selected_case_id")
    if not case_id:
        st.info("케이스 목록 탭에서 케이스를 먼저 선택해 주세요.")
        return

    user = st.session_state.get("auth_user") or {}
    actor_uid = user.get("uid", "")
    try:
        case = cases.load_case(case_id, actor_uid=actor_uid)
    except AppError as err:
        style.show_app_error(err)
        return

    st.markdown(
        f"### {html.escape(str(case.get('case_label') or case_id))} "
        f"{style.status_badge(case.get('status', 'registered'))}",
        unsafe_allow_html=True,
    )
    st.caption(
        f"케이스 ID: {case_id} · 담당 검토자: "
        f"{case.get('assigned_reviewer_uid') or '미배정'}"
    )

    try:
        history = reports.get_case_history(case_id, actor_uid=actor_uid)
    except StorageError as err:
        # 개발 모드는 이력용 Firestore가 없으므로 케이스 요약 화면까지는 확인하게 한다.
        st.info(str(err))
        history = []
    except AppError as err:
        style.show_app_error(err)
        return

    _render_history(history)
