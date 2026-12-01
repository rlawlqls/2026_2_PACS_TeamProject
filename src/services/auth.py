"""로그인·역할 확인 (A 소유, TEAM_CONTRACT §4·§10.5).

로그인 순서 (§10.5):
1. Firebase Auth REST API에 이메일·비밀번호를 보낸다 (FIREBASE_WEB_API_KEY 사용).
2. 돌려받은 idToken을 Admin SDK로 검증해 uid를 얻는다 (응답을 그대로 믿지 않는다).
3. Firestore users/{uid}에서 role·active·display_name을 읽는다.

보안 규칙
- 실패 메시지는 원인(없는 계정/틀린 비밀번호 등)을 구분하지 않는다.
- 비밀번호·토큰·API 키는 로그와 오류 메시지에 절대 넣지 않는다.
- 로그인한 uid·role은 화면이 st.session_state["auth_user"]에 보관하고,
  서비스 함수에는 actor_uid(또는 registered_by)로 넘긴다 (§6.1 검사 위치).
"""

import logging
import os
import re

import requests

from src.errors import NotFoundError, PermissionDeniedError, StorageError, ValidationError
from src.services import firebase_client

logger = logging.getLogger(__name__)

ROLES = ("registrar", "reviewer", "admin")
SIGN_IN_URL = "https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword"
REQUEST_TIMEOUT = 10  # 초

LOGIN_FAILED = "이메일 또는 비밀번호가 올바르지 않습니다."
LOGIN_UNAVAILABLE = "지금은 로그인할 수 없습니다. 잠시 후 다시 시도하거나 관리자에게 문의하세요."

MIN_PASSWORD_LENGTH = 8
MAX_NAME_LENGTH = 40
_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _load_user(uid: str) -> dict:
    """users/{uid} 문서를 읽고 검증한다. 없거나 비활성·잘못된 역할이면 PermissionDeniedError."""
    if not isinstance(uid, str) or not uid.strip():
        raise PermissionDeniedError("로그인이 필요합니다.")
    try:
        snap = firebase_client.get_db().collection("users").document(uid).get()
    except Exception as err:
        logger.error("사용자 정보 조회 실패: %s", type(err).__name__)
        raise PermissionDeniedError(LOGIN_UNAVAILABLE) from None
    user = snap.to_dict() if snap.exists else None
    if not user or user.get("active") is not True:
        raise PermissionDeniedError("사용할 수 없는 계정입니다. 관리자에게 문의하세요.")
    if user.get("role") not in ROLES:
        raise PermissionDeniedError("계정에 역할이 지정되지 않았습니다. 관리자에게 문의하세요.")
    return user


def _verify_id_token(id_token: str) -> str:
    """idToken을 Admin SDK로 검증하고 uid를 반환한다."""
    from firebase_admin import auth as firebase_auth

    firebase_client.get_db()  # Firebase 앱 초기화를 보장한다 (한 번만 수행)
    return firebase_auth.verify_id_token(id_token)["uid"]


def _firebase_error_code(response) -> str:
    """Firebase Auth 오류 응답의 코드만 꺼낸다. 대문자·숫자·밑줄 외의 글자는 버린다 (개인정보가 섞이지 않게)."""
    try:
        message = str(((response.json() or {}).get("error") or {}).get("message") or "")
    except Exception:
        return "UNKNOWN"
    code = message.split(":", 1)[0].strip()
    return code if re.fullmatch(r"[A-Z0-9_]{1,60}", code) else "UNKNOWN"


def _sign_in(email: str, password: str):
    """Firebase Auth REST signInWithPassword 응답을 돌려준다. 키가 없거나 연결이 안 되면 LOGIN_UNAVAILABLE."""
    api_key = os.environ.get("FIREBASE_WEB_API_KEY", "").strip()
    if not api_key:
        logger.error("FIREBASE_WEB_API_KEY가 설정되지 않음")
        raise PermissionDeniedError(LOGIN_UNAVAILABLE)

    try:
        response = requests.post(
            SIGN_IN_URL,
            params={"key": api_key},
            json={"email": email.strip(), "password": password, "returnSecureToken": True},
            timeout=REQUEST_TIMEOUT,
        )
    except requests.RequestException as err:
        # 예외 문자열에는 URL(API 키 포함)이 들어갈 수 있어 종류만 남긴다.
        logger.error("로그인 서버 연결 실패: %s", type(err).__name__)
        raise PermissionDeniedError(LOGIN_UNAVAILABLE) from None
    return response


