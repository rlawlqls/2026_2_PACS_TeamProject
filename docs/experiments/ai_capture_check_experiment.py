"""AI 촬영 점검(분할 모델) 설정 근거와 좋은 사례·나쁜 사례 실험 (C 소유, TEAM_CONTRACT §8.5).

`src/ai/segment.py`의 설정(CONFIG)이 어디서 나왔는지 다시 계산하고, 폐 잘림 점검이 의도대로 동작하는지 센다.
결과 표는 `docs/experiments/ai_capture_check.md`에 옮겨 적는다.

실험
- E1 정면·그 밖 구분: LIDC 23장에서 폐·심장 면적 비율과 신뢰도(ok/low)
- E2 크기 맞추기: 가로·세로를 각각 512로 맞추기(squash)와 여백 채우기(pad)의 결과 겹침
- E3 화질 저하: 흐림·어두움·밝음·낮은 대비를 준 정면 영상에서 분할 결과가 얼마나 유지되는지
- E4 폐 잘림: 정면 영상의 폐를 5~30% 잘라 낸 영상을 잡는지, 잘리지 않은 영상을 잘못 잡는지
- E5 실행 시간: 모델 불러오기와 영상 1장 추론

실행 (저장소 루트에서, 약 10분):

    python docs/experiments/ai_capture_check_experiment.py
    python docs/experiments/ai_capture_check_experiment.py --images        # 예시 그림도 저장

LIDC는 `dicom_data/`에 있어야 한다 (`sample_data/download_lidc.py`, 커밋하지 않음).
결과 JSON과 그림은 `--out` 폴더(기본 `data/experiments/ai_capture_check`, .gitignore 대상)에 저장한다.
판정은 모두 실제 `segment_chest`·`check_capture`를 호출한다. 추론에는 무작위 요소가 없어 다시 실행해도 같은 값이 나온다.

정답 마스크가 없는 데이터라 분할 정확도(정답과의 겹침)는 재지 않았다. 겹침(Dice)은 모두 "같은 영상의 원본 결과"와 비교한 값이다.
"""

import argparse
import importlib.util
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ai import segment  # noqa: E402
from src.dicom_io import to_gray  # noqa: E402
from src.quality.checker import check_quality  # noqa: E402
from src.quality.thresholds import DEFAULT_THRESHOLDS  # noqa: E402

# ---------------------------------------------------------------------------
# 실험 설정 (값을 바꾸면 결과 표도 다시 만든다)
# ---------------------------------------------------------------------------
CONFIG = {
    "data_dir": "dicom_data",
    # 사람이 눈으로 보고 정한 정면 영상 12장 (환자 폴더, 파일 이름). 나머지 11장은 측면 9장 + 뼈 강조 2장.
    "frontal_files": [
        ("LIDC-IDRI-0001", "00000001.dcm"), ("LIDC-IDRI-0002", "00000001.dcm"), ("LIDC-IDRI-0003", "00000001.dcm"),
        ("LIDC-IDRI-0003", "00000005.dcm"), ("LIDC-IDRI-0005", "00000001.dcm"), ("LIDC-IDRI-0006", "00000001.dcm"),
        ("LIDC-IDRI-0007", "00000001.dcm"), ("LIDC-IDRI-0007", "00000004.dcm"), ("LIDC-IDRI-0008", "00000001.dcm"),
        ("LIDC-IDRI-0009", "00000001.dcm"), ("LIDC-IDRI-0011", "00000001.dcm"), ("LIDC-IDRI-0012", "00000001.dcm"),
    ],
    # E3: 화질 저하 (이름: (종류, 값)). blur는 화면(긴 변 512px) 기준 σ, 나머지는 quality_thresholds_experiment의 식.
    "degradations": {
        "blur_2px": ("blur", 2.0),
        "blur_4px": ("blur", 4.0),
        "dark_0.35": ("dark", 0.35),
        "bright_0.35": ("bright", 0.35),
        "low_contrast_0.6": ("low_contrast", 0.6),
    },
    # E4: 폐를 감싸는 사각형의 몇 %를 잘라 낼지. 대조군은 폐와 영상 끝 사이 여백의 절반만 자른다 (폐는 그대로).
    "clip_levels": [0.05, 0.10, 0.20, 0.30],
    "clip_sides": ["top", "bottom", "left", "right"],
    "timing_runs": 5,
}

_QUALITY_EXPERIMENT = ROOT / "docs" / "experiments" / "quality_thresholds_experiment.py"


