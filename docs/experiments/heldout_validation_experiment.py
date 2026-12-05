"""처음 보는 영상으로 다시 확인하는 검증 실험 (C, TEAM_CONTRACT §8.5).

화질 점검 기준값(demo-v2)과 AI 촬영 점검 기준(segment 1.0.0)은 LIDC 23장(환자 10명)을 보고 정했다.
이 실험은 그 값을 **하나도 바꾸지 않고**, 기준을 정할 때 쓰지 않은 영상에서 같은 결과가 나오는지 본다.
또 정답 마스크가 있는 공개 데이터로 분할 정확도(Dice)를 잰다.

실행 (저장소 루트에서)::

    python docs/experiments/heldout_validation_experiment.py --download      # 자료 받기 (약 1.5GB, 한 번만)
    python docs/experiments/heldout_validation_experiment.py
    python docs/experiments/heldout_validation_experiment.py --skip-clipping   # 폐 자르기(약 30분) 생략

배포 서버(JCloud)에서는 돌리지 않는다: 자료를 받는 `data/`가 앱의 영상 저장 폴더(STORAGE_DIR)와 같은 위치이고
약 1.5GB를 쓴다. 각자 PC에서만 실행한다.

자료 (모두 커밋하지 않는다)
- 검증용 LIDC: `data/heldout/dicom/` — TCIA의 LIDC-IDRI DX 목록에서 개발용 10명을 뺀 뒤 앞에서부터 50명
  (결과를 보기 전에 정한 규칙). 114장.
- Montgomery County CXR Set (NLM): `data/external/montgomery/CXR_png/`, `ManualMask/leftMask|rightMask/`
- Montgomery 심장 마스크 (PhysioNet, Duvieusart et al. 2023): `data/external/montgomery/heart_physionet/**/mgmy_masks/`
- 결과: `data/experiments/heldout_validation/result.json`

실험
  H1 화질 점검: 원본 오탐, 흐림·밝기·대비 변화 검출 (검증용 LIDC, Montgomery)
  H2 AI 촬영 점검: 촬영 방향별 신뢰도, 폐 잘림 오탐·미탐 (검증용 LIDC)
  H3 분할 정확도: 폐·심장 Dice / IoU, 정답 폐 마스크로 본 실제 폐 잘림과 AI 판정 비교 (Montgomery 138장)
"""

import argparse
import importlib.util
import json
import math
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from sample_data.generate_samples import add_gaussian_noise  # noqa: E402
from src.ai import segment  # noqa: E402
from src.dicom_io import to_gray  # noqa: E402
from src.quality.checker import CHECKER_VERSION, POSSIBLY_BLURRY, check_quality  # noqa: E402
from src.quality.thresholds import DEFAULT_THRESHOLDS  # noqa: E402


def _load(name: str):
    """같은 폴더의 다른 실험 스크립트를 불러온다 (같은 변형 함수를 그대로 쓰기 위해)."""
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


qexp = _load("quality_thresholds_experiment")
aexp = _load("ai_capture_check_experiment")