def login(email: str, password: str) -> dict:
    """Firebase Auth REST 로그인(§10.5). 반환 {'uid','role','display_name','id_token','must_change_password'};
    실패하면 PermissionDeniedError (원인은 구분하지 않는 일반 메시지).
    must_change_password=True면 관리자가 만든 임시 비밀번호이므로 화면이 비밀번호 변경부터 시킨다 (v2.8)."""
    if not isinstance(email, str) or not email.strip() or not isinstance(password, str) or not password:
        raise PermissionDeniedError(LOGIN_FAILED)

    response = _sign_in(email, password)
    if response.status_code != 200:
        # 화면에는 원인을 구분하지 않지만, 운영자가 원인을 알 수 있게 Firebase 거절 코드만 남긴다
        # (예: INVALID_LOGIN_CREDENTIALS, TOO_MANY_ATTEMPTS_TRY_LATER). 이메일·비밀번호는 남기지 않는다.
        logger.warning("로그인 거절: HTTP %s %s", response.status_code, _firebase_error_code(response))
        raise PermissionDeniedError(LOGIN_FAILED)
    try:
        id_token = (response.json() or {}).get("idToken")
    except ValueError:
        id_token = None
    if not id_token:
        raise PermissionDeniedError(LOGIN_FAILED)

    try:
        uid = _verify_id_token(id_token)
    except StorageError:
        # 서비스 계정 미설정 등 서버 쪽 문제 → 비밀번호 탓으로 안내하지 않는다.
        logger.error("Firebase 초기화 실패로 토큰을 검증하지 못함")
        raise PermissionDeniedError(LOGIN_UNAVAILABLE) from None
    except Exception as err:
        logger.error("ID 토큰 검증 실패: %s", type(err).__name__)
        raise PermissionDeniedError(LOGIN_FAILED) from None

    user = _load_user(uid)
    return {
        "uid": uid,
        "role": user["role"],
        "display_name": str(user.get("display_name") or ""),
        "id_token": id_token,
        "must_change_password": user.get("must_change_password") is True,
    }


def display_names(uids) -> dict:
    """uid → 화면에 보일 이름 (케이스 목록의 담당자 칸용, A 내부 도우미 — §4 계약 함수 아님).

    이름이 없거나 사용자 문서를 읽지 못하면 "(알 수 없음)"으로 채우고 예외를 내지 않는다
    (목록 화면이 담당자 이름 때문에 멈추지 않게). 개발 모드에서는 가상 관리자 이름만 안다.
    """
    from src.config import DEV_USER, is_dev_mode

    wanted = {uid for uid in uids if isinstance(uid, str) and uid}
    names = {uid: "(알 수 없음)" for uid in wanted}
    if is_dev_mode():
        if DEV_USER["uid"] in names:
            names[DEV_USER["uid"]] = DEV_USER["display_name"]
        return names
    try:
        db = firebase_client.get_db()
        for uid in wanted:
            snap = db.collection("users").document(uid).get()
            name = (snap.to_dict() or {}).get("display_name") if snap.exists else None
            if isinstance(name, str) and name.strip():
                names[uid] = name.strip()
    except Exception as err:
        logger.error("담당자 이름 조회 실패: %s", type(err).__name__)
    return names


def list_reviewers() -> list[tuple[str, str]]:
    """배정할 수 있는 검토자 [(uid, 이름)] — 활성 reviewer만, 이름순 (A 내부 도우미, 케이스 상세의 배정 칸용).

    배정 권한(admin)은 D의 assign_case가 다시 검사한다. 읽기에 실패하면 빈 목록 (화면이 멈추지 않게).
    """
    from src.config import is_dev_mode

    if is_dev_mode():
        return []
    try:
        from google.cloud.firestore_v1.base_query import FieldFilter

        query = firebase_client.get_db().collection("users").where(filter=FieldFilter("role", "==", "reviewer"))
        found = [(snap.id, (snap.to_dict() or {})) for snap in query.stream()]
    except Exception as err:
        logger.error("검토자 목록 조회 실패: %s", type(err).__name__)
        return []
    reviewers = [(uid, str(doc.get("display_name") or uid)) for uid, doc in found if doc.get("active") is True]
    return sorted(reviewers, key=lambda item: item[1])


def get_user_role(uid: str) -> str:
    """users/{uid}.role ('registrar'/'reviewer'/'admin'); 문서가 없거나 active가 false면 PermissionDeniedError."""
    return _load_user(uid)["role"]


