"""케이스·영상 저장/조회 (A 소유, TEAM_CONTRACT §4 A 계약).

저장 구조 (§3.2·§5, TEAM_CONTRACT v2.2):
- 원본: originals/{case_id}/{image_id}.dcm|.png|.jpg — 업로드 파일 그대로, 덮어쓰지 않음
- 표시용: display/{case_id}/{image_id}.png — (H,W) uint8 grayscale. load_image()와 자동 점검이 쓴다
- Firestore: cases/{case_id}, images/{image_id}

B·C·D는 load_image()가 돌려주는 (H,W) uint8만 쓰므로 원본이 DICOM인지 알 필요가 없다.

개발 모드(APP_ENV=development, §7.1)에서는 Firebase 대신 make_samples()로 만든
가짜 케이스·샘플 영상을 돌려준다. 탭 코드는 개발/실제 모드 구분 없이 같은 함수를 부르면 된다.
"""

import hashlib
import io
import logging
import math
import uuid
from datetime import datetime, timezone

import numpy as np
from PIL import Image, UnidentifiedImageError

from src import dicom_io, models
from src.config import DEV_USER, is_dev_mode
from src.errors import AppError, NotFoundError, PermissionDeniedError, StateConflictError, StorageError, ValidationError
from src.services import auth, firebase_client, storage

logger = logging.getLogger(__name__)

MIN_SIDE = 32  # §3.1 최소 크기
REGISTER_ROLES = ("registrar", "admin")  # §6.1 케이스/원본 등록
EXAM_TYPES = ("X-ray", "CT", "MRI", "Other")  # §3.3
ORPHAN_LOG_NAME = "orphan_files.log"  # §4 고아 파일 정리 정책 (STORAGE_DIR 아래, .gitignore 대상)

# 파일 형식별 (원본 확장자, MIME, source_format)
_FORMATS = {
    "DICOM": (".dcm", "application/dicom", "dicom"),
    "PNG": (".png", "image/png", "png"),
    "JPEG": (".jpg", "image/jpeg", "png"),  # 스키마의 source_format은 dicom/png 두 값 → 일반 영상은 png로 묶는다
}

# ---------------------------------------------------------------------------
# 개발 모드 전용 데이터 (Firebase 없이 화면 확인용)
# ---------------------------------------------------------------------------
_DEV_PREFIX_CASE = "case_dev_"
_DEV_PREFIX_IMAGE = "img_dev_"

# 개발 모드에서 등록 화면으로 올린 케이스·영상 (메모리 보관, 앱을 끄면 사라짐).
# Firebase 없이도 등록 → 목록 → 뷰어·자동 점검 흐름을 확인할 수 있게 한다.
_DEV_REGISTERED_CASES: list[dict] = []
_DEV_REGISTERED_IMAGES: dict[str, np.ndarray] = {}

DUPLICATE_UPLOAD = ("이미 등록된 영상입니다. 같은 파일은 한 번만 등록할 수 있어요. "
                    "케이스 목록에서 확인하거나, 다른 파일인지 확인해 주세요.")


def _file_hash(data: bytes) -> str:
    """원본 파일의 SHA-256 16진수 (§5 images.file_hash, 중복 등록 확인용). 파일 이름이 달라도 내용이 같으면 같다."""
    return hashlib.sha256(data).hexdigest()


def _check_not_duplicate(file_hash: str) -> None:
    """같은 원본 파일이 이미 등록돼 있으면 ValidationError (§4 v2.7). 누가 올렸든 막되,
    다른 사람 케이스 정보는 메시지에 넣지 않는다. 지운 케이스의 영상은 문서가 없으므로 다시 등록할 수 있다."""
    if is_dev_mode():
        if any(case.get("file_hash") == file_hash for case in _DEV_REGISTERED_CASES):
            raise ValidationError(DUPLICATE_UPLOAD)
        return
    from google.cloud.firestore_v1.base_query import FieldFilter

    try:
        # == 조건 하나만 쓰고 kind는 파이썬에서 거른다 (복합 색인 불필요)
        query = firebase_client.get_db().collection("images").where(filter=FieldFilter("file_hash", "==", file_hash))
        found = any((snap.to_dict() or {}).get("kind") == "original" for snap in query.stream())
    except Exception as err:
        logger.error("중복 등록 확인 실패: %s", type(err).__name__)
        raise StorageError("등록된 영상을 확인하지 못했습니다. 잠시 후 다시 시도해 주세요.") from None
    if found:
        raise ValidationError(DUPLICATE_UPLOAD)


def _dev_samples() -> dict[str, np.ndarray]:
    # 실제 모드에서는 sample_data를 import하지 않도록 함수 안에서 가져온다.
    from sample_data.generate_samples import make_samples

    return make_samples(seed=0)


def _dev_cases() -> list[dict]:
    """등록 화면으로 올린 케이스(최신순) + 샘플 영상 1장당 케이스 1개."""
    cases = [dict(case) for case in reversed(_DEV_REGISTERED_CASES)]
    for number, name in enumerate(_dev_samples(), start=1):
        cases.append({
            "case_id": f"{_DEV_PREFIX_CASE}{name}",
            "image_id": f"{_DEV_PREFIX_IMAGE}{name}",
            "schema_version": 1,
            "case_label": f"DEV-{number:03d}",
            "exam_type": "X-ray",
            "description": f"개발 모드 샘플 영상 ({name})",
            "status": "registered",
            "assigned_reviewer_uid": None,
            "registered_by": DEV_USER["uid"],
            "latest_check_id": None,
            "latest_quality_status": None,
        })
    for case in cases:  # 개발 모드에서 저장한 점검 결과 반영
        saved = _DEV_QUALITY.get(case["image_id"])
        if saved:
            case["latest_check_id"] = saved["check_id"]
            case["latest_quality_status"] = saved["status"]
        ai = _DEV_AI.get(case["image_id"])
        case["latest_ai_check_id"] = ai["ai_check_id"] if ai else None
        case["latest_ai_status"] = ai["status"] if ai else None
    return cases


def _dev_load_case(case_id: str) -> dict:
    for case in _dev_cases():
        if case["case_id"] == case_id:
            return case
    raise NotFoundError("케이스를 찾을 수 없습니다.")


