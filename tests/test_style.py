"""공통 테마 헬퍼 테스트 (A 소유). 화면 맨 아래 데이터·AI 모델 출처 표시 포함 (#124)."""

import re
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src.errors import ValidationError
from src.ui import style

# TEAM_CONTRACT §6.2의 업무 상태 전체
CONTRACT_STATUSES = ["registered", "assigned", "reviewing", "needs_review", "completed"]


@pytest.mark.parametrize("status", CONTRACT_STATUSES)
def test_status_badge_covers_every_contract_status(status):
    label, color = style.STATUS_LABELS[status]
    badge = style.status_badge(status)
    assert label in badge
    assert f"pacs-badge {color}" in badge


def test_status_badge_labels_in_korean():
    assert ">검토 중<" in style.status_badge("reviewing")
    assert ">재검토 요청<" in style.status_badge("needs_review")


@pytest.mark.parametrize("bad", ["needs_check", "", "Reviewing", "unknown"])
def test_status_badge_rejects_unknown_status(bad):
    # needs_check는 자동 점검 결과 값이라 업무 상태 배지로 쓰면 안 된다 (§6.2)
    with pytest.raises(ValidationError):
        style.status_badge(bad)


@pytest.mark.parametrize("value, label, color", [
    (None, "점검 전", "gray"), ("pass", "경고 없음", "green"), ("needs_check", "확인 필요", "orange"),
])
def test_quality_badge_shows_auto_check_status(value, label, color):
    badge = style.quality_badge(value)
    assert f">{label}<" in badge and f"pacs-badge {color}" in badge


@pytest.mark.parametrize("bad", ["reviewing", "", "PASS"])
def test_quality_badge_rejects_unknown_value(bad):
    # 업무 상태 값을 자동 점검 배지로 쓰면 안 된다 (§5: 두 값은 다르다)
    with pytest.raises(ValidationError):
        style.quality_badge(bad)


# --- 화면 맨 아래 데이터·AI 모델 출처 (#124) ---------------------------------------------

APP_PATH = str(Path(__file__).resolve().parents[1] / "app.py")
REQUIRED_TEXT = (
    "영상 데이터: LIDC-IDRI (Armato et al., The Cancer Imaging Archive, 2015, "
    "https://doi.org/10.7937/K9/TCIA.2015.LO9QL9SX), CC BY 3.0. 화면의 영상은 표시용으로 변환하거나 "
    "처리한 것입니다. AI 모델: TorchXRayVision chestx_det PSPNet (Cohen et al., MIDL 2022; Lian et al., IEEE TMI 2021)."
)


def test_attribution_text_is_the_required_wording():
    assert style.ATTRIBUTION_TEXT == REQUIRED_TEXT


def test_attribution_html_links_doi_and_license():
    page = style.ATTRIBUTION_HTML
    doi = "https://doi.org/10.7937/K9/TCIA.2015.LO9QL9SX"
    assert f'<a href="{doi}" target="_blank" rel="noopener noreferrer">{doi}</a>' in page
    assert ('<a href="https://creativecommons.org/licenses/by/3.0/" target="_blank" '
            'rel="noopener noreferrer">CC BY 3.0</a>') in page
    assert page.count("<a ") == 2
    # 링크 태그를 빼면 요청받은 문구 그대로다 (빠진 글자 없음)
    assert re.sub(r"<[^>]+>", "", page) == REQUIRED_TEXT
    # 접거나 숨기지 않는다
    assert "<details" not in page and "title=" not in page and "display:none" not in page.replace(" ", "")


def _footer_at_bottom(at):
    """출처 문구가 한 번만, 그리고 화면의 마지막 글로 그려졌는지."""
    assert not at.exception
    shown = [m.value for m in at.markdown if str(m.value).startswith("<p class=\"pacs-attribution\"")]
    assert shown == [style.ATTRIBUTION_HTML]
    assert at.markdown[-1].value == style.ATTRIBUTION_HTML


def _dev_app(monkeypatch, **state):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    for key, value in state.items():
        at.session_state[key] = value
    return at.run()


@pytest.mark.parametrize("state", [
    {},                                                                            # 케이스 목록 (홈)
    {"nav_screen": "case", "selected_case_id": "case_dev_normal"},                 # 케이스 화면
    {"nav_screen": "work", "selected_case_id": "case_dev_normal",
     "selected_image_id": "img_dev_normal"},                                       # 작업 화면 (탭 아래)
    {"nav_screen": "register"},                                                    # 영상 등록
    {"nav_screen": "batch"},                                                       # 영상 일괄 점검
], ids=["list", "case", "work", "register", "batch"])
def test_every_screen_shows_attribution_at_bottom(monkeypatch, state):
    at = _dev_app(monkeypatch, **state)
    _footer_at_bottom(at)
    # 헤더의 교육용 표시는 그대로 있다
    assert any("교육용 시연 · 실제 진료용 아님" in str(m.value) for m in at.markdown)


def test_login_screen_has_no_attribution(monkeypatch):
    # 로그인 화면에는 영상이 없어 출처를 표시하지 않는다. 로그인하면 바로 나온다.
    monkeypatch.setenv("APP_ENV", "production")
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    assert not at.exception
    assert any(b.label == "로그인" for b in at.button)
    assert not any("pacs-attribution\"" in str(m.value) for m in at.markdown)


def test_first_login_password_screen_shows_attribution(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["auth_user"] = {"uid": "u1", "role": "reviewer", "display_name": "검토",
                                     "id_token": "t", "must_change_password": True}
    at.run()
    assert any(e.value == "비밀번호 변경" for e in at.subheader)
    _footer_at_bottom(at)


# --- 오류: 화면이 중간에 끝나도 출처는 보인다 ----------------------------------------------

def test_attribution_shown_when_case_list_fails(monkeypatch):
    from src.errors import StorageError
    from src.ui import case_list

    def broken(*args, **kwargs):
        raise StorageError("케이스 목록을 불러오지 못했습니다.")

    monkeypatch.setattr(case_list, "search_cases", broken)
    at = _dev_app(monkeypatch)
    assert any("불러오지 못했습니다" in e.value for e in at.error)
    _footer_at_bottom(at)


def test_attribution_shown_when_case_cannot_be_opened(monkeypatch):
    at = _dev_app(monkeypatch, nav_screen="case", selected_case_id="case_nope")
    _footer_at_bottom(at)