# ---------------------------------------------------------------------------
# 계정 관리 — 관리자가 만들고, 본인은 비밀번호만 바꾼다 (v2.8, 이슈 #38·#78)
# ---------------------------------------------------------------------------

DEV_MODE_USERS = "개발 모드에는 실제 사용자 계정이 없어 계정 관리를 할 수 없습니다. 배포 모드에서 확인해 주세요."


def _create_auth_user(email: str, password: str, display_name: str) -> str:
    """Admin SDK로 Firebase Auth 계정을 만들고 uid를 돌려준다 (테스트에서 바꿔 끼운다).

    서버가 계정을 만들므로 Firebase 콘솔의 공개 가입은 꺼 둔 채로 동작한다.
    """
    from firebase_admin import auth as firebase_auth

    firebase_client.get_db()  # Firebase 앱 초기화를 보장한다
    try:
        return firebase_auth.create_user(email=email, password=password, display_name=display_name).uid
    except firebase_auth.EmailAlreadyExistsError:
        raise ValidationError("이미 등록된 이메일입니다. 사용자 목록을 확인해 주세요.") from None


def _delete_auth_user(uid: str) -> None:
    """Firebase Auth 계정을 지운다. 이미 없으면 그대로 둔다 (테스트에서 바꿔 끼운다)."""
    from firebase_admin import auth as firebase_auth

    firebase_client.get_db()
    try:
        firebase_auth.delete_user(uid)
    except firebase_auth.UserNotFoundError:
        pass


def _update_auth_password(uid: str, new_password: str) -> None:
    """Firebase Auth 계정의 비밀번호를 바꾼다 (테스트에서 바꿔 끼운다)."""
    from firebase_admin import auth as firebase_auth

    firebase_client.get_db()
    firebase_auth.update_user(uid, password=new_password)


def _require_admin(actor_uid: str) -> None:
    """요청자가 활성 admin인지 Firestore에서 다시 확인한다 (§6.1, 화면의 버튼 숨김만 믿지 않는다)."""
    from src.config import is_dev_mode

    if is_dev_mode():
        raise ValidationError(DEV_MODE_USERS)
    if get_user_role(actor_uid) != "admin":
        raise PermissionDeniedError("계정 관리는 관리자만 할 수 있습니다.")


def _check_new_password(password) -> None:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        raise ValidationError(f"비밀번호는 {MIN_PASSWORD_LENGTH}자 이상이어야 합니다.")


def create_user(email: str, display_name: str, role: str, temp_password: str, *, actor_uid: str) -> str:
    """admin만. Firebase Auth 계정 + users/{uid}(role, active=True, must_change_password=True) 생성, uid 반환 (§4 v2.8).

    이메일 형식·이름 1~40자·모르는 역할·임시 비밀번호 8자 미만·이미 있는 이메일 → ValidationError.
    비밀번호는 저장·로그하지 않는다 (Firebase Auth에만 전달). 기록 저장이 실패하면 만든 Auth 계정을 지운다.
    """
    _require_admin(actor_uid)
    email = email.strip().lower() if isinstance(email, str) else ""
    name = display_name.strip() if isinstance(display_name, str) else ""
    if not _EMAIL_PATTERN.match(email):
        raise ValidationError("이메일 형식을 확인해 주세요. 예: name@hospital.test")
    if not name or len(name) > MAX_NAME_LENGTH:
        raise ValidationError(f"이름을 1~{MAX_NAME_LENGTH}자로 입력해 주세요.")
    if role not in ROLES:
        raise ValidationError("역할을 골라 주세요 (접수 담당·검토 담당·관리자).")
    _check_new_password(temp_password)

    try:
        uid = _create_auth_user(email, temp_password, name)
    except ValidationError:
        raise
    except Exception as err:
        logger.error("계정 생성 실패: %s", type(err).__name__)
        raise StorageError("지금은 계정을 만들 수 없습니다. 잠시 후 다시 시도해 주세요.") from None

    from google.cloud.firestore import SERVER_TIMESTAMP

    try:
        firebase_client.get_db().collection("users").document(uid).set({
            "display_name": name,
            "email": email,
            "role": role,
            "active": True,
            "must_change_password": True,   # 첫 로그인 때 본인이 바꾼다
            "created_by": actor_uid,
            "created_at": SERVER_TIMESTAMP,
        })
    except Exception as err:
        logger.error("계정 기록 저장 실패: %s", type(err).__name__)
        try:
            _delete_auth_user(uid)
        except Exception as cleanup_err:
            logger.error("계정 정리 실패(uid=%s): %s", uid, type(cleanup_err).__name__)
        raise StorageError("계정 기록을 저장하지 못했습니다. 다시 시도해 주세요.") from None
    return uid


