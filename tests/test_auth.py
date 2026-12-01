"""로그인·역할 확인 테스트 (A 소유) — 비로그인·권한 없음 거절 (TEAM_CONTRACT §2·§10.5).

Firebase에 실제로 접속하지 않는다: 가짜 Firestore(fake_db) + 로그인 서버 응답·토큰 검증을 가짜로 바꿔 끼운다.
"""

import logging

import pytest
import requests

from src.errors import PermissionDeniedError, StorageError
from src.services import auth

API_KEY = "test-api-key-not-real"
PASSWORD = "pw-should-never-be-logged"
TOKEN = "token-should-never-be-logged"
USERS = {
    "uid_reg": {"display_name": "박접수", "role": "registrar", "active": True},
    "uid_rev": {"display_name": "김검토", "role": "reviewer", "active": True},
    "uid_off": {"display_name": "퇴사자", "role": "reviewer", "active": False},
    "uid_norole": {"display_name": "역할없음", "role": "", "active": True},
}
ACCOUNTS = {"reg@pacs.test": "uid_reg", "rev@pacs.test": "uid_rev", "off@pacs.test": "uid_off"}


class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code, self._payload = status_code, payload

    def json(self):
        return self._payload


@pytest.fixture
def firebase(fake_db, monkeypatch):
    """가짜 users 문서 + 가짜 로그인 서버 + 가짜 토큰 검증."""
    fake_db.data["users"] = {uid: dict(doc) for uid, doc in USERS.items()}
    monkeypatch.setenv("FIREBASE_WEB_API_KEY", API_KEY)
    calls = []

    def fake_post(url, params=None, json=None, timeout=None):
        calls.append({"url": url, "params": params, "json": json, "timeout": timeout})
        uid = ACCOUNTS.get(json["email"])
        if uid is None or json["password"] != PASSWORD:
            return FakeResponse(400, {"error": {"message": "INVALID_LOGIN_CREDENTIALS"}})
        return FakeResponse(200, {"idToken": f"{TOKEN}:{uid}", "localId": uid})

    monkeypatch.setattr(auth.requests, "post", fake_post)
    monkeypatch.setattr(auth, "_verify_id_token", lambda token: token.split(":", 1)[1])
    return calls


# --- 정상 ---------------------------------------------------------------------

def test_login_returns_contract_fields(firebase):
    user = auth.login("rev@pacs.test", PASSWORD)
    assert set(user) == {"uid", "role", "display_name", "id_token"}
    assert user["uid"] == "uid_rev" and user["role"] == "reviewer" and user["display_name"] == "김검토"
    assert firebase[0]["params"] == {"key": API_KEY} and firebase[0]["timeout"]


@pytest.mark.parametrize("uid, role", [("uid_reg", "registrar"), ("uid_rev", "reviewer")])
def test_get_user_role_reads_users_document(firebase, uid, role):
    assert auth.get_user_role(uid) == role


# --- 오류 ---------------------------------------------------------------------

@pytest.mark.parametrize("email, password", [
    ("rev@pacs.test", "wrong"),       # 틀린 비밀번호
    ("nobody@pacs.test", PASSWORD),   # 없는 계정
    ("", PASSWORD), ("rev@pacs.test", ""),
])
def test_login_failures_share_one_message(firebase, email, password):
    with pytest.raises(PermissionDeniedError) as exc:
        auth.login(email, password)
    assert str(exc.value) == auth.LOGIN_FAILED  # 원인을 구분하지 않는다 (§10.5)


def test_inactive_account_cannot_login(firebase):
    with pytest.raises(PermissionDeniedError):
        auth.login("off@pacs.test", PASSWORD)


@pytest.mark.parametrize("uid", ["uid_off", "uid_norole", "uid_missing", "", None])
def test_get_user_role_rejects_bad_accounts(firebase, uid):
    with pytest.raises(PermissionDeniedError):
        auth.get_user_role(uid)