CONFIG = {
    "dev_dir": "dicom_data",                      # 기준값을 정할 때 쓴 10명 (검증용에서 뺀다)
    "heldout_dir": "data/heldout/dicom",
    "heldout_patients": 50,
    "montgomery_dir": "data/external/montgomery",
    "montgomery_url": "https://data.lhncbc.nlm.nih.gov/public/Tuberculosis-Chest-X-ray-Datasets/"
                      "Montgomery-County-CXR-Set/MontgomerySet/",
    "heart_masks_url": "https://physionet.org/content/heart-lung-segmentations-data/get-zip/1.0.0/",
    "out_dir": "data/experiments/heldout_validation",
    "seed": 0,
    # 검증용 114장의 종류. 축소 그림판을 보고 분류했고 DICOM 태그(PatientOrientation, ImageType)와
    # 대조해 113장이 일치했다. 작성자가 종류별 그림판으로 114장을 다시 확인했다 (2026-12-05). 여기 없는 영상은 정면(frontal)이다. 개발용 실험과 같이
    # 정면 + 연부조직 강조(soft)를 "정면 계열", 측면 + 뼈 강조(bone)를 "그 밖"으로 본다.
    "labels": {
        "lateral": [
            "LIDC-IDRI-0013/00000002.dcm", "LIDC-IDRI-0014/00000002.dcm", "LIDC-IDRI-0016/00000002.dcm", "LIDC-IDRI-0018/00000002.dcm",
            "LIDC-IDRI-0020/00000002.dcm", "LIDC-IDRI-0021/00000002.dcm", "LIDC-IDRI-0022/00000002.dcm", "LIDC-IDRI-0023/00000002.dcm",
            "LIDC-IDRI-0024/00000001.dcm", "LIDC-IDRI-0026/00000002.dcm", "LIDC-IDRI-0027/00000002.dcm", "LIDC-IDRI-0028/00000002.dcm",
            "LIDC-IDRI-0030/00000002.dcm", "LIDC-IDRI-0033/00000002.dcm", "LIDC-IDRI-0035/00000002.dcm", "LIDC-IDRI-0037/00000002.dcm",
            "LIDC-IDRI-0038/00000002.dcm", "LIDC-IDRI-0040/00000002.dcm", "LIDC-IDRI-0041/00000002.dcm", "LIDC-IDRI-0042/00000002.dcm",
            "LIDC-IDRI-0043/00000002.dcm", "LIDC-IDRI-0044/00000002.dcm", "LIDC-IDRI-0045/00000002.dcm", "LIDC-IDRI-0046/00000002.dcm",
            "LIDC-IDRI-0049/00000002.dcm", "LIDC-IDRI-0050/00000002.dcm", "LIDC-IDRI-0051/00000002.dcm", "LIDC-IDRI-0052/00000002.dcm",
            "LIDC-IDRI-0054/00000002.dcm", "LIDC-IDRI-0055/00000002.dcm", "LIDC-IDRI-0058/00000002.dcm", "LIDC-IDRI-0059/00000002.dcm",
            "LIDC-IDRI-0060/00000002.dcm", "LIDC-IDRI-0061/00000002.dcm", "LIDC-IDRI-0062/00000002.dcm", "LIDC-IDRI-0063/00000002.dcm",
            "LIDC-IDRI-0064/00000002.dcm", "LIDC-IDRI-0067/00000002.dcm", "LIDC-IDRI-0070/00000002.dcm", "LIDC-IDRI-0073/00000002.dcm",
            "LIDC-IDRI-0074/00000002.dcm",
        ],
        "bone": [
            "LIDC-IDRI-0022/00000003.dcm", "LIDC-IDRI-0027/00000003.dcm", "LIDC-IDRI-0030/00000003.dcm", "LIDC-IDRI-0031/00000002.dcm",
            "LIDC-IDRI-0043/00000003.dcm", "LIDC-IDRI-0049/00000003.dcm", "LIDC-IDRI-0051/00000003.dcm", "LIDC-IDRI-0058/00000003.dcm",
            "LIDC-IDRI-0064/00000003.dcm", "LIDC-IDRI-0067/00000003.dcm", "LIDC-IDRI-0070/00000003.dcm",
        ],
        "soft": [
            "LIDC-IDRI-0022/00000004.dcm", "LIDC-IDRI-0027/00000004.dcm", "LIDC-IDRI-0030/00000004.dcm", "LIDC-IDRI-0031/00000003.dcm",
            "LIDC-IDRI-0043/00000004.dcm", "LIDC-IDRI-0049/00000004.dcm", "LIDC-IDRI-0051/00000004.dcm", "LIDC-IDRI-0058/00000004.dcm",
            "LIDC-IDRI-0064/00000004.dcm", "LIDC-IDRI-0067/00000004.dcm", "LIDC-IDRI-0070/00000004.dcm",
        ],
    },
    # 개발용 실험과 같은 조건 (docs/experiments/quality_thresholds_experiment.py, ai_capture_check_experiment.py)
    "blur_levels": [0.5, 1.0, 1.5, 2.0, 3.0],
    "blur_noise": {"level": 2.0, "sigma": 5.0},
    "degradations": qexp.CONFIG["degradations"],
    "external_blur_levels": [1.0, 2.0],
    "clip_levels": aexp.CONFIG["clip_levels"],
    "clip_sides": aexp.CONFIG["clip_sides"],
    "low_dice": 0.8,     # 이보다 낮은 영상 수를 따로 센다 (H3)
    "thresholds": DEFAULT_THRESHOLDS,
}

