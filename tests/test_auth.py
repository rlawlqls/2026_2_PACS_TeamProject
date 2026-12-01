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
    assert set(user) == {"uid", "role", "display_name", "id_token", "must_change_password"}  # v2.8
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


# --- 계정 관리: 관리자가 만들고 본인은 비밀번호만 (v2.8, #38·#78) ---------------------

NEW_PW = "new-password-1234"


@pytest.fixture
def accounts(firebase, fake_db, monkeypatch):
    """관리자 1명 추가 + 가짜 Auth(계정 생성·삭제·비밀번호 변경). 만든·지운·바꾼 기록을 돌려준다."""
    from src.errors import ValidationError

    fake_db.data["users"]["uid_admin"] = {"display_name": "최관리", "email": "admin@pacs.test",
                                          "role": "admin", "active": True}
    fake_db.data["users"]["uid_rev"]["email"] = "rev@pacs.test"
    log = {"created": [], "deleted": [], "passwords": {}}
    existing = {"rev@pacs.test", "admin@pacs.test"}

    def fake_create(email, password, display_name):
        if email in existing:
            raise ValidationError("이미 등록된 이메일입니다. 사용자 목록을 확인해 주세요.")
        existing.add(email)
        uid = f"uid_new{len(log['created'])}"
        log["created"].append((uid, email, display_name))
        return uid

    monkeypatch.setattr(auth, "_create_auth_user", fake_create)
    monkeypatch.setattr(auth, "_delete_auth_user", log["deleted"].append)
    monkeypatch.setattr(auth, "_update_auth_password", lambda uid, pw: log["passwords"].__setitem__(uid, pw))
    return fake_db, log


def test_create_user_by_admin_sets_role_and_temp_password_flag(accounts):
    db, log = accounts
    uid = auth.create_user("  New.Staff@Hospital.test ", " 이신입 ", "reviewer", PASSWORD, actor_uid="uid_admin")
    doc = db.data["users"][uid]
    assert doc["email"] == "new.staff@hospital.test" and doc["display_name"] == "이신입"
    assert doc["role"] == "reviewer" and doc["active"] is True and doc["must_change_password"] is True
    assert PASSWORD not in str(doc)  # 비밀번호는 Firestore에 남기지 않는다
    assert auth.get_user_role(uid) == "reviewer"  # 바로 로그인할 수 있는 계정


def test_login_reports_must_change_password(accounts):
    db, _ = accounts
    db.data["users"]["uid_rev"]["must_change_password"] = True
    assert auth.login("rev@pacs.test", PASSWORD)["must_change_password"] is True
    db.data["users"]["uid_rev"]["must_change_password"] = False
    assert auth.login("rev@pacs.test", PASSWORD)["must_change_password"] is False


@pytest.mark.parametrize("email, name, role, password", [
    ("not-an-email", "이름", "reviewer", PASSWORD),
    ("x@pacs.test", "   ", "reviewer", PASSWORD),
    ("x@pacs.test", "가" * 41, "reviewer", PASSWORD),
    ("x@pacs.test", "이름", "doctor", PASSWORD),
    ("x@pacs.test", "이름", None, PASSWORD),
    ("x@pacs.test", "이름", "reviewer", "short"),
    ("rev@pacs.test", "중복", "reviewer", PASSWORD),
], ids=["email", "blank_name", "long_name", "unknown_role", "no_role", "short_password", "existing_email"])
def test_create_user_rejects_bad_input(accounts, email, name, role, password):
    from src.errors import ValidationError

    db, log = accounts
    before = set(db.data["users"])
    with pytest.raises(ValidationError):
        auth.create_user(email, name, role, password, actor_uid="uid_admin")
    assert set(db.data["users"]) == before and log["created"] == []


@pytest.mark.parametrize("actor", ["uid_reg", "uid_rev", "uid_off", ""])
def test_account_management_only_admin(accounts, actor):
    db, log = accounts
    with pytest.raises(PermissionDeniedError):
        auth.create_user("x@pacs.test", "이름", "admin", PASSWORD, actor_uid=actor)  # 스스로 관리자 만들기 시도
    with pytest.raises(PermissionDeniedError):
        auth.delete_user("uid_rev", actor_uid=actor)
    with pytest.raises(PermissionDeniedError):
        auth.list_users(actor_uid=actor)
    with pytest.raises(PermissionDeniedError):
        auth.set_user_access("uid_reg", "admin", True, actor_uid=actor)
    assert log["created"] == [] and log["deleted"] == [] and "uid_rev" in db.data["users"]


