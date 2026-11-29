"""검토·이력 탭 화면 테스트 (이슈 #66)."""

from datetime import datetime, timezone

import pytest
from streamlit.testing.v1 import AppTest

from src.ui import workflow_panel


PANEL_SCRIPT = """
import streamlit as st
from src.ui import workflow_panel
st.session_state.setdefault(
    "auth_user",
    {"uid": "uid_reviewer", "role": "reviewer", "display_name": "검토자"},
)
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
