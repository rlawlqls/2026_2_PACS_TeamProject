"""Median 필터 비교 실험 재현 스크립트 (D, TEAM_CONTRACT §8.5).

실행: 저장소 루트에서 ``python docs/experiments/median_experiment.py``
결과: ``data/experiments/median/`` 아래 JSON, Markdown 표, 비교 그림을 만든다.
생성 결과는 재현 자료이며 ``data/``는 Git에 커밋하지 않는다.
"""

import json
import math
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from sample_data.generate_samples import make_samples  # noqa: E402
from src.processing.median import apply_median  # noqa: E402
from src.processing.roi import get_roi_stats  # noqa: E402


CONFIG = {
    "seed": 0,
    "conditions": ["normal", "salt_pepper", "gaussian_noise", "blur"],
    "kernel_sizes": [3, 5, 7, 9],
    "rois": {
        "lung": {"x": 60, "y": 90, "width": 44, "height": 76},
        "flat": {"x": 116, "y": 30, "width": 24, "height": 40},
    },
    "out_dir": "data/experiments/median",
}


def _psnr(gray: np.ndarray, reference: np.ndarray) -> float | None:
    """기준 영상과 같은 경우 ``None``, 아니면 PSNR(dB)을 반환한다."""
    difference = gray.astype(np.float64) - reference.astype(np.float64)
    mse = float(np.mean(difference * difference))
    if mse == 0.0:
        return None
    return float(20.0 * math.log10(255.0 / math.sqrt(mse)))


def measure(gray: np.ndarray, reference: np.ndarray, *, rois: dict | None = None) -> dict:
    """영상 전체와 ROI 통계, 깨끗한 기준 영상 대비 오차를 기록한다."""
    selected_rois = CONFIG["rois"] if rois is None else rois
    absolute_error = np.abs(gray.astype(np.int16) - reference.astype(np.int16))
    roi_results = {}
    for name, roi in selected_rois.items():
        stats = get_roi_stats(gray, roi)
        roi_results[name] = {
            "roi": stats["roi"],
            "mean": stats["mean"],
            "variance": stats["variance"],
            "std": stats["std"],
            "min": stats["min"],
            "max": stats["max"],
            "histogram": stats["histogram"],
            "histogram_sum": int(sum(stats["histogram"])),
            "histogram_used_bins": int(np.count_nonzero(stats["histogram"])),
            "pixel_count": stats["pixel_count"],
        }
    return {
        "mean": float(np.mean(gray)),
        "variance": float(np.var(gray)),
        "std": float(np.std(gray)),
        "mae_to_reference": float(np.mean(absolute_error)),
        "max_error_to_reference": int(np.max(absolute_error)),
        "psnr_to_reference": _psnr(gray, reference),
        "changed_pixel_ratio": float(np.mean(gray != reference)),
        "extreme_pixel_ratio": float(np.mean((gray == 0) | (gray == 255))),
        "laplacian_variance": float(cv2.Laplacian(gray, cv2.CV_64F).var()),
        "rois": roi_results,
    }


def run() -> dict:
    """CONFIG 전체 조합을 실행하고 JSON 직렬화 가능한 결과를 반환한다."""
    samples = make_samples(seed=CONFIG["seed"])
    reference = samples["normal"]
    result = {
        "config": CONFIG,
        "environment": {
            "python": sys.version.split()[0],
            "numpy": np.__version__,
            "opencv": cv2.__version__,
        },
        "reference": "normal",
        "conditions": {},
    }
    for name in CONFIG["conditions"]:
        gray = samples[name]
        entry = {"before": measure(gray, reference), "runs": []}
        for kernel_size in CONFIG["kernel_sizes"]:
            processed = apply_median(gray, kernel_size=kernel_size)
            entry["runs"].append(
                {"kernel_size": kernel_size, **measure(processed, reference)}
            )
        result["conditions"][name] = entry
    return result


