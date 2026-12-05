"""케이스 화면 머리 부분 (A 소유). 외부에는 render()만 내보낸다.

목록에서 [열기]한 케이스(§7 공유 키 selected_case_id)를 보여 준다.
  ← 목록 · 제목·상태 · 진행 단계(접수→배정→검토 중→완료) · 영상과 정보 · 역할별 작업
[검토 시작]·[작업 화면 열기]를 누르면 작업 화면(nav_screen="work", case_work.py + B·C·D 탭)으로 간다.
배정·검토 시작·재개는 D의 assign_case·transition_case를 부르고, 권한은 그 함수가 서버에서 다시 검사한다.
이 화면 전용 session_state 키는 case_view_ 접두사를 쓴다.
"""

import html

import streamlit as st

from src.config import is_dev_mode
from src.errors import AppError
from src.services import auth, workflow
from src.services.cases import delete_case, load_case, load_image
from src.ui import style

#: 등록 담당자도 본인 등록 건의 작업 화면을 연다. 단, 영상 뷰어 탭만 보인다 (2차 회의 결정, 계약 v2.7 §6.1·§7,
#: case_work.visible_tabs).
REGISTRAR_CAN_PROCESS = True

STEPS = ["접수", "배정", "검토 중", "완료"]
STEP_INDEX = {"registered": 0, "assigned": 1, "reviewing": 2, "needs_review": 2, "completed": 3}


def steps_html(status: str) -> str:
    """접수 → 배정 → 검토 중 → 완료. 지난 단계는 완료, 지금 단계는 현재 (재검토 요청은 검토 중에서 멈춤)."""
    now = STEP_INDEX.get(status, 0)
    items = []
    for i, name in enumerate(STEPS):
        state = "done" if (i < now or status == "completed") else ("now" if i == now else "wait")
        word = {"done": "완료", "now": "현재", "wait": "대기"}[state]
        items.append(f'<li class="pacs-step {state}"><b>{i + 1}</b> {name} · {word}</li>')
    return f'<ol class="pacs-steps">{"".join(items)}</ol>'


def _actions_for(role: str | None, uid: str, case: dict) -> list[str]:
    """이 사용자가 이 케이스에서 할 수 있는 작업 (§6.1·§6.2, D의 전이 규칙과 같은 조건).

    "assign": 관리자 배정 (접수 상태만) / "start": 검토 시작 / "resume": 검토 재개.
    """
    status = case.get("status")
    mine = case.get("assigned_reviewer_uid") == uid
    actions = []
    if role == "admin" and status == "registered":
        actions.append("assign")
    if status == "assigned" and (role == "admin" or (role == "reviewer" and mine)):
        actions.append("start")
    if status == "needs_review" and (role == "admin" or (role == "reviewer" and mine)):
        actions.append("resume")
    return actions


def can_open_work(role: str | None, uid: str, case: dict) -> bool:
    """작업 화면(뷰어·자동 점검·검토)을 바로 열 수 있는지. [검토 시작] 전에는 열지 않는 것이 기본이다.

    - 관리자: 배정된 뒤부터 / 검토자: 본인 배정 건이 검토 중·재검토 요청·완료일 때 / 접수 담당: 설정(REGISTRAR_CAN_PROCESS)
    - 개발 모드: 상태 변경을 저장하지 않아(D의 규칙, §7.1) 검토 시작을 할 수 없으므로 언제나 연다 (B·C·D 화면 개발용)
    """
    status = case.get("status")
    if is_dev_mode():
        return True
    if role == "admin":
        return status != "registered"
    if role == "reviewer":
        return case.get("assigned_reviewer_uid") == uid and status in ("reviewing", "needs_review", "completed")
    return role == "registrar" and REGISTRAR_CAN_PROCESS


def _hint(role: str | None, case: dict, actions: list[str]) -> str:
    status = case.get("status")
    if role == "registrar":
        return ("접수 담당자는 등록한 케이스의 영상 뷰어(처리·ROI)를 쓸 수 있어요. "
                "자동 점검 결과는 왼쪽에서 확인하고, 배정과 검토는 관리자·검토자가 해요.")
    if status == "reviewing":
        return "검토 중이에요. 작업 화면에서 영상 처리·자동 점검·메모·완료를 해요."
    if status == "completed":
        return "완료된 케이스예요. 작업 화면에서 처리 결과와 이력을 조회할 수 있어요."
    if not actions and role == "reviewer":
        return "관리자가 배정하면 검토를 시작할 수 있어요."
    if "assign" in actions:
        return "검토자를 배정하면 검토자의 목록에 나타나요."
    return "검토를 시작하면 작업 화면(영상 뷰어·자동 점검·검토 이력)으로 넘어가요."


def _back() -> None:
    st.session_state["nav_screen"] = "list"


