"""check_quality 기준값 근거와 샘플별 오탐·미탐 실험 (C 소유, TEAM_CONTRACT §8.5, 이슈 #63).

#28에서 정한 선명도 측정 방식(긴 변 512px 축소)과 기준값(demo-v2)이 어디서 나왔는지 다시 계산하고,
합성 샘플·LIDC 영상에서 경고가 의도대로 나오는지(오탐·미탐) 센다. 결과 표는
`docs/experiments/quality_thresholds.md`에 옮겨 적는다.

실행 (저장소 루트에서):

    python docs/experiments/quality_thresholds_experiment.py            # LIDC + 합성 샘플
    python docs/experiments/quality_thresholds_experiment.py --skip-lidc # 합성 샘플만 (dicom_data 없을 때)

LIDC는 `dicom_data/`에 있어야 한다 (`sample_data/download_lidc.py`, 커밋하지 않음).
결과 JSON은 `--out` 폴더(기본 `data/experiments/quality_thresholds`, .gitignore 대상)에 저장한다.
판정은 모두 실제 `check_quality`·`measure_metrics`를 호출하고, 비교용 측정 방식(원본 해상도, 항상 512px)만
이 파일에서 따로 계산한다. 난수는 CONFIG의 seed로 고정한다.
"""

import argparse
import glob
import io
import json
import math
import sys
from collections import Counter
from pathlib import Path

import cv2
import numpy as np
import pydicom

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sample_data.generate_samples import make_samples  # noqa: E402
from src.dicom_io import read_tags, to_gray  # noqa: E402
from src.quality.checker import (  # noqa: E402
    LOW_CONTRAST,
    POSSIBLY_BLURRY,
    SHARPNESS_MAX_SIDE,
    TOO_BRIGHT,
    TOO_DARK,
    check_quality,
    measure_metrics,
)
from src.quality.thresholds import DEFAULT_THRESHOLDS  # noqa: E402

# ---------------------------------------------------------------------------
# 실험 설정 (값을 바꾸면 결과 표도 다시 만든다)
# ---------------------------------------------------------------------------
CONFIG = {
    "data_dir": "dicom_data",
    "synthetic_seeds": list(range(30)),        # make_samples seed 0–29
    "resize_sides": [None, 1024, 512, 256],    # E1: 같은 영상을 크기만 바꿈 (None = 원본)
    "blur_levels": [0.5, 1.0, 1.5, 2.0, 3.0],  # E2: 화면(긴 변 512px) 기준 Gaussian σ (px)
    "threshold_blur_level": 1.0,               # 기준값 계산에 쓰는 흐림 단계
    "noisy_blur": {"level": 2.0, "noise_sigma": 5.0, "seed": 0},  # E2b: 흐림 + 약한 잡음
    "small_sides": [384, 256],                 # E3: 작은 영상 (긴 변 px)
    "small_blur_levels": [1.0, 2.0],
    # E4·E5: 인위적 화질 저하 (이름: (종류, 배율)). 기대 사유는 EXPECTED_BY_KIND.
    "degradations": {
        "dark_0.5": ("dark", 0.5),             # 밝기 × 0.5
        "dark_0.35": ("dark", 0.35),
        "bright_0.5": ("bright", 0.5),         # 255에서의 거리 × 0.5 (밝아짐)
        "bright_0.3": ("bright", 0.3),
        "low_contrast_0.6": ("low_contrast", 0.6),  # 평균 중심으로 폭 × 0.6
        "low_contrast_0.45": ("low_contrast", 0.45),
        "low_contrast_0.3": ("low_contrast", 0.3),
    },
    "thresholds": DEFAULT_THRESHOLDS,
}

EXPECTED_BY_KIND = {"dark": TOO_DARK, "bright": TOO_BRIGHT, "low_contrast": LOW_CONTRAST}

