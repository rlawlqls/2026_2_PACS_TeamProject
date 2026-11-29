"""CLAHE 비교 실험 재현 스크립트 (B, TEAM_CONTRACT §8.5).

실행: 저장소 루트에서 `python docs/experiments/clahe_experiment.py`
결과: `data/experiments/clahe/result.json`, `tables.md`, 비교 그림 PNG (data/는 커밋하지 않는다).

같은 원본(합성 모의 흉부 영상 normal)에서 만든 조건 5가지에 clip_limit 4종, 격자 수 4종을
적용하고, 전체 통계·ROI 통계(`get_roi_stats`)·포화 픽셀 비율·자동 점검 결과를 기록한다.
설정은 아래 CONFIG만 고치면 된다.
"""

import json
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from sample_data.generate_samples import make_samples  # noqa: E402
from src.processing.clahe import ALGORITHM_VERSION, apply_clahe  # noqa: E402
from src.processing.roi import get_roi_stats  # noqa: E402
from src.quality.checker import check_quality  # noqa: E402
from src.quality.thresholds import DEFAULT_THRESHOLDS  # noqa: E402

CONFIG = {
    "seed": 0,
    # 같은 원본(normal)에서 만든 조건. 이름은 make_samples()의 키.
    "conditions": ["normal", "dark", "bright", "low_contrast", "gaussian_noise"],
    "clip_limits": [1.0, 2.0, 4.0, 8.0],     # 파라미터 1 (격자 8×8 고정)
    "tile_grids": [2, 4, 8, 16],             # 파라미터 2 (clip_limit 2.0 고정)
    "base_clip_limit": 2.0,
    "base_tile_grid": 8,
    # ROI (원본 좌표, 반열림 구간). 256×256 모의 흉부 영상 기준.
    "rois": {
        "lung": {"x": 60, "y": 90, "width": 44, "height": 76},     # 왼쪽 폐 + 갈비뼈 줄무늬: 구조 대비
        "flat": {"x": 116, "y": 30, "width": 24, "height": 40},    # 척추 위쪽 균일 영역: 잡음 증폭
        "air": {"x": 4, "y": 4, "width": 36, "height": 36},        # 몸 바깥 공기: 어두운 균일 영역
    },
    "out_dir": "data/experiments/clahe",
}


def saturated_ratio(gray: np.ndarray) -> float:
    """0 또는 255인 픽셀의 비율. 이 픽셀들은 원래 밝기 차이가 사라진 상태다."""
    return float(np.mean((gray == 0) | (gray == 255)))


def used_levels(gray: np.ndarray) -> int:
    """실제로 쓰인 밝기 단계 수 (0~256)."""
    return int(np.count_nonzero(np.bincount(gray.ravel(), minlength=256)))


def measure(gray: np.ndarray) -> dict:
    """영상 한 장의 전체 통계, ROI 통계, 자동 점검 결과."""
    quality = check_quality(gray, DEFAULT_THRESHOLDS)
    rois = {}
    for name, roi in CONFIG["rois"].items():
        stats = get_roi_stats(gray, roi)
        rois[name] = {key: stats[key] for key in ("mean", "variance", "std", "min", "max", "pixel_count")}
        rois[name]["histogram_peak_bin"] = int(np.argmax(stats["histogram"]))
        rois[name]["histogram_used_bins"] = int(np.count_nonzero(stats["histogram"]))
    return {
        "mean": float(gray.mean()),
        "std": float(gray.std()),
        "used_levels": used_levels(gray),
        "saturated_ratio": saturated_ratio(gray),
        "quality_status": quality["status"],
        "quality_reasons": quality["reasons"],
        "laplacian_variance": quality["metrics"]["laplacian_variance"],
        "rois": rois,
    }


def run() -> dict:
    samples = make_samples(seed=CONFIG["seed"])
    base_clip, base_grid = CONFIG["base_clip_limit"], CONFIG["base_tile_grid"]
    settings = [("clip_limit", clip, base_grid) for clip in CONFIG["clip_limits"]]
    settings += [("tile_grid", base_clip, grid) for grid in CONFIG["tile_grids"]]

    result = {
        "config": CONFIG,
        "algorithm_version": ALGORITHM_VERSION,
        "thresholds_version": DEFAULT_THRESHOLDS["version"],
        "environment": {"python": sys.version.split()[0], "numpy": np.__version__, "opencv": cv2.__version__},
        "conditions": {},
    }
    for name in CONFIG["conditions"]:
        gray = samples[name]
        entry = {"before": measure(gray), "runs": []}
        for series, clip, grid in settings:
            processed = apply_clahe(gray, clip_limit=clip, tile_grid_size=(grid, grid))
            entry["runs"].append({"series": series, "clip_limit": clip, "tile_grid": grid, **measure(processed)})
        result["conditions"][name] = entry
    return result