def test_create_user_removes_auth_account_when_saving_fails(accounts, monkeypatch):
    from conftest import FakeDocument

    db, log = accounts

    def broken_set(self, data):
        raise RuntimeError("firestore down")

    monkeypatch.setattr(FakeDocument, "set", broken_set)
    with pytest.raises(StorageError):
        auth.create_user("x@pacs.test", "이름", "reviewer", PASSWORD, actor_uid="uid_admin")
    assert log["deleted"] == [log["created"][0][0]]  # 반쪽 계정이 남지 않게 정리


def test_delete_user_removes_account_without_records(accounts):
    db, log = accounts
    uid = auth.create_user("wrong@pacs.test", "잘못 만든 계정", "reviewer", PASSWORD, actor_uid="uid_admin")
    auth.delete_user(uid, actor_uid="uid_admin")
    assert log["deleted"] == [uid] and uid not in db.data["users"]
    with pytest.raises(PermissionDeniedError):
        auth.get_user_role(uid)


@pytest.mark.parametrize("collection, field", auth.RECORD_FIELDS)
def test_delete_user_refuses_account_with_records(accounts, collection, field):
    from src.errors import ValidationError

    db, log = accounts
    db.data.setdefault(collection, {})["doc_1"] = {field: "uid_rev"}
    with pytest.raises(ValidationError, match="비활성화"):
        auth.delete_user("uid_rev", actor_uid="uid_admin")
    assert log["deleted"] == [] and "uid_rev" in db.data["users"]  # 기록과 연결이 끊기지 않는다


def test_delete_user_rejects_self_and_unknown(accounts):
    from src.errors import NotFoundError, ValidationError

    db, log = accounts
    with pytest.raises(ValidationError, match="자기 자신"):
        auth.delete_user("uid_admin", actor_uid="uid_admin")
    with pytest.raises(NotFoundError):
        auth.delete_user("uid_nobody", actor_uid="uid_admin")
    assert log["deleted"] == [] and "uid_admin" in db.data["users"]


def test_reset_password_keeps_uid_and_case_links(accounts):
    """PR #79 리뷰: 비밀번호를 잊어도 같은 UID로 초기화해 등록·배정 케이스를 계속 조회한다."""
    from src.services import cases

    db, log = accounts
    db.data["cases"] = {
        "case_reg": {"registered_by": "uid_reg", "assigned_reviewer_uid": "uid_rev", "status": "assigned",
                     "case_label": "C-1", "image_id": "img_1"},
    }
    before_uids = set(db.data["users"])
    auth.reset_password("uid_rev", "temp-reset-pw", actor_uid="uid_admin")
    auth.reset_password("uid_reg", "temp-reset-pw", actor_uid="uid_admin")
    assert set(db.data["users"]) == before_uids  # 계정을 새로 만들지 않는다 (UID 그대로)
    assert log["passwords"] == {"uid_rev": "temp-reset-pw", "uid_reg": "temp-reset-pw"} and log["created"] == []
    assert db.data["users"]["uid_rev"]["must_change_password"] is True  # 다음 로그인 때 본인이 바꾼다
    assert [c["case_id"] for c in cases.search_cases(actor_uid="uid_rev")] == ["case_reg"]  # 배정 케이스 그대로
    assert [c["case_id"] for c in cases.search_cases(actor_uid="uid_reg")] == ["case_reg"]  # 등록 케이스 그대로


def test_reset_password_rejects_bad_input(accounts):
    from src.errors import NotFoundError, ValidationError

    db, log = accounts
    with pytest.raises(ValidationError):
        auth.reset_password("uid_rev", "short", actor_uid="uid_admin")
    with pytest.raises(NotFoundError):
        auth.reset_password("uid_nobody", "temp-reset-pw", actor_uid="uid_admin")
    with pytest.raises(PermissionDeniedError):
        auth.reset_password("uid_admin", "temp-reset-pw", actor_uid="uid_reg")  # 관리자 비밀번호 탈취 시도
    assert log["passwords"] == {}


def test_change_password_checks_current_and_clears_flag(accounts):
    db, log = accounts
    db.data["users"]["uid_rev"]["must_change_password"] = True
    auth.change_password("uid_rev", PASSWORD, NEW_PW)
    assert log["passwords"] == {"uid_rev": NEW_PW}
    assert db.data["users"]["uid_rev"]["must_change_password"] is False