def _dev_image_exists(image_id: str) -> bool:
    return image_id in _DEV_REGISTERED_IMAGES or (
        isinstance(image_id, str)
        and image_id.startswith(_DEV_PREFIX_IMAGE)
        and image_id.removeprefix(_DEV_PREFIX_IMAGE) in _dev_samples()
    )


def _dev_load_image(image_id: str) -> np.ndarray:
    if image_id in _DEV_REGISTERED_IMAGES:
        return _DEV_REGISTERED_IMAGES[image_id].copy()
    name = image_id.removeprefix(_DEV_PREFIX_IMAGE)
    samples = _dev_samples()
    if not image_id.startswith(_DEV_PREFIX_IMAGE) or name not in samples:
        raise NotFoundError("영상을 찾을 수 없습니다.")
    return samples[name].copy()


def _dev_search_cases(query: str, status: str | None) -> list[dict]:
    query = query.strip().lower()
    return [
        case for case in _dev_cases()
        if (not query or query in case["case_label"].lower() or query in case["description"].lower())
        and (status is None or case["status"] == status)
    ]


# ---------------------------------------------------------------------------
# 내부 도우미
# ---------------------------------------------------------------------------

def _new_id(prefix: str) -> str:
    """§3.2 UUID 생성 표준."""
    return f"{prefix}{uuid.uuid4().hex}"


def _server_timestamp():
    # google.cloud.firestore import는 느리고 경고가 나므로 실제로 쓸 때만 가져온다.
    from google.cloud.firestore import SERVER_TIMESTAMP

    return SERVER_TIMESTAMP


def _check_can_register(metadata: dict) -> str:
    """등록자 uid를 확인하고 역할이 registrar/admin인지 검사한다 (§4·§6.1). 반환: uid."""
    uid = metadata.get("registered_by") if isinstance(metadata, dict) else None
    if not isinstance(uid, str) or not uid.strip():
        raise PermissionDeniedError("로그인이 필요합니다.")
    if is_dev_mode():
        # 개발 모드에는 Firestore가 없으므로 세션의 가상 사용자(§7.1)만 인정한다.
        role = DEV_USER["role"] if uid == DEV_USER["uid"] else None
    else:
        role = auth.get_user_role(uid)
    if role not in REGISTER_ROLES:
        raise PermissionDeniedError("영상 등록 권한이 없습니다. 접수 담당자 또는 관리자만 등록할 수 있습니다.")
    return uid


def _check_actor_uid(actor_uid) -> None:
    """요청자 uid가 비어 있으면 비로그인으로 보고 거절한다 (§6.1)."""
    if not isinstance(actor_uid, str) or not actor_uid.strip():
        raise PermissionDeniedError("로그인이 필요합니다.")


def _can_view_case(role: str, actor_uid: str, case: dict) -> bool:
    """§6.1 조회 범위: admin은 전체, registrar는 본인 등록, reviewer는 본인 배정 케이스."""
    if role == "admin":
        return True
    if role == "registrar":
        return case.get("registered_by") == actor_uid
    if role == "reviewer":
        return case.get("assigned_reviewer_uid") == actor_uid
    return False


def _clean_metadata(metadata: dict) -> dict:
    """§3.3 metadata를 검증하고 정리한 사본을 반환한다 (입력 dict는 수정하지 않음)."""
    label = str(metadata.get("case_label") or "").strip()
    if not label:
        raise ValidationError("케이스 표시명(비식별 환자 ID)을 입력해 주세요.")
    exam_type = metadata.get("exam_type") or "Other"
    if exam_type not in EXAM_TYPES:
        raise ValidationError("검사 종류는 X-ray / CT / MRI / Other 중 하나여야 합니다.")
    description = str(metadata.get("description") or "").strip()
    return {"case_label": label, "exam_type": exam_type, "description": description}


def _to_uint8_gray(img: Image.Image) -> np.ndarray:
    """PIL 영상을 (H,W) uint8 grayscale로 바꾼다. RGB는 여기서 한 번만 변환한다 (§3.1)."""
    if img.mode in ("I;16", "I;16B", "I;16L", "I", "F"):
        # 16비트 등 고비트 grayscale PNG: 단순 convert("L")은 255에서 잘리므로 최대값 기준으로 줄인다.
        arr = np.asarray(img, dtype=np.float64)
        peak = arr.max()
        arr = arr / peak * 255.0 if peak > 0 else arr
        return np.clip(arr, 0, 255).astype(np.uint8)
    return np.asarray(img.convert("L"), dtype=np.uint8).copy()


def _decode_upload(image_bytes: bytes) -> tuple[str, np.ndarray, dict | None]:
    """업로드 bytes의 실제 내용으로 형식을 판별하고 표시용 영상을 만든다.

    반환: (형식 이름, gray, dicom 태그 dict 또는 None). 지원하지 않거나 깨진 파일이면 ValidationError.
    확장자는 save_case 인자에 없으므로 등록 화면(st.file_uploader type=...)에서 거르고,
    여기서는 파일 내용(매직 바이트·디코딩 결과)으로 다시 검사한다 (§3.1).
    """
    # PNG/JPEG 매직 바이트를 먼저 본다 → 일반 영상 등록은 dicom_io(C)에 의존하지 않는다.
    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n") or image_bytes.startswith(b"\xff\xd8\xff"):
        try:
            with Image.open(io.BytesIO(image_bytes)) as img:
                fmt = img.format
                if fmt not in ("PNG", "JPEG"):
                    raise ValidationError("DICOM(.dcm)·PNG·JPEG 파일만 등록할 수 있습니다.")
                img.load()
                gray = _to_uint8_gray(img)
        except ValidationError:
            raise
        except (UnidentifiedImageError, OSError, ValueError) as err:
            raise ValidationError("영상 파일을 읽을 수 없습니다. 손상되었거나 지원하지 않는 형식입니다.") from err
        return fmt, gray, None

    if dicom_io.is_dicom(image_bytes):
        tags = dicom_io.read_tags(image_bytes)
        gray = dicom_io.to_gray(image_bytes)
        return "DICOM", gray, tags

    raise ValidationError("DICOM(.dcm)·PNG·JPEG 파일만 등록할 수 있습니다.")