FRONTAL_KINDS = ("frontal", "soft")   # 정면 계열: 폐·심장을 찾아야 하는 영상
OTHER_KINDS = ("lateral", "bone")     # 그 밖: 'AI 점검 불가'로 넘어가야 하는 영상


# ---------------------------------------------------------------------------
# 자료 내려받기 (--download)
# ---------------------------------------------------------------------------
def pick_heldout_series(series_list: list[dict], dev_patients: set[str], count: int) -> list[dict]:
    """검증용 환자를 고른다: 목록 순서대로, 개발용 환자와 이미 고른 환자를 빼고 앞에서부터 count명.

    결과를 보고 고르지 않도록 규칙을 고정했다. 환자 한 명에 시리즈가 여러 개면 첫 시리즈만 쓴다.
    """
    picked, seen = [], set(dev_patients)
    for series in series_list:
        patient = series["PatientID"]
        if patient in seen:
            continue
        seen.add(patient)
        picked.append(series)
        if len(picked) == count:
            break
    return picked


def download_data() -> None:
    """검증용 LIDC와 Montgomery(영상·폐 마스크·심장 마스크)를 받는다. 이미 받은 것은 건너뛴다."""
    import io
    import re
    import zipfile

    import requests

    from sample_data import download_lidc

    heldout_dir = ROOT / CONFIG["heldout_dir"]
    heldout_dir.mkdir(parents=True, exist_ok=True)
    dev = {path.name for path in (ROOT / CONFIG["dev_dir"]).iterdir() if path.is_dir()}
    for series in pick_heldout_series(download_lidc.fetch_series_list(), dev, CONFIG["heldout_patients"]):
        dest = heldout_dir / series["PatientID"]
        if not dest.exists():
            print("LIDC", series["PatientID"], flush=True)
            download_lidc.download_series(series, dest)
            time.sleep(download_lidc.SLEEP_SECONDS)

    base, out = CONFIG["montgomery_url"], ROOT / CONFIG["montgomery_dir"]
    for sub in ("CXR_png/", "ManualMask/leftMask/", "ManualMask/rightMask/"):
        (out / sub).mkdir(parents=True, exist_ok=True)
        names = sorted(set(re.findall(r"(MCUCXR_\d+_\d\.png)", requests.get(base + sub + "index.html", timeout=60).text)))
        print("Montgomery", sub, len(names), flush=True)
        for name in names:
            dest = out / sub / name
            if not dest.exists():
                response = requests.get(base + sub + name, timeout=300)
                response.raise_for_status()
                dest.write_bytes(response.content)
    hearts = out / "heart_physionet"
    if not hearts.exists():
        response = requests.get(CONFIG["heart_masks_url"], timeout=300)
        response.raise_for_status()
        zipfile.ZipFile(io.BytesIO(response.content)).extractall(hearts)


# ---------------------------------------------------------------------------
# 영상 준비
# ---------------------------------------------------------------------------
def kind_of(name: str) -> str:
    for kind, names in CONFIG["labels"].items():
        if name in names:
            return kind
    return "frontal"


