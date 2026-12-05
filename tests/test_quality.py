"""품질 점검 관련 테스트 (C 소유).

- 합성 샘플(`make_samples`)과 변형 함수 (#20), 샘플별 check_quality 사유
- 자동 점검 결과 탭(`src/ui/quality_panel.py`)의 화면 문구 함수와 개발 모드 화면 (#45)
- 기준값 근거·오탐·미탐 재현 스크립트(`docs/experiments/quality_thresholds_experiment.py`) (#63)

check_quality 자체의 계산·검증 테스트는 tests/test_checker.py에 있다.
"""

import importlib.util
import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from streamlit.testing.v1 import AppTest

from sample_data import generate_samples as gs
from sample_data.generate_samples import make_samples
from src.errors import NotFoundError, PermissionDeniedError, StorageError, ValidationError
from src.quality.checker import check_quality
from src.quality.thresholds import DEFAULT_THRESHOLDS
from src.services import cases
from src.ui import quality_panel as qp

SAMPLE_NAMES = {"normal", "dark", "bright", "low_contrast", "blur", "gaussian_noise", "salt_pepper"}

#: 품질 점검 샘플마다 기대하는 점검 사유 (TEAM_CONTRACT §4 reasons 순서)
EXPECTED_REASONS = {
    "normal": [],
    "dark": ["too_dark"],
    "bright": ["too_bright"],
    "low_contrast": ["low_contrast"],
    "blur": ["possibly_blurry"],
}


def contract_reasons(gray: np.ndarray, thresholds: dict) -> list[str]:
    """샘플이 실제 점검 함수(check_quality)에서 받는 사유.

    예전에는 계약 식을 테스트 안에서 따로 계산했는데, 계약이 바뀌면(v2.4 512px 축소)
    실제 구현과 어긋나므로 check_quality 결과를 그대로 쓴다.
    """
    return check_quality(gray, thresholds)["reasons"]


# ---------------------------------------------------------------------------
# make_samples — 정상 입력
# ---------------------------------------------------------------------------
def test_make_samples_returns_seven_images_in_image_spec(samples):
    assert set(samples) == SAMPLE_NAMES
    for name, image in samples.items():
        assert image.ndim == 2, name
        assert image.dtype == np.uint8, name
        assert image.shape == samples["normal"].shape, name


def test_make_samples_same_seed_gives_same_images():
    first, second = make_samples(seed=3), make_samples(seed=3)
    for name in SAMPLE_NAMES:
        assert np.array_equal(first[name], second[name]), name


def test_make_samples_different_seed_gives_different_images():
    assert not np.array_equal(make_samples(seed=0)["normal"], make_samples(seed=1)["normal"])


@pytest.mark.parametrize("seed", range(10))
@pytest.mark.parametrize("name", sorted(EXPECTED_REASONS))
def test_quality_sample_triggers_only_intended_reason(seed, name):
    image = make_samples(seed=seed)[name]
    assert contract_reasons(image, DEFAULT_THRESHOLDS) == EXPECTED_REASONS[name]


def test_noise_samples_are_noisier_than_normal(samples):
    normal = samples["normal"].astype(np.int16)
    assert np.abs(samples["gaussian_noise"].astype(np.int16) - normal).mean() > 10
    changed = samples["salt_pepper"] != samples["normal"]
    assert 0.02 < changed.mean() < 0.06          # 약 4%가 바뀜
    assert set(np.unique(samples["salt_pepper"][changed])) <= {0, 255}


def test_save_samples_writes_png_per_sample(tmp_path):
    paths = gs.save_samples(tmp_path, seed=0)
    assert {path.stem for path in paths} == SAMPLE_NAMES
    reloaded = cv2.imread(str(tmp_path / "normal.png"), cv2.IMREAD_GRAYSCALE)
    assert np.array_equal(reloaded, make_samples(seed=0)["normal"])


# ---------------------------------------------------------------------------
# 변형 함수 — LIDC 같은 다른 크기 영상에도 적용 가능, 원본 불변
# ---------------------------------------------------------------------------
DEGRADERS = [
    lambda g: gs.adjust_exposure(g, *gs.DARK_EXPOSURE),
    lambda g: gs.adjust_exposure(g, *gs.BRIGHT_EXPOSURE),
    lambda g: gs.reduce_contrast(g),
    lambda g: gs.blur(g),
    lambda g: gs.add_gaussian_noise(g, 20.0, np.random.default_rng(0)),
    lambda g: gs.add_salt_pepper(g, 0.04, np.random.default_rng(0)),
]


@pytest.mark.parametrize("degrade", DEGRADERS)
def test_degraders_keep_spec_and_do_not_modify_input(degrade):
    gray = np.random.default_rng(7).integers(0, 256, (300, 200), dtype=np.uint8)
    before = gray.copy()
    out = degrade(gray)
    assert out.shape == gray.shape and out.dtype == np.uint8
    assert np.array_equal(gray, before)
    assert out is not gray


# ---------------------------------------------------------------------------
# 오류 입력
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("seed", [-1, 1.5, "0", True, None])
def test_make_samples_rejects_invalid_seed(seed):
    with pytest.raises(ValidationError):
        make_samples(seed=seed)


