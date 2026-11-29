"""Median 비교 실험 재현 스크립트 테스트 (이슈 #72)."""

from copy import deepcopy

import numpy as np

from docs.experiments.median_experiment import CONFIG, measure, run, tables_markdown


def test_median_experiment_config_covers_required_conditions_and_parameters():
    assert len(CONFIG["conditions"]) >= 3
    assert "salt_pepper" in CONFIG["conditions"]
    assert len(CONFIG["kernel_sizes"]) >= 2
    assert all(size >= 3 and size % 2 == 1 for size in CONFIG["kernel_sizes"])
    assert len(CONFIG["rois"]) >= 1


def test_measure_records_roi_histogram_and_reference_error():
    reference = np.full((64, 64), 128, dtype=np.uint8)
    gray = reference.copy()
    gray[20, 20] = 0
    gray[30, 30] = 255
    roi = {"center": {"x": 8, "y": 8, "width": 48, "height": 48}}

    result = measure(gray, reference, rois=roi)

    stats = result["rois"]["center"]
    assert stats["histogram_sum"] == stats["pixel_count"] == 48 * 48
    assert len(stats["histogram"]) == 256
    assert result["mae_to_reference"] > 0
    assert result["changed_pixel_ratio"] > 0


def test_run_is_reproducible_and_does_not_mutate_config():
    original_config = deepcopy(CONFIG)

    first = run()
    second = run()

    assert first == second
    assert CONFIG == original_config
    assert set(first["conditions"]) == set(CONFIG["conditions"])
    for entry in first["conditions"].values():
        assert len(entry["runs"]) == len(CONFIG["kernel_sizes"])


def test_tables_markdown_contains_conditions_kernels_and_roi_coordinates():
    markdown = tables_markdown(run())

    for condition in CONFIG["conditions"]:
        assert condition in markdown
    for kernel_size in CONFIG["kernel_sizes"]:
        assert f"{kernel_size}x{kernel_size}" in markdown
    for roi in CONFIG["rois"].values():
        assert f'x={roi["x"]}, y={roi["y"]}' in markdown
