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


# ---------------------------------------------------------------------------
# 새 영상 검증 실험의 준비·집계 함수 (docs/experiments/heldout_validation_experiment.py, #97)
# 실제 자료(검증용 LIDC, Montgomery)와 모델 없이, 합성 샘플과 가짜 모델로 계산 과정만 확인한다.
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def heldout():
    path = Path(__file__).resolve().parents[1] / "docs" / "experiments" / "heldout_validation_experiment.py"
    spec = importlib.util.spec_from_file_location("heldout_validation_experiment", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _samples() -> dict:
    from sample_data.generate_samples import make_samples
    return make_samples(seed=0)


def _write_montgomery(base: Path, name: str, gray: np.ndarray, masks: dict) -> None:
    """Montgomery와 같은 폴더 구조로 영상 1장과 정답 3종을 쓴다. leftMask는 영상의 왼쪽(환자의 오른쪽 폐)이다."""
    import cv2
    folders = {"CXR_png": gray, "ManualMask/leftMask": masks["Right Lung"], "ManualMask/rightMask": masks["Left Lung"],
               "heart_physionet/v1/mgmy_masks": masks["Heart"]}
    for folder, image in folders.items():
        (base / folder).mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(base / folder / name), image if image.dtype == np.uint8 else image.astype(np.uint8) * 255)


def test_heldout_wilson_interval_is_not_zero_width_for_zero_count(heldout):
    assert heldout.wilson(0, 0) == [0.0, 0.0]
    low, high = heldout.wilson(0, 114)
    assert low == 0.0 and 0.02 < high < 0.05          # 0건이어도 위쪽 한계는 0이 아니다
    low, high = heldout.wilson(114, 114)
    assert 0.95 < low < 1.0 and high == 1.0


def test_heldout_iou(heldout):
    a = np.zeros((4, 4), bool)
    a[:2] = True
    b = np.zeros((4, 4), bool)
    b[1:3] = True
    assert heldout.iou(a, a) == 1.0 and heldout.iou(a, ~a) == 0.0
    assert heldout.iou(a, b) == pytest.approx(1 / 3)
    assert heldout.iou(np.zeros((4, 4), bool), np.zeros((4, 4), bool)) == 1.0


def test_heldout_labels_cover_114_images_without_overlap(heldout):
    labels = heldout.CONFIG["labels"]
    assert {kind: len(names) for kind, names in labels.items()} == {"lateral": 41, "bone": 11, "soft": 11}
    listed = [name for names in labels.values() for name in names]
    assert len(listed) == len(set(listed))
    assert heldout.kind_of(labels["bone"][0]) == "bone" and heldout.kind_of(labels["soft"][0]) == "soft"
    assert heldout.kind_of("LIDC-IDRI-0013/00000001.dcm") == "frontal"     # 목록에 없으면 정면


def test_heldout_pick_series_skips_development_patients_and_repeats(heldout):
    series = [{"PatientID": p, "SeriesInstanceUID": str(i)} for i, p in enumerate(["A", "B", "B", "C", "D", "E"])]
    picked = heldout.pick_heldout_series(series, dev_patients={"A", "D"}, count=2)
    assert [(s["PatientID"], s["SeriesInstanceUID"]) for s in picked] == [("B", "1"), ("C", "3")]
    assert [s["PatientID"] for s in heldout.pick_heldout_series(series, {"A"}, 10)] == ["B", "C", "D", "E"]
    assert heldout.pick_heldout_series([], set(), 5) == []


def test_heldout_montgomery_files_need_image_and_all_three_masks(heldout, fake_model, tmp_path):
    gray = _samples()["normal"]
    masks = segment.segment_chest(gray)["masks"]
    _write_montgomery(tmp_path, "MCUCXR_0001_0.png", gray, masks)
    _write_montgomery(tmp_path, "MCUCXR_0002_1.png", gray, masks)
    _write_montgomery(tmp_path, "MCUCXR_0003_0.png", gray, masks)
    (tmp_path / "heart_physionet/v1/mgmy_masks/MCUCXR_0003_0.png").unlink()   # 심장 정답이 없는 영상은 뺀다
    files = heldout.montgomery_files(tmp_path)
    assert [row["name"] for row in files] == ["MCUCXR_0001_0.png", "MCUCXR_0002_1.png"]
    assert [row["abnormal"] for row in files] == [False, True]               # 파일 이름 끝 _1이 이상 소견
    assert len(heldout.montgomery_files(tmp_path, limit=1)) == 1
    assert heldout.montgomery_files(tmp_path / "missing") == []


def test_heldout_read_mask_resizes_to_image_shape(heldout, tmp_path):
    import cv2
    mask = np.zeros((40, 60), np.uint8)
    mask[10:30, 20:40] = 255
    cv2.imwrite(str(tmp_path / "m.png"), mask)
    same = heldout.read_mask(tmp_path / "m.png", (40, 60))
    assert same.dtype == bool and same.sum() == 400
    bigger = heldout.read_mask(tmp_path / "m.png", (80, 120))
    assert bigger.shape == (80, 120) and bigger.sum() == 1600