def _go_work() -> None:
    st.session_state["nav_screen"] = "work"


def _run(action, done_message: str, then_work: bool = False) -> None:
    """버튼 콜백에서 D의 업무 함수를 실행한다. 콜백은 화면을 그리기 전에 실행돼, 바뀐 상태가 바로 보인다.
    then_work=True면 성공했을 때 작업 화면으로 넘어간다 (검토 시작·재개)."""
    try:
        action()
    except AppError as err:
        st.session_state["case_view_flash"] = ("error", str(err) or "요청을 처리할 수 없습니다.")
        return
    except Exception:  # 예상 못 한 오류는 상세를 숨기고 일반 안내 (§4)
        st.session_state["case_view_flash"] = ("error", "예상하지 못한 오류가 발생했습니다. 관리자에게 알려 주세요.")
        return
    st.session_state["case_view_flash"] = ("success", done_message)
    if then_work:
        _go_work()


def _do_assign(case_id: str, actor_uid: str, by_name: dict) -> None:
    reviewer_uid = by_name.get(st.session_state.get("case_view_assignee"))
    _run(lambda: workflow.assign_case(case_id, reviewer_uid, actor_uid), "검토자를 배정했어요.")


def _do_transition(case_id: str, action: str, actor_uid: str, done_message: str) -> None:
    _run(lambda: workflow.transition_case(case_id, action, actor_uid), done_message, then_work=True)


def _actions_panel(case: dict, role: str | None, uid: str) -> None:
    st.markdown('<span class="pacs-case-actions"></span><div class="pacs-card-title">할 수 있는 작업</div>',
                unsafe_allow_html=True)
    actions = _actions_for(role, uid, case)
    if "assign" in actions:
        reviewers = auth.list_reviewers()
        if reviewers:
            by_name = {}  # 화면 이름 → uid (같은 이름이면 번호를 붙여 구분)
            for reviewer_uid, name in reviewers:
                label, n = name, 2
                while label in by_name:
                    label, n = f"{name} ({n})", n + 1
                by_name[label] = reviewer_uid
            st.selectbox("검토 담당자", list(by_name), key="case_view_assignee")
            st.button("배정", type="primary", key="case_view_assign", use_container_width=True,
                      on_click=_do_assign, args=(case["case_id"], uid, by_name))
        else:
            st.info("배정할 수 있는 활성 검토자 계정이 없어요. 검토자 계정을 먼저 만들어 주세요. "
                    "(개발 모드에서는 계정이 없어 배정을 확인할 수 없어요)")
    if "start" in actions:
        st.button("검토 시작", type="primary", key="case_view_start", use_container_width=True,
                  on_click=_do_transition, args=(case["case_id"], "start_review", uid,
                                                 "검토를 시작했어요. 영상을 처리하고 메모를 남겨 주세요."))
    if "resume" in actions:
        st.button("검토 재개", key="case_view_resume", use_container_width=True,
                  on_click=_do_transition, args=(case["case_id"], "resume_review", uid, "검토를 재개했어요."))
    if can_open_work(role, uid, case):
        label = "영상 뷰어 열기" if role == "registrar" else "작업 화면 열기 (영상 뷰어·자동 점검·검토)"
        st.button(label, key="case_view_work", use_container_width=True,
                  type="secondary" if actions else "primary", on_click=_go_work)
    st.caption(_hint(role, case, actions))


