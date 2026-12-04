"""AI 분할·촬영 점검 테스트 (C 소유, src/ai/segment.py).

- 규칙 테스트: 모델 없이 돈다. 모델 추론(`_predict`)을 가짜 확률로 바꿔 끼워 나머지 과정을 확인한다.
- 모델 테스트: torch·torchxrayvision이 설치되어 있고 `dicom_data/`에 LIDC-IDRI 23장이 있을 때만 돈다
  (없으면 건너뜀). 처음 실행하면 모델 가중치 273MB를 내려받는다.
"""

import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

from src.ai import segment
from src.errors import NotFoundError, ValidationError

LIDC_DCM = sorted(Path(__file__).resolve().parents[1].glob("dicom_data/**/*.dcm"))
needs_model = pytest.mark.skipif(
    not segment.is_available() or len(LIDC_DCM) < 23,
    reason="torch·torchxrayvision 설치와 dicom_data/의 LIDC-IDRI 23장이 필요함",
)
FRONTAL_INDEX = 2    # LIDC-IDRI-0002, 정면, 세로가 더 긴 영상 (1721×2007)
LATERAL_INDEX = 4    # LIDC-IDRI-0003의 측면 영상

NAMES = list(segment.STRUCTURE_LABELS)   # 모델이 돌려주는 구조 14개


def fake_probs(lung_rows=(120, 400), heart: bool = True) -> np.ndarray:
    """정면 흉부처럼 보이는 가짜 확률 (14, 512, 512). 폐 2개와 심장만 채운다."""
    probs = np.zeros((len(NAMES), 512, 512), np.float32)
    top, bottom = lung_rows
    probs[NAMES.index("Right Lung"), top:bottom, 80:230] = 0.9     # 영상의 왼쪽 = 환자의 오른쪽
    probs[NAMES.index("Left Lung"), top:bottom, 290:440] = 0.9
    if heart:
        probs[NAMES.index("Heart"), 280:400, 200:340] = 0.9
    return probs


@pytest.fixture
def fake_model(monkeypatch):
    """모델 추론을 가짜 확률로 바꾼다. 반환한 dict의 "probs"를 바꾸면 다음 추론 결과가 바뀐다."""
    state = {"probs": fake_probs()}
    monkeypatch.setattr(segment, "_predict", lambda gray: (NAMES, state["probs"]))
    return state


def lung_result(lung: np.ndarray, confidence: str = "ok") -> dict:
    return {"masks": {"Left Lung": lung, "Right Lung": np.zeros_like(lung)}, "confidence": confidence}


# ---------------------------------------------------------------------------
# 입력 검사
# ---------------------------------------------------------------------------
BAD_INPUTS = [None, np.zeros((4, 4, 3), np.uint8), np.zeros((4, 4), np.float32), np.zeros((0, 4), np.uint8)]


@pytest.mark.parametrize("bad", BAD_INPUTS)
def test_segment_chest_rejects_bad_input(bad):
    with pytest.raises(ValidationError):
        segment.segment_chest(bad)


@pytest.mark.parametrize("bad", BAD_INPUTS)
def test_draw_overlay_rejects_bad_input(bad):
    with pytest.raises(ValidationError):
        segment.draw_overlay(bad, {})


def test_segment_chest_raises_not_found_when_libraries_missing(monkeypatch):
    monkeypatch.setattr(segment, "is_available", lambda: False)
    segment._load_model.cache_clear()
    try:
        with pytest.raises(NotFoundError, match="설치되어 있지 않습니다"):
            segment.segment_chest(np.zeros((64, 64), np.uint8))
    finally:
        segment._load_model.cache_clear()