@pytest.mark.parametrize("bad", [
    np.zeros((8, 8, 3), dtype=np.uint8),     # 컬러(3채널)
    np.zeros((8, 8), dtype=np.float64),      # uint8 아님
    [[0, 1], [2, 3]],                        # 배열 아님
])
@pytest.mark.parametrize("degrade", DEGRADERS)
def test_degraders_reject_non_gray_input(degrade, bad):
    with pytest.raises(ValidationError):
        degrade(bad)


@pytest.mark.parametrize("call", [
    lambda g: gs.adjust_exposure(g, 0, 10),
    lambda g: gs.reduce_contrast(g, 0),
    lambda g: gs.reduce_contrast(g, 1.5),
    lambda g: gs.blur(g, 0),
    lambda g: gs.add_gaussian_noise(g, -1, np.random.default_rng(0)),
    lambda g: gs.add_salt_pepper(g, 1.5, np.random.default_rng(0)),
])
def test_degraders_reject_invalid_parameters(call):
    with pytest.raises(ValidationError):
        call(np.zeros((8, 8), dtype=np.uint8))


# ---------------------------------------------------------------------------
# 자동 점검 결과 탭 (src/ui/quality_panel.py, #45) — 화면 문구를 만드는 함수
# ---------------------------------------------------------------------------
APP_PATH = str(Path(__file__).resolve().parents[1] / "app.py")


@pytest.mark.parametrize("status, label, color", [
    ("pass", "경고 없음", "green"),
    ("needs_check", "확인 필요", "orange"),
    ("error", "점검 실패", "orange"),
    (None, "기록 없음", "gray"),
])
def test_status_badge_shows_quality_status(status, label, color):
    assert qp.status_badge(status) == f'<span class="pacs-badge {color}">{label}</span>'


def test_status_badge_escapes_unknown_value():
    badge = qp.status_badge("<b>x</b>")
    assert "<b>" not in badge and "&lt;b&gt;" in badge


@pytest.mark.parametrize("name", sorted(EXPECTED_REASONS))
def test_metric_rows_follow_check_quality_reasons(samples, name):
    result = check_quality(samples[name], DEFAULT_THRESHOLDS)
    rows = qp.metric_rows(result)
    assert [row["metric"] for row in rows] == ["밝기 평균", "대비 (밝기 표준편차)", "선명도 (Laplacian 분산)"]
    warned = [row["verdict"] for row in rows if row["verdict"] != "기준 안"]
    expected = [f"⚠️ {qp.REASON_LABELS[r]}" for r in EXPECTED_REASONS[name]]
    assert warned == expected
    assert rows[0]["value"] == f'{result["metrics"]["brightness_mean"]:.1f}'


def test_metric_rows_show_applied_thresholds():
    result = check_quality(make_samples(0)["normal"], DEFAULT_THRESHOLDS)
    criteria = [row["criterion"] for row in qp.metric_rows(result)]
    t = DEFAULT_THRESHOLDS
    assert criteria == [
        f'{t["brightness_min"]:.1f} 이상, {t["brightness_max"]:.1f} 이하',
        f'{t["contrast_std_min"]:.1f} 이상',
        f'{t["laplacian_var_min"]:.1f} 이상',
    ]


def test_metric_rows_show_both_brightness_reasons_in_one_cell():
    """밝기 칸은 too_dark·too_bright 둘 중 하나만 나오지만, 둘 다 있어도 빠뜨리지 않는다."""
    result = check_quality(make_samples(0)["normal"], DEFAULT_THRESHOLDS)
    result = {**result, "reasons": ["too_dark", "too_bright"]}
    assert qp.metric_rows(result)[0]["verdict"] == "⚠️ 어두움, 너무 밝음"


def test_metrics_table_markdown_has_header_and_escapes_cells():
    rows = [{"metric": "<i>m</i>", "value": "1.0", "criterion": "1.0 이상", "verdict": "기준 안"}]
    table = qp.metrics_table_markdown(rows).splitlines()
    assert table[0] == "| 지표 | 측정값 | 기준 | 판정 |"
    assert len(table) == 3 and "&lt;i&gt;" in table[2]


def test_reason_messages_keep_contract_order_and_explain_each_reason():
    messages = qp.reason_messages(["too_dark", "low_contrast", "possibly_blurry"])
    assert [m.split(":")[0] for m in messages] == ["어두움", "낮은 대비", "흐림 의심"]
    assert all(len(m.split(": ", 1)[1]) > 10 for m in messages)
    assert qp.reason_messages([]) == []


@pytest.mark.parametrize("saved, current, kind", [
    (None, "pass", "info"),
    ("error", "pass", "warning"),
    ("pass", "needs_check", "warning"),
    ("needs_check", "pass", "warning"),
])
def test_saved_status_message_when_record_missing_failed_or_different(saved, current, kind):
    assert qp.saved_status_message(saved, current)[0] == kind


@pytest.mark.parametrize("status", ["pass", "needs_check"])
def test_saved_status_message_is_none_when_same(status):
    assert qp.saved_status_message(status, status) is None


@pytest.mark.parametrize("shape, small", [((256, 256), True), ((512, 300), True), ((513, 100), False), ((2000, 2000), False)])
def test_is_small_image_uses_sharpness_resize_limit(shape, small):
    assert qp.is_small_image(shape) is small


def test_make_thumbnail_shrinks_large_image_and_keeps_input():
    gray = np.random.default_rng(0).integers(0, 256, (1000, 500), dtype=np.uint8)
    before = gray.copy()
    thumb = qp.make_thumbnail(gray, side=320)
    assert thumb.shape == (320, 160) and thumb.dtype == np.uint8
    assert np.array_equal(gray, before)


