"""D 담당 업무 상태 전환 규칙 단위 테스트."""

from datetime import datetime, timezone

import pytest

from src.errors import (
    NotFoundError,
    PermissionDeniedError,
    StateConflictError,
    StorageError,
    ValidationError,
)
from src.services import workflow
from src.services.reports import add_review_note, get_case_history
from src.services.workflow import assign_case, check_transition, transition_case


@pytest.mark.parametrize(
    ("current_status", "action", "expected"),
    [
        ("registered", "assign_case", "assigned"),
        ("assigned", "start_review", "reviewing"),
        ("reviewing", "request_recheck", "needs_review"),
        ("needs_review", "resume_review", "reviewing"),
        ("reviewing", "complete_review", "completed"),
    ],
)
def test_admin_can_perform_every_allowed_transition(current_status, action, expected):
    result = check_transition(
        current_status,
        action,
        actor_role="admin",
        is_assigned_reviewer=False,
        note="영상 품질 재확인 필요",
        has_note_or_report=True,
    )

    assert result == expected


@pytest.mark.parametrize(
    ("current_status", "action", "expected"),
    [
        ("assigned", "start_review", "reviewing"),
        ("reviewing", "request_recheck", "needs_review"),
        ("needs_review", "resume_review", "reviewing"),
        ("reviewing", "complete_review", "completed"),
    ],
)
def test_assigned_reviewer_can_perform_review_transitions(
    current_status, action, expected
):
    result = check_transition(
        current_status,
        action,
        actor_role="reviewer",
        is_assigned_reviewer=True,
        note="영상 품질 재확인 필요",
        has_note_or_report=True,
    )

    assert result == expected


@pytest.mark.parametrize(
    ("current_status", "action"),
    [
        ("assigned", "start_review"),
        ("reviewing", "request_recheck"),
        ("needs_review", "resume_review"),
        ("reviewing", "complete_review"),
    ],
)
def test_unassigned_reviewer_is_rejected(current_status, action):
    with pytest.raises(PermissionDeniedError):
        check_transition(
            current_status,
            action,
            actor_role="reviewer",
            is_assigned_reviewer=False,
            note="재검토 필요",
            has_note_or_report=True,
        )


def test_reviewer_cannot_assign_case():
    with pytest.raises(PermissionDeniedError):
        check_transition(
            "registered",
            "assign_case",
            actor_role="reviewer",
            is_assigned_reviewer=True,
        )


@pytest.mark.parametrize("actor_role", ["registrar", "", "unknown"])
def test_role_without_review_permission_is_rejected(actor_role):
    with pytest.raises(PermissionDeniedError):
        check_transition(
            "assigned",
            "start_review",
            actor_role=actor_role,
            is_assigned_reviewer=True,
        )


@pytest.mark.parametrize("note", ["", "   ", None])
def test_request_recheck_requires_note(note):
    with pytest.raises(ValidationError):
        check_transition(
            "reviewing",
            "request_recheck",
            actor_role="reviewer",
            is_assigned_reviewer=True,
            note=note,
        )


def test_complete_review_requires_note_or_report():
    with pytest.raises(StateConflictError):
        check_transition(
            "reviewing",
            "complete_review",
            actor_role="reviewer",
            is_assigned_reviewer=True,
            has_note_or_report=False,
        )


@pytest.mark.parametrize(
    ("current_status", "action"),
    [
        ("registered", "start_review"),
        ("assigned", "complete_review"),
        ("completed", "start_review"),
        ("reviewing", "unknown_action"),
        ("unknown_status", "start_review"),
    ],
)
def test_undefined_transition_is_rejected(current_status, action):
    with pytest.raises(StateConflictError):
        check_transition(
            current_status,
            action,
            actor_role="admin",
            is_assigned_reviewer=False,
            note="사유",
            has_note_or_report=True,
        )


class ImmediateTransaction:
    """Firestore 트랜잭션 API를 단위 테스트에서 즉시 실행한다."""

    def get(self, ref):
        return ref.get()

    def update(self, ref, data):
        ref.update(data)

    def set(self, ref, data):
        ref.set(data)


class IteratorTransaction(ImmediateTransaction):
    """실제 Firestore처럼 get 결과를 반복자로 반환한다."""

    def get(self, ref):
        return iter([ref.get()])