def iter_heldout(data_dir: Path, limit: int | None = None):
    """(이름, 환자, 종류, gray)를 파일 이름순으로 하나씩. 실제 등록 흐름처럼 to_gray로 변환한다."""
    for index, path in enumerate(sorted(data_dir.glob("**/*.dcm"))):
        if limit is not None and index >= limit:
            return
        patient = next((part for part in path.parts if part.startswith("LIDC-IDRI-")), "")
        name = f"{patient}/{path.name}"
        yield name, patient, kind_of(name), to_gray(path.read_bytes())


def montgomery_files(base: Path, limit: int | None = None) -> list[dict]:
    """영상과 정답 마스크 3종(영상 왼쪽 폐, 영상 오른쪽 폐, 심장)이 모두 있는 파일만 고른다."""
    hearts = {path.name: path for path in base.glob("heart_physionet/**/mgmy_masks/*.png")}
    rows = []
    for image in sorted((base / "CXR_png").glob("*.png")):
        paths = {"image": image, "image_left": base / "ManualMask" / "leftMask" / image.name,
                 "image_right": base / "ManualMask" / "rightMask" / image.name, "heart": hearts.get(image.name)}
        if all(path is not None and Path(path).exists() for path in paths.values()):
            rows.append({"name": image.name, "abnormal": image.stem.endswith("_1"), **paths})
    return rows[:limit] if limit is not None else rows


def read_mask(path: Path, shape: tuple[int, int]) -> np.ndarray:
    mask = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if mask.shape != shape:
        mask = cv2.resize(mask, (shape[1], shape[0]), interpolation=cv2.INTER_NEAREST)
    return mask > 127


def iou(a: np.ndarray, b: np.ndarray) -> float:
    union = int((a | b).sum())
    return 1.0 if union == 0 else float(int((a & b).sum()) / union)


def _r(value: float, digits: int = 3) -> float:
    return round(float(value), digits)


def _stats(values: list[float]) -> dict:
    array = np.asarray(values, dtype=np.float64)
    return {"n": int(array.size), "mean": _r(array.mean()), "std": _r(array.std()), "median": _r(np.median(array)),
            "p5": _r(np.percentile(array, 5)), "min": _r(array.min()), "max": _r(array.max())}


def wilson(count: int, total: int, z: float = 1.96) -> list[float]:
    """비율의 95% 신뢰구간 (Wilson). 0건이어도 위쪽 한계가 0이 되지 않아, 표본이 작을 때 과신하지 않게 한다."""
    if total == 0:
        return [0.0, 0.0]
    p = count / total
    centre = p + z * z / (2 * total)
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    denom = 1 + z * z / total
    return [round(max(0.0, (centre - margin) / denom), 4), round(min(1.0, (centre + margin) / denom), 4)]


def _rate(count: int, total: int) -> dict:
    return {"count": int(count), "of": int(total), "ci95": wilson(int(count), int(total))}


# ---------------------------------------------------------------------------
# H1 화질 점검 (기준값 고정)
# ---------------------------------------------------------------------------
def _reasons(gray: np.ndarray) -> list[str]:
    return check_quality(gray, CONFIG["thresholds"])["reasons"]