#: 합성 샘플의 기대 사유 (make_samples docstring). 잡음 샘플은 필터 비교용이라 점검 대상 밖(None)으로 둔다.
SYNTHETIC_EXPECTED = {
    "normal": [],
    "dark": [TOO_DARK],
    "bright": [TOO_BRIGHT],
    "low_contrast": [LOW_CONTRAST],
    "blur": [POSSIBLY_BLURRY],
    "gaussian_noise": None,
    "salt_pepper": None,
}


# ---------------------------------------------------------------------------
# 영상 준비
# ---------------------------------------------------------------------------
def load_lidc(data_dir: Path) -> list[dict]:
    """LIDC DICOM을 읽어 [{'case', 'bytes', 'gray'}] (파일 이름순). 실제 등록 흐름처럼 to_gray로 변환한다."""
    items = []
    for path in sorted(glob.glob(str(data_dir / "**" / "*.dcm"), recursive=True)):
        data = Path(path).read_bytes()
        items.append({"case": read_tags(data)["case_label"], "bytes": data, "gray": to_gray(data)})
    return items


def resize_long(gray: np.ndarray, long_side: int) -> np.ndarray:
    """긴 변을 long_side로 맞춘다 (줄이면 INTER_AREA, 키우면 INTER_LINEAR, 비율 유지)."""
    height, width = gray.shape
    scale = long_side / max(height, width)
    interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    return cv2.resize(gray, size, interpolation=interp)


def blur_screen(gray: np.ndarray, level: float) -> np.ndarray:
    """화면(긴 변 512px) 기준 σ=level px에 해당하는 Gaussian 흐림을 원본 해상도에 준다.

    σ를 해상도에 비례시키므로, 2000px 영상과 256px 영상이 화면에서 같은 정도로 흐려진다.
    """
    sigma = level * max(gray.shape) / SHARPNESS_MAX_SIDE
    return cv2.GaussianBlur(gray, (0, 0), sigma)


def _transform(values: np.ndarray, kind: str, factor: float, top: float) -> np.ndarray:
    """밝기·대비 변화 식 (float). top은 값의 최댓값(8-bit면 255)."""
    if kind == "dark":
        return values * factor
    if kind == "bright":
        return top - (top - values) * factor
    if kind == "low_contrast":
        mean = values.mean()
        return mean + (values - mean) * factor
    raise ValueError(f"알 수 없는 화질 저하 종류: {kind}")


def degrade_display(gray: np.ndarray, kind: str, factor: float) -> np.ndarray:
    """표시용 8-bit 영상에 밝기·대비 변화를 준다 (어둡거나 밝게 저장된 PNG·JPEG 업로드를 모사)."""
    out = _transform(gray.astype(np.float64), kind, factor, 255.0)
    return np.clip(np.rint(out), 0, 255).astype(np.uint8)


def degrade_dicom(data: bytes, kind: str, factor: float) -> bytes:
    """DICOM 원본 픽셀값에 같은 변화를 주고 다시 DICOM bytes로 만든다 (저선량·노출 부족 모사).

    to_gray는 이 bytes를 받아 실제 등록 흐름과 똑같이 표시용 영상을 만든다.
    """
    ds = pydicom.dcmread(io.BytesIO(data))
    pixels = ds.pixel_array
    top = float(2 ** int(ds.BitsStored) - 1)
    out = _transform(pixels.astype(np.float64), kind, factor, top)
    ds.PixelData = np.clip(np.rint(out), 0, top).astype(pixels.dtype).tobytes()
    buffer = io.BytesIO()
    ds.save_as(buffer)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# 측정 방식 (E1·E2 비교용). 실제 판정은 measure_metrics = "down512"
# ---------------------------------------------------------------------------
def _laplacian_var(gray: np.ndarray) -> float:
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


SHARPNESS_METHODS = {
    "full": _laplacian_var,                                            # 원본 해상도 (v2.3까지)
    "down512": lambda g: measure_metrics(g)["laplacian_variance"],     # 현재 방식 (512px 초과면 축소)
    "fix512": lambda g: _laplacian_var(resize_long(g, SHARPNESS_MAX_SIDE)),  # 항상 512px (작으면 확대)
}


