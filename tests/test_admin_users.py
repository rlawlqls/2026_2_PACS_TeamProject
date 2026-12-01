"""사용자 관리 화면 테스트 (A 소유, #38, TEAM_CONTRACT §7 v2.6).

실제 Firebase에 접속하지 않도록 auth.list_users·set_user_access를 메모리 가짜로 바꾼다.
배포 모드(APP_ENV=production)에서 실행한다 (개발 모드에는 실제 사용자 계정이 없다).
"""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src.errors import PermissionDeniedError, ValidationError
from src.services import auth
from src.ui import case_list

APP_PATH = str(Path(__file__).resolve().parents[1] / "app.py")
ADMIN = {"uid": "uid_admin", "role": "admin", "display_name": "최관리", "id_token": "tok"}
REGISTRAR = {"uid": "uid_reg", "role": "registrar", "display_name": "박접수", "id_token": "tok"}


@pytest.fixture
def users(monkeypatch):
    """메모리 사용자 표 + 호출 기록. set_user_access는 계약의 핵심 검사만 흉내 낸다."""
    monkeypatch.setenv("APP_ENV", "production")
    table = {
        "uid_admin": {"email": "admin@pacs.test", "display_name": "최관리", "role": "admin", "active": True},
        "uid_rev": {"email": "rev@pacs.test", "display_name": "김검토", "role": "reviewer", "active": True},
        "uid_wait": {"email": "new@pacs.test", "display_name": "이신입", "role": None, "active": False},
    }
    calls = []

    def fake_list(*, actor_uid):
        if table.get(actor_uid, {}).get("role") != "admin":
            raise PermissionDeniedError("사용자 관리는 관리자만 할 수 있습니다.")
        rows = [{"uid": uid, "created_at": None, **doc} for uid, doc in table.items()]
        return sorted(rows, key=lambda u: (not (u["role"] is None and not u["active"]), u["display_name"]))

    def fake_set(uid, role, active, *, actor_uid):
        calls.append((uid, role, active, actor_uid))
        if active and role is None:
            raise ValidationError("승인하려면 역할을 먼저 골라 주세요.")
        table[uid].update(role=role, active=active)

    monkeypatch.setattr(auth, "list_users", fake_list)
    monkeypatch.setattr(auth, "set_user_access", fake_set)
    monkeypatch.setattr(case_list, "search_cases", lambda **kwargs: [])
    return table, calls


def _app(user, screen="users"):
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["auth_user"] = dict(user)
    at.session_state["nav_screen"] = screen
    return at.run()


def _texts(at):
    return " ".join(e.value for kind in (at.markdown, at.success, at.error) for e in kind)


# --- 정상 ---------------------------------------------------------------------

def test_admin_opens_user_management_from_list(users):
    at = _app(ADMIN, screen="list")
    at.button(key="case_list_users").click().run()
    assert not at.exception
    assert at.session_state["nav_screen"] == "users"
    assert any(e.value == "사용자 관리" for e in at.subheader)
    assert "승인 대기 1명" in _texts(at) and "이신입" in _texts(at)

    at.button(key="admin_users_back").click().run()
    assert at.session_state["nav_screen"] == "list"


def test_approve_pending_user_with_role(users):
    table, calls = users
    at = _app(ADMIN)
    at.selectbox(key="admin_users_role_uid_wait").set_value("검토 담당").run()
    at.button(key="admin_users_approve_uid_wait").click().run()
    assert not at.exception
    assert calls == [("uid_wait", "reviewer", True, "uid_admin")]
    assert table["uid_wait"] == {**table["uid_wait"], "role": "reviewer", "active": True}
    assert "승인했어요" in _texts(at)
    assert "승인 대기 0명" in _texts(at)  # 승인하면 대기 목록에서 빠진다


def test_deactivate_and_change_role(users):
    table, calls = users
    at = _app(ADMIN)
    at.button(key="admin_users_off_uid_rev").click().run()
    assert calls[-1] == ("uid_rev", "reviewer", False, "uid_admin") and table["uid_rev"]["active"] is False
    assert at.button(key="admin_users_on_uid_rev")  # 비활성화하면 [다시 사용]으로 바뀐다

    at.selectbox(key="admin_users_role_uid_rev").set_value("접수 담당").run()
    at.button(key="admin_users_save_uid_rev").click().run()
    assert calls[-1] == ("uid_rev", "registrar", False, "uid_admin")  # 사용 여부는 그대로, 역할만


# --- 오류 ---------------------------------------------------------------------

def test_approve_without_role_shows_message(users):
    table, calls = users
    at = _app(ADMIN)
    at.button(key="admin_users_approve_uid_wait").click().run()  # 역할을 고르지 않음
    assert not at.exception
    assert calls == [("uid_wait", None, True, "uid_admin")]
    assert "역할을 먼저 골라" in _texts(at)
    assert table["uid_wait"]["active"] is False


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