def h1_quality_heldout(images) -> dict:
    originals = {"n": 0, "flagged": 0, "by_reason": {}, "flagged_names": [], "patients": set(), "patients_flagged": set()}
    by_kind: dict[str, list[int]] = {}
    sharpness = []
    blur = {str(level): 0 for level in CONFIG["blur_levels"]}
    blur_noise = 0
    degraded = {name: {"expected": 0, "needs_check": 0} for name in CONFIG["degradations"]}
    for index, (name, patient, kind, gray) in enumerate(images):
        result = check_quality(gray, CONFIG["thresholds"])
        originals["n"] += 1
        originals["patients"].add(patient)
        sharpness.append(result["metrics"]["laplacian_variance"])
        by_kind.setdefault(kind, [0, 0])[0] += 1
        if result["reasons"]:
            originals["flagged"] += 1
            originals["flagged_names"].append({"name": name, "kind": kind, "reasons": result["reasons"],
                                               "metrics": {k: _r(v, 1) for k, v in result["metrics"].items()}})
            originals["patients_flagged"].add(patient)
            by_kind[kind][1] += 1
            for reason in result["reasons"]:
                originals["by_reason"][reason] = originals["by_reason"].get(reason, 0) + 1
        for level in CONFIG["blur_levels"]:
            blur[str(level)] += POSSIBLY_BLURRY in _reasons(qexp.blur_screen(gray, level))
        blurred = qexp.blur_screen(gray, CONFIG["blur_noise"]["level"])
        noisy = add_gaussian_noise(blurred, CONFIG["blur_noise"]["sigma"], np.random.default_rng(CONFIG["seed"] + index))
        blur_noise += POSSIBLY_BLURRY in _reasons(noisy)
        for key, (kind_name, factor) in CONFIG["degradations"].items():
            reasons = _reasons(qexp.degrade_display(gray, kind_name, factor))
            degraded[key]["expected"] += qexp.EXPECTED_BY_KIND[kind_name] in reasons
            degraded[key]["needs_check"] += bool(reasons)
    n = originals["n"]
    return {
        "images": n, "patients": len(originals["patients"]),
        "original_false_positive": {**_rate(originals["flagged"], n), "by_reason": originals["by_reason"],
                                    "patients_with_any": len(originals["patients_flagged"]),
                                    "by_kind": {k: {"n": v[0], "flagged": v[1]} for k, v in sorted(by_kind.items())},
                                    "flagged": originals["flagged_names"]},
        "original_sharpness": _stats(sharpness),
        "blur_detected": {level: _rate(count, n) for level, count in blur.items()},
        "blur_plus_noise_detected": _rate(blur_noise, n),
        "degradations": {key: {"expected_reason": _rate(v["expected"], n), "needs_check": _rate(v["needs_check"], n)}
                         for key, v in degraded.items()},
    }


def h1_quality_external(files: list[dict]) -> dict:
    flagged, by_reason, sharpness = 0, {}, []
    blur = {str(level): 0 for level in CONFIG["external_blur_levels"]}
    for row in files:
        gray = cv2.imread(str(row["image"]), cv2.IMREAD_GRAYSCALE)
        result = check_quality(gray, CONFIG["thresholds"])
        sharpness.append(result["metrics"]["laplacian_variance"])
        flagged += bool(result["reasons"])
        for reason in result["reasons"]:
            by_reason[reason] = by_reason.get(reason, 0) + 1
        for level in CONFIG["external_blur_levels"]:
            blur[str(level)] += POSSIBLY_BLURRY in _reasons(qexp.blur_screen(gray, level))
    n = len(files)
    return {"images": n, "original_false_positive": {**_rate(flagged, n), "by_reason": by_reason},
            "original_sharpness": _stats(sharpness),
            "blur_detected": {level: _rate(count, n) for level, count in blur.items()}}


