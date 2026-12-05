"""케이스 목록 화면 (A 소유, TEAM_CONTRACT §7). 외부에는 render()만 내보낸다.

로그인하면 처음 보이는 화면이다. 흐름 (아림 HTML 설계):
  케이스 목록 ─[열기]→ 케이스 화면(진행 단계·작업, 그 케이스의 뷰어·자동 점검·검토)
  [+ 케이스 등록] → 등록 화면 → 등록이 끝나면 그 케이스 화면
[열기]는 탭 공유 키(§7) selected_case_id·selected_image_id를 정하고 화면을 "case"로 바꾼다.
이 탭 전용 session_state 키는 case_list_ 접두사, 화면 전환은 app.py의 nav_screen 키를 쓴다.
"""

import html

import streamlit as st

from src.config import is_dev_mode
from src.errors import AppError
from src.services import auth
from src.services.cases import search_cases
from src.ui import style

# 업무 구분 (§7 처리할 업무/완료된 업무 + 재검토 요청). 업무 상태(§6.2) 기준이며 자동 점검 결과와는 무관하다.
WORK_GROUPS = {
    "처리할 업무": ("registered", "assigned", "reviewing"),
    "재검토 요청": ("needs_review",),
    "완료된 업무": ("completed",),
    "전체": None,
}
REGISTER_ROLES = ("registrar", "admin")
ROW_WIDTHS = [2.3, 0.9, 1.3, 1.0, 1.0, 1.1, 0.8]
ROW_TITLES = ["케이스", "검사 종류", "담당 검토자", "업무 상태", "자동 점검", "AI 촬영 점검", ""]


def _filter_by_work(cases: list[dict], group: str) -> list[dict]:
    """업무 구분에 맞는 케이스만. 모르는 구분이면 전체."""
    statuses = WORK_GROUPS.get(group)
    return list(cases) if statuses is None else [c for c in cases if c.get("status") in statuses]


def _work_counts(cases: list[dict]) -> dict:
    return {group: len(_filter_by_work(cases, group)) for group in WORK_GROUPS}


def _row_cells(case: dict, names: dict) -> list[str]:
    """§7 목록 필수 정보(케이스 ID·검사 종류·담당자·업무 상태·자동 점검·AI 촬영 점검 상태)를 줄 하나의 칸 HTML로.

    Streamlit을 쓰지 않아 테스트에서 바로 부를 수 있다. 사용자 입력 값은 모두 HTML 이스케이프한다.
    """
    reviewer = case.get("assigned_reviewer_uid")
    who = html.escape(names.get(reviewer, "(알 수 없음)")) if reviewer else "배정 전"
    label = html.escape(str(case.get("case_label", "")))
    desc = html.escape(str(case.get("description", "")))
    return [
        f'<b>{label}</b><br><span class="pacs-caption">{desc}</span>',
        html.escape(str(case.get("exam_type", ""))),
        who,
        style.status_badge(case["status"]),
        style.quality_badge(case.get("latest_quality_status")),
        style.ai_badge(case.get("latest_ai_status")),  # v2.10, 예전 케이스는 필드가 없어 'AI 점검 전'
    ]


def _empty_message(role: str | None, query: str, group: str) -> str:
    """목록이 비었을 때 안내. 검색어가 없으면 역할별 조회 범위(§6.1)를 알려 줘 고장처럼 보이지 않게 한다."""
    if query.strip() or group in ("완료된 업무", "재검토 요청"):
        return "조건에 맞는 케이스가 없습니다. 업무 구분이나 필터를 바꿔 보세요."
    if role == "reviewer":
        return ("검토자는 배정받은 케이스만 보입니다. 아직 배정된 케이스가 없어요. "
                "관리자가 케이스를 열어 배정하면 여기에 나타납니다.")
    if role == "registrar":
        return "접수 담당자는 본인이 등록한 케이스만 보입니다. [+ 케이스 등록]으로 검사를 등록해 보세요."
    return "등록된 케이스가 없습니다. [+ 케이스 등록]으로 검사를 등록해 보세요."


def _open(case: dict) -> None:
    """[열기]: 그 케이스를 고르고(§7 공유 키) 케이스 화면으로 간다. 콜백이라 화면을 그리기 전에 바뀐다."""
    st.session_state["selected_case_id"] = case["case_id"]
    st.session_state["selected_image_id"] = case["image_id"]
    st.session_state["nav_screen"] = "case"


def _go_register() -> None:
    st.session_state["nav_screen"] = "register"


def _go_batch() -> None:
    st.session_state["nav_screen"] = "batch"


def _go_users() -> None:
    st.session_state["nav_screen"] = "users"


ALL = "전체"
EXAM_OPTIONS = {ALL: ALL, "X-ray": "X-ray", "CT": "CT", "MRI": "MRI", "기타": "Other"}  # 화면 → 저장값 (§3.3)
QUALITY_OPTIONS = {ALL: "any", "점검 전": None, "경고 없음": "pass", "확인 필요": "needs_check"}
AI_OPTIONS = {ALL: "any", "AI 점검 전": None, "경고 없음": "pass", "확인 필요": "review", "AI 점검 불가": "unavailable"}
UNASSIGNED = "배정 전"


def _case_options(cases: list[dict]) -> dict:
    """케이스 고르는 칸의 문구 → case_id. 표시명·설명이 같으면 번호를 붙여 구분한다."""
    options = {}
    for case in cases:
        base = f'{case.get("case_label", "")} · {case.get("description", "")}'
        label, n = base, 2
        while label in options:
            label, n = f"{base} ({n})", n + 1
        options[label] = case["case_id"]
    return options


