"""케이스 목록 화면 테스트 (A 소유, TEAM_CONTRACT §7 케이스 목록, #58).

§7 필수 정보: 케이스 ID, 검사 종류, 담당자, 업무 상태, 자동 점검 상태.
"""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src.errors import ValidationError
from src.ui import case_list

APP_PATH = str(Path(__file__).resolve().parents[1] / "app.py")


def _case(**over):
    case = {"case_id": "case_1", "image_id": "img_1", "case_label": "LIDC-0001", "exam_type": "X-ray",
            "description": "CHEST", "status": "registered", "assigned_reviewer_uid": None,
            "latest_quality_status": None}
    return {**case, **over}


# --- 정상 ---------------------------------------------------------------------

def test_row_shows_reviewer_status_and_quality():
    first = case_list._row_cells(_case(), {})
    second = case_list._row_cells(_case(assigned_reviewer_uid="uid_rev", status="reviewing",
                                        latest_quality_status="needs_check"), {"uid_rev": "김검토"})
    assert "LIDC-0001" in first[0] and "CHEST" in first[0]
    assert first[2] == "배정 전" and ">접수<" in first[3] and ">점검 전<" in first[4]
    assert second[2] == "김검토" and ">검토 중<" in second[3] and ">확인 필요<" in second[4]


def test_row_escapes_user_text():
    cells = case_list._row_cells(_case(case_label="<b>x</b>", assigned_reviewer_uid="u"), {"u": "<i>y</i>"})
    joined = "".join(cells)
    assert "<b>x</b>" not in joined and "&lt;b&gt;" in joined and "&lt;i&gt;" in joined


def _all_text(at):
    return "\n".join(str(m.value) for m in at.markdown)


@pytest.mark.parametrize("role, query, group, expected", [
    ("reviewer", "", "처리할 업무", "배정받은 케이스만"),
    ("registrar", "", "전체", "본인이 등록한 케이스만"),
    ("admin", "", "처리할 업무", "등록된 케이스가 없습니다"),
    ("reviewer", "필터", "처리할 업무", "필터를 바꿔"),
    ("admin", "", "완료된 업무", "필터를 바꿔"),
])
def test_empty_message_explains_scope_by_role(role, query, group, expected):
    assert expected in case_list._empty_message(role, query, group)


# --- 오류 ---------------------------------------------------------------------

def test_row_rejects_unknown_quality_status():
    with pytest.raises(ValidationError):
        case_list._row_cells(_case(latest_quality_status="ok"), {})


def test_list_shows_error_message_when_search_fails(monkeypatch):
    from src.errors import StorageError

    def broken(*args, **kwargs):
        raise StorageError("케이스 목록을 불러오지 못했습니다.")

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setattr(case_list, "search_cases", broken)
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    assert not at.exception
    assert any("불러오지 못했습니다" in e.value for e in at.error)


# --- 처리할 업무 / 완료된 업무 필터 (§7) -----------------------------------------

STATUSES = ["registered", "assigned", "reviewing", "needs_review", "completed"]


def test_filter_splits_todo_recheck_and_done():
    cases = [_case(case_id=s, status=s) for s in STATUSES]
    assert [c["case_id"] for c in case_list._filter_by_work(cases, "처리할 업무")] == STATUSES[:3]
    assert [c["case_id"] for c in case_list._filter_by_work(cases, "재검토 요청")] == ["needs_review"]
    assert [c["case_id"] for c in case_list._filter_by_work(cases, "완료된 업무")] == ["completed"]
    assert len(case_list._filter_by_work(cases, "전체")) == 5
    assert case_list._work_counts(cases) == {"처리할 업무": 3, "재검토 요청": 1, "완료된 업무": 1, "전체": 5}


