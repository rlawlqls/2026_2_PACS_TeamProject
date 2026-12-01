"""케이스 화면 테스트 (A 소유) — 목록에서 [열기] → 진행 단계 · 역할별 작업 · 그 케이스의 탭.

배정·검토 시작은 D의 workflow 함수를 부른다. 실제 저장은 D 테스트가 검사하므로 여기서는 가짜로 바꿔 끼운다.
"""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src.ui import case_view

APP_PATH = str(Path(__file__).resolve().parents[1] / "app.py")


def _case(**over):
    return {"case_id": "case_1", "status": "registered", "assigned_reviewer_uid": None, **over}


def _open_case(monkeypatch, case_id="case_dev_normal"):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    at.button(key=f"case_list_open_{case_id}").click().run()
    assert not at.exception
    return at


# --- 정상 ---------------------------------------------------------------------

@pytest.mark.parametrize("status, expected", [
    ("registered", ["now", "wait", "wait", "wait"]),
    ("reviewing", ["done", "done", "now", "wait"]),
    ("needs_review", ["done", "done", "now", "wait"]),   # 재검토 요청은 검토 중 단계에서 멈춤
    ("completed", ["done", "done", "done", "done"]),
])
def test_steps_mark_progress(status, expected):
    text = case_view.steps_html(status)
    states = [text.split(f"<b>{i}</b>")[0].rsplit("pacs-step ", 1)[1].split('"')[0] for i in range(1, 5)]
    assert states == expected


@pytest.mark.parametrize("role, uid, status, assigned, expected", [
    ("admin", "a", "registered", None, ["assign"]),
    ("admin", "a", "assigned", "r1", ["start"]),
    ("reviewer", "r1", "assigned", "r1", ["start"]),
    ("reviewer", "r2", "assigned", "r1", []),            # 남에게 배정된 케이스
    ("reviewer", "r1", "needs_review", "r1", ["resume"]),
    ("registrar", "g", "registered", None, []),          # 접수 담당은 조회만
    ("admin", "a", "completed", "r1", []),
])
def test_actions_follow_role_and_status(role, uid, status, assigned, expected):
    assert case_view._actions_for(role, uid, _case(status=status, assigned_reviewer_uid=assigned)) == expected


def test_case_screen_shows_title_steps_without_work_tabs(monkeypatch):
    at = _open_case(monkeypatch)
    assert any('class="pacs-steps"' in str(m.value) for m in at.markdown)
    assert any("DEV-001" in str(m.value) for m in at.markdown)
    assert len(at.tabs) == 0   # 작업 탭은 검토 시작·작업 화면 열기 뒤에


def test_work_screen_has_case_tabs_and_back(monkeypatch):
    at = _open_case(monkeypatch)
    at.button(key="case_view_work").click().run()   # 개발 모드는 검토 시작을 저장하지 않으므로 바로 연다
    assert not at.exception
    assert [t.label for t in at.tabs] == ["영상 뷰어·ROI", "자동 점검", "검토·이력"]
    at.button(key="case_work_back").click().run()
    assert len(at.tabs) == 0 and any(b.key == "case_view_work" for b in at.button)


@pytest.mark.parametrize("role, uid, status, assigned, expected", [
    ("admin", "a", "registered", None, False),          # 배정 전에는 작업 화면 없음
    ("admin", "a", "assigned", "r1", True),
    ("reviewer", "r1", "assigned", "r1", False),        # 검토 시작을 눌러야 들어간다
    ("reviewer", "r1", "reviewing", "r1", True),
    ("reviewer", "r2", "reviewing", "r1", False),
])
def test_can_open_work_requires_review_start(monkeypatch, role, uid, status, assigned, expected):
    monkeypatch.setenv("APP_ENV", "production")
    assert case_view.can_open_work(role, uid, _case(status=status, assigned_reviewer_uid=assigned)) is expected


def test_start_review_moves_to_work_screen(monkeypatch):
    from src.services import workflow

    monkeypatch.setattr(case_view, "_actions_for", lambda role, uid, case: ["start"])
    monkeypatch.setattr(workflow, "transition_case", lambda case_id, action, actor: None)
    at = _open_case(monkeypatch)
    at.button(key="case_view_start").click().run()
    assert not at.exception
    assert at.session_state["nav_screen"] == "work"
    assert [t.label for t in at.tabs] == ["영상 뷰어·ROI", "자동 점검", "검토·이력"]