def reasons_of(gray: np.ndarray, thresholds: dict) -> list[str]:
    return check_quality(gray, thresholds)["reasons"]


def _r(value: float) -> float:
    return round(float(value), 1)


# ---------------------------------------------------------------------------
# 실험
# ---------------------------------------------------------------------------
def e1_resolution(lidc: list[dict], sides: list) -> dict:
    """같은 영상을 크기만 바꿨을 때 선명도 값이 얼마나 달라지나 (방식별 중앙값, 최대/최소 배율)."""
    out = {}
    for name, fn in SHARPNESS_METHODS.items():
        per_image = []
        for item in lidc:
            versions = [item["gray"] if s is None else resize_long(item["gray"], s) for s in sides]
            per_image.append([fn(v) for v in versions])
        arr = np.array(per_image)
        ratios = [max(row) / max(min(row), 1e-9) for row in per_image]
        out[name] = {
            "median_by_side": [_r(v) for v in np.median(arr, axis=0)],
            "median_max_over_min": round(float(np.median(ratios)), 2),
        }
    return {"sides": ["original" if s is None else s for s in sides], "methods": out}


def e2_blur_levels(lidc: list[dict], levels: list[float]) -> dict:
    """LIDC 원본과 흐림 단계별 선명도 (방식별 최소·5백분위·중앙값·최대)."""
    out = {}
    for name, fn in SHARPNESS_METHODS.items():
        rows = {"original": [fn(item["gray"]) for item in lidc]}
        for level in levels:
            rows[f"blur_{level}"] = [fn(blur_screen(item["gray"], level)) for item in lidc]
        out[name] = {
            key: {"min": _r(min(v)), "p5": _r(np.percentile(v, 5)), "median": _r(np.median(v)), "max": _r(max(v))}
            for key, v in rows.items()
        }
    return out


def derive_threshold(e2: dict, blur_level: float) -> dict:
    """현재 방식(down512)에서 '정상 원본의 최솟값'과 '흐림 영상의 최댓값' 사이 기하평균."""
    sharp_min = e2["down512"]["original"]["min"]
    blur_max = e2["down512"][f"blur_{blur_level}"]["max"]
    return {
        "original_min": sharp_min,
        "blur_level": blur_level,
        "blur_max": blur_max,
        "geometric_mean": _r(math.sqrt(sharp_min * blur_max)),
        "applied": CONFIG["thresholds"]["laplacian_var_min"],
    }


def e2b_noisy_blur(lidc: list[dict], level: float, noise_sigma: float, seed: int) -> dict:
    """흐림 + 약한 잡음: 원본 해상도에서는 잡음이 선명도를 부풀려 흐림을 가리는지 확인."""
    rng = np.random.default_rng(seed)
    images = []
    for item in lidc:
        noisy = blur_screen(item["gray"], level).astype(np.float64) + rng.normal(0, noise_sigma, item["gray"].shape)
        images.append(np.clip(np.rint(noisy), 0, 255).astype(np.uint8))
    limit = CONFIG["thresholds"]["laplacian_var_min"]
    out = {}
    for name, fn in SHARPNESS_METHODS.items():
        values = [fn(g) for g in images]
        out[name] = {"min": _r(min(values)), "median": _r(np.median(values)), "max": _r(max(values)),
                     "detected": sum(v < limit for v in values), "n": len(values)}
    return out


#: E3에서 작은 영상을 만드는 두 순서. 둘 다 실제로 있을 수 있어 함께 잰다.
SMALL_IMAGE_ORDERS = {
    # 작게 저장된 영상 자체가 흐린 경우 (#29 답변 수치를 낸 순서)
    "shrink_then_blur": lambda gray, side, level: blur_screen(resize_long(gray, side), level),
    # 흐린 원본을 작게 줄여 저장한 경우. 축소가 흐림을 상대적으로 줄여 보이게 한다.
    "blur_then_shrink": lambda gray, side, level: resize_long(blur_screen(gray, level), side),
}


