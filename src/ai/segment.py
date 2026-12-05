"""흉부 X-ray 구조 분할과 AI 촬영 점검 (C 소유).

과제 요구: "영상 입력 → AI 모델 추론 → 결과 표시". 이 파일은 그중 추론과 판정을 맡는다.

- 문제 유형: 분할(segmentation). 영상의 픽셀마다 어느 구조(폐·심장 등)인지 찾는다.
- 모델: TorchXRayVision의 `chestx_det.PSPNet` (공개 사전학습 모델, 이 프로젝트에서 추가 학습하지 않음).
  출처: Cohen et al., "TorchXRayVision: A library of chest X-ray datasets and models", MIDL 2022.
  학습 데이터: ChestX-Det (Lian et al., IEEE TMI 2021). 구조 14개를 찾는다.
- 흐름: (H, W) uint8 흑백 영상 → 512×512로 줄임 → 모델 추론 → 구조별 확률 → 마스크 → 원래 크기로 되돌림.
- 쓰임: 분할 결과로 **폐가 영상 밖으로 잘렸는지**를 점검한다 (`check_capture`). 화질 점검(밝기·대비·흐림)이
  보지 못하는 "촬영 범위" 문제를 본다.

설정은 CONFIG 한 곳에 모았다. 값의 근거와 실험 결과는 docs/experiments/ai_capture_check.md.

한계
- 정면 흉부 X-ray로 학습된 모델이다. 측면 영상, 뼈 강조 영상, 흉부가 아닌 영상에서는 폐·심장을 찾지 못한다.
  이때는 폐 잘림을 판단하지 않고 "unavailable"(AI 점검 불가)로 돌려준다.
- "pass"는 폐가 영상 경계에 닿지 않았다는 뜻일 뿐, 영상이 좋다거나 진단할 수 있다는 판정이 아니다.
- 교육용 기능이며 진단 도구가 아니다.

torch·torchxrayvision은 추론할 때만 불러온다. 설치되어 있지 않아도 앱의 다른 기능은 그대로 동작하고,
`is_available()`이 False를 돌려준다.
"""

import importlib.util
import threading
import warnings
from functools import lru_cache

import cv2
import numpy as np

from src.errors import NotFoundError, ValidationError

#: 분할·판정 방식의 버전. 설정이나 판정 규칙이 바뀌면 올린다.
SEGMENT_VERSION = "1.0.0"

CONFIG = {
    "model_name": "chestx-det-pspnet",
    "input_side": 512,              # 모델 입력 크기 (모델이 학습된 크기)
    "resize": "squash",             # 가로·세로를 각각 512로 맞춘다. 여백을 채우는 방식과 결과가 거의 같았다
    "threshold": 0.5,               # 확률이 이 값보다 크면 그 구조로 본다
    "keep_largest": True,           # 구조마다 가장 큰 덩어리만 남긴다 (떨어진 작은 조각 제거)
    "default_structures": ("Left Lung", "Right Lung", "Heart"),
    "min_heart_fraction": 0.02,     # 심장 면적 / 영상 면적이 이보다 작으면 신뢰 낮음
    "min_lung_fraction": 0.05,      # 한쪽 폐 면적 / 영상 면적이 이보다 작으면 신뢰 낮음
    "clip_band": 0.01,              # 폐 잘림: 영상 경계에서 변 길이의 1% 두께 띠를 본다
    "clip_min_touch": 0.03,         # 그 띠 안에 폐가 변 길이의 3% 이상 있으면 그쪽이 잘린 것으로 본다
}

#: 촬영 점검 상태 (check_capture의 status)
CAPTURE_PASS = "pass"
CAPTURE_REVIEW = "review"
CAPTURE_UNAVAILABLE = "unavailable"

#: 잘린 쪽 이름 (영상에서 보이는 방향 기준). check_capture는 이 순서로 돌려준다.
SIDE_LABELS = {"top": "위쪽", "bottom": "아래쪽", "left": "왼쪽", "right": "오른쪽"}

#: 화면에 보여 줄 한국어 이름 (모델의 영어 이름 → 한국어). 왼쪽·오른쪽은 환자 기준이다.
STRUCTURE_LABELS = {
    "Left Clavicle": "왼쪽 쇄골", "Right Clavicle": "오른쪽 쇄골",
    "Left Scapula": "왼쪽 견갑골", "Right Scapula": "오른쪽 견갑골",
    "Left Lung": "왼쪽 폐", "Right Lung": "오른쪽 폐",
    "Left Hilus Pulmonis": "왼쪽 폐문", "Right Hilus Pulmonis": "오른쪽 폐문",
    "Heart": "심장", "Aorta": "대동맥", "Facies Diaphragmatica": "횡격막",
    "Mediastinum": "종격동", "Weasand": "기관", "Spine": "척추",
}