@pytest.fixture
def workflow_db(fake_db, monkeypatch):
    monkeypatch.setattr(
        workflow,
        "_run_transaction",
        lambda db, operation: operation(ImmediateTransaction()),
    )
    fake_db.data["users"] = {
        "uid_admin": {"role": "admin", "active": True},
        "uid_reviewer": {"role": "reviewer", "active": True},
        "uid_other_reviewer": {"role": "reviewer", "active": True},
        "uid_registrar": {"role": "registrar", "active": True},
        "uid_inactive": {"role": "reviewer", "active": False},
        # active가 bool True가 아닌 값: auth.get_user_role과 같은 기준으로 모두 비활성 처리
        "uid_active_str_false": {"role": "admin", "active": "false"},
        "uid_active_one": {"role": "reviewer", "active": 1},
        "uid_active_missing": {"role": "reviewer"},
        "uid_no_role": {"active": True},
    }
    fake_db.data["cases"] = {
        "case_demo": {
            "status": "registered",
            "assigned_reviewer_uid": None,
            "registered_by": "uid_registrar",
        }
    }
    return fake_db


def test_transaction_snapshot_accepts_firestore_iterator(workflow_db):
    ref = workflow_db.collection("cases").document("case_demo")

    snapshot = workflow._transaction_snapshot(IteratorTransaction(), ref)

    assert snapshot.exists
    assert snapshot.to_dict()["status"] == "registered"


def test_assign_case_updates_case_and_creates_event(workflow_db):
    result = assign_case("case_demo", "uid_reviewer", "uid_admin")

    stored = workflow_db.data["cases"]["case_demo"]
    assert result["case_id"] == "case_demo"
    assert result["status"] == "assigned"
    assert result["assigned_reviewer_uid"] == "uid_reviewer"
    assert stored["status"] == "assigned"
    assert stored["assigned_reviewer_uid"] == "uid_reviewer"

    events = list(workflow_db.data["case_events"].values())
    assert len(events) == 1
    assert events[0]["action"] == "assign_case"
    assert events[0]["from_status"] == "registered"
    assert events[0]["to_status"] == "assigned"
    assert events[0]["actor_uid"] == "uid_admin"


@pytest.mark.parametrize("actor_uid", ["uid_registrar", "uid_reviewer"])
def test_assign_case_requires_admin(workflow_db, actor_uid):
    with pytest.raises(PermissionDeniedError):
        assign_case("case_demo", "uid_reviewer", actor_uid)


@pytest.mark.parametrize("reviewer_uid", ["uid_registrar", "uid_inactive"])
def test_assign_case_requires_active_reviewer(workflow_db, reviewer_uid):
    with pytest.raises(PermissionDeniedError):
        assign_case("case_demo", reviewer_uid, "uid_admin")


def test_assign_case_rejects_unknown_reviewer(workflow_db):
    with pytest.raises(NotFoundError):
        assign_case("case_demo", "uid_missing", "uid_admin")


def test_assign_case_rejects_missing_case(workflow_db):
    with pytest.raises(NotFoundError):
        assign_case("case_missing", "uid_reviewer", "uid_admin")


def test_assign_case_rejects_duplicate_assignment(workflow_db):
    assign_case("case_demo", "uid_reviewer", "uid_admin")

    with pytest.raises(StateConflictError):
        assign_case("case_demo", "uid_reviewer", "uid_admin")


def test_transition_case_starts_review_and_creates_event(workflow_db):
    assign_case("case_demo", "uid_reviewer", "uid_admin")

    result = transition_case("case_demo", "start_review", "uid_reviewer")

    assert result["status"] == "reviewing"
    assert workflow_db.data["cases"]["case_demo"]["status"] == "reviewing"
    events = list(workflow_db.data["case_events"].values())
    assert [event["action"] for event in events] == ["assign_case", "start_review"]


def test_transition_case_rejects_unassigned_reviewer(workflow_db):
    assign_case("case_demo", "uid_reviewer", "uid_admin")

    with pytest.raises(PermissionDeniedError):
        transition_case("case_demo", "start_review", "uid_other_reviewer")