# ---------------------------------------------------------------------------
# H2 AI 촬영 점검 (기준 고정, 검증용 LIDC)
# ---------------------------------------------------------------------------
def h2_ai_heldout(images, skip_clipping: bool) -> dict:
    sides, levels = CONFIG["clip_sides"], CONFIG["clip_levels"]
    kinds: dict[str, dict] = {}
    heart, small_lung = {}, {}
    clip = {"n": 0, "original_flagged": 0, "control_flagged": 0, "wrong_side": 0,
            "hit": {str(level): 0 for level in levels}, "unavailable": {str(level): 0 for level in levels},
            "passed": {str(level): 0 for level in levels}}
    mistakes = []
    for name, _patient, kind, gray in images:
        base = segment.segment_chest(gray)
        entry = kinds.setdefault(kind, {"n": 0, "ok": 0})
        entry["n"] += 1
        entry["ok"] += base["confidence"] == "ok"
        area = base["area_fraction"]
        heart.setdefault(kind, []).append(area["Heart"])
        small_lung.setdefault(kind, []).append(min(area["Left Lung"], area["Right Lung"]))
        expected_ok = kind in FRONTAL_KINDS
        if (base["confidence"] == "ok") != expected_ok:
            mistakes.append({"name": name, "kind": kind, "confidence": base["confidence"],
                             "heart": _r(area["Heart"]), "smaller_lung": _r(min(area["Left Lung"], area["Right Lung"]))})
        if not expected_ok or base["confidence"] != "ok":
            continue
        clip["n"] += 1
        capture = segment.check_capture(base)
        clip["original_flagged"] += capture["status"] != segment.CAPTURE_PASS
        if capture["status"] != segment.CAPTURE_PASS:
            mistakes.append({"name": name, "kind": kind, "original_capture": capture["status"],
                             "clipped_sides": capture["clipped_sides"]})
        if skip_clipping:
            continue
        roi = segment.lung_roi(base["masks"])
        del base
        for side in sides:
            control = segment.check_capture(segment.segment_chest(aexp.cut_lung(gray, roi, side, None)))
            clip["control_flagged"] += control["status"] != segment.CAPTURE_PASS
            for level in levels:
                checked = segment.check_capture(segment.segment_chest(aexp.cut_lung(gray, roi, side, level)))
                hit = side in checked["clipped_sides"]
                clip["hit"][str(level)] += hit
                clip["unavailable"][str(level)] += (not hit) and checked["status"] == segment.CAPTURE_UNAVAILABLE
                clip["passed"][str(level)] += checked["status"] == segment.CAPTURE_PASS
                clip["wrong_side"] += any(other != side for other in checked["clipped_sides"])
    frontal_n = sum(kinds.get(k, {"n": 0})["n"] for k in FRONTAL_KINDS)
    frontal_ok = sum(kinds.get(k, {"ok": 0})["ok"] for k in FRONTAL_KINDS)
    other_n = sum(kinds.get(k, {"n": 0})["n"] for k in OTHER_KINDS)
    other_ok = sum(kinds.get(k, {"ok": 0})["ok"] for k in OTHER_KINDS)
    per_level = clip["n"] * len(sides)
    return {
        "by_kind": {k: {"n": v["n"], "confidence_ok": int(v["ok"]),
                        "heart_fraction": _stats(heart[k]), "smaller_lung_fraction": _stats(small_lung[k])}
                    for k, v in sorted(kinds.items())},
        "frontal_group_found": _rate(frontal_ok, frontal_n),
        "other_group_sent_to_unavailable": _rate(other_n - other_ok, other_n),
        "clipping": None if skip_clipping else {
            "n_images": clip["n"],
            "control_false_positive": _rate(clip["control_flagged"], per_level),
            "by_level": {level: {"hit": _rate(clip["hit"][level], per_level),
                                 "unavailable": clip["unavailable"][level], "passed": clip["passed"][level]}
                         for level in clip["hit"]},
            "wrong_side_flags": {"count": clip["wrong_side"], "of": per_level * len(levels)},
        },
        "original_capture_false_positive": _rate(clip["original_flagged"], clip["n"]),
        "unexpected": mistakes,
        "rule": {key: segment.CONFIG[key] for key in ("min_heart_fraction", "min_lung_fraction", "clip_band", "clip_min_touch")},
    }