def _encode_png(gray: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(gray, mode="L").save(buf, format="PNG")
    return buf.getvalue()


def _record_orphan(path: str) -> None:
    """삭제하지 못한 고아 파일 경로를 로컬 로그에 남긴다 (§4). 경로와 시각만 적는다."""
    line = f"{datetime.now(timezone.utc).isoformat()}\t{path}\n"
    try:
        log_path = storage.storage_root() / ORPHAN_LOG_NAME
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass
    logger.error("고아 파일 정리 필요: %s", path)


def _cleanup_uploaded(paths: list[str]) -> None:
    """업로드한 파일을 지운다. 지우지 못한 파일은 고아 로그에 기록한다."""
    for path in paths:
        try:
            storage.delete_image(path)
        except Exception:
            _record_orphan(path)


def _find_original_image(db, case_id: str) -> dict | None:
    """케이스의 원본 영상 문서 하나를 찾는다 (images.case_id로 조회, §5)."""
    from google.cloud.firestore_v1.base_query import FieldFilter

    query = db.collection("images").where(filter=FieldFilter("case_id", "==", case_id))
    for snap in query.stream():
        data = snap.to_dict() or {}
        if data.get("kind") == "original":
            return {"image_id": snap.id, **data}
    return None


# ---------------------------------------------------------------------------
# 계약 함수 (§4)
# ---------------------------------------------------------------------------


def save_case(metadata: dict, image_bytes: bytes) -> tuple[str, str]:
    """원본을 영상 저장소(storage.py)에 보존하고 Firestore 케이스·영상 생성.
    반환: (case_id, image_id); 실패 시 AppError 계열 예외.
    권한: registrar 또는 admin.
    중복 등록 방지 (v2.7): 같은 파일(SHA-256)이 이미 원본으로 있으면 업로드 전에 ValidationError(DUPLICATE_UPLOAD).
    Storage 업로드 성공 후 Firestore 기록 실패 시:
      - Storage 파일 삭제 시도 후 StorageError 발생
      - 삭제 실패 시 고아 파일 경로를 로그에 기록하고 StorageError 발생
    """
    uid = _check_can_register(metadata)
    meta = _clean_metadata(metadata)

    if not isinstance(image_bytes, (bytes, bytearray)) or not image_bytes:
        raise ValidationError("업로드된 파일이 비어 있습니다.")
    if len(image_bytes) > models.MAX_UPLOAD_BYTES:
        raise ValidationError("파일이 25MB를 넘습니다. 25MB 이하 파일만 등록할 수 있습니다.")

    fmt, gray, tags = _decode_upload(bytes(image_bytes))
    if gray.ndim != 2 or gray.dtype != np.uint8:
        raise ValidationError("영상을 (H,W) uint8 grayscale로 변환하지 못했습니다.")
    height, width = gray.shape
    if height < MIN_SIDE or width < MIN_SIDE:
        raise ValidationError(f"영상이 너무 작습니다. 최소 {MIN_SIDE}×{MIN_SIDE} 픽셀이어야 합니다.")

    file_hash = _file_hash(bytes(image_bytes))
    _check_not_duplicate(file_hash)  # 파일을 올리기 전에 확인한다 (중복이면 저장소에 아무것도 남기지 않음)

    ext, mime, source_format = _FORMATS[fmt]
    case_id = _new_id("case_")
    image_id = _new_id("img_")

    if is_dev_mode():
        # 개발 모드: 파일·Firestore 대신 메모리에 보관한다 (§7.1, 앱을 끄면 사라짐).
        _DEV_REGISTERED_IMAGES[image_id] = gray.copy()
        _DEV_REGISTERED_CASES.append({
            "case_id": case_id,
            "image_id": image_id,
            "schema_version": models.SCHEMA_VERSION,
            **meta,
            "status": "registered",
            "assigned_reviewer_uid": None,
            "registered_by": uid,
            "latest_check_id": None,
            "latest_quality_status": None,
            "source_format": source_format,
            "file_hash": file_hash,
        })
        return case_id, image_id

    original = models.original_path(case_id, image_id, ext)
    display = models.display_path(case_id, image_id)

    # 1) 영상 파일 저장: 원본 → 표시용. 원본 업로드가 실패하면 지울 것이 없다.
    uploaded: list[str] = []
    storage.upload_image(original, bytes(image_bytes), content_type=mime)
    uploaded.append(original)
    try:
        storage.upload_image(display, _encode_png(gray), content_type="image/png")
        uploaded.append(display)
    except Exception as err:
        _cleanup_uploaded(uploaded)
        raise StorageError("표시용 영상을 저장하지 못했습니다. 다시 시도해 주세요.") from err

    # 2) Firestore 기록: 케이스·영상 문서를 한 번에 커밋한다.
    now = _server_timestamp()
    case_doc: models.CaseDoc = {
        "schema_version": models.SCHEMA_VERSION,
        **meta,
        "status": "registered",
        "assigned_reviewer_uid": None,
        "registered_by": uid,
        "created_at": now,
        "updated_at": now,
        "latest_check_id": None,
        "latest_quality_status": None,
        "latest_ai_check_id": None,   # v2.10: 등록 직후 AI 촬영 점검이 채운다
        "latest_ai_status": None,
    }
    image_doc: models.ImageDoc = {
        "case_id": case_id,
        "kind": "original",
        "parent_image_id": None,
        "storage_path": original,
        "display_path": display,
        "source_format": source_format,
        "mime_type": mime,
        "width": int(width),
        "height": int(height),
        "byte_size": len(image_bytes),
        "file_hash": file_hash,
        "uploaded_by": uid,
        "created_at": now,
    }
    if tags is not None:
        image_doc["dicom"] = dict(tags.get("dicom") or {})

    try:
        db = firebase_client.get_db()
        batch = db.batch()
        batch.set(db.collection("cases").document(case_id), case_doc)
        batch.set(db.collection("images").document(image_id), image_doc)
        batch.commit()
    except Exception as err:
        _cleanup_uploaded(uploaded)
        raise StorageError("케이스 기록을 저장하지 못했습니다. 업로드한 파일은 정리했습니다. 다시 시도해 주세요.") from err

    return case_id, image_id


def load_case(case_id: str, *, actor_uid: str) -> dict:
    """케이스 메타데이터/상태/최근 점검 요약 포함 dict; 없으면 NotFoundError.
    actor_uid의 역할로 §6.1 조회 범위를 검사한다. 범위 밖 케이스면 PermissionDeniedError.

    개발 모드(§7.1)에서는 가상 관리자만 있으므로 uid가 있는지만 확인한다.
    """
    _check_actor_uid(actor_uid)
    if is_dev_mode():
        return _dev_load_case(case_id)

    # 역할을 먼저 확인한다: 비활성·미등록 계정에는 케이스가 있는지조차 알려 주지 않는다.
    role = auth.get_user_role(actor_uid)
    if not isinstance(case_id, str) or not case_id:
        raise NotFoundError("케이스를 찾을 수 없습니다.")
    try:
        db = firebase_client.get_db()
        snap = db.collection("cases").document(case_id).get()
        if not snap.exists:
            raise NotFoundError("케이스를 찾을 수 없습니다.")
        case = {"case_id": case_id, **(snap.to_dict() or {})}
        original = _find_original_image(db, case_id)
    except AppError:
        raise
    except Exception as err:
        raise StorageError("케이스 정보를 불러오지 못했습니다.") from err

    if not _can_view_case(role, actor_uid, case):
        raise PermissionDeniedError("이 케이스를 볼 권한이 없습니다.")

    # 화면이 바로 영상을 열 수 있도록 원본 영상 id를 같이 돌려준다 (개발 모드 형식과 동일).
    case["image_id"] = original["image_id"] if original else None
    return case


def load_image(image_id: str) -> np.ndarray:
    """Storage 파일을 디코딩하여 (H,W) uint8 grayscale로 반환."""
    if is_dev_mode():
        return _dev_load_image(image_id)

    if not isinstance(image_id, str) or not image_id:
        raise NotFoundError("영상을 찾을 수 없습니다.")
    try:
        snap = firebase_client.get_db().collection("images").document(image_id).get()
    except AppError:
        raise
    except Exception as err:
        raise StorageError("영상 정보를 불러오지 못했습니다.") from err
    if not snap.exists:
        raise NotFoundError("영상을 찾을 수 없습니다.")

    doc = snap.to_dict() or {}
    # 표시용 PNG가 기준이다 (§5). 처리 결과처럼 표시용이 따로 없으면 저장 경로의 PNG를 읽는다.
    path = doc.get("display_path") or doc.get("storage_path")
    if not path:
        raise NotFoundError("영상 파일 경로가 없습니다.")
    data = storage.download_image(path)
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.load()
            return _to_uint8_gray(img)
    except (UnidentifiedImageError, OSError, ValueError) as err:
        raise StorageError("저장된 영상을 읽을 수 없습니다.") from err


def search_cases(query: str = "", status: str | None = None, *, actor_uid: str) -> list[dict]:
    """actor_uid의 권한 범위 내 케이스 목록, 등록일 내림차순.
    registrar: 본인 등록 케이스만
    reviewer: 본인 배정 케이스만
    admin: 전체

    개발 모드(§7.1)에서는 가상 관리자만 있으므로 uid가 있는지만 확인한다.
    """
    _check_actor_uid(actor_uid)
    if is_dev_mode():
        return _dev_search_cases(query, status)
    role = auth.get_user_role(actor_uid)  # 비로그인·비활성 계정은 여기서 PermissionDeniedError
    text = query.strip().lower() if isinstance(query, str) else ""

    try:
        db = firebase_client.get_db()
        found = [{"case_id": snap.id, **(snap.to_dict() or {})} for snap in _scoped_cases(db, role, actor_uid)]
        result = [
            case for case in found
            if _can_view_case(role, actor_uid, case)  # 조회 조건과 별개로 같은 기준을 한 번 더 확인
            and (status is None or case.get("status") == status)
            and (not text or text in str(case.get("case_label", "")).lower()
                 or text in str(case.get("description", "")).lower())
        ]
        result.sort(key=_created_sort_key, reverse=True)  # 등록일 내림차순
        for case in result:  # 목록에서 바로 뷰어를 열 수 있게 원본 영상 id (load_case와 같은 형식)
            original = _find_original_image(db, case["case_id"])
            case["image_id"] = original["image_id"] if original else None
    except AppError:
        raise
    except Exception as err:
        raise StorageError("케이스 목록을 불러오지 못했습니다.") from err
    return result


def _scoped_cases(db, role: str, actor_uid: str):
    """역할별 조회 범위(§6.1)에 맞는 케이스 문서만 Firestore에서 가져온다.

    '==' 조건 하나만 쓰므로 Firestore 복합 색인이 필요 없다. 정렬·검색은 가져온 뒤 파이썬에서 한다.
    """
    from google.cloud.firestore_v1.base_query import FieldFilter

    collection = db.collection("cases")
    if role == "admin":
        return collection.stream()
    field = {"registrar": "registered_by", "reviewer": "assigned_reviewer_uid"}.get(role)
    if field is None:
        return []
    return collection.where(filter=FieldFilter(field, "==", actor_uid)).stream()


def _created_sort_key(case: dict) -> float:
    """created_at(Firestore 시각)을 정렬용 숫자로. 시각이 없거나 아직 저장 전 값이면 가장 오래된 것으로."""
    created = case.get("created_at")
    try:
        return created.timestamp()
    except (AttributeError, TypeError, ValueError, OSError):
        return float("-inf")


#: 뷰어가 저장할 수 있는 알고리즘 → 처리 함수 모듈 (B·C·D 소유). 버전은 모듈의 ALGORITHM_VERSION을 기록한다.
PROCESSING_ALGORITHMS = {
    "clahe": "src.processing.clahe",
    "gaussian": "src.processing.gaussian",
    "median": "src.processing.median",
}

# 개발 모드에서 저장한 처리 기록 (Firebase 없이 뷰어 저장·이력 확인용). 결과 영상은 _DEV_REGISTERED_IMAGES에 둔다.
_DEV_RUNS: list[dict] = []


def _algorithm_version(algorithm: str) -> str:
    """처리 함수 모듈의 ALGORITHM_VERSION. 상수가 없는 모듈이면 "unversioned"로 남긴다."""
    import importlib

    module = importlib.import_module(PROCESSING_ALGORITHMS[algorithm])
    version = getattr(module, "ALGORITHM_VERSION", None)
    return version if isinstance(version, str) and version else "unversioned"


def _validate_run_input(algorithm, params, processed_gray, roi) -> tuple[dict, dict | None]:
    """save_processing_run 입력 검사. params·roi는 Firestore에 저장할 수 있는 새 dict로 돌려준다."""
    if algorithm not in PROCESSING_ALGORITHMS:
        raise ValidationError(f"지원하지 않는 처리 알고리즘입니다: {algorithm}")
    if not isinstance(params, dict) or not all(isinstance(k, str) for k in params):
        raise ValidationError("처리 설정(params)은 문자열 키를 가진 dict여야 합니다.")
    clean_params = {}
    for key, value in params.items():
        if isinstance(value, np.generic):  # numpy 숫자 → 파이썬 숫자 (Firestore 저장용)
            value = value.item()
        if isinstance(value, (list, tuple)):
            value = [v.item() if isinstance(v, np.generic) else v for v in value]
        if not isinstance(value, (bool, int, float, str, list)) or (
                isinstance(value, float) and not math.isfinite(value)):
            raise ValidationError(f"처리 설정 '{key}' 값은 숫자·문자열·목록이어야 합니다.")
        clean_params[key] = value
    if not isinstance(processed_gray, np.ndarray) or processed_gray.ndim != 2 \
            or processed_gray.dtype != np.uint8 or processed_gray.size == 0:
        raise ValidationError("처리 결과 영상은 (H, W) 모양의 uint8 grayscale 배열이어야 합니다.")
    if roi is None:
        return clean_params, None
    keys = ("x", "y", "width", "height")
    if not isinstance(roi, dict) or set(roi) != set(keys) \
            or not all(isinstance(roi[k], (int, np.integer)) and not isinstance(roi[k], bool) for k in keys):
        raise ValidationError("ROI는 {'x','y','width','height'} 정수 dict여야 합니다.")
    x, y, w, h = (int(roi[k]) for k in keys)
    height, width = processed_gray.shape
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > width or y + h > height:
        raise ValidationError("ROI가 영상 범위를 벗어났습니다.")
    return clean_params, {"x": x, "y": y, "width": w, "height": h}


def save_processing_run(image_id: str, algorithm: str, params: dict,
                        processed_gray: np.ndarray, actor_uid: str,
                        roi: dict | None = None) -> str:
    """결과 파일 Storage 저장 + processing_runs Firestore 기록; 반환: run_id.

    - 요청자는 그 케이스를 볼 수 있는 사람이어야 한다 (§6.1 영상 열람/처리).
    - 결과는 `processed/{case_id}/{run_id}.png`에 새로 저장하고(덮어쓰지 않음) 원본은 건드리지 않는다.
    - 결과 영상도 images 문서(kind="processed", parent_image_id=원본)로 남겨 load_image로 다시 열 수 있다.
    - Firestore 기록이 실패하면 올린 파일을 지우고, 지우지 못하면 고아 로그에 남긴다 (§4).
    """
    _check_actor_uid(actor_uid)
    clean_params, clean_roi = _validate_run_input(algorithm, params, processed_gray, roi)
    run_id, result_image_id = _new_id("run_"), _new_id("img_")
    version = _algorithm_version(algorithm)

    if is_dev_mode():
        if not _dev_image_exists(image_id):
            raise NotFoundError("영상을 찾을 수 없습니다.")
        if _dev_load_image(image_id).shape != processed_gray.shape:
            raise ValidationError("처리 결과 영상의 크기가 원본과 다릅니다.")
        _DEV_REGISTERED_IMAGES[result_image_id] = processed_gray.copy()
        _DEV_RUNS.append({
            "run_id": run_id, "case_id": None, "source_image_id": image_id,
            "result_image_id": result_image_id, "algorithm": algorithm, "algorithm_version": version,
            "params": clean_params, "roi": clean_roi, "actor_uid": actor_uid,
            "created_at": datetime.now(timezone.utc),
        })
        return run_id

    # 역할을 먼저 확인한다: 비활성·미등록 계정에는 영상이 있는지조차 알려 주지 않는다.
    role = auth.get_user_role(actor_uid)
    if not isinstance(image_id, str) or not image_id:
        raise NotFoundError("영상을 찾을 수 없습니다.")
    try:
        db = firebase_client.get_db()
        image_snap = db.collection("images").document(image_id).get()
        source = (image_snap.to_dict() or {}) if image_snap.exists else None
        case_id = (source or {}).get("case_id")
        case_snap = db.collection("cases").document(case_id).get() if case_id else None
    except AppError:
        raise
    except Exception as err:
        raise StorageError("영상 정보를 불러오지 못했습니다.") from err
    if source is None:
        raise NotFoundError("영상을 찾을 수 없습니다.")
    case = case_snap.to_dict() if case_snap is not None and case_snap.exists else None
    if case is None:
        raise NotFoundError("영상에 연결된 케이스가 없습니다.")
    if not _can_view_case(role, actor_uid, case):
        raise PermissionDeniedError("이 케이스의 영상을 처리·저장할 권한이 없습니다.")
    height, width = processed_gray.shape
    if (source.get("height"), source.get("width")) != (height, width):
        raise ValidationError("처리 결과 영상의 크기가 원본과 다릅니다.")

    # 1) 결과 파일 저장 (이미 있는 경로면 storage가 StorageError — 덮어쓰지 않음)
    path = models.processed_path(case_id, run_id)
    png = _encode_png(processed_gray)
    storage.upload_image(path, png, "image/png")

    # 2) Firestore: 결과 영상 문서 + 처리 기록을 한 번에
    now = _server_timestamp()
    image_doc: models.ImageDoc = {
        "case_id": case_id, "kind": "processed", "parent_image_id": image_id,
        "storage_path": path, "display_path": path, "source_format": "png", "mime_type": "image/png",
        "width": int(width), "height": int(height), "byte_size": len(png),
        "uploaded_by": actor_uid, "created_at": now,
    }
    run_doc: models.ProcessingRunDoc = {
        "case_id": case_id, "source_image_id": image_id, "result_image_id": result_image_id,
        "algorithm": algorithm, "algorithm_version": version, "params": clean_params,
        "roi": clean_roi, "actor_uid": actor_uid, "created_at": now,
    }
    try:
        batch = db.batch()
        batch.set(db.collection("images").document(result_image_id), image_doc)
        batch.set(db.collection("processing_runs").document(run_id), run_doc)
        batch.commit()
    except Exception as err:
        _cleanup_uploaded([path])
        raise StorageError("처리 결과를 저장하지 못했습니다. 올린 파일은 정리했습니다. 다시 시도해 주세요.") from err
    return run_id


def get_processing_runs(image_id: str) -> list[dict]:
    """run 이력을 최신순 반환.

    image_id는 처리 전 원본 영상(source_image_id)이다. 각 기록에 run_id를 넣어 돌려주고,
    결과 영상은 load_image(record["result_image_id"])로 다시 열 수 있다 (이력 탭의 "결과 재열기", §7).
    조회 권한(§6.1)은 이 함수를 부르는 쪽(D의 get_case_history 등)이 케이스 단위로 검사한다 (계약에 actor_uid 없음).
    """
    if not isinstance(image_id, str) or not image_id:
        raise NotFoundError("영상을 찾을 수 없습니다.")
    if is_dev_mode():
        if not _dev_image_exists(image_id):
            raise NotFoundError("영상을 찾을 수 없습니다.")
        runs = [dict(run) for run in _DEV_RUNS if run["source_image_id"] == image_id]
    else:
        from google.cloud.firestore_v1.base_query import FieldFilter

        try:
            db = firebase_client.get_db()
            if not db.collection("images").document(image_id).get().exists:
                raise NotFoundError("영상을 찾을 수 없습니다.")
            query = db.collection("processing_runs").where(filter=FieldFilter("source_image_id", "==", image_id))
            runs = [{"run_id": snap.id, **(snap.to_dict() or {})} for snap in query.stream()]
        except AppError:
            raise
        except Exception as err:
            raise StorageError("처리 기록을 불러오지 못했습니다.") from err
    runs.sort(key=_created_sort_key, reverse=True)  # 최신순 (색인 없이 파이썬에서 정렬)
    return runs


QUALITY_STATUSES = ("pass", "needs_check")  # C의 check_quality 반환값 (§4)
QUALITY_REASONS = ("too_dark", "too_bright", "low_contrast", "possibly_blurry")  # 이 순서로 정렬 (§4)
QUALITY_METRICS = ("brightness_mean", "contrast_std", "laplacian_variance")

# 개발 모드에서 저장한 점검 결과 (메모리, 앱을 끄면 사라짐). 개발용 케이스 목록에 반영된다.
_DEV_QUALITY: dict[str, dict] = {}


def _validate_quality_result(result: dict) -> dict:
    """C의 check_quality 결과가 §4 표준 형식인지 검사하고, Firestore에 넣을 수 있는 사본을 만든다."""
    if not isinstance(result, dict):
        raise ValidationError("점검 결과 형식이 올바르지 않습니다.")
    status = result.get("status")
    if status not in QUALITY_STATUSES:
        raise ValidationError("점검 결과의 status는 pass 또는 needs_check여야 합니다.")

    metrics = result.get("metrics")
    if not isinstance(metrics, dict) or set(QUALITY_METRICS) - set(metrics):
        raise ValidationError("점검 결과에 밝기·대비·흐림 지표(metrics)가 모두 있어야 합니다.")
    try:
        # numpy 숫자는 Firestore에 그대로 못 넣으므로 float으로 바꾼다.
        clean_metrics = {key: float(metrics[key]) for key in QUALITY_METRICS}
    except (TypeError, ValueError) as err:
        raise ValidationError("점검 지표는 숫자여야 합니다.") from err
    if any(v != v for v in clean_metrics.values()):  # NaN
        raise ValidationError("점검 지표에 계산되지 않은 값(NaN)이 있습니다.")

    reasons = result.get("reasons")
    if not isinstance(reasons, list) or any(r not in QUALITY_REASONS for r in reasons) or len(set(reasons)) != len(reasons):
        raise ValidationError("점검 사유(reasons)에 알 수 없는 값이 있습니다.")
    if reasons != sorted(reasons, key=QUALITY_REASONS.index):
        raise ValidationError("점검 사유 순서가 표준(밝기 → 대비 → 흐림)과 다릅니다.")
    if (status == "pass") != (not reasons):
        raise ValidationError("pass이면 사유가 없어야 하고, needs_check이면 사유가 있어야 합니다.")

    thresholds = result.get("thresholds")
    if not isinstance(thresholds, dict) or not thresholds.get("version"):
        raise ValidationError("점검 결과에 적용한 임계값(thresholds)과 version이 있어야 합니다.")
    checker_version = result.get("checker_version")
    if not isinstance(checker_version, str) or not checker_version:
        raise ValidationError("점검 결과에 checker_version이 있어야 합니다.")

    return {
        "status": status,
        "metrics": clean_metrics,
        "reasons": list(reasons),
        "thresholds": {k: (float(v) if isinstance(v, (int, float, np.number)) and not isinstance(v, bool) else v)
                       for k, v in thresholds.items()},
        "checker_version": checker_version,
    }


def _case_for_check(image_id: str, actor_uid: str | None):
    """점검 결과를 저장하기 전에 영상 → 케이스를 찾고, 사람이 저장하면 조회 범위(§6.1)를 확인한다. 반환 (db, case_id).

    actor_uid=None은 등록 직후 시스템 자동 점검. save_quality_check·save_ai_check가 함께 쓴다.
    """
    # 역할을 먼저 확인한다: 비활성·미등록 계정에는 영상이 있는지조차 알려 주지 않는다 (load_case와 같은 순서).
    role = auth.get_user_role(actor_uid) if actor_uid is not None else None
    if not isinstance(image_id, str) or not image_id:
        raise NotFoundError("영상을 찾을 수 없습니다.")
    try:
        db = firebase_client.get_db()
        image_snap = db.collection("images").document(image_id).get()
        case_id = (image_snap.to_dict() or {}).get("case_id") if image_snap.exists else None
        case_snap = db.collection("cases").document(case_id).get() if case_id and role else None
    except AppError:
        raise
    except Exception as err:
        raise StorageError("영상 정보를 불러오지 못했습니다.") from err
    if not image_snap.exists:
        raise NotFoundError("영상을 찾을 수 없습니다.")
    if not case_id:
        raise NotFoundError("영상에 연결된 케이스가 없습니다.")
    if role is not None:
        case = case_snap.to_dict() if case_snap is not None and case_snap.exists else None
        if case is None:
            raise NotFoundError("케이스를 찾을 수 없습니다.")
        if not _can_view_case(role, actor_uid, case):
            raise PermissionDeniedError("이 케이스의 점검 결과를 저장할 권한이 없습니다.")
    return db, case_id


def save_quality_check(image_id: str, result: dict, actor_uid: str | None = None) -> str:
    """C의 result를 검증하고 Firestore quality_checks에 저장.
    cases/{case_id}.latest_check_id, latest_quality_status도 동시 업데이트.
    반환: check_id.

    actor_uid가 None이면 등록 직후 시스템이 실행한 자동 점검으로 본다.
    사람이 저장하면(actor_uid 있음) 로그인·활성 계정인지, 그 케이스를 볼 수 있는 사람인지(§6.1) 확인한다.
    점검 결과 저장이 실패해도 원본 영상·케이스는 그대로 남는다 (§4 A와 C의 조율).
    """
    clean = _validate_quality_result(result)
    check_id = _new_id("qc_")
    if actor_uid is not None:
        _check_actor_uid(actor_uid)

    if is_dev_mode():
        if not _dev_image_exists(image_id):
            raise NotFoundError("영상을 찾을 수 없습니다.")
        _DEV_QUALITY[image_id] = {"check_id": check_id, **clean}
        return check_id

    db, case_id = _case_for_check(image_id, actor_uid)

    now = _server_timestamp()
    check_doc: models.QualityCheckDoc = {
        "case_id": case_id,
        "image_id": image_id,
        **clean,
        "actor_uid": actor_uid,
        "created_at": now,
    }
    try:
        # 점검 기록과 케이스의 최신 점검 요약을 한 번에 저장한다 (하나만 저장되는 일이 없게).
        batch = db.batch()
        batch.set(db.collection("quality_checks").document(check_id), check_doc)
        batch.update(db.collection("cases").document(case_id), {
            "latest_check_id": check_id,
            "latest_quality_status": clean["status"],
            "updated_at": now,
        })
        batch.commit()
    except Exception as err:
        raise StorageError("점검 결과를 저장하지 못했습니다. 등록된 영상은 그대로 있습니다.") from err
    return check_id


# ---------------------------------------------------------------------------
# AI 촬영 점검 결과 저장 (계약 v2.10 §4·§5, 이슈 #103)
# ---------------------------------------------------------------------------

AI_STATUSES = ("pass", "review", "unavailable")   # C의 check_capture 상태 (§4 C)
AI_SIDES = ("top", "bottom", "left", "right")
_DEV_AI: dict[str, dict] = {}   # 개발 모드: image_id → 최신 AI 점검 결과


def _plain(value):
    """Firestore에 넣을 수 있는 단순 값만 남긴다 (정수는 int, 실수는 float, NaN·무한대는 None, 그 밖의 객체는 문자열)."""
    if isinstance(value, (bool, np.bool_)) or isinstance(value, str) or value is None:
        return bool(value) if isinstance(value, np.bool_) else value
    if isinstance(value, (int, np.integer)):
        return int(value)  # np.int64(3) → 3 (3.0이 되지 않게, PR #105 리뷰)
    if isinstance(value, (float, np.floating)):
        return float(value) if math.isfinite(value) else None
    return str(value)


def _validate_ai_result(capture: dict, model: dict) -> dict:
    """C의 check_capture 결과와 모델 정보를 검사하고 저장할 사본을 만든다. 마스크는 받지도 저장하지도 않는다."""
    if not isinstance(capture, dict):
        raise ValidationError("AI 점검 결과 형식이 올바르지 않습니다.")
    status = capture.get("status")
    if status not in AI_STATUSES:
        raise ValidationError("AI 점검 결과의 status는 pass, review, unavailable 중 하나여야 합니다.")
    reasons = capture.get("reasons", [])
    if not isinstance(reasons, list) or not all(isinstance(r, str) for r in reasons):
        raise ValidationError("AI 점검 사유(reasons)는 문장 목록이어야 합니다.")
    sides = capture.get("clipped_sides", [])
    if not isinstance(sides, list) or any(side not in AI_SIDES for side in sides):
        raise ValidationError("잘린 방향(clipped_sides)에 알 수 없는 값이 있습니다.")
    if status == "review" and not sides:
        raise ValidationError("확인 필요(review)이면 잘린 방향이 있어야 합니다.")
    touch = capture.get("border_touch", {})
    if not isinstance(touch, dict) or any(key not in AI_SIDES for key in touch):
        raise ValidationError("경계 접촉 비율(border_touch) 형식이 올바르지 않습니다.")
    try:
        clean_touch = {key: float(value) for key, value in touch.items()}
    except (TypeError, ValueError) as err:
        raise ValidationError("경계 접촉 비율은 숫자여야 합니다.") from err
    if any(not math.isfinite(v) or not 0.0 <= v <= 1.0 for v in clean_touch.values()):
        raise ValidationError("경계 접촉 비율은 0~1 사이 숫자여야 합니다.")  # NaN·범위 밖 거절 (PR #105 리뷰)
    if not isinstance(model, dict) or not model:
        raise ValidationError("AI 모델 정보(model)가 있어야 합니다.")
    return {
        "status": status,
        "reasons": list(reasons),
        "clipped_sides": list(sides),
        "border_touch": clean_touch,
        "model": {str(key): _plain(value) for key, value in model.items()},
    }


def save_ai_check(image_id: str, capture: dict, model: dict, actor_uid: str | None = None) -> str:
    """AI 촬영 점검 결과를 Firestore ai_checks에 저장한다 (§4 v2.10).

    capture: C의 check_capture() 반환값, model: segment_chest() 반환값의 'model'. 마스크는 저장하지 않는다.
    cases/{case_id}.latest_ai_check_id, latest_ai_status도 한 번에 업데이트한다.
    형식이 틀리면 ValidationError, 없는 영상 NotFoundError, 저장 실패 StorageError.
    actor_uid=None은 등록 직후 시스템 자동 점검, 사람이 저장하면 조회 범위(§6.1)를 확인한다 (save_quality_check와 같음).
    반환: ai_check_id ("ai_" + uuid4().hex).
    """
    clean = _validate_ai_result(capture, model)
    ai_check_id = _new_id("ai_")
    if actor_uid is not None:
        _check_actor_uid(actor_uid)

    if is_dev_mode():
        if not _dev_image_exists(image_id):
            raise NotFoundError("영상을 찾을 수 없습니다.")
        _DEV_AI[image_id] = {"ai_check_id": ai_check_id, **clean}
        return ai_check_id

    db, case_id = _case_for_check(image_id, actor_uid)
    now = _server_timestamp()
    try:
        batch = db.batch()
        batch.set(db.collection("ai_checks").document(ai_check_id), {
            "case_id": case_id,
            "image_id": image_id,
            **clean,
            "actor_uid": actor_uid,
            "created_at": now,
        })
        batch.update(db.collection("cases").document(case_id), {
            "latest_ai_check_id": ai_check_id,
            "latest_ai_status": clean["status"],
            "updated_at": now,
        })
        batch.commit()
    except Exception as err:
        raise StorageError("AI 점검 결과를 저장하지 못했습니다. 등록된 영상은 그대로 있습니다.") from err
    return ai_check_id


# ---------------------------------------------------------------------------
# 케이스 삭제 (계약 v2.7 §4·§5·§6.1, 이슈 #83)
# ---------------------------------------------------------------------------

DELETE_ROLES = ("registrar", "admin")
#: 케이스에 딸린 문서 (컬렉션). 모두 case_id 필드를 가진다 (§5). 접수 상태에는 D의 이력·메모·리포트가 없다.
CASE_CHILD_COLLECTIONS = ("images", "quality_checks", "ai_checks", "processing_runs")  # ai_checks: v2.10


def _dev_delete_case(case_id: str, actor_uid: str) -> None:
    """개발 모드: 등록 화면으로 올린 케이스만 메모리에서 지운다 (코드로 만든 샘플 케이스는 지울 수 없다)."""
    if actor_uid != DEV_USER["uid"]:
        raise PermissionDeniedError("케이스를 삭제할 권한이 없습니다.")
    case = next((c for c in _DEV_REGISTERED_CASES if c["case_id"] == case_id), None)
    if case is None:
        if case_id.startswith(_DEV_PREFIX_CASE) and any(c["case_id"] == case_id for c in _dev_cases()):
            raise ValidationError("개발 모드 샘플 케이스는 삭제할 수 없습니다. 등록 화면으로 올린 케이스만 지울 수 있어요.")
        raise NotFoundError("케이스를 찾을 수 없습니다.")
    if case.get("status") != "registered":
        raise StateConflictError("배정된 뒤에는 케이스를 삭제할 수 없습니다. 접수 상태에서만 삭제할 수 있어요.")
    image_id = case["image_id"]
    _DEV_REGISTERED_CASES.remove(case)
    _DEV_REGISTERED_IMAGES.pop(image_id, None)
    _DEV_QUALITY.pop(image_id, None)
    _DEV_AI.pop(image_id, None)
    for run in [r for r in _DEV_RUNS if r["source_image_id"] == image_id]:
        _DEV_RUNS.remove(run)
        _DEV_REGISTERED_IMAGES.pop(run["result_image_id"], None)


def delete_case(case_id: str, *, actor_uid: str) -> None:
    """접수(registered) 상태 케이스를 하드 삭제한다 (§4 v2.7).

    권한: 등록자 본인(registrar) 또는 admin. 그 외 PermissionDeniedError, 없는 케이스 NotFoundError,
    registered가 아니면(배정된 뒤) StateConflictError, 저장소 오류 StorageError.
    지우는 것: cases 문서, 그 케이스의 images·quality_checks·processing_runs 문서, 원본·표시용·처리 결과 파일.
    Firestore 문서를 한 번에(batch) 먼저 지우고 파일은 그다음에 지운다. 파일 삭제가 실패하면 고아 로그에 남긴다.
    한계: 상태 확인과 삭제 사이(아주 짧은 시간)에 관리자가 배정하면 그 배정과 함께 지워질 수 있다.
    """
    _check_actor_uid(actor_uid)
    if not isinstance(case_id, str) or not case_id.strip():
        raise NotFoundError("케이스를 찾을 수 없습니다.")
    if is_dev_mode():
        _dev_delete_case(case_id, actor_uid)
        return

    role = auth.get_user_role(actor_uid)  # 비로그인·비활성 계정은 여기서 PermissionDeniedError
    if role not in DELETE_ROLES:
        raise PermissionDeniedError("케이스 삭제는 등록한 접수 담당자나 관리자만 할 수 있습니다.")

    from google.cloud.firestore_v1.base_query import FieldFilter

    try:
        db = firebase_client.get_db()
        case_ref = db.collection("cases").document(case_id)
        snap = case_ref.get()
        case = snap.to_dict() if snap.exists else None
    except Exception as err:
        raise StorageError("케이스를 확인하지 못했습니다. 잠시 후 다시 시도해 주세요.") from err
    if case is None:
        raise NotFoundError("케이스를 찾을 수 없습니다.")
    if role == "registrar" and case.get("registered_by") != actor_uid:
        raise PermissionDeniedError("본인이 등록한 케이스만 삭제할 수 있습니다.")
    if case.get("status") != "registered":
        raise StateConflictError("배정된 뒤에는 케이스를 삭제할 수 없습니다. 접수 상태에서만 삭제할 수 있어요.")

    try:
        children = []  # (참조, 문서)
        for name in CASE_CHILD_COLLECTIONS:
            query = db.collection(name).where(filter=FieldFilter("case_id", "==", case_id))
            children += [(db.collection(name).document(s.id), s.to_dict() or {}) for s in query.stream()]
        batch = db.batch()
        for ref, _ in children:
            batch.delete(ref)
        batch.delete(case_ref)
        batch.commit()
    except Exception as err:
        raise StorageError("케이스를 삭제하지 못했습니다. 잠시 후 다시 시도해 주세요.") from err

    # 문서가 지워진 뒤 파일 정리 (원본·표시용·처리 결과). 실패한 파일은 고아 로그에 남긴다 (§4 고아 파일 정책).
    paths = []
    for _, doc in children:
        for key in ("storage_path", "display_path"):
            path = doc.get(key)
            if isinstance(path, str) and path and path not in paths:
                paths.append(path)
    _cleanup_uploaded(paths)