@pytest.mark.parametrize("current, new, error", [
    ("wrong-current", NEW_PW, PermissionDeniedError),   # 현재 비밀번호 틀림
    ("", NEW_PW, PermissionDeniedError),
    (PASSWORD, "short", "ValidationError"),             # 새 비밀번호 8자 미만
    (PASSWORD, PASSWORD, "ValidationError"),            # 지금과 같음
], ids=["wrong_current", "blank_current", "short_new", "same_as_current"])
def test_change_password_rejects_bad_input(accounts, current, new, error):
    from src.errors import ValidationError

    db, log = accounts
    db.data["users"]["uid_rev"]["must_change_password"] = True
    with pytest.raises(ValidationError if error == "ValidationError" else error):
        auth.change_password("uid_rev", current, new)
    assert log["passwords"] == {} and db.data["users"]["uid_rev"]["must_change_password"] is True


def test_change_password_rejects_inactive_account(accounts):
    _, log = accounts
    with pytest.raises(PermissionDeniedError):
        auth.change_password("uid_off", PASSWORD, NEW_PW)
    assert log["passwords"] == {}


def test_list_users_sorted_by_name_with_fields(accounts):
    users = auth.list_users(actor_uid="uid_admin")
    names = [u["display_name"] for u in users]
    assert names == sorted(names)
    assert set(users[0]) == {"uid", "email", "display_name", "role", "active", "must_change_password", "created_at"}


def test_set_user_access_deactivates_and_changes_role(accounts):
    db, _ = accounts
    auth.set_user_access("uid_rev", "reviewer", False, actor_uid="uid_admin")
    with pytest.raises(PermissionDeniedError, match="사용할 수 없는 계정"):
        auth.get_user_role("uid_rev")
    auth.set_user_access("uid_rev", "registrar", True, actor_uid="uid_admin")
    assert auth.get_user_role("uid_rev") == "registrar"


@pytest.mark.parametrize("uid, role, active", [
    ("uid_rev", None, True),           # 역할 없음 (v2.8에서는 불가)
    ("uid_rev", "doctor", True),       # 모르는 역할
    ("uid_rev", "reviewer", "yes"),    # active가 bool이 아님
    ("uid_admin", "admin", False),     # 자기 자신 비활성화
    ("uid_admin", "reviewer", True),   # 자기 자신 admin 빼기
], ids=["no_role", "unknown_role", "active_not_bool", "self_deactivate", "self_demote"])
def test_set_user_access_rejects_bad_change(accounts, uid, role, active):
    from src.errors import ValidationError

    db, _ = accounts
    before = dict(db.data["users"][uid])
    with pytest.raises(ValidationError):
        auth.set_user_access(uid, role, active, actor_uid="uid_admin")
    assert db.data["users"][uid] == before


def test_set_user_access_unknown_user_and_storage_error(accounts, monkeypatch):
    from conftest import FakeDocument
    from src.errors import NotFoundError

    with pytest.raises(NotFoundError):
        auth.set_user_access("uid_nobody", "reviewer", True, actor_uid="uid_admin")

    def broken_update(self, data):
        raise RuntimeError("firestore down")

    monkeypatch.setattr(FakeDocument, "update", broken_update)
    with pytest.raises(StorageError):
        auth.set_user_access("uid_rev", "reviewer", True, actor_uid="uid_admin")


def test_account_management_not_available_in_dev_mode(accounts, monkeypatch):
    from src.errors import ValidationError

    monkeypatch.setenv("APP_ENV", "development")
    for call in (lambda: auth.list_users(actor_uid="dev-admin"),
                 lambda: auth.create_user("x@pacs.test", "이름", "reviewer", PASSWORD, actor_uid="dev-admin"),
                 lambda: auth.delete_user("uid_rev", actor_uid="dev-admin"),
                 lambda: auth.reset_password("uid_rev", NEW_PW, actor_uid="dev-admin"),
                 lambda: auth.change_password("dev-admin", PASSWORD, NEW_PW)):
        with pytest.raises(ValidationError, match="개발 모드"):
            call()


def test_account_passwords_never_logged(accounts, caplog):
    caplog.set_level(logging.DEBUG)
    auth.create_user("x@pacs.test", "이름", "reviewer", PASSWORD, actor_uid="uid_admin")
    auth.change_password("uid_rev", PASSWORD, NEW_PW)
    auth.reset_password("uid_reg", "temp-reset-pw", actor_uid="uid_admin")
    with pytest.raises(PermissionDeniedError):
        auth.change_password("uid_rev", "wrong-current", NEW_PW)
    assert PASSWORD not in caplog.text and NEW_PW not in caplog.text and "wrong-current" not in caplog.text
    assert "temp-reset-pw" not in caplog.text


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