def test_heldout_quality_counts_false_positives_and_blur_detection(heldout):
    samples = _samples()
    images = [("p1/a.dcm", "p1", "frontal", samples["normal"]), ("p1/b.dcm", "p1", "lateral", samples["blur"]),
              ("p2/a.dcm", "p2", "frontal", samples["normal"])]
    result = heldout.h1_quality_heldout(iter(images))
    assert result["images"] == 3 and result["patients"] == 2
    wrong = result["original_false_positive"]
    assert wrong["count"] == 1 and wrong["of"] == 3 and wrong["by_reason"] == {"possibly_blurry": 1}
    assert wrong["patients_with_any"] == 1 and wrong["flagged"][0]["name"] == "p1/b.dcm"
    assert wrong["by_kind"] == {"frontal": {"n": 2, "flagged": 0}, "lateral": {"n": 1, "flagged": 1}}
    assert result["blur_detected"]["3.0"]["count"] == 3                       # 화면 기준 3px 흐림은 모두 잡는다
    assert set(result["degradations"]) == set(heldout.CONFIG["degradations"])


def test_heldout_ai_counts_by_kind_and_sends_low_confidence_to_unavailable(heldout, fake_model, monkeypatch):
    gray = _samples()["normal"]
    with_heart, without_heart = fake_probs(), fake_probs(heart=False)

    def predict(image):                      # 영상 종류를 밝기 평균으로 구분해 심장이 없는 결과를 돌려준다
        return NAMES, (without_heart if image.mean() > 200 else with_heart)

    monkeypatch.setattr(segment, "_predict", predict)
    images = [("p1/a.dcm", "p1", "frontal", gray), ("p1/b.dcm", "p1", "lateral", np.full_like(gray, 255)),
              ("p2/a.dcm", "p2", "soft", gray)]
    result = heldout.h2_ai_heldout(iter(images), skip_clipping=True)
    assert result["by_kind"]["frontal"]["confidence_ok"] == 1 and result["by_kind"]["lateral"]["confidence_ok"] == 0
    assert result["frontal_group_found"]["count"] == 2 and result["frontal_group_found"]["of"] == 2
    assert result["other_group_sent_to_unavailable"]["count"] == 1 and result["unexpected"] == []
    assert result["clipping"] is None and result["original_capture_false_positive"]["count"] == 0


def test_heldout_ai_clipping_table_has_four_sides_per_frontal_image(heldout, fake_model):
    result = heldout.h2_ai_heldout(iter([("p1/a.dcm", "p1", "frontal", _samples()["normal"])]), skip_clipping=False)
    clipping = result["clipping"]
    assert clipping["n_images"] == 1 and clipping["control_false_positive"]["of"] == 4
    for level in heldout.CONFIG["clip_levels"]:
        row = clipping["by_level"][str(level)]
        assert row["hit"]["of"] == 4 and row["hit"]["count"] + row["unavailable"] + row["passed"] <= 4


def test_heldout_accuracy_compares_with_truth_masks_and_true_clipping(heldout, fake_model, tmp_path):
    gray = _samples()["normal"]
    masks = segment.segment_chest(gray)["masks"]
    _write_montgomery(tmp_path, "MCUCXR_0001_0.png", gray, masks)            # 정답 = 예측
    clipped = {name: mask.copy() for name, mask in masks.items()}
    clipped["Right Lung"][-40:, 40:115] = True                               # 정답 폐가 영상 아래쪽 경계에 닿는다
    _write_montgomery(tmp_path, "MCUCXR_0002_1.png", gray, clipped)

    result = heldout.h3_external_accuracy(heldout.montgomery_files(tmp_path))
    assert result["images"] == 2 and result["normal"]["n"] == 1 and result["abnormal"]["n"] == 1
    assert result["normal"]["dice_lungs"]["mean"] == 1.0 and result["normal"]["dice_heart"]["mean"] == 1.0
    assert result["abnormal"]["dice_lungs"]["mean"] < 1.0
    assert result["dice_swapped_mean"] == 0.0                                # 좌우를 바꿔 짝지으면 겹치지 않는다
    truth = result["clipping_vs_truth"]
    assert truth["images_truly_clipped"] == 1 and truth["images_flagged"] == 0 and truth["side_missed"] == 1
    assert truth["missed"][0]["name"] == "MCUCXR_0002_1.png" and truth["missed"][0]["truth_clipped"] == ["bottom"]
    assert truth["images_not_clipped_but_flagged"] == 0


def test_heldout_main_writes_json_even_when_data_is_missing(heldout, tmp_path, monkeypatch, capsys):
    for key in ("heldout_dir", "montgomery_dir"):
        monkeypatch.setitem(heldout.CONFIG, key, str(tmp_path / "missing"))
    monkeypatch.setitem(heldout.CONFIG, "out_dir", str(tmp_path / "out"))
    path = heldout.main(["--skip-ai"])
    saved = json.loads(path.read_text())
    assert "h1_heldout" not in saved and "h3_external" not in saved and saved["config"]["checker_version"]
    assert "저장:" in capsys.readouterr().out