#: 윤곽선 색 (RGB)
STRUCTURE_COLORS = {
    "Left Lung": (80, 220, 80), "Right Lung": (40, 200, 230), "Heart": (255, 90, 40),
    "Spine": (250, 220, 60), "Mediastinum": (200, 120, 255), "Aorta": (255, 120, 180),
}
_DEFAULT_COLOR = (255, 255, 255)

_WEIGHTS_NAME = "pspnet_chestxray_best_model_4.pth"

# 모델 불러오기와 추론은 한 번에 하나씩만 한다. 여러 사람이 동시에 눌러도 모델을 두 번 불러오거나
# 추론이 겹쳐 메모리가 한꺼번에 늘지 않게 한다 (서버 메모리가 작다).
_LOCK = threading.Lock()


def is_available() -> bool:
    """torch와 torchxrayvision이 설치되어 있으면 True. 무거운 import를 하지 않는다."""
    return all(importlib.util.find_spec(name) is not None for name in ("torch", "torchxrayvision"))


@lru_cache(maxsize=1)
def _load_model():
    """모델을 한 번만 불러온다 (약 3초). 가중치 273MB는 처음 한 번만 내려받는다."""
    if not is_available():
        raise NotFoundError("AI 모델 라이브러리(torch, torchxrayvision)가 설치되어 있지 않습니다.")
    import torch
    import torchxrayvision as xrv

    torch.manual_seed(0)
    try:
        model = xrv.baseline_models.chestx_det.PSPNet()
    except Exception as err:   # 가중치를 내려받지 못했거나 파일이 깨진 경우
        raise NotFoundError("AI 모델 파일을 불러오지 못했습니다. 인터넷 연결을 확인한 뒤 다시 시도해 주세요.") from err
    model.eval()
    return model


def model_info() -> dict:
    """기록·보고서용 모델 정보 (JSON으로 저장할 수 있는 값만)."""
    info = {"model_name": CONFIG["model_name"], "weights": _WEIGHTS_NAME, "input_side": CONFIG["input_side"],
            "threshold": CONFIG["threshold"], "segment_version": SEGMENT_VERSION}
    try:
        import torch
        import torchxrayvision as xrv
    except ImportError:     # 설치되어 있지 않으면 라이브러리 버전은 뺀다
        return info
    info.update({"torchxrayvision": xrv.__version__, "torch": torch.__version__})
    return info


def _check_gray(gray: np.ndarray) -> None:
    if not isinstance(gray, np.ndarray) or gray.ndim != 2 or gray.dtype != np.uint8:
        raise ValidationError("영상은 (H, W) 모양의 uint8 grayscale 배열이어야 합니다.")
    if gray.size == 0:
        raise ValidationError("빈 영상은 처리할 수 없습니다.")


def _largest_piece(mask: np.ndarray) -> np.ndarray:
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    if count <= 2:      # 배경 + 덩어리 0개 또는 1개
        return mask
    return labels == (1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA])))


def _confidence(fractions: dict) -> tuple[str, list[str]]:
    """면적 비율로 결과를 믿을 만한지 본다. 반환: ("ok" 또는 "low", 사유 목록)."""
    reasons = []
    if fractions["Heart"] < CONFIG["min_heart_fraction"]:
        reasons.append("심장을 거의 찾지 못했습니다.")
    for name in ("Left Lung", "Right Lung"):
        if fractions[name] < CONFIG["min_lung_fraction"]:
            reasons.append(f"{STRUCTURE_LABELS[name]}를 거의 찾지 못했습니다.")
    return ("low" if reasons else "ok"), reasons


def _predict(gray: np.ndarray) -> tuple[list[str], np.ndarray]:
    """모델을 실행해 (구조 이름 목록, 확률 배열 (14, 512, 512))을 돌려준다. 테스트에서는 이 함수를 바꿔 끼운다."""
    with _LOCK:
        model = _load_model()
        import torch
        import torchxrayvision as xrv

        side = CONFIG["input_side"]
        small = cv2.resize(gray, (side, side), interpolation=cv2.INTER_AREA).astype(np.float32)
        tensor = torch.from_numpy(xrv.datasets.normalize(small, 255))[None, None]   # 0~255 → -1024~1024
        with torch.no_grad(), warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)    # 라이브러리 안의 오래된 함수 경고 (결과와 무관)
            probs = torch.sigmoid(model(tensor))[0].numpy()
    return list(model.targets), probs