def test_admin_assigns_reviewer(monkeypatch):
    from src.services import auth, workflow

    calls = []
    monkeypatch.setattr(auth, "list_reviewers", lambda: [("uid_rev", "김검토")])
    monkeypatch.setattr(workflow, "assign_case",
                        lambda case_id, reviewer, actor: calls.append((case_id, reviewer, actor)))
    at = _open_case(monkeypatch)
    at.button(key="case_view_assign").click().run()
    assert not at.exception
    assert calls == [("case_dev_normal", "uid_rev", "dev-admin")]
    assert any("배정했어요" in s.value for s in at.success)


# --- 오류 ---------------------------------------------------------------------

def test_assign_error_is_shown_not_crashed(monkeypatch):
    # 개발 모드에서 D의 assign_case는 저장하지 않고 안내(StorageError)를 낸다 → 화면에 안내
    from src.services import auth

    monkeypatch.setattr(auth, "list_reviewers", lambda: [("uid_rev", "김검토")])
    at = _open_case(monkeypatch)
    at.button(key="case_view_assign").click().run()
    assert not at.exception
    assert any("개발 모드에서는" in e.value for e in at.error)


def test_case_screen_without_selection_asks_to_open_from_list(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["nav_screen"] = "case"
    at.run()
    assert not at.exception
    assert any("케이스 목록에서 케이스를 열어" in i.value for i in at.info)
    assert len(at.tabs) == 0   # 케이스가 없으면 뷰어·점검·검토 탭도 없다


def test_case_out_of_scope_shows_error_and_no_tabs(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["nav_screen"] = "case"
    at.session_state["selected_case_id"] = "case_does_not_exist"
    at.run()
    assert not at.exception
    assert at.error and len(at.tabs) == 0


def test_work_screen_home_button_goes_to_list(monkeypatch):
    at = _open_case(monkeypatch)
    at.button(key="case_view_work").click().run()
    at.button(key="case_work_home").click().run()
    assert not at.exception
    assert at.session_state["nav_screen"] == "list" and len(at.tabs) == 0
    assert any(e.value == "케이스 목록" for e in at.subheader)


# --- 등록 담당자는 영상 뷰어 탭만 (계약 v2.7 §6.1·§7, #80) ---------------------------

REGISTRAR = {"uid": "dev-registrar", "role": "registrar", "display_name": "개발용 접수", "id_token": ""}
TAB_NAMES = ["영상 뷰어·ROI", "자동 점검", "검토·이력"]


@pytest.mark.parametrize("role, expected", [
    ("registrar", ["영상 뷰어·ROI"]),
    ("reviewer", TAB_NAMES),
    ("admin", TAB_NAMES),
])
def test_visible_tabs_by_role(role, expected):
    from src.ui import case_work

    assert case_work.visible_tabs(role, TAB_NAMES) == expected


def _work_screen_as(monkeypatch, user):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["auth_user"] = dict(user)
    at.session_state["selected_case_id"] = "case_dev_normal"
    at.session_state["selected_image_id"] = "img_dev_normal"
    at.session_state["nav_screen"] = "work"
    return at.run()


def test_registrar_work_screen_shows_only_viewer_tab(monkeypatch):
    at = _work_screen_as(monkeypatch, REGISTRAR)
    assert not at.exception
    assert [t.label for t in at.tabs] == ["영상 뷰어·ROI"]  # 자동 점검·검토 탭이 없다


def test_registrar_case_screen_offers_viewer_only(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["auth_user"] = dict(REGISTRAR)
    at.session_state["selected_case_id"] = "case_dev_normal"
    at.session_state["nav_screen"] = "case"
    at.run()
    assert not at.exception
    assert at.button(key="case_view_work").label == "영상 뷰어 열기"
    assert not any(b.key in ("case_view_assign", "case_view_start") for b in at.button)  # 배정·검토는 못 한다


def test_admin_work_screen_keeps_all_tabs(monkeypatch):
    from src.config import DEV_USER

    at = _work_screen_as(monkeypatch, DEV_USER)
    assert [t.label for t in at.tabs] == TAB_NAMES
