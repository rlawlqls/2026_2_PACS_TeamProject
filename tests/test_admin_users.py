"""사용자 관리 화면 테스트 (A 소유, #38, TEAM_CONTRACT §7 v2.8).

실제 Firebase에 접속하지 않도록 auth의 계정 관리 함수를 메모리 가짜로 바꾼다.
배포 모드(APP_ENV=production)에서 실행한다 (개발 모드에는 실제 사용자 계정이 없다).
"""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src.errors import PermissionDeniedError, ValidationError
from src.services import auth
from src.ui import case_list

APP_PATH = str(Path(__file__).resolve().parents[1] / "app.py")
ADMIN = {"uid": "uid_admin", "role": "admin", "display_name": "최관리", "id_token": "tok",
         "must_change_password": False}
REGISTRAR = {"uid": "uid_reg", "role": "registrar", "display_name": "박접수", "id_token": "tok",
             "must_change_password": False}
TEMP_PW = "temp-password-1"


@pytest.fixture
def users(monkeypatch):
    """메모리 사용자 표 + 호출 기록. 가짜 함수는 계약의 핵심 검사만 흉내 낸다."""
    monkeypatch.setenv("APP_ENV", "production")
    table = {
        "uid_admin": {"email": "admin@pacs.test", "display_name": "최관리", "role": "admin", "active": True,
                      "must_change_password": False},
        "uid_rev": {"email": "rev@pacs.test", "display_name": "김검토", "role": "reviewer", "active": True,
                    "must_change_password": False},
    }
    calls = []

    def is_admin(actor_uid):
        if table.get(actor_uid, {}).get("role") != "admin":
            raise PermissionDeniedError("계정 관리는 관리자만 할 수 있습니다.")

    def fake_list(*, actor_uid):
        is_admin(actor_uid)
        rows = [{"uid": uid, "created_at": None, **doc} for uid, doc in table.items()]
        return sorted(rows, key=lambda u: u["display_name"])

    def fake_create(email, display_name, role, temp_password, *, actor_uid):
        is_admin(actor_uid)
        calls.append(("create", email, display_name, role))
        if role is None:
            raise ValidationError("역할을 골라 주세요 (접수 담당·검토 담당·관리자).")
        if len(temp_password) < 8:
            raise ValidationError("비밀번호는 8자 이상이어야 합니다.")
        table["uid_new"] = {"email": email, "display_name": display_name, "role": role, "active": True,
                            "must_change_password": True}
        return "uid_new"

    def fake_set(uid, role, active, *, actor_uid):
        calls.append(("set", uid, role, active))
        table[uid].update(role=role, active=active)

    def fake_delete(uid, *, actor_uid):
        calls.append(("delete", uid))
        if table[uid].get("has_records"):
            raise ValidationError("업무 기록(케이스 등록·배정, 이력, 메모·리포트, 처리·점검)이 있는 계정은 삭제할 수 없습니다. "
                                  "퇴사자는 [비활성화]를 쓰세요.")
        table.pop(uid)

    def fake_reset(uid, temp_password, *, actor_uid):
        is_admin(actor_uid)
        if len(temp_password) < 8:
            raise ValidationError("비밀번호는 8자 이상이어야 합니다.")
        calls.append(("reset", uid))
        table[uid]["must_change_password"] = True

    monkeypatch.setattr(auth, "list_users", fake_list)
    monkeypatch.setattr(auth, "create_user", fake_create)
    monkeypatch.setattr(auth, "set_user_access", fake_set)
    monkeypatch.setattr(auth, "delete_user", fake_delete)
    monkeypatch.setattr(auth, "reset_password", fake_reset)
    monkeypatch.setattr(case_list, "search_cases", lambda **kwargs: [])
    return table, calls


def _app(user, screen="users"):
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["auth_user"] = dict(user)
    at.session_state["nav_screen"] = screen
    return at.run()


def _texts(at):
    return " ".join(e.value for kind in (at.markdown, at.success, at.error, at.warning, at.info) for e in kind)


def _create(at, email, name, role, password):
    fields = {t.label: t for t in at.text_input}
    fields["이메일"].input(email)
    fields["이름"].input(name)
    fields["임시 비밀번호 (8자 이상)"].input(password)
    next(s for s in at.selectbox if s.label == "역할" and s.key is None).set_value(role)
    next(b for b in at.button if b.label == "계정 만들기").click()
    return at.run()


# --- 정상 ---------------------------------------------------------------------

def test_admin_opens_user_management_from_list(users):
    at = _app(ADMIN, screen="list")
    at.button(key="case_list_users").click().run()
    assert not at.exception
    assert at.session_state["nav_screen"] == "users"
    assert any(e.value == "사용자 관리" for e in at.subheader)
    assert "사용자 2명" in _texts(at) and "김검토" in _texts(at)
    assert not any(b.key == "admin_users_delete_uid_admin" for b in at.button)  # 자기 자신은 삭제 버튼 없음

    at.button(key="admin_users_back").click().run()
    assert at.session_state["nav_screen"] == "list"