def test_transition_case_records_recheck_note(workflow_db):
    assign_case("case_demo", "uid_reviewer", "uid_admin")
    transition_case("case_demo", "start_review", "uid_reviewer")

    result = transition_case(
        "case_demo",
        "request_recheck",
        "uid_reviewer",
        note="  밝기 확인 필요  ",
    )

    assert result["status"] == "needs_review"
    events = list(workflow_db.data["case_events"].values())
    assert events[-1]["note"] == "밝기 확인 필요"


def test_transition_case_requires_content_before_completion(workflow_db):
    assign_case("case_demo", "uid_reviewer", "uid_admin")
    transition_case("case_demo", "start_review", "uid_reviewer")

    with pytest.raises(StateConflictError):
        transition_case("case_demo", "complete_review", "uid_reviewer")


def test_transition_case_completes_when_note_exists(workflow_db):
    assign_case("case_demo", "uid_reviewer", "uid_admin")
    transition_case("case_demo", "start_review", "uid_reviewer")
    workflow_db.data["review_notes"] = {
        "note_demo": {"case_id": "case_demo", "content": "검토 완료"}
    }

    result = transition_case("case_demo", "complete_review", "uid_reviewer")

    assert result["status"] == "completed"


def test_transition_case_rejects_duplicate_action(workflow_db):
    assign_case("case_demo", "uid_reviewer", "uid_admin")
    transition_case("case_demo", "start_review", "uid_reviewer")

    with pytest.raises(StateConflictError):
        transition_case("case_demo", "start_review", "uid_reviewer")


@pytest.fixture
def review_note_db(workflow_db):
    workflow_db.data["cases"]["case_demo"].update({
        "status": "assigned",
        "assigned_reviewer_uid": "uid_reviewer",
    })
    workflow_db.data["cases"]["case_other"] = {
        "status": "assigned",
        "assigned_reviewer_uid": "uid_other_reviewer",
        "registered_by": "uid_registrar",
    }
    workflow_db.data["images"] = {
        "img_demo": {"case_id": "case_demo", "kind": "original"},
        "img_other": {"case_id": "case_other", "kind": "original"},
    }
    workflow_db.data["processing_runs"] = {
        "run_demo": {
            "case_id": "case_demo",
            "source_image_id": "img_demo",
        },
        "run_other": {
            "case_id": "case_other",
            "source_image_id": "img_other",
        },
    }
    return workflow_db


def test_add_review_note_saves_trimmed_content(review_note_db):
    note_id = add_review_note(
        "case_demo",
        "img_demo",
        "uid_reviewer",
        "  밝기와 대비 확인  ",
    )

    assert note_id.startswith("note_")
    stored = review_note_db.data["review_notes"][note_id]
    assert stored["case_id"] == "case_demo"
    assert stored["image_id"] == "img_demo"
    assert stored["run_id"] is None
    assert stored["content"] == "밝기와 대비 확인"
    assert stored["author_uid"] == "uid_reviewer"
    assert "created_at" in stored


def test_add_review_note_links_processing_run(review_note_db):
    note_id = add_review_note(
        "case_demo",
        "img_demo",
        "uid_admin",
        "Median 결과 확인",
        run_id="run_demo",
    )

    assert review_note_db.data["review_notes"][note_id]["run_id"] == "run_demo"


@pytest.mark.parametrize("content", ["", "   ", None])
def test_add_review_note_rejects_empty_content(review_note_db, content):
    with pytest.raises(ValidationError):
        add_review_note("case_demo", "img_demo", "uid_reviewer", content)


@pytest.mark.parametrize(
    "actor_uid",
    ["uid_registrar", "uid_inactive", "uid_active_str_false", "uid_missing", ""],
)
def test_add_review_note_rejects_unauthorized_actor(review_note_db, actor_uid):
    with pytest.raises(PermissionDeniedError):
        add_review_note("case_demo", "img_demo", actor_uid, "검토 메모")


def test_add_review_note_rejects_unassigned_reviewer(review_note_db):
    with pytest.raises(PermissionDeniedError):
        add_review_note(
            "case_demo",
            "img_demo",
            "uid_other_reviewer",
            "검토 메모",
        )


@pytest.mark.parametrize(
    ("case_id", "image_id"),
    [("case_missing", "img_demo"), ("case_demo", "img_missing")],
)
def test_add_review_note_rejects_missing_target(review_note_db, case_id, image_id):
    with pytest.raises(NotFoundError):
        add_review_note(case_id, image_id, "uid_admin", "검토 메모")