def test_make_thumbnail_does_not_enlarge_small_image():
    gray = np.zeros((64, 32), dtype=np.uint8)
    thumb = qp.make_thumbnail(gray, side=320)
    assert thumb.shape == gray.shape and thumb is not gray


# ---------------------------------------------------------------------------
# 자동 점검 결과 탭 — 개발 모드에서 실제 앱 화면 (streamlit AppTest)
# ---------------------------------------------------------------------------
@pytest.fixture
def dev_app(monkeypatch):
    """개발 모드 앱. 개발 모드 점검 저장소는 테스트마다 비운다 (테스트끼리 영향 없게)."""
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setattr(cases, "_DEV_QUALITY", {})
    return AppTest.from_file(APP_PATH, default_timeout=30).run()


def choose_case(at: AppTest, sample: str) -> None:
    """샘플 케이스를 고르고 자동 점검 탭이 보이게 한다.

    - 새 화면 흐름(#68): 목록 [열기] → 케이스 화면 [작업 화면 열기]. 이미 작업 화면이면 그대로 둔다
      (선택은 세션에 유지된다).
    - 예전 흐름: 케이스 목록 탭의 '케이스 선택' 상자. AppTest(1.32)는 format_func가 있는 선택 상자의
      값을 다음 실행에 넘기지 못하므로 실행할 때마다 다시 고른다.
    """
    keys = {b.key for b in at.button if b.key}
    open_key = f"case_list_open_case_dev_{sample}"
    if open_key in keys:
        at.button(key=open_key).click().run()
        keys = {b.key for b in at.button if b.key}
    if "case_view_work" in keys:
        at.button(key="case_view_work").click()
        return
    boxes = [s for s in at.selectbox if s.label == "케이스 선택"]
    if boxes:
        box = boxes[0]
        box.select_index(next(i for i, option in enumerate(box.options) if option.endswith(f"({sample})")))


def select_case(at: AppTest, sample: str) -> AppTest:
    choose_case(at, sample)
    at = at.run()
    assert at.session_state["selected_case_id"] == f"case_dev_{sample}"
    return at


def texts(elements) -> list[str]:
    return [element.value for element in elements]


@pytest.mark.parametrize("sample", sorted(EXPECTED_REASONS))
def test_panel_shows_intended_reasons_for_each_dev_sample(dev_app, sample):
    at = select_case(dev_app, sample)
    assert not at.exception
    shown = [w.split(":")[0] for w in texts(at.warning) if ":" in w and w.split(":")[0] in qp.REASON_LABELS.values()]
    assert shown == [qp.REASON_LABELS[r] for r in EXPECTED_REASONS[sample]]
    if not EXPECTED_REASONS[sample]:
        assert "팀 기준상 경고 없음 (의학적 판정 아님)" in texts(at.success)
    table = next(m for m in texts(at.markdown) if m.startswith("| 지표 |"))
    assert "밝기 평균" in table and "선명도 (Laplacian 분산)" in table
    assert any(DEFAULT_THRESHOLDS["version"] in c and "1.1.0" in c for c in texts(at.caption))


def test_panel_saves_current_result_and_shows_saved_status(dev_app):
    at = select_case(dev_app, "dark")
    assert any("저장된 점검 기록이 없습니다" in m for m in texts(at.info))

    choose_case(at, "dark")
    at = at.button(key="quality_save").click().run()
    assert not at.exception
    assert any(s.startswith("점검 기록을 저장했습니다 (qc_") for s in texts(at.success))
    saved = cases._DEV_QUALITY["img_dev_dark"]
    assert saved["status"] == "needs_check" and saved["reasons"] == ["too_dark"]
    header = next(m for m in texts(at.markdown) if "저장된 최근 점검" in m)
    assert header.count("확인 필요") == 2       # 저장된 결과와 현재 결과가 같다
    assert not any("저장된 점검 기록이 없습니다" in m for m in texts(at.info))


def test_panel_warns_when_saved_status_differs_from_current(dev_app):
    """기준값이 바뀌기 전에 저장된 기록처럼, 저장된 상태와 지금 결과가 다르면 안내한다."""
    cases._DEV_QUALITY["img_dev_normal"] = {"check_id": "qc_old", "status": "needs_check"}
    at = select_case(dev_app, "normal")
    assert any("저장된 결과(확인 필요)와 현재 기준으로 다시 잰 결과(경고 없음)가 다릅니다" in w
               for w in texts(at.warning))


def test_panel_shows_small_image_note_for_dev_samples(dev_app):
    at = select_case(dev_app, "normal")             # 합성 샘플은 256px
    assert qp.SMALL_IMAGE_NOTE in texts(at.info)


PANEL_SCRIPT = """
import streamlit as st
from src.ui import quality_panel
st.session_state.setdefault("auth_user", {"uid": "u1", "role": "reviewer"})
{setup}
quality_panel.render()
"""


def run_panel(setup: str = "") -> AppTest:
    return AppTest.from_string(PANEL_SCRIPT.replace("{setup}", setup), default_timeout=30).run()


def test_panel_asks_to_select_case_when_nothing_selected():
    at = run_panel()
    assert not at.exception
    assert texts(at.info) == ["케이스 목록 탭에서 케이스를 먼저 선택해 주세요."]