def _apply_filters(cases: list[dict], *, case_id: str | None, exam: str, reviewer: str | None,
                   quality: str, ai: str = "any") -> list[dict]:
    """고르는 칸으로 거른다. reviewer는 uid, "" 이면 배정 전, None이면 전체. quality·ai가 "any"면 전체."""
    out = []
    for c in cases:
        if case_id and c["case_id"] != case_id:
            continue
        if exam != ALL and c.get("exam_type") != exam:
            continue
        if reviewer is not None and (c.get("assigned_reviewer_uid") or "") != reviewer:
            continue
        if quality != "any" and c.get("latest_quality_status") != quality:
            continue
        if ai != "any" and c.get("latest_ai_status") != ai:
            continue
        out.append(c)
    return out


def _pick_group(group: str) -> None:
    st.session_state["case_list_group"] = group


def render() -> None:
    user = st.session_state.get("auth_user", {})
    # 오른쪽 버튼은 헤더의 비밀번호 변경·로그아웃과 같은 폭 (style.action_row). 보이는 버튼만 칸을 만든다.
    buttons = []
    if user.get("role") == "admin" and not is_dev_mode():  # 개발 모드에는 실제 계정이 없다 (PR #85 리뷰)
        buttons.append(("사용자 관리", "case_list_users", _go_users, "secondary"))
    if user.get("role") in REGISTER_ROLES:  # 일괄 점검도 접수 담당·관리자 (계약 v2.9 §6.1)
        buttons.append(("영상 일괄 점검", "case_list_batch", _go_batch, "secondary"))
        buttons.append((r"\+ 케이스 등록", "case_list_add", _go_register, "primary"))
    title_col, button_cols = style.action_row(len(buttons))
    with title_col:
        style.page_header("케이스 목록", "케이스를 열어 배정·검토·영상 처리를 진행합니다.")
    for col, (label, key, go, kind) in zip(button_cols, buttons):
        col.button(label, type=kind, key=key, use_container_width=True, on_click=go)

    try:
        # 로그인한 사용자의 uid로 조회 범위를 검사한다 (§6.1). app.py가 로그인 후에만 이 화면을 그린다.
        found = search_cases(actor_uid=user.get("uid", ""))
    except AppError as err:
        style.show_app_error(err)
        return
    names = auth.display_names(c.get("assigned_reviewer_uid") for c in found)
    flash = st.session_state.pop("case_list_flash", None)  # 케이스 화면에서 삭제한 직후 안내
    if flash:
        st.success(flash)

    # 고르는 칸: 케이스(글자를 치면 줄어든다) · 검사 종류 · 담당 검토자
    by_case = _case_options(found)
    reviewer_options = {ALL: None, UNASSIGNED: ""}
    for uid in sorted({c.get("assigned_reviewer_uid") for c in found if c.get("assigned_reviewer_uid")},
                      key=lambda u: names.get(u, u)):
        label, n = names.get(uid, uid), 2
        while label in reviewer_options:
            label, n = f"{names.get(uid, uid)} ({n})", n + 1
        reviewer_options[label] = uid
    case_col, exam_col, reviewer_col, quality_col, ai_col = st.columns([2.0, 0.9, 1.1, 1.0, 1.1])
    picked_case = case_col.selectbox("케이스", [ALL, *by_case], key="case_list_f_case")
    exam = EXAM_OPTIONS[exam_col.selectbox("검사 종류", list(EXAM_OPTIONS), key="case_list_f_exam")]
    picked_reviewer = reviewer_col.selectbox("담당 검토자", list(reviewer_options), key="case_list_f_reviewer")
    quality_label = quality_col.selectbox("자동 점검", list(QUALITY_OPTIONS), key="case_list_f_quality")
    ai_label = ai_col.selectbox("AI 촬영 점검", list(AI_OPTIONS), key="case_list_f_ai")

    # 업무 구분: 칸 자체를 누르는 버튼 (건수 포함)
    group = st.session_state.get("case_list_group", "처리할 업무")
    if group not in WORK_GROUPS:
        group = "처리할 업무"
    filtered = _apply_filters(found, case_id=by_case.get(picked_case), exam=exam,
                              reviewer=reviewer_options.get(picked_reviewer), quality="any")
    counts = _work_counts(filtered)
    for col, name in zip(st.columns([1, 1, 1, 1, 1.6]), WORK_GROUPS):
        col.button(f"{name}  {counts[name]}", key=f"case_list_group_{name}", use_container_width=True,
                   type="primary" if name == group else "secondary", on_click=_pick_group, args=(name,))

    cases = _filter_by_work(_apply_filters(filtered, case_id=None, exam=ALL, reviewer=None,
                                           quality=QUALITY_OPTIONS[quality_label], ai=AI_OPTIONS[ai_label]), group)
    with style.card():
        if not cases:
            narrowed = (picked_case != ALL or exam != ALL or picked_reviewer != ALL or quality_label != ALL
                        or ai_label != ALL)
            st.info(_empty_message(user.get("role"), "필터" if narrowed else "", group))
            return
        for col, title in zip(st.columns(ROW_WIDTHS), ROW_TITLES):
            col.markdown(f'<span class="pacs-row-head">{title}</span>', unsafe_allow_html=True)
        for case in cases:
            row = st.columns(ROW_WIDTHS)
            for col, cell in zip(row, _row_cells(case, names)):
                col.markdown(f'<div class="pacs-row-cell">{cell}</div>', unsafe_allow_html=True)
            row[-1].button("열기", key=f"case_list_open_{case['case_id']}", use_container_width=True,
                           on_click=_open, args=(case,))