#: 사람 uid를 담는 업무 기록 (컬렉션, 필드). 하나라도 있으면 그 계정은 지우지 않는다 (§4 v2.8 delete_user).
RECORD_FIELDS = (
    ("cases", "registered_by"),
    ("cases", "assigned_reviewer_uid"),
    ("case_events", "actor_uid"),
    ("review_notes", "author_uid"),
    ("reports", "author_uid"),
    ("processing_runs", "actor_uid"),
    ("quality_checks", "actor_uid"),
)
HAS_RECORDS = "업무 기록(케이스 등록·배정, 이력, 메모·리포트, 처리·점검)이 있는 계정은 삭제할 수 없습니다. 퇴사자는 [비활성화]를 쓰세요."


def _has_records(db, uid: str) -> bool:
    """이 uid가 업무 기록 어디에든 남아 있으면 True (== 조건 + 1개만 확인, 복합 색인 불필요)."""
    from google.cloud.firestore_v1.base_query import FieldFilter

    for collection, field in RECORD_FIELDS:
        query = db.collection(collection).where(filter=FieldFilter(field, "==", uid)).limit(1)
        if any(True for _ in query.stream()):
            return True
    return False


def delete_user(uid: str, *, actor_uid: str) -> None:
    """admin만. 업무 기록이 하나도 없는 계정(잘못 만든 계정 등)만 Auth 계정과 users/{uid}를 지운다 (§4 v2.8).

    기록이 있으면 ValidationError(HAS_RECORDS) — 지운 UID가 기록에 남아 고립되지 않게 한다. 퇴사자는 비활성화.
    자기 자신 → ValidationError, 없는 uid → NotFoundError. 로그인 계정을 먼저 지워, 중간에 실패해도
    지운 사람이 다시 로그인할 수 없게 한다.
    """
    _require_admin(actor_uid)
    if uid == actor_uid:
        raise ValidationError("자기 자신은 삭제할 수 없습니다. 다른 관리자에게 요청하세요.")
    if not isinstance(uid, str) or not uid.strip():
        raise NotFoundError("사용자를 찾을 수 없습니다.")
    try:
        db = firebase_client.get_db()
        ref = db.collection("users").document(uid)
        if not ref.get().exists:
            raise NotFoundError("사용자를 찾을 수 없습니다.")
        if _has_records(db, uid):
            raise ValidationError(HAS_RECORDS)
        _delete_auth_user(uid)
        ref.delete()
    except (NotFoundError, ValidationError):
        raise
    except Exception as err:
        logger.error("계정 삭제 실패(uid=%s): %s", uid, type(err).__name__)
        raise StorageError("계정을 지우지 못했습니다. 잠시 후 다시 시도해 주세요.") from None


def reset_password(uid: str, temp_password: str, *, actor_uid: str) -> None:
    """admin만. 비밀번호를 잊은 직원에게 같은 UID 그대로 임시 비밀번호를 주고 must_change_password=True (§4 v2.8).

    UID가 유지되므로 등록·배정 케이스와 이력 연결이 그대로다 (지우고 다시 만들면 UID가 바뀌어 끊긴다).
    임시 비밀번호 8자 미만 → ValidationError, 없는 uid → NotFoundError. 비밀번호는 저장·로그하지 않는다.
    """
    _require_admin(actor_uid)
    _check_new_password(temp_password)
    if not isinstance(uid, str) or not uid.strip():
        raise NotFoundError("사용자를 찾을 수 없습니다.")

    from google.cloud.firestore import SERVER_TIMESTAMP

    try:
        ref = firebase_client.get_db().collection("users").document(uid)
        if not ref.get().exists:
            raise NotFoundError("사용자를 찾을 수 없습니다.")
        _update_auth_password(uid, temp_password)
        ref.update({"must_change_password": True, "updated_at": SERVER_TIMESTAMP})
    except NotFoundError:
        raise
    except Exception as err:
        logger.error("비밀번호 초기화 실패(uid=%s): %s", uid, type(err).__name__)
        raise StorageError("비밀번호를 초기화하지 못했습니다. 잠시 후 다시 시도해 주세요.") from None