def test_create_account_with_role_and_temp_password(users):
    table, calls = users
    at = _create(_app(ADMIN), "new@pacs.test", "이신입", "검토 담당", TEMP_PW)
    assert not at.exception
    assert calls == [("create", "new@pacs.test", "이신입", "reviewer")]
    assert "계정을 만들었어요" in _texts(at)
    assert "이신입" in _texts(at) and "임시 비밀번호 (첫 로그인 전)" in _texts(at)  # 목록에 바로 보인다
    assert all(TEMP_PW not in str(v) for v in at.session_state.filtered_state.values())


def test_deactivate_and_change_role(users):
    table, calls = users
    at = _app(ADMIN)
    at.button(key="admin_users_off_uid_rev").click().run()
    assert calls[-1] == ("set", "uid_rev", "reviewer", False) and table["uid_rev"]["active"] is False
    assert at.button(key="admin_users_on_uid_rev")  # 비활성화하면 [다시 사용]으로 바뀐다

    at.selectbox(key="admin_users_role_uid_rev").set_value("접수 담당").run()
    at.button(key="admin_users_save_uid_rev").click().run()
    assert calls[-1] == ("set", "uid_rev", "registrar", False)  # 사용 여부는 그대로, 역할만


def test_delete_asks_once_more_then_deletes(users):
    table, calls = users
    at = _app(ADMIN)
    at.button(key="admin_users_delete_uid_rev").click().run()
    assert "삭제할까요" in _texts(at) and calls == []  # 바로 지우지 않는다

    at.button(key="admin_users_delete_no").click().run()
    assert "삭제할까요" not in _texts(at) and "uid_rev" in table

    at.button(key="admin_users_delete_uid_rev").click().run()
    at.button(key="admin_users_delete_yes_uid_rev").click().run()
    assert not at.exception
    assert calls == [("delete", "uid_rev")] and "uid_rev" not in table
    assert "계정을 삭제했어요" in _texts(at) and "사용자 1명" in _texts(at)


# --- 오류 ---------------------------------------------------------------------

def test_create_account_errors_are_shown(users):
    table, calls = users
    at = _create(_app(ADMIN), "new@pacs.test", "이신입", "역할 선택", TEMP_PW)  # 역할을 고르지 않음
    assert not at.exception and "역할을 골라" in _texts(at) and "uid_new" not in table

    at = _create(at, "new@pacs.test", "이신입", "검토 담당", "short")
    assert "8자 이상" in _texts(at) and "uid_new" not in table


def test_non_admin_cannot_open_user_management(users):
    at = _app(REGISTRAR, screen="list")
    assert not any(b.key == "case_list_users" for b in at.button)  # 버튼이 없다

    at = _app(REGISTRAR, screen="users")  # 세션 값을 억지로 바꿔도
    assert not at.exception
    assert not any(e.value == "사용자 관리" for e in at.subheader)  # 목록 화면이 나온다
    assert any(e.value == "케이스 목록" for e in at.subheader)


def test_list_users_error_is_shown_without_crash(users, monkeypatch):
    def broken(*, actor_uid):
        raise RuntimeError("secret-detail")

    monkeypatch.setattr(auth, "list_users", broken)
    at = _app(ADMIN)
    assert not at.exception
    assert at.error and all("secret-detail" not in e.value for e in at.error)


def test_reset_password_keeps_account_and_marks_temp(users):
    table, calls = users
    at = _app(ADMIN)
    assert not any(b.key == "admin_users_reset_uid_admin" for b in at.button)  # 내 비밀번호는 헤더에서 바꾼다
    at.button(key="admin_users_reset_uid_rev").click().run()
    assert "임시 비밀번호를 입력하세요" in _texts(at)

    field = [t for t in at.text_input if t.label == "임시 비밀번호 (8자 이상)"][-1]  # 앞은 계정 만들기 폼
    field.input("short")
    next(b for b in at.button if b.label == "비밀번호 초기화" and b.key != "admin_users_reset_uid_rev").click()
    at.run()
    assert "8자 이상" in _texts(at) and calls == []

    field = [t for t in at.text_input if t.label == "임시 비밀번호 (8자 이상)"][-1]  # 앞은 계정 만들기 폼
    field.input("reset-pw-123")
    next(b for b in at.button if b.label == "비밀번호 초기화" and b.key != "admin_users_reset_uid_rev").click()
    at.run()
    assert not at.exception
    assert calls == [("reset", "uid_rev")] and "uid_rev" in table  # 계정을 지우지 않는다 (UID 그대로)
    assert "비밀번호를 초기화했어요" in _texts(at) and "임시 비밀번호 (첫 로그인 전)" in _texts(at)
    assert all("reset-pw-123" not in str(v) for v in at.session_state.filtered_state.values())


def test_delete_account_with_records_is_refused(users):
    table, calls = users
    table["uid_rev"]["has_records"] = True
    at = _app(ADMIN)
    at.button(key="admin_users_delete_uid_rev").click().run()
    at.button(key="admin_users_delete_yes_uid_rev").click().run()
    assert not at.exception
    assert "uid_rev" in table and "삭제할 수 없습니다" in _texts(at)


def test_dev_mode_hides_account_buttons(monkeypatch):
    """PR #85 리뷰: 개발 모드에는 실제 계정이 없으므로 [사용자 관리]·[비밀번호 변경]을 보이지 않는다."""
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    assert not at.exception
    keys = {b.key for b in at.button}
    assert "case_list_users" not in keys and "auth_password_open" not in keys
    assert any(e.value == "케이스 목록" for e in at.subheader)