def render() -> None:
    """케이스 화면: 제목·진행 단계·영상과 정보·할 수 있는 작업."""
    user = st.session_state.get("auth_user", {})
    role, uid = user.get("role"), user.get("uid", "")

    flash = st.session_state.pop("case_view_flash", None)  # 배정·검토 시작 직후 결과 안내
    if flash:
        (st.success if flash[0] == "success" else st.error)(flash[1])

    case_id = st.session_state.get("selected_case_id")
    case, error = None, None
    if case_id:
        try:
            case = load_case(case_id, actor_uid=uid)  # 조회 범위(§6.1)를 다시 확인한다
        except AppError as err:
            error = err
    if case is None:  # 케이스를 못 열면 [← 목록]만 맨 위에 둔다
        st.button("← 목록", key="case_view_back", on_click=_back)
        if error is not None:
            style.show_app_error(error)
        else:
            st.info("케이스 목록에서 케이스를 열어 주세요.")
        return

    names = auth.display_names([case.get("assigned_reviewer_uid"), case.get("registered_by")])
    reviewer = case.get("assigned_reviewer_uid")
    st.markdown(
        f'<div class="pacs-detail-head"><span class="pacs-detail-title">'
        f'{html.escape(str(case.get("case_label", "")))}</span>{style.status_badge(case["status"])}'
        f'<span class="pacs-caption">{html.escape(str(case.get("exam_type", "")))} · '
        f'{html.escape(str(case.get("description", "")))} · 담당 '
        f'{html.escape(names.get(reviewer, "")) if reviewer else "배정 전"}</span></div>',
        unsafe_allow_html=True,
    )
    # 진행 단계 줄 오른쪽에 [← 목록] (중요한 내용이 아래로 밀리지 않게, 헤더 버튼과 같은 폭)
    steps_col, (back_col,) = style.action_row(1)
    steps_col.markdown('<span class="pacs-case-page"></span>' + steps_html(case["status"]), unsafe_allow_html=True)
    back_col.button("← 목록", key="case_view_back", on_click=_back, use_container_width=True)
    if case["status"] == "needs_review":
        st.warning("재검토가 요청된 케이스예요. 담당 검토자나 관리자가 검토를 재개해요.")

    info, work = st.columns([3, 2])
    with info, style.card():
        st.markdown('<span class="pacs-case-info"></span><div class="pacs-card-title">등록된 영상과 정보</div>',
                    unsafe_allow_html=True)
        pic, meta = st.columns([3, 2])
        with pic:
            if case.get("image_id"):
                try:  # 크기는 화면 높이에 맞춰 CSS가 정한다 (style.py "케이스 화면")
                    st.image(load_image(case["image_id"]), caption="등록된 영상 (표시용)", use_column_width=True)
                except AppError as err:
                    style.show_app_error(err)
        with meta:
            created = case.get("created_at")
            when = created.strftime("%Y-%m-%d") if hasattr(created, "strftime") else "-"
            st.markdown(
                '<div class="pacs-case-meta">'
                f'검사 구분<br><b>{html.escape(str(case.get("exam_type", "")))}</b><br><br>'
                f'검사 설명<br><b>{html.escape(str(case.get("description", "")))}</b><br><br>'
                f'등록일<br><b>{when}</b><br><br>'
                f'등록자<br><b>{html.escape(names.get(case.get("registered_by"), "-"))}</b><br><br>'
                f'자동 점검<br>{style.quality_badge(case.get("latest_quality_status"))}</div>',
                unsafe_allow_html=True,
            )
    with work, style.card():
        _actions_panel(case, role, uid)
        _delete_section(case, role, uid)


# --- 케이스 삭제 (계약 v2.7 §6.1, #83): 접수 상태만, 등록자 본인·관리자 -------------------------

def can_delete(role: str | None, uid: str, case: dict) -> bool:
    """[삭제] 버튼을 보일지. 권한은 delete_case가 서버에서 다시 검사한다."""
    if case.get("status") != "registered":
        return False
    return role == "admin" or (role == "registrar" and case.get("registered_by") == uid)


def _ask_delete(case_id: str) -> None:
    st.session_state["case_view_confirm_delete"] = case_id  # 다른 케이스를 열면 확인 창이 따라오지 않게 케이스로 기억


def _cancel_delete() -> None:
    st.session_state.pop("case_view_confirm_delete", None)


def _do_delete(case_id: str, label: str, actor_uid: str) -> None:
    st.session_state.pop("case_view_confirm_delete", None)
    try:
        delete_case(case_id, actor_uid=actor_uid)
    except AppError as err:
        st.session_state["case_view_flash"] = ("error", str(err) or "케이스를 삭제할 수 없습니다.")
        return
    except Exception:
        st.session_state["case_view_flash"] = ("error", "예상하지 못한 오류가 발생했습니다. 관리자에게 알려 주세요.")
        return
    for key in ("selected_case_id", "selected_image_id"):  # 지운 케이스를 다른 화면이 열지 않게
        st.session_state.pop(key, None)
    st.session_state["case_list_flash"] = f"{label} 케이스를 삭제했어요."
    st.session_state["nav_screen"] = "list"


def _delete_section(case: dict, role: str | None, uid: str) -> None:
    if not can_delete(role, uid, case):
        return
    st.divider()
    if st.session_state.get("case_view_confirm_delete") != case["case_id"]:
        st.button("케이스 삭제", key="case_view_delete", use_container_width=True, on_click=_ask_delete,
                  args=(case["case_id"],))
        st.caption("잘못 등록했다면 배정 전(접수 상태)에만 삭제할 수 있어요.")
        return
    label = str(case.get("case_label", ""))
    st.warning(f"{label} 케이스를 삭제할까요? 영상 파일과 자동 점검·처리 기록이 모두 지워지고 되돌릴 수 없어요.")
    yes, no = st.columns(2)
    yes.button("정말 삭제", type="primary", key="case_view_delete_yes", use_container_width=True,
               on_click=_do_delete, args=(case["case_id"], label, uid))
    no.button("취소", key="case_view_delete_no", use_container_width=True, on_click=_cancel_delete)
