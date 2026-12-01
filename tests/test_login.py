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


# --- 가입 신청 (v2.6, #38) -------------------------------------------------------

@pytest.fixture
def signup_calls(prod, monkeypatch):
    calls = []

    def fake_signup(email, password, display_name):
        from src.errors import ValidationError

        if email == "taken@pacs.test":
            raise ValidationError("이미 가입된 이메일입니다. 로그인하거나 관리자에게 문의하세요.")
        calls.append((email, display_name))
        return "uid_new"

    monkeypatch.setattr(auth, "request_signup", fake_signup)
    return calls


def _open_signup(at):
    at.button(key="auth_signup_toggle").click()
    return at.run()


def _fill_signup(at, email, name, password, confirm):
    signup_inputs = at.text_input[2:]  # 앞의 두 칸은 로그인 폼
    for field, value in zip(signup_inputs, (email, name, password, confirm)):
        field.input(value)
    next(b for b in at.button if b.label == "가입 신청").click()
    return at.run()


def test_signup_form_hidden_until_opened(signup_calls):
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    assert len(at.text_input) == 2  # 처음에는 로그인 칸만
    at = _open_signup(at)
    assert not at.exception and len(at.text_input) == 6
    assert [t.label for t in at.text_input[2:]] == ["이메일", "이름", "비밀번호 (8자 이상)", "비밀번호 확인"]


def test_signup_success_shows_waiting_message(signup_calls):
    at = _open_signup(AppTest.from_file(APP_PATH, default_timeout=30).run())
    at = _fill_signup(at, "new@pacs.test", "이신입", "long-enough-pw", "long-enough-pw")
    assert not at.exception
    assert signup_calls == [("new@pacs.test", "이신입")]
    assert any("승인하면 로그인할 수 있어요" in s.value for s in at.success)
    assert len(at.text_input) == 2  # 신청 후 폼이 닫힌다
    assert "auth_user" not in at.session_state  # 신청만으로는 로그인되지 않는다
    assert all("long-enough-pw" not in str(v) for v in at.session_state.filtered_state.values())


def test_signup_password_mismatch_is_rejected_before_request(signup_calls):
    at = _open_signup(AppTest.from_file(APP_PATH, default_timeout=30).run())
    at = _fill_signup(at, "new@pacs.test", "이신입", "long-enough-pw", "different-pw")
    assert signup_calls == []
    assert any("서로 다릅니다" in e.value for e in at.error)


def test_signup_shows_service_error_message(signup_calls):
    at = _open_signup(AppTest.from_file(APP_PATH, default_timeout=30).run())
    at = _fill_signup(at, "taken@pacs.test", "중복", "long-enough-pw", "long-enough-pw")
    assert not at.exception and signup_calls == []
    assert any("이미 가입된 이메일" in e.value for e in at.error)
    assert len(at.text_input) == 6  # 실패하면 폼이 열린 채로 다시 입력할 수 있다
