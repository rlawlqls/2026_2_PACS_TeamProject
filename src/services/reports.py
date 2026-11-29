"""메모·리포트·이력 (D 소유, TEAM_CONTRACT §4 D 계약).

A가 Day 0 선행 작업으로 만든 stub이다. 실제 구현은 D가 한다.
"""

import uuid

from src.config import is_dev_mode
from src.errors import (
    AppError,
    NotFoundError,
    PermissionDeniedError,
    StorageError,
    ValidationError,
)
from src.services import auth, firebase_client


#: 개발 모드에서 이력 조회를 부르면 내는 안내 (TEAM_CONTRACT §7.1)
DEV_MODE_MESSAGE = (
    "개발 모드에서는 케이스 이력을 불러오지 않습니다. "
    "이력 조회는 실제 Firebase에 연결해 확인합니다 (TEAM_CONTRACT §7.1)."
)


def _reject_dev_mode() -> None:
    """개발 모드에서는 Firestore에 접근하지 않고 명확한 안내를 반환한다."""
    if is_dev_mode():
        raise StorageError(DEV_MODE_MESSAGE)


def _new_id(prefix: str) -> str:
    return f"{prefix}{uuid.uuid4().hex}"


def _server_timestamp():
    from google.cloud.firestore import SERVER_TIMESTAMP

    return SERVER_TIMESTAMP


def _get_active_actor(actor_uid: str) -> str:
    role = auth.get_user_role(actor_uid)
    if role not in {"reviewer", "admin"}:
        raise PermissionDeniedError("검토자 또는 관리자만 메모를 작성할 수 있습니다.")
    return role


def add_review_note(case_id: str, image_id: str,
                    actor_uid: str, content: str,
                    run_id: str | None = None) -> str:
    """메모 저장; 반환 note_id. 빈 메모 금지, 대상 케이스와 이미지 관계 확인."""
    if not isinstance(content, str) or not content.strip():
        raise ValidationError("검토 메모 내용을 입력해야 합니다.")
    if not isinstance(case_id, str) or not case_id.strip():
        raise NotFoundError("케이스를 찾을 수 없습니다.")
    if not isinstance(image_id, str) or not image_id.strip():
        raise NotFoundError("영상을 찾을 수 없습니다.")
    if run_id is not None and (not isinstance(run_id, str) or not run_id.strip()):
        raise NotFoundError("처리 기록을 찾을 수 없습니다.")

    try:
        db = firebase_client.get_db()
        actor_role = _get_active_actor(actor_uid)

        case_snapshot = db.collection("cases").document(case_id).get()
        if not case_snapshot.exists:
            raise NotFoundError("케이스를 찾을 수 없습니다.")
        case = case_snapshot.to_dict() or {}
        if (
            actor_role == "reviewer"
            and case.get("assigned_reviewer_uid") != actor_uid
        ):
            raise PermissionDeniedError("배정된 케이스에만 메모를 작성할 수 있습니다.")

        image_snapshot = db.collection("images").document(image_id).get()
        if not image_snapshot.exists:
            raise NotFoundError("영상을 찾을 수 없습니다.")
        image = image_snapshot.to_dict() or {}
        if image.get("case_id") != case_id:
            raise ValidationError("선택한 영상이 해당 케이스에 속하지 않습니다.")

        if run_id is not None:
            run_snapshot = db.collection("processing_runs").document(run_id).get()
            if not run_snapshot.exists:
                raise NotFoundError("처리 기록을 찾을 수 없습니다.")
            run = run_snapshot.to_dict() or {}
            if (
                run.get("case_id") != case_id
                or run.get("source_image_id") != image_id
            ):
                raise ValidationError("처리 기록이 선택한 케이스·영상과 연결되지 않습니다.")

        note_id = _new_id("note_")
        db.collection("review_notes").document(note_id).set({
            "case_id": case_id,
            "image_id": image_id,
            "run_id": run_id,
            "content": content.strip(),
            "author_uid": actor_uid,
            "created_at": _server_timestamp(),
        })
        return note_id
    except AppError:
        raise
    except Exception as err:
        raise StorageError("검토 메모를 저장하지 못했습니다.") from err


def _case_records(db, collection_name: str, case_id: str,
                  record_type: str) -> list[dict]:
    from google.cloud.firestore_v1.base_query import FieldFilter

    query = db.collection(collection_name).where(
        filter=FieldFilter("case_id", "==", case_id)
    )
    return [
        {
            "record_type": record_type,
            "record_id": snapshot.id,
            **(snapshot.to_dict() or {}),
        }
        for snapshot in query.stream()
    ]


def _history_sort_key(record: dict) -> float:
    created_at = record.get("created_at")
    try:
        return created_at.timestamp()
    except (AttributeError, TypeError, ValueError, OSError):
        return float("-inf")


def _can_view_history(role: str, actor_uid: str, case: dict) -> bool:
    if role == "admin":
        return True
    if role == "registrar":
        return case.get("registered_by") == actor_uid
    if role == "reviewer":
        return case.get("assigned_reviewer_uid") == actor_uid
    return False


def get_case_history(case_id: str, *, actor_uid: str) -> list[dict]:
    """업무 이벤트/메모/처리 기록을 최신순으로 반환."""
    _reject_dev_mode()
    role = auth.get_user_role(actor_uid)
    if not isinstance(case_id, str) or not case_id.strip():
        raise NotFoundError("케이스를 찾을 수 없습니다.")

    try:
        db = firebase_client.get_db()
        case_snapshot = db.collection("cases").document(case_id).get()
        if not case_snapshot.exists:
            raise NotFoundError("케이스를 찾을 수 없습니다.")
        case = case_snapshot.to_dict() or {}
        if not _can_view_history(role, actor_uid, case):
            raise PermissionDeniedError("이 케이스의 이력을 볼 권한이 없습니다.")

        history = [
            *_case_records(db, "case_events", case_id, "case_event"),
            *_case_records(db, "review_notes", case_id, "review_note"),
            *_case_records(db, "processing_runs", case_id, "processing_run"),
        ]
        history.sort(key=_history_sort_key, reverse=True)
        return history
    except AppError:
        raise
    except Exception as err:
        raise StorageError("케이스 이력을 불러오지 못했습니다.") from err