def save_figures(out_dir: Path) -> list[Path]:
    """조건별 입력과 커널별 결과를 한 장의 비교 PNG로 저장한다."""
    samples = make_samples(seed=CONFIG["seed"])
    rows = []
    for name in CONFIG["conditions"]:
        gray = samples[name]
        tiles = [gray]
        tiles.extend(apply_median(gray, kernel_size=size) for size in CONFIG["kernel_sizes"])
        row = cv2.cvtColor(np.hstack(tiles), cv2.COLOR_GRAY2BGR)
        for roi in CONFIG["rois"].values():
            cv2.rectangle(
                row,
                (roi["x"], roi["y"]),
                (roi["x"] + roi["width"] - 1, roi["y"] + roi["height"] - 1),
                (32, 176, 255),
                1,
            )
        rows.append(row)
    path = out_dir / "compare_kernel_sizes.png"
    ok, encoded = cv2.imencode(".png", np.vstack(rows))
    if not ok:
        raise RuntimeError(f"비교 그림을 PNG로 만들지 못했습니다: {path.name}")
    path.write_bytes(encoded.tobytes())
    return [path]


def _fmt_psnr(value: float | None) -> str:
    return "동일" if value is None else f"{value:.1f}"


def tables_markdown(result: dict) -> str:
    """보고서에 옮길 조건·커널 비교표와 ROI 통계표를 만든다."""
    lines = [
        "### 조건 × 커널 비교",
        "",
        "| 조건 | 설정 | 평균 | std | 기준 대비 MAE | PSNR(dB) | 변경 픽셀 | 0·255 비율 | 선명도 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, entry in result["conditions"].items():
        items = [("원본", entry["before"])]
        items.extend((f'{run_item["kernel_size"]}x{run_item["kernel_size"]}', run_item)
                     for run_item in entry["runs"])
        for label, item in items:
            lines.append(
                f'| {name} | {label} | {item["mean"]:.1f} | {item["std"]:.1f} | '
                f'{item["mae_to_reference"]:.2f} | {_fmt_psnr(item["psnr_to_reference"])} | '
                f'{item["changed_pixel_ratio"] * 100:.1f}% | '
                f'{item["extreme_pixel_ratio"] * 100:.1f}% | {item["laplacian_variance"]:.0f} |'
            )

    lines += [
        "",
        "### ROI 통계 (기본 커널 5x5)",
        "",
        "| 조건 | ROI | 좌표·크기 | 평균 (전 → 후) | 분산 (전 → 후) | 히스토그램 사용 bin (전 → 후) | 히스토그램 합계 |",
        "|---|---|---|---|---|---|---:|",
    ]
    for name, entry in result["conditions"].items():
        default = next(item for item in entry["runs"] if item["kernel_size"] == 5)
        for roi_name, roi in CONFIG["rois"].items():
            before = entry["before"]["rois"][roi_name]
            after = default["rois"][roi_name]
            lines.append(
                f'| {name} | {roi_name} | x={roi["x"]}, y={roi["y"]}, '
                f'{roi["width"]}x{roi["height"]} | {before["mean"]:.1f} → {after["mean"]:.1f} | '
                f'{before["variance"]:.1f} → {after["variance"]:.1f} | '
                f'{before["histogram_used_bins"]} → {after["histogram_used_bins"]} | '
                f'{after["histogram_sum"]} |'
            )
    return "\n".join(lines) + "\n"


def main() -> None:
    out_dir = ROOT / CONFIG["out_dir"]
    out_dir.mkdir(parents=True, exist_ok=True)
    result = run()
    result_path = out_dir / "result.json"
    table_path = out_dir / "tables.md"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    table_path.write_text(tables_markdown(result), encoding="utf-8")
    figures = save_figures(out_dir)
    print(f"저장: {result_path}")
    print(f"저장: {table_path}")
    for path in figures:
        print(f"저장: {path}")


if __name__ == "__main__":
    main()