def e3_small_images(lidc: list[dict], sides: list[int], levels: list[float], thresholds: dict) -> dict:
    """작은 영상(긴 변 512px 이하): 정상 영상의 오탐과 흐림 단계별 검출 수 (만드는 순서별).

    512px 이하는 축소 없이 그대로 재므로 같은 화면 기준 흐림이라도 값이 달라진다.
    """
    out = {}
    for side in sides:
        smalls = [resize_long(item["gray"], side) for item in lidc]
        row = {"n": len(lidc),
               "original_min": _r(min(measure_metrics(g)["laplacian_variance"] for g in smalls)),
               "original_flagged": sum(POSSIBLY_BLURRY in reasons_of(g, thresholds) for g in smalls)}
        for order, make in SMALL_IMAGE_ORDERS.items():
            for level in levels:
                images = [make(item["gray"], side, level) for item in lidc]
                row[f"{order}_{level}_detected"] = sum(POSSIBLY_BLURRY in reasons_of(g, thresholds) for g in images)
                row[f"{order}_{level}_max"] = _r(max(measure_metrics(g)["laplacian_variance"] for g in images))
        out[str(side)] = row
    return out


def _tally(expected: list[str] | None, results: list[list[str]]) -> dict:
    """한 조건(같은 기대 사유를 가진 영상 묶음)의 판정 집계.

    - 기대 사유가 없는 묶음(정상): 경고가 하나라도 나오면 오탐.
    - 기대 사유가 있는 묶음: 그 사유가 빠지면 미탐. 다른 사유는 '동반 사유'로 따로 센다
      (예: 어둡게 만들면 대비도 함께 줄어 low_contrast가 같이 나올 수 있다).
    - flagged: 사유와 상관없이 경고가 하나라도 나온 수. 업무에서는 경고가 있으면 사람이 다시 보므로,
      n - flagged가 '확인 없이 그대로 지나간 영상' 수가 된다.
    """
    n = len(results)
    extra = Counter(r for reasons in results for r in reasons if r not in (expected or []))
    row = {"n": n, "expected": expected, "extra_reasons": dict(sorted(extra.items())),
           "flagged": sum(bool(reasons) for reasons in results)}
    if expected is None:
        return row
    if not expected:
        row["false_positive"] = sum(bool(reasons) for reasons in results)
        return row
    row["detected"] = sum(all(e in reasons for e in expected) for reasons in results)
    row["false_negative"] = n - row["detected"]
    return row


def e5_synthetic_table(seeds: list[int], thresholds: dict) -> dict:
    """합성 샘플 종류별 × seed: 기대 판정 대비 오탐·미탐."""
    results = {name: [] for name in SYNTHETIC_EXPECTED}
    for seed in seeds:
        for name, gray in make_samples(seed).items():
            results[name].append(reasons_of(gray, thresholds))
    return {name: _tally(SYNTHETIC_EXPECTED[name], rows) for name, rows in results.items()}


def e5_lidc_table(lidc: list[dict], thresholds: dict) -> dict:
    """LIDC: 원본·흐림 단계·밝기/대비 저하(표시용 영상 / DICOM 원본 값)별 오탐·미탐."""
    table = {"original": _tally([], [reasons_of(item["gray"], thresholds) for item in lidc])}
    for level in CONFIG["blur_levels"]:
        table[f"blur_{level}"] = _tally(
            [POSSIBLY_BLURRY], [reasons_of(blur_screen(item["gray"], level), thresholds) for item in lidc])
    for name, (kind, factor) in CONFIG["degradations"].items():
        expected = [EXPECTED_BY_KIND[kind]]
        table[f"display_{name}"] = _tally(
            expected, [reasons_of(degrade_display(item["gray"], kind, factor), thresholds) for item in lidc])
        table[f"dicom_{name}"] = _tally(
            expected, [reasons_of(to_gray(degrade_dicom(item["bytes"], kind, factor)), thresholds) for item in lidc])
    return table