def test_case_filter_narrows_list_in_dev_mode(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    box = at.selectbox(key="case_list_f_case")
    box.set_value(next(o for o in box.options if o.startswith("DEV-003"))).run()
    assert not at.exception
    open_keys = [b.key for b in at.button if b.key and b.key.startswith("case_list_open_")]
    assert open_keys == ["case_list_open_case_dev_bright"]   # DEV-003 = bright 샘플 한 줄만


def test_done_group_with_no_cases_shows_notice(monkeypatch):
    # 개발 모드 샘플은 모두 '접수' 상태라 완료된 업무가 없다 → 빈 목록 안내 (오류로 멈추지 않음)
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    at.button(key="case_list_group_완료된 업무").click().run()   # 칸을 누르는 업무 구분 버튼
    assert not at.exception
    assert any("조건에 맞는 케이스가 없습니다" in i.value for i in at.info)




def test_dev_mode_list_shows_rows_with_open_buttons_only(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    assert not at.exception
    text = "\n".join(str(m.value) for m in at.markdown)
    assert "담당 검토자" in text and "배정 전" in text and "점검 전" in text
    assert not any(s.label == "케이스 선택" for s in at.selectbox)   # 예전 "케이스 선택" 드롭다운 없음
    assert len(at.tabs) == 0                                  # 케이스를 열기 전에는 뷰어·점검·검토 탭이 없다
    opens = [b for b in at.button if b.key and b.key.startswith("case_list_open_")]
    assert opens and all(b.label == "열기" for b in opens)


def test_open_goes_to_case_screen(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    at.button(key="case_list_open_case_dev_blur").click().run()
    assert not at.exception
    assert at.session_state["selected_case_id"] == "case_dev_blur"
    assert at.session_state["selected_image_id"] == "img_dev_blur"
    assert len(at.tabs) == 0                                  # 케이스 화면에는 작업 탭이 아직 없다
    at.button(key="case_view_back").click().run()             # ← 목록
    assert len(at.tabs) == 0 and any(b.key == "case_list_open_case_dev_blur" for b in at.button)


@pytest.mark.parametrize("role, shown", [("admin", True), ("registrar", True), ("reviewer", False)])
def test_register_button_only_for_registrar_and_admin(monkeypatch, role, shown):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["auth_user"] = {"uid": "dev-admin", "role": role, "display_name": "테스트", "id_token": ""}
    at.run()
    assert not at.exception
    assert any(b.key == "case_list_add" for b in at.button) is shown


def test_group_buttons_show_counts_and_switch(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    todo = at.button(key="case_list_group_처리할 업무")
    assert todo.label == "처리할 업무  7" and todo.proto.type == "primary"   # 고른 칸은 진한 파랑
    at.button(key="case_list_group_전체").click().run()
    assert at.button(key="case_list_group_전체").proto.type == "primary"
    assert at.session_state["case_list_group"] == "전체"


def test_apply_filters_by_exam_reviewer_and_quality():
    cases = [_case(case_id="a", exam_type="X-ray", assigned_reviewer_uid=None, latest_quality_status=None),
             _case(case_id="b", exam_type="CT", assigned_reviewer_uid="r1", latest_quality_status="pass"),
             _case(case_id="c", exam_type="CT", assigned_reviewer_uid="r2", latest_quality_status="needs_check")]
    ids = lambda **kw: [c["case_id"] for c in case_list._apply_filters(
        cases, **{"case_id": None, "exam": "전체", "reviewer": None, "quality": "any", **kw})]
    assert ids(exam="CT") == ["b", "c"]
    assert ids(reviewer="") == ["a"]            # 배정 전
    assert ids(reviewer="r2") == ["c"]
    assert ids(quality=None) == ["a"]           # 점검 전
    assert ids(quality="needs_check") == ["c"]
    assert ids(case_id="b") == ["b"]


def test_quality_filter_next_to_reviewer_filter(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    at.selectbox(key="case_list_f_quality").set_value("확인 필요").run()
    assert not at.exception
    assert any("조건에 맞는 케이스가 없습니다" in i.value for i in at.info)   # 개발 샘플은 모두 점검 전
    assert at.button(key="case_list_group_처리할 업무").label == "처리할 업무  7"  # 건수는 업무 구분 기준


# --- 영상 일괄 점검 화면 연결 (계약 v2.9 §6.1·§7) ------------------------------------

def _list_as(monkeypatch, user):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    if user is not None:
        at.session_state["auth_user"] = dict(user)
    return at.run()


def test_batch_button_opens_batch_screen_and_back(monkeypatch):
    at = _list_as(monkeypatch, None)  # 개발 모드 가상 관리자
    at.button(key="case_list_batch").click().run()
    assert not at.exception
    assert at.session_state["nav_screen"] == "batch"
    assert any(e.value == "영상 일괄 자동 점검" for e in at.subheader)
    at.button(key="batch_back").click().run()
    assert at.session_state["nav_screen"] == "list" and any(e.value == "케이스 목록" for e in at.subheader)


def test_registrar_sees_batch_button(monkeypatch):
    at = _list_as(monkeypatch, {"uid": "dev-reg", "role": "registrar", "display_name": "접수", "id_token": ""})
    assert any(b.key == "case_list_batch" for b in at.button)


def test_reviewer_cannot_open_batch_screen(monkeypatch):
    reviewer = {"uid": "dev-rev", "role": "reviewer", "display_name": "검토", "id_token": ""}
    at = _list_as(monkeypatch, reviewer)
    assert not any(b.key == "case_list_batch" for b in at.button)  # 버튼이 없다
    at.session_state["nav_screen"] = "batch"  # 세션 값을 억지로 바꿔도
    at.run()
    assert not at.exception
    assert not any(e.value == "영상 일괄 자동 점검" for e in at.subheader)
    assert any(e.value == "케이스 목록" for e in at.subheader)


# --- AI 촬영 점검 칸과 필터 (계약 v2.10 §7, #103) --------------------------------------

@pytest.mark.parametrize("ai_status, label", [
    (None, "AI 점검 전"), ("pass", "경고 없음"), ("review", "확인 필요"), ("unavailable", "AI 점검 불가"),
])
def test_row_shows_ai_status(ai_status, label):
    case = {"case_id": "c1", "case_label": "L", "description": "d", "exam_type": "X-ray", "status": "registered",
            "assigned_reviewer_uid": None, "latest_quality_status": "pass", "latest_ai_status": ai_status}
    cells = case_list._row_cells(case, {})
    assert len(cells) == len(case_list.ROW_TITLES) - 1 and label in cells[-1]


def test_old_case_without_ai_field_shows_not_checked():
    case = {"case_id": "c1", "case_label": "L", "description": "d", "exam_type": "X-ray", "status": "registered",
            "assigned_reviewer_uid": None, "latest_quality_status": None}  # v2.10 전에 등록한 케이스
    assert "AI 점검 전" in case_list._row_cells(case, {})[-1]


def test_unknown_ai_status_is_rejected():
    from src.ui import style

    with pytest.raises(ValidationError):
        style.ai_badge("needs_check")  # 화질 점검 값과 섞지 않는다


def test_ai_filter_picks_matching_cases():
    rows = [{"case_id": "a", "latest_ai_status": "review"}, {"case_id": "b", "latest_ai_status": "pass"},
            {"case_id": "c"}]
    pick = lambda ai: [c["case_id"] for c in case_list._apply_filters(  # noqa: E731
        rows, case_id=None, exam=case_list.ALL, reviewer=None, quality="any", ai=ai)]
    assert pick("review") == ["a"] and pick(None) == ["c"] and pick("any") == ["a", "b", "c"]


def test_list_screen_has_ai_column_and_filter(monkeypatch):
    from src.services import cases

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setattr(cases, "_DEV_AI", {"img_dev_normal": {"ai_check_id": "ai_1", "status": "review"}})
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    assert any("AI 촬영 점검" in m.value for m in at.markdown)  # 표 머리
    at.selectbox(key="case_list_f_ai").set_value("확인 필요").run()
    assert not at.exception
    assert [b.key for b in at.button if b.key and b.key.startswith("case_list_open_")] == ["case_list_open_case_dev_normal"]
