"""검토·이력 탭 화면 테스트 (이슈 #66)."""

from datetime import datetime, timezone

import pytest
from streamlit.testing.v1 import AppTest

from src.errors import StorageError
from src.services import cases, reports, workflow
from src.ui import workflow_panel


PANEL_SCRIPT = """
import streamlit as st
from src.ui import workflow_panel
st.session_state.setdefault("auth_user", {"uid": "uid_reviewer", "role": "reviewer"})
{setup}
workflow_panel.render()
"""


def run_panel(setup: str = "") -> AppTest:
    return AppTest.from_string(
        PANEL_SCRIPT.replace("{setup}", setup), default_timeout=30
    ).run()


@pytest.mark.parametrize(
    ("status", "role", "assigned", "expected"),
    [
        ("registered", "admin", False, []),
        ("assigned", "reviewer", True, ["start_review"]),
        ("assigned", "reviewer", False, []),
        ("reviewing", "reviewer", True, ["request_recheck", "complete_review"]),
        ("needs_review", "reviewer", True, ["resume_review"]),
        ("completed", "admin", False, []),
    ],
)
def test_available_actions_follows_workflow_contract(status, role, assigned, expected):
    assert workflow_panel.available_actions(status, role, assigned) == expected


def test_format_history_record_explains_event_note_and_processing():
    created_at = datetime(2026, 11, 29, 1, 2, tzinfo=timezone.utc)

    event = workflow_panel.format_history_record({
        "record_type": "case_event",
        "action": "start_review",
        "actor_uid": "uid_reviewer",
        "created_at": created_at,
    })
    note = workflow_panel.format_history_record({
        "record_type": "review_note",
        "content": "밝기 확인",
        "author_uid": "uid_reviewer",
        "created_at": created_at,
    })
    processing = workflow_panel.format_history_record({
        "record_type": "processing_run",
        "algorithm": "median",
        "params": {"kernel_size": 5},
        "actor_uid": "uid_reviewer",
        "created_at": created_at,
    })

    assert event["kind"] == "상태 변경"
    assert event["summary"] == "검토 시작"
    assert note["kind"] == "검토 메모"
    assert note["summary"] == "밝기 확인"
    assert processing["kind"] == "영상 처리"
    assert "median" in processing["summary"]
    assert "kernel_size=5" in processing["summary"]
    assert event["actor"] == note["actor"] == "uid_reviewer"
    assert event["created_at"] == "2026-11-29 10:02 KST"


def test_panel_asks_to_select_case_when_nothing_selected():
    at = run_panel()

    assert not at.exception
    assert [item.value for item in at.info] == [
        "케이스 목록 탭에서 케이스를 먼저 선택해 주세요."
    ]


@pytest.fixture
def panel_services(monkeypatch):
    calls = []
    current_case = {
        "case_id": "case_demo",
        "image_id": "img_demo",
        "case_label": "CASE-001",
        "status": "assigned",
        "assigned_reviewer_uid": "uid_reviewer",
    }

    def load_case(case_id, *, actor_uid):
        calls.append(("load", case_id, actor_uid))
        return dict(current_case)

    def get_history(case_id, *, actor_uid):
        calls.append(("history", case_id, actor_uid))
        return [{
            "record_type": "case_event",
            "action": "assign_case",
            "actor_uid": "uid_admin",
            "created_at": datetime(2026, 11, 29, tzinfo=timezone.utc),
        }]

    monkeypatch.setattr(cases, "load_case", load_case)
    monkeypatch.setattr(reports, "get_case_history", get_history)
    monkeypatch.setattr(
        workflow,
        "transition_case",
        lambda case_id, action, actor_uid, note="": calls.append(
            ("transition", case_id, action, actor_uid, note)
        ) or {**current_case, "status": "reviewing"},
    )
    monkeypatch.setattr(
        workflow,
        "assign_case",
        lambda case_id, reviewer_uid, actor_uid: calls.append(
            ("assign", case_id, reviewer_uid, actor_uid)
        ) or {**current_case, "status": "assigned"},
    )
    monkeypatch.setattr(
        reports,
        "add_review_note",
        lambda case_id, image_id, actor_uid, content, run_id=None: calls.append(
            ("note", case_id, image_id, actor_uid, content, run_id)
        ) or "note_test",
    )
    return current_case, calls


def test_panel_loads_case_and_history_with_logged_in_uid(panel_services):
    _, calls = panel_services

    at = run_panel('st.session_state["selected_case_id"] = "case_demo"')

    assert not at.exception
    assert ("load", "case_demo", "uid_reviewer") in calls
    assert ("history", "case_demo", "uid_reviewer") in calls
    assert any("검토자 배정" in item.value for item in at.markdown)


def test_reviewer_can_start_assigned_case(panel_services):
    _, calls = panel_services
    at = run_panel('st.session_state["selected_case_id"] = "case_demo"')

    at.button(key="workflow_action_start_review").click().run()

    assert ("transition", "case_demo", "start_review", "uid_reviewer", "") in calls
    assert any("검토 시작 작업을 저장했습니다" in item.value for item in at.success)


def test_recheck_passes_required_reason(panel_services):
    current_case, calls = panel_services
    current_case["status"] = "reviewing"
    at = run_panel('st.session_state["selected_case_id"] = "case_demo"')

    at.text_area(key="workflow_recheck_note").input("밝기 다시 확인").run()
    at.button(key="workflow_action_request_recheck").click().run()

    assert (
        "transition", "case_demo", "request_recheck", "uid_reviewer", "밝기 다시 확인"
    ) in calls


def test_reviewer_can_save_note_for_selected_image(panel_services):
    _, calls = panel_services
    at = run_panel('st.session_state["selected_case_id"] = "case_demo"')

    at.text_area(key="workflow_note_content").input("중앙부 잡음 확인").run()
    at.button(key="workflow_note_save").click().run()

    assert (
        "note", "case_demo", "img_demo", "uid_reviewer", "중앙부 잡음 확인", None
    ) in calls
    assert any("검토 메모를 저장했습니다" in item.value for item in at.success)


def test_admin_can_assign_reviewer_uid(panel_services):
    current_case, calls = panel_services
    current_case.update(status="registered", assigned_reviewer_uid=None)
    setup = '''
st.session_state["auth_user"] = {"uid": "uid_admin", "role": "admin"}
st.session_state["selected_case_id"] = "case_demo"
'''
    at = run_panel(setup)

    at.text_input(key="workflow_reviewer_uid").input("uid_new_reviewer").run()
    at.button(key="workflow_assign").click().run()

    assert ("assign", "case_demo", "uid_new_reviewer", "uid_admin") in calls


def test_action_error_is_shown_without_success(panel_services, monkeypatch):
    def fail(*args, **kwargs):
        raise StorageError("업무 상태를 저장하지 못했습니다.")

    monkeypatch.setattr(workflow, "transition_case", fail)
    at = run_panel('st.session_state["selected_case_id"] = "case_demo"')

    at.button(key="workflow_action_start_review").click().run()

    assert [item.value for item in at.error] == ["업무 상태를 저장하지 못했습니다."]
    assert not at.success


def test_history_storage_error_is_error_in_production(panel_services, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")

    def fail(*args, **kwargs):
        raise StorageError("케이스 이력을 불러오지 못했습니다.")

    monkeypatch.setattr(reports, "get_case_history", fail)
    at = run_panel('st.session_state["selected_case_id"] = "case_demo"')

    assert not at.exception
    assert [item.value for item in at.error] == ["케이스 이력을 불러오지 못했습니다."]
    assert not any("케이스 이력을 불러오지 못했습니다" in item.value for item in at.info)