def save_figures(out_dir: Path) -> list[Path]:
    """조건별로 원본과 파라미터별 결과를 가로로 이어 붙인 비교 그림을 저장한다 (ROI 사각형 포함)."""
    samples = make_samples(seed=CONFIG["seed"])
    base_clip, base_grid = CONFIG["base_clip_limit"], CONFIG["base_tile_grid"]
    paths = []
    for series, values in (("clip_limit", CONFIG["clip_limits"]), ("tile_grid", CONFIG["tile_grids"])):
        rows = []
        for name in CONFIG["conditions"]:
            gray = samples[name]
            tiles = [gray]
            for value in values:
                clip, grid = (value, base_grid) if series == "clip_limit" else (base_clip, value)
                tiles.append(apply_clahe(gray, clip_limit=clip, tile_grid_size=(grid, grid)))
            row = cv2.cvtColor(np.hstack(tiles), cv2.COLOR_GRAY2BGR)
            for roi in CONFIG["rois"].values():   # 원본 칸에만 ROI 표시
                cv2.rectangle(row, (roi["x"], roi["y"]),
                              (roi["x"] + roi["width"] - 1, roi["y"] + roi["height"] - 1), (32, 176, 255), 1)
            rows.append(row)
        path = out_dir / f"compare_{series}.png"
        # cv2.imwrite는 Windows에서 한글이 든 경로에 저장하지 못하므로(오류 없이 실패) 직접 쓴다.
        ok, encoded = cv2.imencode(".png", np.vstack(rows))
        if not ok:
            raise RuntimeError(f"그림을 PNG로 만들지 못했습니다: {path.name}")
        path.write_bytes(encoded.tobytes())
        paths.append(path)
    return paths


def _fmt_reasons(item: dict) -> str:
    return "pass" if item["quality_status"] == "pass" else ", ".join(item["quality_reasons"])


def tables_markdown(result: dict) -> str:
    """보고서에 붙일 표 (조건 × 파라미터)."""
    lines = []
    for series, title in (("clip_limit", "clip_limit 변화 (격자 8×8)"), ("tile_grid", "격자 수 변화 (clip_limit 2.0)")):
        lines += [f"### {title}", "",
                  "| 조건 | 설정 | 전체 평균 | 전체 std | 밝기 단계 수 | 포화 비율 | lung std | flat std | air std | 선명도 | 자동 점검 |",
                  "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
        for name, entry in result["conditions"].items():
            items = [("원본", entry["before"])]
            items += [(f'{run["clip_limit"]:g}' if series == "clip_limit" else f'{run["tile_grid"]}×{run["tile_grid"]}', run)
                      for run in entry["runs"] if run["series"] == series]
            for label, item in items:
                rois = item["rois"]
                lines.append(
                    f'| {name} | {label} | {item["mean"]:.1f} | {item["std"]:.1f} | {item["used_levels"]} | '
                    f'{item["saturated_ratio"] * 100:.1f}% | {rois["lung"]["std"]:.1f} | {rois["flat"]["std"]:.1f} | '
                    f'{rois["air"]["std"]:.1f} | {item["laplacian_variance"]:.0f} | {_fmt_reasons(item)} |'
                )
        lines.append("")

    lines += ["### ROI 통계 (기본 설정 clip_limit 2.0, 격자 8×8)", "",
              "| 조건 | ROI | 좌표·크기 | 평균 (전 → 후) | 분산 (전 → 후) | 최소~최대 (전 → 후) | 히스토그램 사용 bin (전 → 후) |",
              "|---|---|---|---|---|---|---|"]
    for name, entry in result["conditions"].items():
        base = next(run for run in entry["runs"]
                    if run["series"] == "clip_limit" and run["clip_limit"] == CONFIG["base_clip_limit"])
        for roi_name, roi in CONFIG["rois"].items():
            before, after = entry["before"]["rois"][roi_name], base["rois"][roi_name]
            lines.append(
                f'| {name} | {roi_name} | x={roi["x"]}, y={roi["y"]}, {roi["width"]}×{roi["height"]} | '
                f'{before["mean"]:.1f} → {after["mean"]:.1f} | {before["variance"]:.1f} → {after["variance"]:.1f} | '
                f'{before["min"]}~{before["max"]} → {after["min"]}~{after["max"]} | '
                f'{before["histogram_used_bins"]} → {after["histogram_used_bins"]} |'
            )
    return "\n".join(lines) + "\n"


def main() -> None:
    out_dir = ROOT / CONFIG["out_dir"]
    out_dir.mkdir(parents=True, exist_ok=True)
    result = run()
    (out_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "tables.md").write_text(tables_markdown(result), encoding="utf-8")
    figures = save_figures(out_dir)
    print(f"저장: {out_dir / 'result.json'}")
    print(f"저장: {out_dir / 'tables.md'}")
    for path in figures:
        print(f"저장: {path}")


if __name__ == "__main__":
    main()
