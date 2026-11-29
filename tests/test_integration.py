"""앱 전체 실행 테스트 (A 총괄, 전원 참여).

Streamlit 내장 테스트 도구(AppTest)로 브라우저 없이 app.py를 한 번 실행해 본다.
"""

from pathlib import Path

from streamlit.testing.v1 import AppTest

APP_PATH = str(Path(__file__).resolve().parents[1] / "app.py")
CASE_TABS = ["영상 뷰어·ROI", "자동 점검", "검토·이력"]


def test_app_runs_in_dev_mode_list_then_case_screen(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()

    assert not at.exception
    assert at.session_state["auth_user"]["role"] == "admin"
    assert len(at.tabs) == 0                                  # 처음은 케이스 목록 화면
    opener = next(b for b in at.button if b.key and b.key.startswith("case_list_open_"))
    opener.click().run()                                      # 케이스 화면
    at.button(key="case_view_work").click().run()             # 작업 화면 = 그 케이스의 탭
    assert not at.exception
    assert [tab.label for tab in at.tabs] == CASE_TABS
    assert at.session_state["selected_image_id"].startswith("img_")


def test_app_requires_login_in_production(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()

    assert not at.exception
    assert len(at.tabs) == 0                      # 로그인 전에는 탭이 보이지 않는다
    assert "auth_user" not in at.session_state     # 개발용 가상 사용자가 들어가지 않는다