def test_network_error_does_not_leak_api_key(firebase, monkeypatch, caplog):
    def broken_post(*args, **kwargs):
        raise requests.ConnectionError(f"failed to reach url?key={API_KEY}")

    monkeypatch.setattr(auth.requests, "post", broken_post)
    with caplog.at_level(logging.DEBUG), pytest.raises(PermissionDeniedError) as exc:
        auth.login("rev@pacs.test", PASSWORD)
    assert str(exc.value) == auth.LOGIN_UNAVAILABLE
    assert API_KEY not in caplog.text and exc.value.__cause__ is None


def test_missing_api_key_is_reported_as_unavailable(firebase, monkeypatch):
    monkeypatch.delenv("FIREBASE_WEB_API_KEY")
    with pytest.raises(PermissionDeniedError) as exc:
        auth.login("rev@pacs.test", PASSWORD)
    assert str(exc.value) == auth.LOGIN_UNAVAILABLE


def test_firebase_not_configured_is_not_blamed_on_password(firebase, monkeypatch):
    def not_configured(token):
        raise StorageError("서비스 계정 미설정")

    monkeypatch.setattr(auth, "_verify_id_token", not_configured)
    with pytest.raises(PermissionDeniedError) as exc:
        auth.login("rev@pacs.test", PASSWORD)
    assert str(exc.value) == auth.LOGIN_UNAVAILABLE


def test_forged_token_is_rejected(firebase, monkeypatch):
    def bad_token(token):
        raise ValueError("invalid signature")

    monkeypatch.setattr(auth, "_verify_id_token", bad_token)
    with pytest.raises(PermissionDeniedError) as exc:
        auth.login("rev@pacs.test", PASSWORD)
    assert str(exc.value) == auth.LOGIN_FAILED


def test_password_and_token_never_logged(firebase, caplog):
    with caplog.at_level(logging.DEBUG):
        auth.login("rev@pacs.test", PASSWORD)
        with pytest.raises(PermissionDeniedError):
            auth.login("rev@pacs.test", "wrong")
    assert PASSWORD not in caplog.text and TOKEN not in caplog.text


# --- display_names (케이스 목록 담당자 칸) ---------------------------------------

def test_display_names_reads_users_and_fills_unknown(firebase):
    names = auth.display_names(["uid_rev", "uid_missing", None, ""])
    assert names == {"uid_rev": "김검토", "uid_missing": "(알 수 없음)"}


def test_display_names_never_raises_when_firestore_fails(firebase, monkeypatch):
    def broken():
        raise RuntimeError("network down")

    monkeypatch.setattr(auth.firebase_client, "get_db", broken)
    assert auth.display_names(["uid_rev"]) == {"uid_rev": "(알 수 없음)"}


def test_list_reviewers_only_active_reviewers_sorted(firebase, fake_db):
    fake_db.data["users"]["uid_rev2"] = {"display_name": "가검토", "role": "reviewer", "active": True}
    assert auth.list_reviewers() == [("uid_rev2", "가검토"), ("uid_rev", "김검토")]  # 퇴사자(비활성) 제외


def test_list_reviewers_empty_when_firestore_fails(firebase, monkeypatch):
    def broken():
        raise RuntimeError("down")

    monkeypatch.setattr(auth.firebase_client, "get_db", broken)
    assert auth.list_reviewers() == []


# --- 가입 신청 (v2.6, #38) -------------------------------------------------------

@pytest.fixture
def signup(firebase, fake_db, monkeypatch):
    """가짜 Auth 계정 생성: 이미 있는 이메일은 거절, 만든 uid와 지운 uid를 기록."""
    created, deleted = [], []
    existing = {"rev@pacs.test"}

    def fake_create(email, password, display_name):
        if email in existing:
            raise auth.ValidationError("이미 가입된 이메일입니다.")
        existing.add(email)
        uid = f"uid_new{len(created)}"
        created.append((uid, email, display_name))
        return uid

    monkeypatch.setattr(auth, "_create_auth_user", fake_create)
    monkeypatch.setattr(auth, "_delete_auth_user", deleted.append)
    return fake_db, created, deleted