@pytest.mark.parametrize("error", [
    PermissionDeniedError("이 케이스를 볼 권한이 없습니다."),
    NotFoundError("케이스를 찾을 수 없습니다."),
])
def test_panel_shows_error_when_case_cannot_be_loaded(monkeypatch, error):
    def fail(case_id, *, actor_uid):
        raise error
    monkeypatch.setattr(cases, "load_case", fail)
    at = run_panel('st.session_state["selected_case_id"] = "case_x"')
    assert not at.exception
    assert texts(at.error) == [str(error)]
    assert not any(b.key == "quality_save" for b in at.button)    # 저장 버튼을 보이지 않는다


def test_panel_shows_error_when_image_cannot_be_loaded(monkeypatch):
    monkeypatch.setattr(cases, "load_case", lambda case_id, *, actor_uid: {"case_id": case_id, "image_id": "img_x"})
    def missing(image_id):
        raise NotFoundError("영상을 찾을 수 없습니다.")
    monkeypatch.setattr(cases, "load_image", missing)
    at = run_panel('st.session_state["selected_case_id"] = "case_x"')
    assert not at.exception
    assert texts(at.error) == ["영상을 찾을 수 없습니다."]


def test_panel_passes_logged_in_uid_to_load_case(monkeypatch):
    seen = {}
    def record(case_id, *, actor_uid):
        seen.update(case_id=case_id, actor_uid=actor_uid)
        return {"case_id": case_id, "image_id": None}
    monkeypatch.setattr(cases, "load_case", record)
    at = run_panel('st.session_state["selected_case_id"] = "case_x"')
    assert seen == {"case_id": "case_x", "actor_uid": "u1"}
    assert texts(at.info) == ["이 케이스에는 점검할 영상이 없습니다."]


def test_panel_shows_error_and_keeps_status_when_save_fails(dev_app, monkeypatch):
    def fail(image_id, result, actor_uid=None):
        raise StorageError("점검 결과를 저장하지 못했습니다. 등록된 영상은 그대로 있습니다.")
    monkeypatch.setattr(cases, "save_quality_check", fail)
    at = select_case(dev_app, "blur")
    choose_case(at, "blur")
    at = at.button(key="quality_save").click().run()
    assert not at.exception
    assert texts(at.error) == ["점검 결과를 저장하지 못했습니다. 등록된 영상은 그대로 있습니다."]
    assert not any(s.startswith("점검 기록을 저장했습니다") for s in texts(at.success))
    assert "img_dev_blur" not in cases._DEV_QUALITY


LIDC_DCM = sorted(Path(__file__).resolve().parents[1].glob("dicom_data/**/*.dcm"))


@pytest.mark.skipif(not LIDC_DCM, reason="dicom_data/에 LIDC-IDRI가 없음 (download_lidc.py로 받기)")
def test_panel_with_large_lidc_image_has_no_small_image_note(monkeypatch):
    """실제 크기(약 2000px)의 LIDC 표시용 영상: 정상 판정, 작은 영상 안내 없음, 미리보기는 축소."""
    from src.dicom_io import to_gray

    gray = to_gray(LIDC_DCM[0].read_bytes())
    monkeypatch.setattr(cases, "load_case",
                        lambda case_id, *, actor_uid: {"case_id": case_id, "image_id": "img_lidc",
                                                       "case_label": "LIDC", "latest_quality_status": "pass"})
    monkeypatch.setattr(cases, "load_image", lambda image_id: gray.copy())
    at = run_panel('st.session_state["selected_case_id"] = "case_lidc"')
    assert not at.exception
    assert qp.SMALL_IMAGE_NOTE not in texts(at.info)
    assert check_quality(gray, DEFAULT_THRESHOLDS)["status"] == "pass"
    assert "팀 기준상 경고 없음 (의학적 판정 아님)" in texts(at.success)
    assert any(f"{gray.shape[1]}×{gray.shape[0]}px" in c for c in texts(at.caption))
    assert max(at.session_state["quality_cache"]["thumbnail"].shape) == qp._THUMBNAIL_SIDE


def test_preview_is_large_enough_for_fullscreen():
    """전체화면은 영상을 원래 픽셀 크기까지만 키운다. 미리보기가 작으면 화면 한쪽에 작게 보인다."""
    assert qp._THUMBNAIL_SIDE >= 1024 and qp._AI_OVERLAY_SIDE >= 1024
    big = np.zeros((2000, 1700), dtype=np.uint8)
    assert max(qp.make_thumbnail(big).shape) == qp._THUMBNAIL_SIDE


def test_panel_draws_preview_at_column_width_in_marked_column(monkeypatch, dev_app):
    """영상 칸에 표시를 넣어 LAYOUT_CSS가 그 칸을 px 너비로 고정하게 하고, 영상은 칸 너비로 그린다.
    (화면을 축소·확대하면 글자와 함께 변하고, 설명은 영상 바로 옆에서 시작한다.)
    st.image에 너비를 숫자로 주면 Streamlit이 영상을 그 크기로 줄여 보내 전체화면에서도 작게 보인다."""
    images, columns = [], []
    real_image, real_columns = qp.st.image, qp.st.columns

    def spy_image(image, *args, **kwargs):
        images.append(kwargs)
        return real_image(image, *args, **kwargs)

    def spy_columns(spec, *args, **kwargs):
        columns.append((spec, kwargs))
        return real_columns(spec, *args, **kwargs)

    monkeypatch.setattr(qp.st, "image", spy_image)
    monkeypatch.setattr(qp.st, "columns", spy_columns)
    at = select_case(dev_app, "normal")
    assert not at.exception
    preview = next(k for k in images if "미리보기" in k.get("caption", ""))
    assert preview.get("use_column_width") is True and "width" not in preview
    assert (qp._IMAGE_INFO_COLUMNS, {"gap": "large"}) in columns
    assert qp._PREVIEW_WIDTH < qp._THUMBNAIL_SIDE
    assert qp._IMAGE_COLUMN_MARK in texts(at.markdown)