def segment_chest(gray: np.ndarray) -> dict:
    """흉부 X-ray에서 구조 14개의 마스크를 찾는다. 입력은 수정하지 않는다.

    반환::

        {
            "masks": {"Left Lung": (H, W) bool 배열, ...},   # 구조 14개, 원본 크기
            "area_fraction": {"Left Lung": 0.137, ...},      # 마스크 면적 / 영상 면적
            "confidence": "ok" | "low",                      # low면 폐나 심장을 찾지 못한 것
            "confidence_reasons": ["심장을 거의 찾지 못했습니다."],
            "model": {...},                                  # model_info()
        }

    잘못된 영상은 ValidationError, 모델을 쓸 수 없으면(라이브러리·가중치 없음) NotFoundError.
    같은 영상에는 항상 같은 결과가 나온다 (추론에 무작위 요소가 없다).
    """
    _check_gray(gray)
    names, probs = _predict(gray)
    height, width = gray.shape

    masks, fractions = {}, {}
    for name, prob in zip(names, probs):
        mask = cv2.resize(prob, (width, height), interpolation=cv2.INTER_LINEAR) > CONFIG["threshold"]
        if CONFIG["keep_largest"]:
            mask = _largest_piece(mask)
        masks[name] = mask
        fractions[name] = round(float(mask.mean()), 4)
    confidence, reasons = _confidence(fractions)
    return {"masks": masks, "area_fraction": fractions, "confidence": confidence,
            "confidence_reasons": reasons, "model": model_info()}


def draw_overlay(gray: np.ndarray, masks: dict, structures=None, thickness: int | None = None) -> np.ndarray:
    """원본 위에 고른 구조의 윤곽선을 그린 (H, W, 3) RGB 영상을 돌려준다. 입력은 수정하지 않는다."""
    _check_gray(gray)
    structures = structures or CONFIG["default_structures"]
    thickness = thickness or max(2, round(max(gray.shape) / 300))
    image = cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)
    for name in structures:
        if name not in masks:
            raise ValidationError(f"알 수 없는 구조 이름입니다: {name}")
        contours, _ = cv2.findContours(masks[name].astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        cv2.drawContours(image, contours, -1, STRUCTURE_COLORS.get(name, _DEFAULT_COLOR), thickness)
    return image


def lung_roi(masks: dict) -> dict | None:
    """양쪽 폐를 감싸는 사각형을 ROI 형식(x, y, width, height)으로 돌려준다. 폐가 없으면 None."""
    lung = masks["Left Lung"] | masks["Right Lung"]
    if not lung.any():
        return None
    ys, xs = np.where(lung)
    return {"x": int(xs.min()), "y": int(ys.min()),
            "width": int(xs.max() - xs.min() + 1), "height": int(ys.max() - ys.min() + 1)}


def lung_border_touch(masks: dict) -> dict:
    """변마다, 경계 띠 안에 폐 마스크가 있는 길이의 비율(0~1)을 돌려준다. 키는 top, bottom, left, right."""
    lung = masks["Left Lung"] | masks["Right Lung"]
    height, width = lung.shape
    band_h, band_w = max(1, round(height * CONFIG["clip_band"])), max(1, round(width * CONFIG["clip_band"]))
    return {"top": float(lung[:band_h].any(axis=0).mean()), "bottom": float(lung[-band_h:].any(axis=0).mean()),
            "left": float(lung[:, :band_w].any(axis=1).mean()), "right": float(lung[:, -band_w:].any(axis=1).mean())}


def check_capture(result: dict) -> dict:
    """segment_chest 결과로 촬영 범위를 점검한다 (AI 촬영 점검). 정면 흉부 영상만 대상이다.

    반환::

        {
            "status": "pass" | "review" | "unavailable",
            "reasons": ["폐가 영상 아래쪽에서 잘렸을 수 있습니다."],
            "clipped_sides": ["bottom"],
            "border_touch": {"top": 0.0, "bottom": 0.41, "left": 0.0, "right": 0.0},
        }

    - unavailable: 모델이 폐나 심장을 찾지 못했다 (측면 영상 등). 폐 잘림은 판단하지 않는다.
    - review: 폐가 영상 경계에 닿아 있다 (잘렸을 수 있음).
    - pass: 위 두 가지에 걸리지 않았다. 영상이 좋다는 뜻은 아니다.
    """
    touch = {side: round(value, 4) for side, value in lung_border_touch(result["masks"]).items()}
    if result["confidence"] == "low":
        return {"status": CAPTURE_UNAVAILABLE, "clipped_sides": [], "border_touch": touch,
                "reasons": ["AI가 폐나 심장을 찾지 못했습니다. 정면 흉부 영상이 아닐 수 있습니다."]}
    sides = [side for side in SIDE_LABELS if touch[side] >= CONFIG["clip_min_touch"]]
    reasons = [f"폐가 영상 {SIDE_LABELS[side]}에서 잘렸을 수 있습니다." for side in sides]
    return {"status": CAPTURE_REVIEW if sides else CAPTURE_PASS, "reasons": reasons,
            "clipped_sides": sides, "border_touch": touch}