# ---------------------------------------------------------------------------
# 분할 결과 만들기 (가짜 모델)
# ---------------------------------------------------------------------------
def test_segment_chest_returns_masks_at_input_size_without_changing_input(fake_model):
    gray = np.full((300, 400), 120, np.uint8)          # 정사각형이 아닌 영상
    before = gray.copy()
    result = segment.segment_chest(gray)
    assert np.array_equal(gray, before)
    assert list(result["masks"]) == NAMES
    assert all(mask.shape == gray.shape and mask.dtype == bool for mask in result["masks"].values())
    assert result["confidence"] == "ok" and result["confidence_reasons"] == []
    assert result["area_fraction"]["Left Lung"] == pytest.approx(150 * 280 / 512 ** 2, abs=0.01)
    assert result["area_fraction"]["Spine"] == 0.0
    json.dumps({key: result[key] for key in ("area_fraction", "confidence", "confidence_reasons", "model")})


def test_segment_chest_keeps_only_largest_piece(fake_model):
    fake_model["probs"][NAMES.index("Heart"), 10:20, 10:20] = 0.9     # 떨어진 작은 조각
    heart = segment.segment_chest(np.zeros((512, 512), np.uint8))["masks"]["Heart"]
    assert heart[300, 250] and not heart[15, 15]


def test_segment_chest_marks_low_confidence_when_heart_is_missing(fake_model):
    fake_model["probs"] = fake_probs(heart=False)
    result = segment.segment_chest(np.zeros((512, 512), np.uint8))
    assert result["confidence"] == "low" and "심장" in result["confidence_reasons"][0]
    assert segment.check_capture(result)["status"] == "unavailable"


def test_probability_equal_to_threshold_is_not_in_mask(fake_model):
    fake_model["probs"] = np.full((len(NAMES), 512, 512), segment.CONFIG["threshold"], np.float32)
    result = segment.segment_chest(np.zeros((64, 64), np.uint8))
    assert not any(mask.any() for mask in result["masks"].values())


def test_confidence_rule():
    ok = {"Heart": 0.06, "Left Lung": 0.15, "Right Lung": 0.15}
    assert segment._confidence(ok) == ("ok", [])
    level, reasons = segment._confidence({**ok, "Heart": 0.0})
    assert level == "low" and "심장" in reasons[0]
    level, reasons = segment._confidence({**ok, "Left Lung": 0.01})
    assert level == "low" and "왼쪽 폐" in reasons[0]


def test_largest_piece_and_lung_roi():
    mask = np.zeros((20, 20), bool)
    mask[2:10, 2:10] = True          # 큰 덩어리
    mask[15:17, 15:17] = True        # 작은 조각
    kept = segment._largest_piece(mask)
    assert kept[5, 5] and not kept[15, 15]
    empty = np.zeros((20, 20), bool)
    assert segment.lung_roi({"Left Lung": empty, "Right Lung": empty}) is None
    assert segment.lung_roi({"Left Lung": kept, "Right Lung": empty}) == {"x": 2, "y": 2, "width": 8, "height": 8}


# ---------------------------------------------------------------------------
# 윤곽선 그리기
# ---------------------------------------------------------------------------
def test_draw_overlay_draws_contours_in_structure_colors(fake_model):
    gray = np.full((512, 512), 100, np.uint8)
    before = gray.copy()
    masks = segment.segment_chest(gray)["masks"]
    overlay = segment.draw_overlay(gray, masks)
    assert overlay.shape == (512, 512, 3) and overlay.dtype == np.uint8
    assert np.array_equal(gray, before)
    for name in segment.CONFIG["default_structures"]:
        assert (overlay == np.array(segment.STRUCTURE_COLORS[name], np.uint8)).all(axis=2).any()
    assert tuple(overlay[5, 5]) == (100, 100, 100)        # 구조가 없는 곳은 원본 그대로
    only_heart = segment.draw_overlay(gray, masks, structures=["Heart"])
    assert not (only_heart == np.array(segment.STRUCTURE_COLORS["Left Lung"], np.uint8)).all(axis=2).any()