def test_panel_layout_css_fixes_image_column_and_centers_only_in_fullscreen(dev_app):
    at = select_case(dev_app, "normal")
    css = qp.LAYOUT_CSS
    assert css in texts(at.markdown)
    assert f"flex: 0 0 {qp._PREVIEW_WIDTH}px" in css                           # 영상 칸을 px 너비로 고정
    assert "span.pacs-quality-image-col" in css and "@media (min-width: 641px)" in css   # 표시한 칸만, 넓은 화면만
    assert 'button[title="Exit fullscreen"]' in css and "justify-content: center" in css  # 전체화면일 때만 가운데
    # 가운데 정렬은 표시가 든 영상 칸 안의 전체화면에만 건다 (영상 뷰어 등 다른 화면의 전체화면은 건드리지 않는다)
    frame_rules = [rule for rule in css.split("}") if "stFullScreenFrame" in rule]
    assert len(frame_rules) == 1
    assert frame_rules[0].strip().startswith('div[data-testid="column"]:has(span.pacs-quality-image-col) ')


def test_preview_cache_is_rebuilt_when_preview_size_changes(dev_app):
    """세션에 둔 예전 크기의 미리보기를 계속 쓰지 않는다 (크기를 바꾼 뒤에도 작은 영상이 보이던 문제)."""
    at = select_case(dev_app, "normal")
    assert qp._THUMBNAIL_SIDE in at.session_state["quality_cache"]["key"]


# --- 기준값 근거·오탐·미탐 재현 스크립트 (#63) -----------------------------------