def e4_brightness_ranges(lidc: list[dict]) -> dict:
    """밝기 평균·대비 표준편차의 범위 (원본, 표시용 영상 저하별). 기준값 50 / 205 / 35를 둔 근거."""
    def ranges(images):
        metrics = [measure_metrics(g) for g in images]
        means = [m["brightness_mean"] for m in metrics]
        stds = [m["contrast_std"] for m in metrics]
        return {"mean": [_r(min(means)), _r(max(means))], "std": [_r(min(stds)), _r(max(stds))]}

    out = {"original": ranges([item["gray"] for item in lidc])}
    for name, (kind, factor) in CONFIG["degradations"].items():
        out[name] = ranges([degrade_display(item["gray"], kind, factor) for item in lidc])
    return out


def synthetic_metric_ranges(seeds: list[int]) -> dict:
    """합성 샘플 종류별 지표 범위 (seed 전체 최소·최대)."""
    values = {}
    for seed in seeds:
        for name, gray in make_samples(seed).items():
            for key, value in measure_metrics(gray).items():
                values.setdefault(name, {}).setdefault(key, []).append(value)
    return {name: {key: [_r(min(v)), _r(max(v))] for key, v in metrics.items()} for name, metrics in values.items()}


def run(data_dir: Path | None, seeds: list[int]) -> dict:
    """전체 실험. data_dir가 None이면 합성 샘플만 돌린다."""
    thresholds = CONFIG["thresholds"]
    result = {
        "thresholds": dict(thresholds),
        "synthetic": {
            "seeds": [min(seeds), max(seeds), len(seeds)],
            "metric_ranges": synthetic_metric_ranges(seeds),
            "table": e5_synthetic_table(seeds, thresholds),
        },
    }
    if data_dir is None:
        return result

    lidc = load_lidc(data_dir)
    if not lidc:
        raise SystemExit(f"{data_dir}에 DICOM이 없습니다. sample_data/download_lidc.py로 받거나 --skip-lidc를 쓰세요.")
    e2 = e2_blur_levels(lidc, CONFIG["blur_levels"])
    result["lidc"] = {
        "n_images": len(lidc),
        "n_cases": len({item["case"] for item in lidc}),
        "sizes": sorted({f"{item['gray'].shape[1]}x{item['gray'].shape[0]}" for item in lidc}),
        "e1_resolution": e1_resolution(lidc, CONFIG["resize_sides"]),
        "e2_blur_levels": e2,
        "threshold": derive_threshold(e2, CONFIG["threshold_blur_level"]),
        "e2b_noisy_blur": e2b_noisy_blur(lidc, **CONFIG["noisy_blur"]),
        "e3_small_images": e3_small_images(lidc, CONFIG["small_sides"], CONFIG["small_blur_levels"], thresholds),
        "e4_brightness_ranges": e4_brightness_ranges(lidc),
        "table": e5_lidc_table(lidc, thresholds),
    }
    return result


def main(argv: list[str] | None = None) -> Path:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", default=str(ROOT / CONFIG["data_dir"]))
    parser.add_argument("--out", default=str(ROOT / "data" / "experiments" / "quality_thresholds"))
    parser.add_argument("--skip-lidc", action="store_true", help="LIDC 없이 합성 샘플만 실행")
    parser.add_argument("--seeds", type=int, default=len(CONFIG["synthetic_seeds"]),
                        help="합성 샘플 seed 개수 (0부터)")
    args = parser.parse_args(argv)

    seeds = list(range(args.seeds))
    result = run(None if args.skip_lidc else Path(args.data_dir), seeds)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "result.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=1))
    print(f"\n저장: {path}")
    return path


if __name__ == "__main__":
    main()