def test_draw_overlay_rejects_unknown_structure(fake_model):
    gray = np.zeros((64, 64), np.uint8)
    with pytest.raises(ValidationError, match="알 수 없는 구조"):
        segment.draw_overlay(gray, segment.segment_chest(gray)["masks"], structures=["Liver"])


# ---------------------------------------------------------------------------
# 촬영 점검 규칙 (폐 잘림)
# ---------------------------------------------------------------------------
def test_check_capture_passes_when_lung_is_inside():
    inside = np.zeros((200, 200), bool)
    inside[50:150, 50:150] = True
    checked = segment.check_capture(lung_result(inside))
    assert checked["status"] == "pass" and checked["reasons"] == [] and checked["clipped_sides"] == []
    assert checked["border_touch"] == {"top": 0.0, "bottom": 0.0, "left": 0.0, "right": 0.0}


def test_check_capture_reports_side_where_lung_touches_border():
    cut = np.zeros((200, 200), bool)
    cut[100:200, 50:150] = True                      # 아래 경계에 닿음
    checked = segment.check_capture(lung_result(cut))
    assert checked["status"] == "review" and checked["clipped_sides"] == ["bottom"]
    assert checked["reasons"] == ["폐가 영상 아래쪽에서 잘렸을 수 있습니다."]
    assert checked["border_touch"]["bottom"] == pytest.approx(0.5)


def test_check_capture_lists_sides_in_fixed_order():
    corner = np.zeros((200, 200), bool)
    corner[0:100, 100:200] = True                    # 위와 오른쪽 경계에 닿음
    assert segment.check_capture(lung_result(corner))["clipped_sides"] == ["top", "right"]


def test_check_capture_ignores_touch_shorter_than_limit():
    speck = np.zeros((200, 200), bool)
    speck[198:200, 0:3] = True                       # 경계에 닿은 길이가 3% 미만
    assert segment.check_capture(lung_result(speck))["status"] == "pass"
    edge = np.zeros((200, 200), bool)
    edge[198:200, 50:56] = True                      # 정확히 3% (기준과 같으면 잘림으로 본다)
    assert segment.check_capture(lung_result(edge))["clipped_sides"] == ["bottom"]


def test_check_capture_does_not_judge_low_confidence_result():
    cut = np.zeros((200, 200), bool)
    cut[100:200, 50:150] = True
    checked = segment.check_capture(lung_result(cut, confidence="low"))
    assert checked["status"] == "unavailable" and checked["clipped_sides"] == []
    assert "찾지 못했습니다" in checked["reasons"][0]


def test_model_info_has_settings_and_is_json_serializable():
    info = segment.model_info()
    assert info["model_name"] == "chestx-det-pspnet" and info["segment_version"] == segment.SEGMENT_VERSION
    json.dumps(info)