def change_password(uid: str, current_password: str, new_password: str) -> None:
    """본인 비밀번호 변경 (§4 v2.8). 화면이 로그인한 uid를 넘긴다.

    현재 비밀번호를 Firebase로 다시 확인한 뒤 바꾸고 must_change_password=False로 저장한다.
    현재 비밀번호 틀림 → PermissionDeniedError, 새 비밀번호 8자 미만·현재와 같음 → ValidationError.
    """
    from src.config import is_dev_mode

    if is_dev_mode():
        raise ValidationError(DEV_MODE_USERS)
    user = _load_user(uid)  # 비활성·없는 계정이면 여기서 거절
    _check_new_password(new_password)
    if new_password == current_password:
        raise ValidationError("새 비밀번호가 지금 비밀번호와 같습니다. 다른 비밀번호를 입력해 주세요.")
    if not isinstance(current_password, str) or not current_password:
        raise PermissionDeniedError("현재 비밀번호가 올바르지 않습니다.")
    response = _sign_in(str(user.get("email") or ""), current_password)
    if response.status_code != 200:
        logger.warning("비밀번호 변경 거절: HTTP %s %s", response.status_code, _firebase_error_code(response))
        raise PermissionDeniedError("현재 비밀번호가 올바르지 않습니다.")

    from google.cloud.firestore import SERVER_TIMESTAMP

    try:
        _update_auth_password(uid, new_password)
        firebase_client.get_db().collection("users").document(uid).update(
            {"must_change_password": False, "updated_at": SERVER_TIMESTAMP})
    except Exception as err:
        logger.error("비밀번호 변경 실패(uid=%s): %s", uid, type(err).__name__)
        raise StorageError("비밀번호를 바꾸지 못했습니다. 잠시 후 다시 시도해 주세요.") from None


def list_users(*, actor_uid: str) -> list[dict]:
    """admin만. [{'uid','email','display_name','role','active','must_change_password','created_at'}] — 이름순
    (§4 v2.8). admin이 아니면 PermissionDeniedError, 읽기 실패 StorageError."""
    _require_admin(actor_uid)
    try:
        snaps = list(firebase_client.get_db().collection("users").stream())
    except Exception as err:
        logger.error("사용자 목록 조회 실패: %s", type(err).__name__)
        raise StorageError("사용자 목록을 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.") from None
    users = []
    for snap in snaps:
        doc = snap.to_dict() or {}
        users.append({
            "uid": snap.id,
            "email": str(doc.get("email") or ""),
            "display_name": str(doc.get("display_name") or ""),
            "role": doc.get("role") if doc.get("role") in ROLES else None,
            "active": doc.get("active") is True,
            "must_change_password": doc.get("must_change_password") is True,
            "created_at": doc.get("created_at"),
        })
    return sorted(users, key=lambda u: (u["display_name"], u["uid"]))


def set_user_access(uid: str, role: str, active: bool, *, actor_uid: str) -> None:
    """admin만 역할 변경·비활성화·다시 사용 (§4 v2.8). role은 'registrar'/'reviewer'/'admin'.

    모르는 역할, 관리자가 자기 자신을 비활성화하거나 admin 역할을 빼는 것 → ValidationError.
    없는 uid → NotFoundError. 비활성화된 계정은 로그인할 때 _load_user가 거절한다.
    """
    _require_admin(actor_uid)
    if role not in ROLES:
        raise ValidationError("알 수 없는 역할입니다. 접수 담당·검토 담당·관리자 중에서 골라 주세요.")
    if not isinstance(active, bool):
        raise ValidationError("사용 여부 값이 올바르지 않습니다.")
    if uid == actor_uid and (not active or role != "admin"):
        raise ValidationError("자기 자신의 관리자 권한을 빼거나 비활성화할 수 없습니다. 다른 관리자에게 요청하세요.")
    if not isinstance(uid, str) or not uid.strip():
        raise NotFoundError("사용자를 찾을 수 없습니다.")

    from google.cloud.firestore import SERVER_TIMESTAMP

    try:
        ref = firebase_client.get_db().collection("users").document(uid)
        if not ref.get().exists:
            raise NotFoundError("사용자를 찾을 수 없습니다.")
        ref.update({"role": role, "active": active, "updated_at": SERVER_TIMESTAMP})
    except NotFoundError:
        raise
    except Exception as err:
        logger.error("사용자 권한 변경 실패(uid=%s): %s", uid, type(err).__name__)
        raise StorageError("사용자 권한을 바꾸지 못했습니다. 잠시 후 다시 시도해 주세요.") from None
