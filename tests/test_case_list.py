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

def test_table_shows_reviewer_status_and_quality():
    table = case_list._cases_table(
        [_case(), _case(case_id="case_2", assigned_reviewer_uid="uid_rev", status="reviewing",
                        latest_quality_status="needs_check")],
        {"uid_rev": "김검토"},
    )
    header, _, first, second = table.splitlines()
    assert "담당 검토자" in header and "자동 점검" in header
    assert "배정 전" in first and ">접수<" in first and ">점검 전<" in first
    assert "김검토" in second and ">검토 중<" in second and ">확인 필요<" in second


def test_table_escapes_user_text():
    table = case_list._cases_table([_case(case_label="<b>x</b>", assigned_reviewer_uid="u")], {"u": "<i>y</i>"})
    assert "<b>" not in table and "&lt;b&gt;" in table and "&lt;i&gt;" in table


def test_dev_mode_list_shows_new_columns(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    assert not at.exception
    table = next(m.value for m in at.markdown if "담당 검토자" in m.value)
    assert "배정 전" in table and "점검 전" in table


# --- 오류 ---------------------------------------------------------------------

def test_table_rejects_unknown_quality_status():
    with pytest.raises(ValidationError):
        case_list._cases_table([_case(latest_quality_status="ok")], {})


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


def test_filter_splits_todo_and_done():
    cases = [_case(case_id=s, status=s) for s in STATUSES]
    assert [c["case_id"] for c in case_list._filter_by_work(cases, "처리할 업무")] == STATUSES[:4]
    assert [c["case_id"] for c in case_list._filter_by_work(cases, "완료된 업무")] == ["completed"]
    assert len(case_list._filter_by_work(cases, "전체")) == 5


def test_search_box_narrows_list_in_dev_mode(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    at.text_input(key="case_list_query").input("DEV-003").run()
    assert not at.exception
    table = next(m.value for m in at.markdown if "담당 검토자" in m.value)
    assert "DEV-003" in table and "DEV-001" not in table


def test_done_group_with_no_cases_shows_notice(monkeypatch):
    # 개발 모드 샘플은 모두 '접수' 상태라 완료된 업무가 없다 → 빈 목록 안내 (오류로 멈추지 않음)
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    at.radio(key="case_list_group").set_value("완료된 업무").run()
    assert not at.exception
    assert any("조건에 맞는 케이스가 없습니다" in i.value for i in at.info)


def test_option_labels_keep_same_named_cases_apart():
    labels = case_list._option_labels([_case(case_id="a"), _case(case_id="b"), _case(case_id="c")])
    assert list(labels) == ["LIDC-0001 · CHEST", "LIDC-0001 · CHEST (2)", "LIDC-0001 · CHEST (3)"]
    assert [c["case_id"] for c in labels.values()] == ["a", "b", "c"]


def test_case_chosen_in_another_tab_stays_selected(monkeypatch):
    # 등록 탭이 selected_case_id를 바꾸면 목록도 그 케이스를 기본 선택으로 보여 준다 (§7 공유 키)
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["selected_case_id"] = "case_dev_blur"
    at.run()
    assert not at.exception
    assert at.session_state["selected_case_id"] == "case_dev_blur"
    assert at.session_state["selected_image_id"] == "img_dev_blur"