def _quality_helpers():
    """화질 저하 함수는 기준값 실험(quality_thresholds_experiment.py)의 것을 그대로 쓴다."""
    spec = importlib.util.spec_from_file_location("quality_thresholds_experiment", _QUALITY_EXPERIMENT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# 영상 준비
# ---------------------------------------------------------------------------
def load_lidc(data_dir: Path) -> list[dict]:
    """LIDC DICOM을 읽어 [{'name', 'frontal', 'gray'}] (경로 이름순). 등록 흐름처럼 to_gray로 변환한다."""
    frontal = set(CONFIG["frontal_files"])
    items = []
    for path in sorted(Path(data_dir).glob("**/*.dcm")):
        patient = next((part for part in path.parts if part.startswith("LIDC-IDRI-")), "")
        items.append({"name": f"{patient}/{path.name}", "frontal": (patient, path.name) in frontal,
                      "gray": to_gray(path.read_bytes())})
    return items


def dice(a: np.ndarray, b: np.ndarray) -> float:
    """두 마스크의 겹침 (0~1). 둘 다 비어 있으면 1."""
    total = int(a.sum()) + int(b.sum())
    return 1.0 if total == 0 else float(2 * int((a & b).sum()) / total)


def lungs(masks: dict) -> np.ndarray:
    return masks["Left Lung"] | masks["Right Lung"]


def pad_square(gray: np.ndarray) -> tuple[np.ndarray, int, int]:
    """검은 여백을 채워 정사각형으로 만든다. 반환: (영상, 위 여백, 왼쪽 여백)."""
    height, width = gray.shape
    side = max(height, width)
    top, left = (side - height) // 2, (side - width) // 2
    padded = cv2.copyMakeBorder(gray, top, side - height - top, left, side - width - left,
                                cv2.BORDER_CONSTANT, value=0)
    return padded, top, left


def segment_padded(gray: np.ndarray) -> dict:
    """여백 채우기 방식으로 분할한 마스크 (원본 크기로 잘라 돌려준다)."""
    padded, top, left = pad_square(gray)
    height, width = gray.shape
    masks = segment.segment_chest(padded)["masks"]
    return {name: mask[top:top + height, left:left + width] for name, mask in masks.items()}


def cut_lung(gray: np.ndarray, roi: dict, side: str, fraction: float | None) -> np.ndarray:
    """폐 사각형(roi)의 fraction만큼을 side 쪽에서 잘라 낸 영상. fraction이 None이면 대조군
    (폐와 영상 끝 사이 여백의 절반만 잘라 폐는 그대로 둔다)."""
    height, width = gray.shape
    x0, y0 = roi["x"], roi["y"]
    x1, y1 = x0 + roi["width"] - 1, y0 + roi["height"] - 1
    if side == "top":
        cut = y0 // 2 if fraction is None else round(y0 + (y1 - y0) * fraction)
        out = gray[cut:]
    elif side == "bottom":
        cut = (y1 + height) // 2 if fraction is None else round(y1 - (y1 - y0) * fraction)
        out = gray[:cut]
    elif side == "left":
        cut = x0 // 2 if fraction is None else round(x0 + (x1 - x0) * fraction)
        out = gray[:, cut:]
    elif side == "right":
        cut = (x1 + width) // 2 if fraction is None else round(x1 - (x1 - x0) * fraction)
        out = gray[:, :cut]
    else:
        raise ValueError(f"알 수 없는 변: {side}")
    return np.ascontiguousarray(out)


def _r(value: float) -> float:
    return round(float(value), 3)


def _span(values: list[float]) -> dict:
    return {"min": _r(min(values)), "median": _r(np.median(values)), "max": _r(max(values))}


# ---------------------------------------------------------------------------
# 실험
# ---------------------------------------------------------------------------
def e1_view_separation(lidc: list[dict], results: list[dict]) -> dict:
    """정면 12장과 그 밖 11장에서 폐·심장 면적 비율과 신뢰도."""
    rows = []
    for item, result in zip(lidc, results):
        fractions = result["area_fraction"]
        rows.append({"name": item["name"], "frontal": item["frontal"],
                     "size": f'{item["gray"].shape[1]}x{item["gray"].shape[0]}',
                     "heart": fractions["Heart"], "left_lung": fractions["Left Lung"],
                     "right_lung": fractions["Right Lung"], "confidence": result["confidence"],
                     "capture": segment.check_capture(result)["status"]})

    def group(frontal: bool) -> dict:
        picked = [row for row in rows if row["frontal"] == frontal]
        return {"n": len(picked), "ok": sum(row["confidence"] == "ok" for row in picked),
                "heart": _span([row["heart"] for row in picked]),
                "smaller_lung": _span([min(row["left_lung"], row["right_lung"]) for row in picked])}

    return {"frontal": group(True), "other": group(False), "rows": rows,
            "limits": {"min_heart_fraction": segment.CONFIG["min_heart_fraction"],
                       "min_lung_fraction": segment.CONFIG["min_lung_fraction"]}}


def e2_resize(lidc: list[dict], results: list[dict]) -> dict:
    """squash(현재 설정)와 pad의 결과 겹침. 정사각형 영상은 두 방식이 같으므로 정사각형이 아닌 영상만 센다."""
    rows = []
    for item, result in zip(lidc, results):
        height, width = item["gray"].shape
        if height == width or not item["frontal"]:
            continue
        padded = segment_padded(item["gray"])
        rows.append({"name": item["name"], "size": f"{width}x{height}",
                     "lung": _r(dice(lungs(result["masks"]), lungs(padded))),
                     "heart": _r(dice(result["masks"]["Heart"], padded["Heart"]))})
    if not rows:
        return {"n": 0, "rows": []}
    return {"n": len(rows), "lung": _span([row["lung"] for row in rows]),
            "heart": _span([row["heart"] for row in rows]), "rows": rows}


def e3_degradation(lidc: list[dict], results: list[dict], helpers) -> dict:
    """정면 영상에 화질 저하를 주고, 원본 결과와의 겹침·화질 점검 사유·촬영 점검 상태를 본다."""
    table = {}
    for label, (kind, value) in CONFIG["degradations"].items():
        lung, heart, quality_flagged, capture = [], [], 0, {"pass": 0, "review": 0, "unavailable": 0}
        for item, base in zip(lidc, results):
            if not item["frontal"]:
                continue
            degraded = (helpers.blur_screen(item["gray"], value) if kind == "blur"
                        else helpers.degrade_display(item["gray"], kind, value))
            result = segment.segment_chest(degraded)
            lung.append(dice(lungs(base["masks"]), lungs(result["masks"])))
            heart.append(dice(base["masks"]["Heart"], result["masks"]["Heart"]))
            quality_flagged += bool(check_quality(degraded, DEFAULT_THRESHOLDS)["reasons"])
            capture[segment.check_capture(result)["status"]] += 1
        table[label] = {"n": len(lung), "lung": _span(lung), "heart": _span(heart),
                        "quality_flagged": quality_flagged, "capture": capture}
    return table


def e4_clipping(lidc: list[dict], results: list[dict]) -> dict:
    """정면 영상의 폐를 잘라 낸 영상을 잡는지(미탐)와, 잘리지 않은 영상을 잘못 잡는지(오탐)."""
    sides, levels = CONFIG["clip_sides"], CONFIG["clip_levels"]
    original_flagged, control_flagged, wrong_side, total_cut = 0, 0, 0, 0
    hits = {str(level): {side: 0 for side in sides} for level in levels}
    caught = {str(level): 0 for level in levels}      # 잘린 쪽을 맞혔거나 'AI 점검 불가'로 넘어간 수
    touch_at_smallest, n_frontal = [], 0
    for item, base in zip(lidc, results):
        if not item["frontal"]:
            continue
        n_frontal += 1
        original_flagged += segment.check_capture(base)["status"] != segment.CAPTURE_PASS
        roi = segment.lung_roi(base["masks"])
        for side in sides:
            control = segment.check_capture(segment.segment_chest(cut_lung(item["gray"], roi, side, None)))
            control_flagged += control["status"] != segment.CAPTURE_PASS
            for level in levels:
                checked = segment.check_capture(segment.segment_chest(cut_lung(item["gray"], roi, side, level)))
                total_cut += 1
                hit = side in checked["clipped_sides"]
                hits[str(level)][side] += hit
                caught[str(level)] += hit or checked["status"] == segment.CAPTURE_UNAVAILABLE
                wrong_side += any(other != side for other in checked["clipped_sides"])
                if level == min(levels):
                    touch_at_smallest.append(checked["border_touch"][side])
    per_level = n_frontal * len(sides)
    return {"n_frontal": n_frontal, "original_flagged": original_flagged,
            "control_flagged": control_flagged, "n_control": per_level,
            "hits": {level: {"total": sum(by_side.values()), "of": per_level, "by_side": by_side,
                             "caught_including_unavailable": caught[level]}
                     for level, by_side in hits.items()},
            "wrong_side_flags": wrong_side, "n_cut": total_cut,
            "touch_at_smallest_cut": _span(touch_at_smallest),
            "rule": {"clip_band": segment.CONFIG["clip_band"], "clip_min_touch": segment.CONFIG["clip_min_touch"]}}


def e5_timing(gray: np.ndarray, load_seconds: float, runs: int) -> dict:
    seconds = []
    for _ in range(runs):
        started = time.perf_counter()
        segment.segment_chest(gray)
        seconds.append(time.perf_counter() - started)
    return {"model_load_seconds": _r(load_seconds), "runs": runs, "size": f"{gray.shape[1]}x{gray.shape[0]}",
            "inference_seconds": _span(seconds)}


def save_examples(lidc: list[dict], results: list[dict], out_dir: Path, side: int = 360) -> Path:
    """23장의 분할 결과를 한 장에 모은 그림 (LIDC에서 만든 그림이므로 커밋하지 않는다)."""
    tiles = []
    for item, result in zip(lidc, results):
        overlay = segment.draw_overlay(item["gray"], result["masks"])
        scale = side / max(overlay.shape[:2])
        small = cv2.resize(overlay, (round(overlay.shape[1] * scale), round(overlay.shape[0] * scale)),
                           interpolation=cv2.INTER_AREA)
        tile = cv2.copyMakeBorder(small, 0, side - small.shape[0], 0, side - small.shape[1], cv2.BORDER_CONSTANT)
        text = f'{"frontal" if item["frontal"] else "other"} / {result["confidence"]}'
        cv2.rectangle(tile, (0, 0), (side, 22), (0, 0, 0), -1)
        cv2.putText(tile, text, (4, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)
        tiles.append(cv2.cvtColor(tile, cv2.COLOR_RGB2BGR))
    columns = 6
    tiles += [np.zeros_like(tiles[0])] * (-len(tiles) % columns)
    sheet = np.vstack([np.hstack(tiles[start:start + columns]) for start in range(0, len(tiles), columns)])
    path = out_dir / "lidc_overlays.png"
    cv2.imwrite(str(path), sheet)
    return path


def run(data_dir: Path) -> tuple[dict, list[dict], list[dict]]:
    if not segment.is_available():
        raise SystemExit("torch·torchxrayvision이 설치되어 있지 않습니다 (requirements.txt).")
    lidc = load_lidc(data_dir)
    if not lidc:
        raise SystemExit(f"{data_dir}에 DICOM이 없습니다. sample_data/download_lidc.py로 받으세요.")

    started = time.perf_counter()
    segment._load_model()
    load_seconds = time.perf_counter() - started

    results = [segment.segment_chest(item["gray"]) for item in lidc]
    first_frontal = next(item["gray"] for item in lidc if item["frontal"])
    result = {
        "model": segment.model_info(),
        "config": {key: (list(value) if isinstance(value, tuple) else value) for key, value in segment.CONFIG.items()},
        "n_images": len(lidc),
        "n_frontal": sum(item["frontal"] for item in lidc),
        "e1_view_separation": e1_view_separation(lidc, results),
        "e2_resize": e2_resize(lidc, results),
        "e3_degradation": e3_degradation(lidc, results, _quality_helpers()),
        "e4_clipping": e4_clipping(lidc, results),
        "e5_timing": e5_timing(first_frontal, load_seconds, CONFIG["timing_runs"]),
    }
    return result, lidc, results


def main(argv: list[str] | None = None) -> Path:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", default=str(ROOT / CONFIG["data_dir"]))
    parser.add_argument("--out", default=str(ROOT / "data" / "experiments" / "ai_capture_check"))
    parser.add_argument("--images", action="store_true", help="23장의 분할 결과 그림도 저장")
    args = parser.parse_args(argv)

    result, lidc, results = run(Path(args.data_dir))
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "result.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "e1_view_separation"},
                     ensure_ascii=False, indent=1))
    print(json.dumps({key: result["e1_view_separation"][key] for key in ("frontal", "other", "limits")},
                     ensure_ascii=False, indent=1))
    print(f"\n저장: {path}")
    if args.images:
        print(f"그림: {save_examples(lidc, results, out_dir)}")
    return path


if __name__ == "__main__":
    main()