def test_signup_creates_pending_user(signup):
    db, created, _ = signup
    uid = auth.request_signup("  New.Staff@Hospital.test ", PASSWORD, " 이신입 ")
    doc = db.data["users"][uid]
    assert doc["email"] == "new.staff@hospital.test" and doc["display_name"] == "이신입"
    assert doc["role"] is None and doc["active"] is False  # 승인 대기
    assert "password" not in doc and PASSWORD not in str(doc)


def test_pending_user_login_shows_waiting_message(signup):
    db, _, _ = signup
    db.data["users"]["uid_wait"] = {"display_name": "대기", "email": "w@pacs.test", "role": None, "active": False}
    with pytest.raises(PermissionDeniedError, match="승인 대기"):
        auth.get_user_role("uid_wait")


@pytest.mark.parametrize("email, password, name", [
    ("not-an-email", PASSWORD, "이름"),
    ("a@b", PASSWORD, "이름"),
    ("x@pacs.test", "short", "이름"),
    ("x@pacs.test", PASSWORD, "   "),
    ("x@pacs.test", PASSWORD, "가" * 41),
], ids=["email", "email_no_dot", "short_password", "blank_name", "long_name"])
def test_signup_rejects_bad_input(signup, email, password, name):
    from src.errors import ValidationError

    _, created, _ = signup
    with pytest.raises(ValidationError):
        auth.request_signup(email, password, name)
    assert created == []


def test_signup_rejects_existing_email(signup):
    from src.errors import ValidationError

    with pytest.raises(ValidationError, match="이미 가입"):
        auth.request_signup("rev@pacs.test", PASSWORD, "중복")


def test_signup_removes_auth_account_when_saving_fails(signup, monkeypatch):
    db, created, deleted = signup

    def broken_set(self, data):
        raise RuntimeError("firestore down")

    from conftest import FakeDocument
    monkeypatch.setattr(FakeDocument, "set", broken_set)
    with pytest.raises(StorageError):
        auth.request_signup("x@pacs.test", PASSWORD, "이름")
    assert deleted == [created[0][0]]  # 반쪽 계정이 남지 않게 정리


def test_signup_not_available_in_dev_mode(signup, monkeypatch):
    from src.errors import ValidationError

    monkeypatch.setenv("APP_ENV", "development")
    with pytest.raises(ValidationError, match="개발 모드"):
        auth.request_signup("x@pacs.test", PASSWORD, "이름")


def test_signup_password_never_logged(signup, caplog):
    caplog.set_level(logging.DEBUG)
    auth.request_signup("x@pacs.test", PASSWORD, "이름")
    assert PASSWORD not in caplog.text


# --- 사용자 관리: admin 전용 (v2.6, #38) -------------------------------------------

@pytest.fixture
def admin_db(firebase, fake_db):
    """firebase 사용자 + 관리자 1명 + 승인 대기 2명."""
    fake_db.data["users"].update({
        "uid_admin": {"display_name": "최관리", "email": "admin@pacs.test", "role": "admin", "active": True},
        "uid_wait_b": {"display_name": "나대기", "email": "b@pacs.test", "role": None, "active": False},
        "uid_wait_a": {"display_name": "가대기", "email": "a@pacs.test", "role": None, "active": False},
    })
    return fake_db


def test_list_users_pending_first_then_by_name(admin_db):
    users = auth.list_users(actor_uid="uid_admin")
    assert [u["uid"] for u in users[:2]] == ["uid_wait_a", "uid_wait_b"]  # 승인 대기가 먼저, 이름순
    names = [u["display_name"] for u in users[2:]]
    assert names == sorted(names)
    assert set(users[0]) == {"uid", "email", "display_name", "role", "active", "created_at"}
    assert users[0]["role"] is None and users[0]["active"] is False


@pytest.mark.parametrize("actor", ["uid_reg", "uid_rev", "uid_off", "", "uid_wait_a"])
def test_list_users_only_admin(admin_db, actor):
    with pytest.raises(PermissionDeniedError):
        auth.list_users(actor_uid=actor)