# ---------------------------------------------------------------------------
# H3 분할 정확도 (Montgomery: 폐는 NLM 정답, 심장은 PhysioNet 정답)
# ---------------------------------------------------------------------------
def h3_external_accuracy(files: list[dict]) -> dict:
    rows = []
    for row in files:
        gray = cv2.imread(str(row["image"]), cv2.IMREAD_GRAYSCALE)
        truth_left_side = read_mask(row["image_left"], gray.shape)    # 영상의 왼쪽 = 환자의 오른쪽 폐
        truth_right_side = read_mask(row["image_right"], gray.shape)  # 영상의 오른쪽 = 환자의 왼쪽 폐
        truth_heart = read_mask(row["heart"], gray.shape)
        result = segment.segment_chest(gray)
        masks = result["masks"]
        capture = segment.check_capture(result)
        both_truth, both_pred = truth_left_side | truth_right_side, masks["Left Lung"] | masks["Right Lung"]
        overlap = int((both_truth & both_pred).sum())
        # Montgomery 정답은 "심장 뒤의 폐"를 뺀다 (ReadMe). 정의를 맞춰 본 보조 지표: 예측 폐에서 예측 심장을 뺀다.
        pred_no_heart = both_pred & ~masks["Heart"]
        # 실제 폐 잘림: 사람이 그린 폐 정답에 AI 촬영 점검과 같은 규칙(경계 띠, 닿은 길이)을 적용한다.
        truth_touch = segment.lung_border_touch({"Right Lung": truth_left_side, "Left Lung": truth_right_side})
        truth_clipped = [side for side in CONFIG["clip_sides"] if truth_touch[side] >= segment.CONFIG["clip_min_touch"]]
        rows.append({
            "name": row["name"], "abnormal": row["abnormal"], "confidence": result["confidence"],
            "capture": capture["status"], "clipped_sides": capture["clipped_sides"],
            "truth_clipped": truth_clipped, "truth_touch": {side: _r(value) for side, value in truth_touch.items()},
            "dice_lungs": aexp.dice(both_truth, both_pred), "iou_lungs": iou(both_truth, both_pred),
            "precision_lungs": overlap / max(1, int(both_pred.sum())), "recall_lungs": overlap / max(1, int(both_truth.sum())),
            "dice_lungs_heart_excluded": aexp.dice(both_truth, pred_no_heart),
            "dice_right_lung": aexp.dice(truth_left_side, masks["Right Lung"]),
            "dice_left_lung": aexp.dice(truth_right_side, masks["Left Lung"]),
            "dice_swapped": aexp.dice(truth_left_side, masks["Left Lung"]),   # 좌우를 바꿔 짝지었을 때 (짝이 맞는지 확인용)
            "dice_heart": aexp.dice(truth_heart, masks["Heart"]), "iou_heart": iou(truth_heart, masks["Heart"]),
        })

    def summary(subset: list[dict]) -> dict:
        if not subset:
            return {"n": 0}
        out = {key: _stats([r[key] for r in subset]) for key in
               ("dice_lungs", "iou_lungs", "precision_lungs", "recall_lungs", "dice_lungs_heart_excluded",
                "dice_right_lung", "dice_left_lung", "dice_heart", "iou_heart")}
        out["n"] = len(subset)
        out["lungs_below"] = sum(r["dice_lungs"] < CONFIG["low_dice"] for r in subset)
        out["heart_below"] = sum(r["dice_heart"] < CONFIG["low_dice"] for r in subset)
        return out

    n = len(rows)
    truth_sets = [set(r["truth_clipped"]) for r in rows]
    pred_sets = [set(r["clipped_sides"]) for r in rows]
    clipping_vs_truth = {
        "images_truly_clipped": sum(bool(t) for t in truth_sets),
        "images_flagged": sum(bool(q) for q in pred_sets),
        "images_flagged_and_truly_clipped": sum(bool(t) and bool(q) for t, q in zip(truth_sets, pred_sets)),
        "images_not_clipped": sum(not t for t in truth_sets),
        "images_not_clipped_but_flagged": sum((not t) and bool(q) for t, q in zip(truth_sets, pred_sets)),
        "side_correct": sum(len(t & q) for t, q in zip(truth_sets, pred_sets)),
        "side_false": sum(len(q - t) for t, q in zip(truth_sets, pred_sets)),
        "side_missed": sum(len(t - q) for t, q in zip(truth_sets, pred_sets)),
        "missed": [{"name": r["name"], "truth_clipped": r["truth_clipped"], "truth_touch": r["truth_touch"],
                    "capture": r["capture"], "dice_lungs": _r(r["dice_lungs"])}
                   for r, t, q in zip(rows, truth_sets, pred_sets) if t - q],
    }
    worst = sorted(rows, key=lambda r: r["dice_lungs"])[:5]
    worst_heart = sorted(rows, key=lambda r: r["dice_heart"])[:5]
    return {
        "images": n,
        "all": summary(rows),
        "normal": summary([r for r in rows if not r["abnormal"]]),
        "abnormal": summary([r for r in rows if r["abnormal"]]),
        "dice_swapped_mean": _r(np.mean([r["dice_swapped"] for r in rows])) if rows else None,
        "confidence_ok": _rate(sum(r["confidence"] == "ok" for r in rows), n),
        "capture": {status: sum(r["capture"] == status for r in rows)
                    for status in (segment.CAPTURE_PASS, segment.CAPTURE_REVIEW, segment.CAPTURE_UNAVAILABLE)},
        "capture_review": [{"name": r["name"], "clipped_sides": r["clipped_sides"], "truth_clipped": r["truth_clipped"]}
                           for r in rows if r["capture"] == segment.CAPTURE_REVIEW],
        "clipping_vs_truth": clipping_vs_truth,
        "worst_lungs": [{"name": r["name"], "dice": _r(r["dice_lungs"])} for r in worst],
        "worst_heart": [{"name": r["name"], "dice": _r(r["dice_heart"])} for r in worst_heart],
        "low_dice": CONFIG["low_dice"],
    }


