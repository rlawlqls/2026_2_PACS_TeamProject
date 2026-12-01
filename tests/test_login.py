"""로그인 화면·로그아웃 테스트 (A 소유, #41).

실제 Firebase에 접속하지 않도록 auth.login을 가짜 함수로 바꾼다.
배포 모드(APP_ENV=production)에서 실행해 개발 모드 우회가 끼어들지 않게 한다.
"""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src.errors import PermissionDeniedError
from src.services import auth

APP_PATH = str(Path(__file__).resolve().parents[1] / "app.py")
REVIEWER = {"uid": "uid_rev", "role": "reviewer", "display_name": "테스트 검토자", "id_token": "tok"}


@pytest.fixture
def prod(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    calls = []

    def fake_login(email, password):
        calls.append(email)
        if email == "reviewer@pacs.test" and password == "right-pw":
            return dict(REVIEWER)
        raise PermissionDeniedError(auth.LOGIN_FAILED)

    monkeypatch.setattr(auth, "login", fake_login)
    return calls


def _submit(at, email, password):
    at.text_input[0].input(email)
    at.text_input[1].input(password)
    next(b for b in at.button if b.label == "로그인").click()
    return at.run()


# --- 정상 ---------------------------------------------------------------------

def test_login_success_opens_app_with_role(prod):
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    assert not at.exception and len(at.tabs) == 0  # 로그인 전에는 탭이 없다

    _submit(at, "reviewer@pacs.test", "right-pw")
    assert not at.exception
    assert at.session_state["auth_user"] == REVIEWER
    assert any(e.value == "케이스 목록" for e in at.subheader)  # 로그인하면 케이스 목록 화면
    assert any("테스트 검토자" in m.value for m in at.markdown)  # 헤더에 이름


def test_logout_clears_session_and_returns_to_login(prod):
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["auth_user"] = dict(REVIEWER)
    at.session_state["selected_case_id"] = "case_old"
    at.run()
    assert any(e.value == "케이스 목록" for e in at.subheader)

    next(b for b in at.button if b.label == "로그아웃").click()
    at.run()
    assert not at.exception
    assert "auth_user" not in at.session_state
    assert "selected_case_id" not in at.session_state  # 이전 사용자의 선택이 남지 않는다
    assert not any(e.value == "케이스 목록" for e in at.subheader) and any(b.label == "로그인" for b in at.button)


def test_dev_mode_skips_login_and_hides_logout(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    assert not at.exception and any(e.value == "케이스 목록" for e in at.subheader)
    assert not any(b.label == "로그아웃" for b in at.button)


# --- 오류 ---------------------------------------------------------------------

def test_wrong_password_shows_generic_message_and_keeps_no_password(prod):
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    _submit(at, "reviewer@pacs.test", "wrong-pw")
    assert not at.exception
    assert "auth_user" not in at.session_state
    assert [e.value for e in at.error] == [auth.LOGIN_FAILED]
    assert len(at.tabs) == 0
    # 코드가 읽을 수 있는 세션 값 어디에도 비밀번호가 남지 않는다
    assert all("wrong-pw" not in str(v) for v in at.session_state.filtered_state.values())


def test_unexpected_error_does_not_leak_details(prod, monkeypatch):
    def broken(email, password):
        raise RuntimeError("secret-detail-from-server")

    monkeypatch.setattr(auth, "login", broken)
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    _submit(at, "reviewer@pacs.test", "right-pw")
    assert "auth_user" not in at.session_state
    assert at.error and all("secret-detail" not in e.value for e in at.error)



# --- 비밀번호 변경 (v2.8, #38·#78) ------------------------------------------------

NEW_PW = "my-new-password"


@pytest.fixture
def pw_calls(prod, monkeypatch):
    from src.ui import case_list

    calls = []

    def fake_change(uid, current, new):
        if current != "temp-password":
            raise PermissionDeniedError("현재 비밀번호가 올바르지 않습니다.")
        calls.append((uid, new))

    monkeypatch.setattr(auth, "change_password", fake_change)
    monkeypatch.setattr(case_list, "search_cases", lambda **kwargs: [])  # 목록 화면이 Firebase에 가지 않게
    return calls


def _logged_in(user):
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["auth_user"] = dict(user)
    return at.run()


def _change(at, current, new, confirm):
    for field, value in zip(at.text_input, (current, new, confirm)):
        field.input(value)
    next(b for b in at.button if b.label == "비밀번호 바꾸기").click()
    return at.run()


def test_first_login_with_temp_password_shows_only_password_screen(pw_calls):
    at = _logged_in({**REVIEWER, "must_change_password": True})
    assert not at.exception
    assert any(e.value == "비밀번호 변경" for e in at.subheader)
    assert not any(e.value == "케이스 목록" for e in at.subheader)  # 다른 화면은 안 보인다
    assert not any(b.key in ("auth_password_back", "auth_password_open") for b in at.button)
    assert any(b.label == "로그아웃" for b in at.button)  # 로그아웃은 할 수 있다

    at = _change(at, "temp-password", NEW_PW, NEW_PW)
    assert not at.exception
    assert pw_calls == [("uid_rev", NEW_PW)]
    assert at.session_state["auth_user"]["must_change_password"] is False
    assert any(e.value == "케이스 목록" for e in at.subheader)  # 바꾸면 목록으로
    assert any("비밀번호를 바꿨어요" in s.value for s in at.success)
    assert all(NEW_PW not in str(v) and "temp-password" not in str(v)
               for v in at.session_state.filtered_state.values())


def test_password_change_from_header_and_back(pw_calls):
    at = _logged_in(REVIEWER)
    at.button(key="auth_password_open").click().run()
    assert any(e.value == "비밀번호 변경" for e in at.subheader)
    at.button(key="auth_password_back").click().run()
    assert any(e.value == "케이스 목록" for e in at.subheader) and pw_calls == []


def test_password_change_mismatch_and_wrong_current(pw_calls):
    at = _logged_in({**REVIEWER, "must_change_password": True})
    at = _change(at, "temp-password", NEW_PW, "different-pw")
    assert pw_calls == [] and any("서로 다릅니다" in e.value for e in at.error)

    at = _change(at, "wrong-temp", NEW_PW, NEW_PW)
    assert not at.exception and pw_calls == []
    assert any("현재 비밀번호가 올바르지 않습니다" in e.value for e in at.error)
    assert at.session_state["auth_user"]["must_change_password"] is True  # 아직 다른 화면으로 못 간다
    assert not any(e.value == "케이스 목록" for e in at.subheader)