def test_set_user_access_approves_pending_user(admin_db):
    auth.set_user_access("uid_wait_a", "reviewer", True, actor_uid="uid_admin")
    doc = admin_db.data["users"]["uid_wait_a"]
    assert doc["role"] == "reviewer" and doc["active"] is True
    assert auth.get_user_role("uid_wait_a") == "reviewer"  # 이제 로그인할 수 있다
    assert ("uid_wait_a", "가대기") in auth.list_reviewers()  # 배정 후보에도 나타난다


def test_set_user_access_deactivates_user(admin_db):
    auth.set_user_access("uid_rev", "reviewer", False, actor_uid="uid_admin")
    with pytest.raises(PermissionDeniedError, match="사용할 수 없는 계정"):
        auth.get_user_role("uid_rev")


@pytest.mark.parametrize("uid, role, active", [
    ("uid_wait_a", None, True),          # 역할 없이 승인
    ("uid_wait_a", "doctor", True),      # 모르는 역할
    ("uid_wait_a", "reviewer", "yes"),   # active가 bool이 아님
    ("uid_admin", "admin", False),       # 자기 자신 비활성화
    ("uid_admin", "reviewer", True),     # 자기 자신 admin 빼기
], ids=["no_role", "unknown_role", "active_not_bool", "self_deactivate", "self_demote"])
def test_set_user_access_rejects_bad_change(admin_db, uid, role, active):
    from src.errors import ValidationError

    before = dict(admin_db.data["users"][uid])
    with pytest.raises(ValidationError):
        auth.set_user_access(uid, role, active, actor_uid="uid_admin")
    assert admin_db.data["users"][uid] == before


def test_set_user_access_only_admin_and_existing_user(admin_db):
    from src.errors import NotFoundError

    with pytest.raises(PermissionDeniedError):
        auth.set_user_access("uid_wait_a", "admin", True, actor_uid="uid_reg")  # 접수 담당이 스스로 관리자 승격 시도
    assert admin_db.data["users"]["uid_wait_a"]["role"] is None
    with pytest.raises(NotFoundError):
        auth.set_user_access("uid_nobody", "reviewer", True, actor_uid="uid_admin")


def test_user_management_storage_errors(admin_db, monkeypatch):
    from conftest import FakeDocument

    def broken_update(self, data):
        raise RuntimeError("firestore down")

    monkeypatch.setattr(FakeDocument, "update", broken_update)
    with pytest.raises(StorageError):
        auth.set_user_access("uid_wait_a", "reviewer", True, actor_uid="uid_admin")


def test_user_management_not_available_in_dev_mode(admin_db, monkeypatch):
    from src.errors import ValidationError

    monkeypatch.setenv("APP_ENV", "development")
    with pytest.raises(ValidationError, match="개발 모드"):
        auth.list_users(actor_uid="dev-admin")
    with pytest.raises(ValidationError, match="개발 모드"):
        auth.set_user_access("uid_wait_a", "reviewer", True, actor_uid="dev-admin")


# --- 로그인 거절 원인 기록 (운영자 진단용) -------------------------------------------

@pytest.mark.parametrize("message, code", [
    ("INVALID_LOGIN_CREDENTIALS", "INVALID_LOGIN_CREDENTIALS"),
    ("TOO_MANY_ATTEMPTS_TRY_LATER : Access disabled due to many failed attempts", "TOO_MANY_ATTEMPTS_TRY_LATER"),
    ("weird message with user@pacs.test", "UNKNOWN"),   # 코드 모양이 아니면 원문을 남기지 않는다
])
def test_login_rejection_logs_only_firebase_code(firebase, monkeypatch, caplog, message, code):
    monkeypatch.setattr(auth.requests, "post",
                        lambda *a, **k: FakeResponse(400, {"error": {"message": message}}))
    caplog.set_level(logging.WARNING)
    with pytest.raises(PermissionDeniedError, match="올바르지 않습니다"):  # 화면 문구는 그대로
        auth.login("rev@pacs.test", PASSWORD)
    assert code in caplog.text
    assert PASSWORD not in caplog.text and "rev@pacs.test" not in caplog.text and "user@pacs.test" not in caplog.text