def test_add_review_note_rejects_image_from_other_case(review_note_db):
    with pytest.raises(ValidationError):
        add_review_note("case_demo", "img_other", "uid_admin", "검토 메모")


def test_add_review_note_rejects_missing_processing_run(review_note_db):
    with pytest.raises(NotFoundError):
        add_review_note(
            "case_demo",
            "img_demo",
            "uid_admin",
            "검토 메모",
            run_id="run_missing",
        )


def test_add_review_note_rejects_run_from_other_case(review_note_db):
    with pytest.raises(ValidationError):
        add_review_note(
            "case_demo",
            "img_demo",
            "uid_admin",
            "검토 메모",
            run_id="run_other",
        )


@pytest.fixture
def case_history_db(workflow_db):
    workflow_db.data["users"]["uid_other_registrar"] = {
        "role": "registrar",
        "active": True,
    }
    workflow_db.data["cases"]["case_demo"].update({
        "status": "reviewing",
        "assigned_reviewer_uid": "uid_reviewer",
    })
    workflow_db.data["cases"]["case_other"] = {
        "status": "assigned",
        "assigned_reviewer_uid": "uid_other_reviewer",
        "registered_by": "uid_other_registrar",
    }
    workflow_db.data["case_events"] = {
        "evt_old": {
            "case_id": "case_demo",
            "action": "assign_case",
            "created_at": datetime(2026, 11, 27, 1, tzinfo=timezone.utc),
        },
        "evt_other": {
            "case_id": "case_other",
            "action": "assign_case",
            "created_at": datetime(2026, 11, 27, 4, tzinfo=timezone.utc),
        },
    }
    workflow_db.data["review_notes"] = {
        "note_middle": {
            "case_id": "case_demo",
            "content": "검토 메모",
            "created_at": datetime(2026, 11, 27, 2, tzinfo=timezone.utc),
        },
    }
    workflow_db.data["processing_runs"] = {
        "run_new": {
            "case_id": "case_demo",
            "algorithm": "median",
            "created_at": datetime(2026, 11, 27, 3, tzinfo=timezone.utc),
        },
    }
    return workflow_db


def test_get_case_history_combines_records_latest_first(case_history_db):
    history = get_case_history("case_demo", actor_uid="uid_admin")

    assert [item["record_type"] for item in history] == [
        "processing_run",
        "review_note",
        "case_event",
    ]
    assert [item["record_id"] for item in history] == [
        "run_new",
        "note_middle",
        "evt_old",
    ]
    assert all(item["case_id"] == "case_demo" for item in history)


@pytest.mark.parametrize("actor_uid", ["uid_registrar", "uid_reviewer", "uid_admin"])
def test_get_case_history_allows_actor_in_scope(case_history_db, actor_uid):
    assert len(get_case_history("case_demo", actor_uid=actor_uid)) == 3


@pytest.mark.parametrize(
    "actor_uid",
    ["uid_other_registrar", "uid_other_reviewer", "uid_inactive", "uid_missing", ""],
)
def test_get_case_history_rejects_actor_out_of_scope(case_history_db, actor_uid):
    with pytest.raises(PermissionDeniedError):
        get_case_history("case_demo", actor_uid=actor_uid)


def test_get_case_history_rejects_missing_case(case_history_db):
    with pytest.raises(NotFoundError):
        get_case_history("case_missing", actor_uid="uid_admin")


