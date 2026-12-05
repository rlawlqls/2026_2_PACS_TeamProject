"""케이스 화면 테스트 (A 소유) — 목록에서 [열기] → 진행 단계 · 역할별 작업 · 그 케이스의 탭.

배정·검토 시작은 D의 workflow 함수를 부른다. 실제 저장은 D 테스트가 검사하므로 여기서는 가짜로 바꿔 끼운다.
"""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src.ui import case_list, case_view, case_work, style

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


def test_history_restores_cases_without_clearing_login_or_session_data(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    sent = []
    event = None

    def history_component(**args):
        sent.append(args)
        return event

    monkeypatch.setattr(style, "_HISTORY", history_component)
    monkeypatch.setattr(case_list, "render", lambda: None)
    monkeypatch.setattr(case_view, "render", lambda: None)
    monkeypatch.setattr(case_work, "render", lambda: False)
    user = {"uid": "reviewer", "role": "reviewer", "display_name": "검토자"}
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["auth_user"] = user
    at.session_state["draft"] = "검토 중인 메모"
    at.run()
    scope = sent[-1]["scope"]

    for screen, case in (("case", "one"), ("work", "one"), ("case", "two")):
        at.session_state["nav_screen"] = screen
        at.session_state["selected_case_id"] = case
        at.session_state["selected_image_id"] = f"image_{case}"
        at.run()

    for number, screen, case in ((2, "work", "one"), (1, "case", "one"), (0, "list", None), (3, "case", "two")):
        event = {"scope": scope, "entry": number, "id": f"event:{number}"}
        at.run()
        assert at.session_state["nav_screen"] == screen
        assert at.session_state["auth_user"] == user
        assert at.session_state["draft"] == "검토 중인 메모"
        if case:
            assert at.session_state["selected_case_id"] == case
            assert at.session_state["selected_image_id"] == f"image_{case}"
        else:
            assert "selected_case_id" not in at.session_state
    assert all(set(args) == {"scope", "entry", "screen", "key"} for args in sent)
    assert not at.exception


@pytest.mark.parametrize("route", ["work", "work:case_other", "work:missing", "users"])
def test_direct_url_keeps_reviewer_on_case_list(monkeypatch, route):
    monkeypatch.setenv("APP_ENV", "production")
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["auth_user"] = {"uid": "reviewer", "role": "reviewer", "display_name": "검토자"}
    at.query_params["route"] = route
    at.run()

    assert not at.exception and len(at.tabs) == 0
    assert "selected_case_id" not in at.session_state
    assert any(e.value == "케이스 목록" for e in at.subheader)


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


# --- 케이스 삭제 (계약 v2.7 §6.1, #83) ----------------------------------------------

@pytest.mark.parametrize("role, uid, status, registered_by, expected", [
    ("admin", "a", "registered", "r", True),
    ("registrar", "r", "registered", "r", True),
    ("registrar", "r", "registered", "other", False),   # 남의 등록 건
    ("reviewer", "v", "registered", "r", False),
    ("admin", "a", "assigned", "r", False),             # 배정 뒤에는 삭제 불가
])
def test_can_delete_by_role_and_status(role, uid, status, registered_by, expected):
    assert case_view.can_delete(role, uid, _case(status=status, registered_by=registered_by)) is expected


@pytest.fixture
def dev_registered(monkeypatch, samples):
    """개발 모드에서 등록 화면으로 올린 케이스 하나를 연 케이스 화면."""
    import io

    from PIL import Image

    from src.config import DEV_USER
    from src.services import cases

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setattr(cases, "_DEV_REGISTERED_CASES", [])
    monkeypatch.setattr(cases, "_DEV_REGISTERED_IMAGES", {})
    buf = io.BytesIO()
    Image.fromarray(samples["normal"]).save(buf, format="PNG")
    meta = {"case_label": "DEL-001", "exam_type": "X-ray", "description": "지울 케이스", "registered_by": DEV_USER["uid"]}
    case_id, image_id = cases.save_case(meta, buf.getvalue())
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    at.button(key=f"case_list_open_{case_id}").click().run()
    return at, case_id, cases


def test_delete_asks_then_removes_case_and_returns_to_list(dev_registered):
    at, case_id, cases = dev_registered
    at.button(key="case_view_delete").click().run()
    assert any("삭제할까요" in w.value for w in at.warning) and len(cases._DEV_REGISTERED_CASES) == 1

    at.button(key="case_view_delete_no").click().run()  # 취소하면 그대로
    assert not any("삭제할까요" in w.value for w in at.warning) and len(cases._DEV_REGISTERED_CASES) == 1

    at.button(key="case_view_delete").click().run()
    at.button(key="case_view_delete_yes").click().run()
    assert not at.exception
    assert cases._DEV_REGISTERED_CASES == []
    assert at.session_state["nav_screen"] == "list" and "selected_case_id" not in at.session_state
    assert any("DEL-001 케이스를 삭제했어요" in s.value for s in at.success)
    assert not any(b.key == f"case_list_open_{case_id}" for b in at.button)  # 목록에서도 사라진다


def test_delete_error_is_shown_and_case_kept(dev_registered, monkeypatch):
    from src.errors import StateConflictError

    at, case_id, cases = dev_registered

    def refuse(case_id, *, actor_uid):
        raise StateConflictError("배정된 뒤에는 케이스를 삭제할 수 없습니다.")

    monkeypatch.setattr(case_view, "delete_case", refuse)
    at.button(key="case_view_delete").click().run()
    at.button(key="case_view_delete_yes").click().run()
    assert not at.exception
    assert any("삭제할 수 없습니다" in e.value for e in at.error)
    assert len(cases._DEV_REGISTERED_CASES) == 1 and at.session_state["nav_screen"] == "case"


def test_sample_case_has_no_delete_for_reviewer(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["auth_user"] = {"uid": "dev-rev", "role": "reviewer", "display_name": "검토", "id_token": ""}
    at.session_state["selected_case_id"] = "case_dev_normal"
    at.session_state["nav_screen"] = "case"
    at.run()
    assert not any(b.key == "case_view_delete" for b in at.button)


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


# --- 진행 단계 줄 오른쪽 버튼 (화면 배치 정리) -----------------------------------------

def test_back_buttons_sit_in_steps_row(monkeypatch):
    at = _open_case(monkeypatch)
    assert at.button(key="case_view_back").label == "← 목록"  # 케이스 화면: 단계 줄 오른쪽
    at.button(key="case_view_work").click().run()
    assert {"case_work_back", "case_work_home"} <= {b.key for b in at.button}  # 작업 화면도 같은 줄
    assert any("pacs-actions-mark" in m.value for m in at.markdown)


def test_work_screen_without_case_still_has_back_buttons(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["nav_screen"] = "work"
    at.run()
    assert not at.exception and len(at.tabs) == 0
    assert {"case_work_back", "case_work_home"} <= {b.key for b in at.button}  # 케이스가 없어도 돌아갈 수 있다


def test_case_screen_without_case_still_has_back_button(monkeypatch):
    """PR #116 리뷰: 케이스를 못 열어도(선택 없음·없는 케이스) 케이스 화면에 [← 목록]이 있다."""
    monkeypatch.setenv("APP_ENV", "development")
    for selected in (None, "case_nope"):
        at = AppTest.from_file(APP_PATH, default_timeout=30)
        at.session_state["nav_screen"] = "case"
        if selected:
            at.session_state["selected_case_id"] = selected
        at.run()
        assert not at.exception
        assert at.button(key="case_view_back").label == "← 목록"
        at.button(key="case_view_back").click().run()
        assert any(e.value == "케이스 목록" for e in at.subheader)
