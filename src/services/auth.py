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

import requests

from src.errors import PermissionDeniedError, StorageError
from src.services import firebase_client

logger = logging.getLogger(__name__)

ROLES = ("registrar", "reviewer", "admin")
SIGN_IN_URL = "https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword"
REQUEST_TIMEOUT = 10  # 초

LOGIN_FAILED = "이메일 또는 비밀번호가 올바르지 않습니다."
LOGIN_UNAVAILABLE = "지금은 로그인할 수 없습니다. 잠시 후 다시 시도하거나 관리자에게 문의하세요."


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


def login(email: str, password: str) -> dict:
    """Firebase Auth REST 로그인(§10.5). 반환 {'uid','role','display_name','id_token'};
    실패하면 PermissionDeniedError (원인은 구분하지 않는 일반 메시지)."""
    if not isinstance(email, str) or not email.strip() or not isinstance(password, str) or not password:
        raise PermissionDeniedError(LOGIN_FAILED)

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

    if response.status_code != 200:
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