# ---------------------------------------------------------------------------
# 실행
# ---------------------------------------------------------------------------
def run(skip_clipping: bool = False, skip_ai: bool = False, limit: int | None = None) -> dict:
    heldout_dir, montgomery_dir = ROOT / CONFIG["heldout_dir"], ROOT / CONFIG["montgomery_dir"]
    result = {"config": {**CONFIG, "checker_version": CHECKER_VERSION, "segment_version": segment.SEGMENT_VERSION,
                         "segment_config": {k: (list(v) if isinstance(v, tuple) else v) for k, v in segment.CONFIG.items()}}}
    started = time.perf_counter()
    if heldout_dir.exists():
        result["h1_heldout"] = h1_quality_heldout(iter_heldout(heldout_dir, limit))
        if not skip_ai:
            result["h2_heldout"] = h2_ai_heldout(iter_heldout(heldout_dir, limit), skip_clipping)
    files = montgomery_files(montgomery_dir, limit) if montgomery_dir.exists() else []
    if files:
        result["h1_external"] = h1_quality_external(files)
        if not skip_ai:
            result["h3_external"] = h3_external_accuracy(files)
    result["seconds"] = _r(time.perf_counter() - started, 1)
    return result


def main(argv: list[str] | None = None) -> Path:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--skip-clipping", action="store_true", help="폐 자르기 실험(추론 약 1,300회)을 건너뛴다")
    parser.add_argument("--skip-ai", action="store_true", help="AI 모델이 필요한 실험(H2, H3)을 건너뛴다")
    parser.add_argument("--limit", type=int, default=None, help="자료마다 앞에서부터 이 수만큼만 (동작 확인용)")
    parser.add_argument("--download", action="store_true", help="검증용 LIDC와 Montgomery 자료를 받고 끝낸다")
    args = parser.parse_args(argv)
    if args.download:
        download_data()
        return ROOT / CONFIG["heldout_dir"]

    result = run(args.skip_clipping, args.skip_ai, args.limit)
    out_dir = ROOT / CONFIG["out_dir"]
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / ("result.json" if args.limit is None else f"result_limit{args.limit}.json")
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1))
    for key in ("h1_heldout", "h1_external"):
        if key in result:
            print(key, "원본 오탐", result[key]["original_false_positive"]["count"], "/", result[key]["images"])
    if "h3_external" in result:
        all_rows = result["h3_external"]["all"]
        print("H3 폐 Dice", all_rows["dice_lungs"]["mean"], "±", all_rows["dice_lungs"]["std"],
              "| 심장 Dice", all_rows["dice_heart"]["mean"], "±", all_rows["dice_heart"]["std"])
    print("저장:", path, f'({result["seconds"]}초)')
    return path


if __name__ == "__main__":
    main()