def _load_threshold_experiment():
    """docs/experiments/는 패키지가 아니라서 파일 경로로 불러온다."""
    path = Path(__file__).resolve().parents[1] / "docs" / "experiments" / "quality_thresholds_experiment.py"
    spec = importlib.util.spec_from_file_location("quality_thresholds_experiment", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def qexp():
    return _load_threshold_experiment()


def test_threshold_experiment_synthetic_table_matches_intended_reasons(qexp):
    # 합성 샘플은 모두 의도한 사유만 받는다: 정상은 오탐 0, 문제 샘플은 미탐 0
    table = qexp.run(None, [0, 1])["synthetic"]["table"]
    assert table["normal"]["false_positive"] == 0
    for name in ("dark", "bright", "low_contrast", "blur"):
        assert table[name]["detected"] == table[name]["n"] == 2
        assert table[name]["false_negative"] == 0
        assert table[name]["extra_reasons"] == {}
    # 잡음 샘플은 점검 대상 밖이라 오탐·미탐을 세지 않고 경고 수만 기록한다
    assert table["gaussian_noise"]["expected"] is None
    assert "false_positive" not in table["gaussian_noise"]


def test_threshold_experiment_main_writes_json_without_lidc(qexp, tmp_path, capsys):
    path = qexp.main(["--skip-lidc", "--seeds", "1", "--out", str(tmp_path)])
    result = json.loads(path.read_text(encoding="utf-8"))
    assert path == tmp_path / "result.json"
    assert "lidc" not in result
    assert result["thresholds"]["version"] == DEFAULT_THRESHOLDS["version"]
    assert result["synthetic"]["seeds"] == [0, 0, 1]
    assert "저장:" in capsys.readouterr().out


def test_threshold_experiment_tally_counts_false_positive_and_negative(qexp):
    clean = qexp._tally([], [[], ["too_dark"], []])
    assert clean["false_positive"] == 1
    blurred = qexp._tally(["possibly_blurry"], [["low_contrast", "possibly_blurry"], []])
    assert (blurred["detected"], blurred["false_negative"]) == (1, 1)
    assert blurred["extra_reasons"] == {"low_contrast": 1}
    assert (clean["flagged"], blurred["flagged"]) == (1, 1)  # 사유와 상관없이 경고가 나온 수


def test_threshold_experiment_degrade_display_changes_metrics(qexp):
    normal = make_samples(0)["normal"]
    before = normal.copy()
    dark = qexp.degrade_display(normal, "dark", 0.5)
    low = qexp.degrade_display(normal, "low_contrast", 0.5)
    assert dark.dtype == np.uint8 and dark.shape == normal.shape
    assert dark.mean() < normal.mean() * 0.6
    assert abs(low.mean() - normal.mean()) < 1 and low.std() < normal.std() * 0.6
    np.testing.assert_array_equal(normal, before)  # 입력 영상은 바뀌지 않는다


def test_threshold_experiment_blur_screen_scales_with_resolution(qexp):
    # 같은 화면 기준 흐림이면 크기가 2배인 영상에 σ도 2배가 적용되어, 512px로 줄인 뒤의 선명도가 비슷하다
    normal = make_samples(0)["normal"]                       # 256px
    large = cv2.resize(normal, (1024, 1024), interpolation=cv2.INTER_LINEAR)
    small_val = qexp.measure_metrics(qexp.blur_screen(qexp.resize_long(normal, 512), 1.0))["laplacian_variance"]
    large_val = qexp.measure_metrics(qexp.blur_screen(large, 1.0))["laplacian_variance"]
    assert large_val == pytest.approx(small_val, rel=0.25)


def test_threshold_experiment_rejects_unknown_degradation(qexp):
    with pytest.raises(ValueError):
        qexp.degrade_display(make_samples(0)["normal"], "noise", 0.5)


def test_threshold_experiment_requires_dicom_files(qexp, tmp_path):
    with pytest.raises(SystemExit):
        qexp.run(tmp_path, [0])


@pytest.mark.skipif(not LIDC_DCM, reason="dicom_data/에 LIDC-IDRI가 없음 (download_lidc.py로 받기)")
def test_threshold_experiment_dicom_darkening_is_undone_by_to_gray(qexp):
    # 문서의 DICOM 한계 근거: 원본 값을 어둡게 해도 to_gray의 백분위 펼치기가 되돌려 밝기가 거의 같다
    from src.dicom_io import to_gray

    data = LIDC_DCM[0].read_bytes()
    original = to_gray(data)
    darkened = to_gray(qexp.degrade_dicom(data, "dark", 0.35))
    assert darkened.shape == original.shape
    assert abs(float(darkened.mean()) - float(original.mean())) < 2.0


def test_threshold_experiment_small_images_reports_both_orders(qexp):
    # #29 답변은 '축소 → 흐림' 순서로 잰 값이라, 두 순서를 모두 기록해야 문서와 답변 수치가 맞는다
    large = cv2.resize(make_samples(0)["normal"], (1024, 1024), interpolation=cv2.INTER_LINEAR)
    row = qexp.e3_small_images([{"gray": large}], [256], [2.0], DEFAULT_THRESHOLDS)["256"]
    assert row["n"] == 1 and row["original_flagged"] == 0
    for order in ("shrink_then_blur", "blur_then_shrink"):
        assert f"{order}_2.0_detected" in row
        assert f"{order}_2.0_max" in row


# ---------------------------------------------------------------------------
# 자동 점검 결과 탭 — AI 촬영 점검 구역 (분할 모델, src/ai/segment.py)
# 모델 추론(segment._predict)을 가짜 확률로 바꿔 끼워, 모델이 설치되지 않은 환경에서도 화면을 확인한다.
# ---------------------------------------------------------------------------
from src.ai import segment  # noqa: E402

AI_NAMES = list(segment.STRUCTURE_LABELS)


def ai_fake_probs(lung_bottom: int = 400, heart: bool = True) -> np.ndarray:
    probs = np.zeros((len(AI_NAMES), 512, 512), np.float32)
    probs[AI_NAMES.index("Right Lung"), 120:lung_bottom, 80:230] = 0.9
    probs[AI_NAMES.index("Left Lung"), 120:lung_bottom, 290:440] = 0.9
    if heart:
        probs[AI_NAMES.index("Heart"), 280:400, 200:340] = 0.9
    return probs


@pytest.fixture
def ai_panel(monkeypatch):
    """케이스 1개가 선택된 자동 점검 탭 + 가짜 AI 모델. state["probs"]를 바꾸면 추론 결과가 바뀐다.

    AI 결과 저장(save_ai_check, A의 함수)은 가짜로 바꿔 state["saved"]에 호출 내용을 모은다.
    state["save_error"]에 예외를 넣으면 저장이 그 예외로 실패한다.
    """
    state = {"probs": ai_fake_probs(), "calls": 0, "saved": [], "save_error": None}

    def save_ai_check(image_id, capture, model, actor_uid=None):
        if state["save_error"] is not None:
            raise state["save_error"]
        state["saved"].append({"image_id": image_id, "capture": capture, "model": model, "actor_uid": actor_uid})
        return f"ai_{len(state['saved'])}"

    monkeypatch.setattr(cases, "save_ai_check", save_ai_check)

    def predict(gray):
        state["calls"] += 1
        return AI_NAMES, state["probs"]

    monkeypatch.setattr(segment, "is_available", lambda: True)
    monkeypatch.setattr(segment, "_predict", predict)
    monkeypatch.setattr(cases, "load_case",
                        lambda case_id, *, actor_uid: {"case_id": case_id, "image_id": f"img_{case_id}",
                                                       "case_label": "AI", "latest_quality_status": "pass",
                                                       "latest_ai_status": "pass"})   # 등록할 때 저장된 AI 점검 결과
    monkeypatch.setattr(cases, "load_image", lambda image_id: make_samples(seed=0)["normal"].copy())
    state["at"] = run_panel('st.session_state["selected_case_id"] = st.session_state.get("pick", "case_a")')
    return state


def test_ai_status_badge_shows_capture_status_and_escapes_unknown_value():
    assert "폐 잘림 없음" in qp.ai_status_badge("pass") and "green" in qp.ai_status_badge("pass")
    assert "확인 필요" in qp.ai_status_badge("review") and "orange" in qp.ai_status_badge("review")
    assert "AI 점검 불가" in qp.ai_status_badge("unavailable")
    assert "<b>" not in qp.ai_status_badge("<b>x</b>")


def test_ai_touch_rows_follow_check_capture_result():
    capture = {"status": "review", "clipped_sides": ["bottom"],
               "border_touch": {"top": 0.0, "bottom": 0.412, "left": 0.0, "right": 0.01}}
    rows = qp.ai_touch_rows(capture)
    assert [row["side"] for row in rows] == ["위쪽", "아래쪽", "왼쪽", "오른쪽"]
    assert rows[1] == {"side": "아래쪽", "touch": "41.2%", "criterion": "3% 미만", "verdict": "⚠️ 잘림 의심"}
    assert rows[3]["touch"] == "1.0%" and rows[3]["verdict"] == "기준 안"
    table = qp.ai_touch_table_markdown(rows)
    assert table.startswith("| 영상의 변 |") and "| 아래쪽 | 41.2% | 3% 미만 | ⚠️ 잘림 의심 |" in table


def test_ai_section_does_not_run_model_until_button_is_pressed(ai_panel):
    at = ai_panel["at"]
    assert not at.exception and ai_panel["calls"] == 0
    assert any("버튼을 누르면 이 영상에 AI 모델을 다시 실행하고 결과를 저장합니다" in c for c in texts(at.caption))
    assert "quality_ai_cache" not in at.session_state and ai_panel["saved"] == []


def test_ai_section_shows_pass_result_after_button(ai_panel):
    at = ai_panel["at"].button(key="quality_ai_run").click().run()
    assert not at.exception and ai_panel["calls"] == 1
    assert "폐가 영상 경계에 닿지 않았습니다 (의학적 판정 아님)." in texts(at.success)
    assert any("폐 잘림 없음" in m for m in texts(at.markdown))
    assert any(m.startswith("| 영상의 변 |") for m in texts(at.markdown))
    assert any("chestx-det-pspnet" in c and segment.SEGMENT_VERSION in c for c in texts(at.caption))
    overlay = at.session_state["quality_ai_cache"]["overlay"]
    assert overlay.ndim == 3 and overlay.shape[2] == 3
    at = at.run()                                    # 다시 그려도 모델을 다시 실행하지 않는다
    assert ai_panel["calls"] == 1 and "폐가 영상 경계에 닿지 않았습니다 (의학적 판정 아님)." in texts(at.success)


def test_ai_section_warns_when_lung_touches_border(ai_panel):
    ai_panel["probs"] = ai_fake_probs(lung_bottom=512)
    at = ai_panel["at"].button(key="quality_ai_run").click().run()
    assert "폐가 영상 아래쪽에서 잘렸을 수 있습니다." in texts(at.warning)
    table = next(m for m in texts(at.markdown) if m.startswith("| 영상의 변 |"))
    assert "⚠️ 잘림 의심" in table


def test_ai_section_shows_unavailable_when_heart_is_not_found(ai_panel):
    ai_panel["probs"] = ai_fake_probs(heart=False)
    at = ai_panel["at"].button(key="quality_ai_run").click().run()
    assert any("AI가 폐나 심장을 찾지 못했습니다" in m and "폐 잘림을 판단하지 않았습니다" in m for m in texts(at.info))
    assert not any(m.startswith("| 영상의 변 |") for m in texts(at.markdown))


def test_ai_section_discards_result_when_another_image_is_selected(ai_panel):
    at = ai_panel["at"].button(key="quality_ai_run").click().run()
    assert at.session_state["quality_ai_cache"]["key"][0] == "img_case_a"
    at.session_state["pick"] = "case_b"
    at = at.run()
    assert "quality_ai_cache" not in at.session_state
    assert any("버튼을 누르면 이 영상에 AI 모델을 다시 실행하고 결과를 저장합니다" in c for c in texts(at.caption))


def test_ai_section_explains_when_libraries_are_not_installed(ai_panel, monkeypatch):
    monkeypatch.setattr(segment, "is_available", lambda: False)
    at = ai_panel["at"].run()
    assert not at.exception
    assert qp.AI_NOT_INSTALLED in texts(at.info)
    assert "quality_ai_run" not in {b.key for b in at.button}
    assert "팀 기준상 경고 없음 (의학적 판정 아님)" in texts(at.success)      # 화질 점검은 그대로 보인다


def test_ai_section_shows_error_when_model_cannot_be_loaded(ai_panel, monkeypatch):
    def broken(gray):
        raise NotFoundError("AI 모델 파일을 불러오지 못했습니다. 인터넷 연결을 확인한 뒤 다시 시도해 주세요.")

    monkeypatch.setattr(segment, "_predict", broken)
    at = ai_panel["at"].button(key="quality_ai_run").click().run()
    assert not at.exception
    assert any("AI 모델 파일을 불러오지 못했습니다" in e for e in texts(at.error))
    assert "quality_ai_cache" not in at.session_state


def test_ai_section_shows_plain_message_for_unexpected_error(ai_panel, monkeypatch):
    """추론 중 torch 오류(메모리 부족 등)가 나도 traceback 대신 안내 문구를 보여 준다 (PR #91 리뷰)."""
    def broken(gray):
        raise RuntimeError("out of memory: secret-path /srv/model")

    monkeypatch.setattr(segment, "_predict", broken)
    at = ai_panel["at"].button(key="quality_ai_run").click().run()
    assert not at.exception
    assert any("예상하지 못한 오류가 발생했습니다" in e for e in texts(at.error))
    assert not any("secret-path" in e for e in texts(at.error))     # 내부 오류 문구는 화면에 내보내지 않는다
    assert "quality_ai_cache" not in at.session_state


# --- AI 촬영 점검 결과 저장 (계약 v2.10: 자동 점검 탭에서 다시 실행하면 save_ai_check로 저장) ---

def test_ai_section_saves_result_when_run_and_shows_saved_status(ai_panel):
    at = ai_panel["at"]
    assert any("저장된 최근 AI 촬영 점검" in m and "폐 잘림 없음" in m for m in texts(at.markdown))   # 케이스의 latest_ai_status
    at = at.button(key="quality_ai_run").click().run()
    assert not at.exception
    assert len(ai_panel["saved"]) == 1
    saved = ai_panel["saved"][0]
    assert saved["image_id"] == "img_case_a" and saved["actor_uid"] == "u1"
    assert saved["capture"]["status"] == "pass" and set(saved["capture"]) >= {"status", "reasons", "clipped_sides", "border_touch"}
    assert saved["model"]["model_name"] == "chestx-det-pspnet" and saved["model"]["segment_version"] == segment.SEGMENT_VERSION
    json.dumps(saved["capture"]), json.dumps(saved["model"])        # 마스크 같은 배열이 섞여 있지 않다
    assert "AI 촬영 점검 결과를 저장했습니다 (ai_1)." in texts(at.success)
    at = at.run()                                                   # 다시 그려도 다시 저장하지 않고, 안내는 한 번만
    assert len(ai_panel["saved"]) == 1
    assert not any("AI 촬영 점검 결과를 저장했습니다" in m for m in texts(at.success))


def test_ai_section_saved_status_follows_new_result(ai_panel):
    """저장된 상태가 '경고 없음'인 케이스에서 다시 실행한 결과가 '확인 필요'면, 저장된 최근 점검도 바뀌어 보인다."""
    ai_panel["probs"] = ai_fake_probs(lung_bottom=512)
    at = ai_panel["at"].button(key="quality_ai_run").click().run()
    assert ai_panel["saved"][0]["capture"]["status"] == "review"
    assert ai_panel["saved"][0]["capture"]["clipped_sides"] == ["bottom"]
    line = next(m for m in texts(at.markdown) if "저장된 최근 AI 촬영 점검" in m)
    assert "확인 필요" in line and "폐 잘림 없음" not in line


def test_ai_section_shows_ai_check_pending_when_case_has_no_saved_result(ai_panel, monkeypatch):
    monkeypatch.setattr(cases, "load_case",
                        lambda case_id, *, actor_uid: {"case_id": case_id, "image_id": f"img_{case_id}",
                                                       "case_label": "AI", "latest_quality_status": "pass"})
    at = run_panel('st.session_state["selected_case_id"] = "case_a"')
    assert any("저장된 최근 AI 촬영 점검" in m and "AI 점검 전" in m for m in texts(at.markdown))


@pytest.mark.parametrize("error, text", [
    (PermissionDeniedError("이 케이스를 볼 권한이 없습니다."), "이 케이스를 볼 권한이 없습니다."),
    (StorageError("AI 점검 결과를 저장하지 못했습니다. 등록된 영상은 그대로 있습니다."), "AI 점검 결과를 저장하지 못했습니다."),
])
def test_ai_section_keeps_result_on_screen_when_save_fails(ai_panel, error, text):
    ai_panel["save_error"] = error
    at = ai_panel["at"].button(key="quality_ai_run").click().run()
    assert not at.exception
    assert any(text in e for e in texts(at.error))
    assert any("화면에서만 확인할 수 있습니다" in w for w in texts(at.warning))
    assert "폐가 영상 경계에 닿지 않았습니다 (의학적 판정 아님)." in texts(at.success)   # 실행한 결과는 그대로 보여 준다
    line = next(m for m in texts(at.markdown) if "저장된 최근 AI 촬영 점검" in m)
    assert "폐 잘림 없음" in line                                     # 저장된 상태는 예전 것 그대로


def test_ai_section_does_not_save_when_model_fails(ai_panel, monkeypatch):
    def broken(gray):
        raise RuntimeError("out of memory")

    monkeypatch.setattr(segment, "_predict", broken)
    at = ai_panel["at"].button(key="quality_ai_run").click().run()
    assert not at.exception and ai_panel["saved"] == []


def test_save_ai_result_returns_id_or_error_without_raising(monkeypatch):
    result = {"capture": {"status": "pass"}, "model": {"model_name": "m"}}
    calls = []
    monkeypatch.setattr(cases, "save_ai_check", lambda *args, **kwargs: calls.append((args, kwargs)) or "ai_x")
    assert qp.save_ai_result("img", result, "u1") == {"saved": "ai_x", "save_error": None}
    assert calls == [(("img", {"status": "pass"}, {"model_name": "m"}), {"actor_uid": "u1"})]
    error = ValidationError("AI 점검 결과 형식이 올바르지 않습니다.")

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(cases, "save_ai_check", fail)
    assert qp.save_ai_result("img", result, "u1") == {"saved": None, "save_error": error}


def test_saved_ai_badge_uses_same_words_as_result_and_marks_pending():
    assert "AI 점검 전" in qp.saved_ai_badge(None)
    assert "폐 잘림 없음" in qp.saved_ai_badge("pass") and "경고 없음" not in qp.saved_ai_badge("pass")
    assert "확인 필요" in qp.saved_ai_badge("review") and "AI 점검 불가" in qp.saved_ai_badge("unavailable")
    assert "<b>" not in qp.saved_ai_badge("<b>x</b>")