# ---------------------------------------------------------------------------
# 실험 스크립트의 영상 준비 함수 (docs/experiments/ai_capture_check_experiment.py)
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def experiment():
    path = Path(__file__).resolve().parents[1] / "docs" / "experiments" / "ai_capture_check_experiment.py"
    spec = importlib.util.spec_from_file_location("ai_capture_check_experiment", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_experiment_dice(experiment):
    a = np.zeros((10, 10), bool)
    a[:, :5] = True
    b = np.zeros((10, 10), bool)
    b[:, :10] = True
    assert experiment.dice(a, a) == 1.0
    assert experiment.dice(a, b) == pytest.approx(2 * 50 / 150)
    assert experiment.dice(a, ~b) == 0.0
    assert experiment.dice(~b, ~b) == 1.0          # 둘 다 비어 있으면 같은 결과로 본다


def test_experiment_cut_lung_removes_given_fraction_of_lung_box(experiment):
    gray = np.arange(100 * 200, dtype=np.uint32).reshape(100, 200).astype(np.uint8)
    before = gray.copy()
    roi = {"x": 40, "y": 20, "width": 101, "height": 61}       # 폐 사각형: x 40~140, y 20~80
    assert experiment.cut_lung(gray, roi, "top", 0.1).shape == (100 - 26, 200)      # 20 + 60 × 0.1
    assert experiment.cut_lung(gray, roi, "bottom", 0.1).shape == (74, 200)         # 80 - 60 × 0.1
    assert experiment.cut_lung(gray, roi, "left", 0.2).shape == (100, 200 - 60)     # 40 + 100 × 0.2
    assert experiment.cut_lung(gray, roi, "right", 0.2).shape == (100, 120)         # 140 - 100 × 0.2
    assert np.array_equal(gray, before)
    with pytest.raises(ValueError):
        experiment.cut_lung(gray, roi, "front", 0.1)


def test_experiment_control_cut_keeps_whole_lung_box(experiment):
    gray = np.zeros((100, 200), np.uint8)
    roi = {"x": 40, "y": 20, "width": 101, "height": 61}
    assert experiment.cut_lung(gray, roi, "top", None).shape == (90, 200)       # 위 여백 20의 절반만 자름
    assert experiment.cut_lung(gray, roi, "bottom", None).shape == (90, 200)    # 폐 아래 끝(80)과 영상 끝 사이의 중간
    assert experiment.cut_lung(gray, roi, "left", None).shape == (100, 180)
    assert experiment.cut_lung(gray, roi, "right", None).shape == (100, 170)


def test_experiment_pad_square_centers_image(experiment):
    gray = np.full((40, 100), 200, np.uint8)
    padded, top, left = experiment.pad_square(gray)
    assert padded.shape == (100, 100) and (top, left) == (30, 0)
    assert np.array_equal(padded[30:70], gray) and padded[:30].max() == 0


def test_experiment_frontal_list_has_twelve_files(experiment):
    assert len(set(experiment.CONFIG["frontal_files"])) == 12


# ---------------------------------------------------------------------------
# 실제 모델 (LIDC-IDRI, 설치·데이터가 있을 때만)
# ---------------------------------------------------------------------------
def lidc_gray(index: int) -> np.ndarray:
    from src.dicom_io import to_gray

    return to_gray(LIDC_DCM[index].read_bytes())


@pytest.fixture(scope="module")
def frontal():
    gray = lidc_gray(FRONTAL_INDEX)
    return gray, segment.segment_chest(gray)


@needs_model
def test_model_finds_lungs_and_heart_on_frontal_image(frontal):
    gray, result = frontal
    assert len(result["masks"]) == 14
    assert all(mask.shape == gray.shape and mask.dtype == bool for mask in result["masks"].values())
    assert result["confidence"] == "ok"
    assert result["area_fraction"]["Heart"] > 0.05
    assert min(result["area_fraction"]["Left Lung"], result["area_fraction"]["Right Lung"]) > 0.1
    roi = segment.lung_roi(result["masks"])
    assert 0 <= roi["x"] and roi["x"] + roi["width"] <= gray.shape[1]
    assert segment.check_capture(result)["status"] == "pass"


@needs_model
def test_model_gives_same_result_for_same_image(frontal):
    gray, first = frontal
    second = segment.segment_chest(gray)
    assert all(np.array_equal(first["masks"][name], second["masks"][name]) for name in first["masks"])


@needs_model
def test_model_capture_check_flags_cropped_lung(frontal):
    gray, result = frontal
    lung = segment.lung_roi(result["masks"])
    cropped = np.ascontiguousarray(gray[: lung["y"] + round(lung["height"] * 0.9)])   # 폐 아래 10%를 잘라 냄
    checked = segment.check_capture(segment.segment_chest(cropped))
    assert checked["status"] == "review" and checked["clipped_sides"] == ["bottom"]


@needs_model
def test_model_capture_check_is_unavailable_on_lateral_image():
    assert segment.check_capture(segment.segment_chest(lidc_gray(LATERAL_INDEX)))["status"] == "unavailable"