def test_get_case_history_rejects_dev_mode_with_clear_message(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")

    def no_db():
        raise AssertionError("개발 모드에서는 Firestore에 연결하지 않아야 한다")

    monkeypatch.setattr("src.services.firebase_client.get_db", no_db)
    with pytest.raises(StorageError) as info:
        get_case_history("case_dev_normal", actor_uid="dev-admin")

    assert str(info.value) == (
        "개발 모드에서는 케이스 이력을 불러오지 않습니다. "
        "이력 조회는 실제 Firebase에 연결해 확인합니다 (TEAM_CONTRACT §7.1)."
    )


# --- 역할 확인은 auth.get_user_role 기준 (§6.1) -------------------------------

def test_workflow_uses_auth_get_user_role(workflow_db, monkeypatch):
    calls = []

    def fake_role(uid):
        calls.append(uid)
        return {"uid_admin": "admin", "uid_reviewer": "reviewer"}[uid]

    monkeypatch.setattr(workflow.auth, "get_user_role", fake_role)
    assign_case("case_demo", "uid_reviewer", "uid_admin")
    transition_case("case_demo", "start_review", "uid_reviewer")
    assert calls == ["uid_admin", "uid_reviewer", "uid_reviewer"]  # 실행자, 배정 대상, 실행자


@pytest.mark.parametrize("actor_uid", ["uid_active_str_false", "uid_missing", "", None])
def test_assign_case_rejects_actor_not_active_true(workflow_db, actor_uid):
    with pytest.raises(PermissionDeniedError):
        assign_case("case_demo", "uid_reviewer", actor_uid)


@pytest.mark.parametrize("reviewer_uid", ["uid_active_one", "uid_active_missing", "uid_no_role"])
def test_assign_case_rejects_reviewer_not_active_true(workflow_db, reviewer_uid):
    with pytest.raises(PermissionDeniedError):
        assign_case("case_demo", reviewer_uid, "uid_admin")
    assert workflow_db.data["cases"]["case_demo"]["status"] == "registered"


@pytest.mark.parametrize("reviewer_uid", ["", None])
def test_assign_case_rejects_empty_reviewer_uid(workflow_db, reviewer_uid):
    with pytest.raises(NotFoundError):
        assign_case("case_demo", reviewer_uid, "uid_admin")


def test_transition_case_rejects_actor_not_active_true(workflow_db):
    workflow_db.data["cases"]["case_demo"].update(status="assigned", assigned_reviewer_uid="uid_active_one")
    with pytest.raises(PermissionDeniedError):
        transition_case("case_demo", "start_review", "uid_active_one")
    assert workflow_db.data["cases"]["case_demo"]["status"] == "assigned"


# --- 개발 모드 (§7.1) ----------------------------------------------------------

@pytest.mark.parametrize("call", [
    lambda: assign_case("case_dev_normal", "uid_reviewer", "dev-admin"),
    lambda: transition_case("case_dev_normal", "start_review", "dev-admin"),
], ids=["assign_case", "transition_case"])
def test_dev_mode_rejects_with_clear_message(monkeypatch, call):
    monkeypatch.setenv("APP_ENV", "development")

    def no_db():
        raise AssertionError("개발 모드에서는 Firestore에 연결하지 않아야 한다")

    monkeypatch.setattr("src.services.firebase_client.get_db", no_db)
    with pytest.raises(StorageError) as info:
        call()
    assert str(info.value) == workflow.DEV_MODE_MESSAGE
    assert "APP_ENV=development" not in str(info.value)  # 이미 개발 모드인데 개발 모드로 안내하지 않는다


def test_production_mode_still_saves_transition(workflow_db):
    # fake_db fixture는 APP_ENV=production이다: 개발 모드 차단이 실제 동작을 막지 않는지 확인
    assert assign_case("case_demo", "uid_reviewer", "uid_admin")["status"] == "assigned"


# --- Firestore 조회 방식 -------------------------------------------------------

def test_has_note_or_report_uses_filter_keyword():
    """위치 인자 where("case_id", "==", …)는 실제 SDK에서 UserWarning이 난다 → filter=FieldFilter만 허용."""
    seen = []

    class KeywordOnlyQuery:
        def where(self, *args, filter=None):
            assert not args, "where는 filter= 키워드로만 불러야 한다"
            seen.append((filter.field_path, filter.op_string, filter.value))
            return self

        def stream(self):
            return iter([])

    class Db:
        def collection(self, name):
            return KeywordOnlyQuery()

    assert workflow._has_note_or_report(Db(), "case_demo") is False
    assert seen == [("case_id", "==", "case_demo")] * 2  # review_notes, reports


def test_has_note_or_report_finds_matching_case_only(workflow_db):
    workflow_db.data["review_notes"] = {"n1": {"case_id": "case_other", "content": "다른 케이스"}}
    assert workflow._has_note_or_report(workflow_db, "case_demo") is False
    workflow_db.data["reports"] = {"r1": {"case_id": "case_demo"}}
    assert workflow._has_note_or_report(workflow_db, "case_demo") is True
