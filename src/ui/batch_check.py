"""영상 일괄 자동 점검 화면 (C 소유). 외부에는 render()만 내보낸다.

사람이 영상을 한 장씩 열어 잘 나왔는지 확인하기 어려우므로, 여러 장을 한 번에 올리면 장마다 자동으로 점검하고
"확인 필요"로 나온 영상만 사람이 열어 보게 한다.

흐름
1. 영상 여러 장 선택 (DICOM·PNG·JPEG, 한 번에 MAX_FILES장까지)
2. [점검 시작] → 장마다
   - 화질 점검: `check_quality` (밝기·대비·흐림)
   - AI 촬영 점검: `segment_chest` → `check_capture` (폐 잘림, 정면 흉부 X-ray 전용)
3. 결과 표: 통과 / 확인 필요 / AI 점검 불가 / 읽기 실패 + 사유
4. 표에서 고른 영상을 원본과 AI 윤곽선으로 나란히 보고, 그 오른쪽에서 그 영상의 점검 결과를 읽는다
5. [등록하기] (계약 v2.10·v2.11): 고른 **DICOM** 영상을 **이미 실행한 점검 결과 그대로** 케이스로 등록한다.
   `save_case` → `save_quality_check` → `save_ai_check` 순서로 저장하고 점검은 다시 실행하지 않는다.
   검사 정보는 DICOM 태그(`read_tags`)로 자동 입력하므로 여러 장을 한 번에 등록한다. 한 장이 실패해도
   나머지는 계속한다. 같은 파일을 두 번 등록하면 `save_case`가 거절한다.
   PNG·JPG는 검사 정보가 없어 여기서 등록하지 않고, 케이스 등록 화면에서 한 장씩 등록하라고 안내한다.

[등록하기]를 누르지 않은 영상의 점검 결과는 저장하지 않는다.
영상을 읽는 규칙은 등록(`save_case`)과 같게 맞췄다 (25MB 이하, 파일 내용으로 형식 판별, 16비트 PNG는 최댓값 기준).

`check_one` 등 판정 함수는 Streamlit을 쓰지 않아 테스트에서 바로 부를 수 있다.
`st.session_state` 키는 `batch_` 접두사만 쓴다. 화면을 옮길 때만 `nav_screen`을, 등록한 케이스를 열 때만
탭이 함께 쓰는 `selected_case_id`·`selected_image_id`(§7)를 쓴다.
"""

import hashlib
import html
import io
import logging
import time

import cv2
import numpy as np
import streamlit as st
from PIL import Image, UnidentifiedImageError

from src import dicom_io
from src.ai import segment
from src.errors import AppError, NotFoundError, ValidationError
from src.models import MAX_UPLOAD_BYTES
from src.quality.checker import (LOW_CONTRAST, POSSIBLY_BLURRY, REASON_LABELS, TOO_BRIGHT, TOO_DARK,
                                 check_quality)
from src.quality.thresholds import DEFAULT_THRESHOLDS
from src.services import cases
from src.ui import style

logger = logging.getLogger(__name__)

# 종합 결과 코드
PASS = "pass"
REVIEW = "review"
UNAVAILABLE = "unavailable"
ERROR = "error"

#: 종합 결과 → (화면 표시, 배지 색). 표와 요약은 이 순서로 보여 준다.
STATUS_LABELS = {
    PASS: ("통과", "green"),
    REVIEW: ("확인 필요", "orange"),
    UNAVAILABLE: ("AI 점검 불가", "gray"),
    ERROR: ("읽기 실패", "orange"),
}

BATCH_ROLES = ("registrar", "admin")   # 영상을 등록하는 역할 (§6.1)
MAX_FILES = 20                          # 한 번에 점검하는 영상 수 (1장에 1~4초 걸리고, 올린 파일은 서버 메모리에 있다)
MIN_SIDE = 32                           # §3.1 최소 크기
#: 화면에 보여 줄 영상의 긴 변 (세션에 두는 크기). 전체화면(⛶)은 영상을 이 크기까지만 키우므로,
#: 640이면 넓은 화면 한가운데에 작게 보였다. 자동 점검 탭의 미리보기와 같은 크기로 맞춘다.
PREVIEW_SIDE = 1024
DISPLAY_WIDTH = 480                     # 영상 칸의 너비(px). 넓은 화면에서 늘어나 흐려지지 않게 이 너비까지만 커진다
INFO_MIN_WIDTH = 420                    # 결과 칸이 영상 옆에 있을 때의 최소 너비(px). 창이 좁으면 영상 칸이 먼저 줄어든다
FULLSCREEN_MARGIN = 96                  # 전체화면에서 영상 위아래로 남기는 높이(px): 영상 틀의 여백과 캡션 한 줄
SIDE_BY_SIDE_FROM = 1100                # 창 너비가 이 값(px) 이상이면 결과 칸을 영상 옆에 두고, 더 좁으면 영상 아래로 내린다
_JPEG_QUALITY = 85                      # 미리보기는 JPEG로 줄여 세션에 둔다 (원본+윤곽선 한 장에 약 0.3MB, 20장이면 약 6MB)

INTRO = ("영상 여러 장을 한 번에 올리면 장마다 화질 점검과 AI 촬영 점검을 실행합니다. "
         "사람은 '확인 필요'로 나온 영상만 열어 보면 됩니다.")
RESULT_NOTE = (
    "'통과'는 점검 항목에 걸리지 않았다는 뜻이며 영상이 좋다는 판정이 아닙니다. "
    "'AI 점검 불가'는 AI가 폐나 심장을 찾지 못한 영상입니다 (측면 영상 등 정면 흉부 X-ray가 아닐 수 있음). "
    "이때도 화질 점검은 실행됩니다. 교육용 기능이며 진단에 쓸 수 없습니다."
)
NOT_SAVED_NOTE = ("점검만으로는 아무것도 저장되지 않습니다. 점검한 뒤 DICOM 영상을 골라 [등록하기]를 누르면 "
                  "케이스로 등록되고, 이미 실행한 점검 결과가 함께 저장됩니다.")
#: 검사 종류 (§3.3, save_case가 받는 값)와 화면 표시
EXAM_TYPES = ["X-ray", "CT", "MRI", "Other"]
EXAM_LABELS = {"X-ray": "X-ray", "CT": "CT", "MRI": "MRI", "Other": "기타"}
AI_EXAM_TYPE = "X-ray"   # AI 촬영 점검은 흉부 X-ray 전용이라, 다른 검사 종류로 등록하면 AI 결과는 저장하지 않는다
STALE_REGISTER_NOTE = "올린 파일이 점검한 뒤에 바뀌어 등록할 수 없습니다. [점검 시작]으로 다시 점검해 주세요."
#: PNG·JPG 줄의 안내 (계약 v2.11): 검사 정보를 장마다 입력받지 않도록, 일괄 점검에서는 DICOM만 등록한다
NOT_DICOM_NOTE = ("PNG·JPG 영상은 여기서 등록하지 않습니다. 검사 정보가 없어서, 케이스 목록의 "
                  "[케이스 등록]에서 한 장씩 등록해 주세요.")
AI_OFF_NOTE = ("AI 모델 라이브러리(torch, torchxrayvision)가 설치되어 있지 않아 화질 점검만 실행합니다. "
               "폐 잘림은 확인하지 않습니다.")
AI_OFF_TEXT = "실행 안 함"
QUALITY_OK_TEXT = "경고 없음"
CAPTURE_OK_TEXT = "폐 잘림 없음"
_MARKUP_CHARS = frozenset("&<>\"'\\`*_~[]()$#|")     # plain_text가 문자 참조로 바꾸는 HTML·마크다운 문자
OVERLAY_LEGEND = "윤곽선 색: 파랑 오른쪽 폐 · 초록 왼쪽 폐 · 빨강 심장 (영상의 오른쪽이 환자의 왼쪽)"

#: 영상 칸 표시. 이 표시가 든 칸만 LAYOUT_CSS가 영상 너비로 맞춘다 (표시 자체는 화면에 보이지 않는다).
_IMAGE_COLUMN_MARK = '<span class="pacs-batch-image-col"></span>'
_IMAGE_COLUMN = 'div[data-testid="column"]:has(span.pacs-batch-image-col)'
_IMAGE_ROW = 'div[data-testid="stHorizontalBlock"]:has(> div[data-testid="column"] span.pacs-batch-image-col)'
_INFO_COLUMN = f'{_IMAGE_ROW} > div[data-testid="column"]:not(:has(span.pacs-batch-image-col))'
_FULLSCREEN = '[data-testid="stFullScreenFrame"]:has(button[title="Exit fullscreen"])'       # 전체화면(⛶)으로 연 영상
_NOT_FULLSCREEN = '[data-testid="stFullScreenFrame"]:not(:has(button[title="Exit fullscreen"]))'
#: [영상 열어 보기]의 배치 CSS (표시가 든 영상 칸과 그 줄의 결과 칸에만 적용)
#: 1. 영상 칸은 DISPLAY_WIDTH까지만 커지고, 결과 칸이 남는 너비를 모두 쓴다. 칸을 창 너비의 비율로 나누면
#:    넓은 창에서 두 영상이 멀리 떨어지고 오른쪽이 비었다. st.image에 너비를 숫자로 주지 않는 이유:
#:    Streamlit이 영상 자체를 그 크기로 줄여 보내서 전체화면(⛶)에서도 작게 보인다.
#: 2. 창이 SIDE_BY_SIDE_FROM 이상이면 한 줄에 두고, 너비가 모자라면 영상 칸이 줄어든다 (결과 칸은 INFO_MIN_WIDTH 유지).
#:    그보다 좁으면 영상 두 장이 한 줄을 나눠 쓰고 결과 칸은 그 아래로 내려간다.
#:    640px 이하에서는 Streamlit이 칸을 위아래로 쌓는 동작을 그대로 둔다.
#: 3. 공통 스타일이 영상 둘레에 여백(8px)을 둬서 틀이 칸보다 넓어진다. 틀을 칸 안에 맞춰 옆 칸과 닿지 않게 한다.
#: 4. 전체화면에서 영상을 화면 가운데에 둔다 (Streamlit은 왼쪽에 붙여 그린다). 표시가 든 칸의 영상에만 건다.
#:    영상 높이는 캡션 자리를 남기고 창 높이까지만 쓴다 (Streamlit은 창 높이를 다 써서 캡션이 화면 밖으로 밀린다).
#:
#: ⚠ Streamlit 버전을 올릴 때 확인할 것 (requirements는 1.32.0, PR #125 리뷰):
#: 이 CSS는 1.32가 그리는 이름에 맞춰져 있다 — data-testid "column"·"stHorizontalBlock"·"element-container"·
#: "stImage"·"stImageCaption"·"stFullScreenFrame", 전체화면 닫기 버튼의 title "Exit fullscreen", 그리고
#: st.image의 use_column_width. 1.37 이후로 이 이름들이 바뀌어서, 올리면 CSS가 조용히 적용되지 않는다
#: (영상 칸이 다시 반씩 나뉘고 전체화면 영상이 왼쪽에 붙는다). 테스트는 CSS 문자열만 보므로 통과한다.
#: 올린 뒤에는 화면을 직접 찍어 확인하고 이름을 새 버전에 맞게 고친다.
LAYOUT_CSS = (
    "<style>"
    "@media (min-width: 641px) {"
    f" {_IMAGE_COLUMN} {{ flex: 0 1 {DISPLAY_WIDTH}px !important; width: {DISPLAY_WIDTH}px !important;"
    " min-width: 0 !important; }"
    f" {_INFO_COLUMN} {{ flex: 1 0 {INFO_MIN_WIDTH}px !important; width: auto !important;"
    f" min-width: {INFO_MIN_WIDTH}px !important; }} }}"
    f"@media (min-width: {SIDE_BY_SIDE_FROM}px) {{ {_IMAGE_ROW} {{ flex-wrap: nowrap !important; }} }}"
    f"@media (min-width: 641px) and (max-width: {SIDE_BY_SIDE_FROM - 1}px) {{"
    f" {_IMAGE_ROW} {{ flex-wrap: wrap !important; }}"
    f" {_IMAGE_COLUMN} {{ flex-basis: calc(50% - 0.5rem - 1px) !important; max-width: {DISPLAY_WIDTH}px; }} }}"
    # Streamlit은 영상과 캡션에 칸 너비를 px로 직접 적으므로 !important로 덮는다. 전체화면일 때는 그대로 둔다.
    f" {_IMAGE_COLUMN} {_NOT_FULLSCREEN}"
    ' [data-testid="stImage"] { box-sizing: border-box; max-width: 100%; }'
    f' {_IMAGE_COLUMN} {_NOT_FULLSCREEN} [data-testid="stImage"] img,'
    f' {_IMAGE_COLUMN} {_NOT_FULLSCREEN} [data-testid="stImageCaption"] {{ width: 100% !important; }}'
    f" {_INFO_COLUMN} table {{ margin-bottom: 1rem; }}"
    f" {_INFO_COLUMN} td:last-child {{ white-space: nowrap; }}"      # 좁은 칸에서도 판정은 한 줄로 읽는다
    ' div[data-testid="element-container"]:has(span.pacs-batch-image-col) { display: none; }'
    f" {_IMAGE_COLUMN} {_FULLSCREEN} > div {{ justify-content: center; }}"
    f" {_IMAGE_COLUMN} {_FULLSCREEN} img {{ max-height: calc(100vh - {FULLSCREEN_MARGIN}px) !important; }}"
    "</style>"
)


# ---------------------------------------------------------------------------
# 판정 (Streamlit 없이 쓰는 함수)
# ---------------------------------------------------------------------------

def decode_gray(data: bytes) -> np.ndarray:
    """업로드한 파일 내용을 (H, W) uint8 흑백 영상으로 바꾼다. 읽을 수 없으면 ValidationError.

    등록할 때(`save_case`)와 같은 규칙이다: 25MB 이하, 확장자가 아니라 파일 내용으로 형식을 판별,
    일반 영상은 PNG·JPEG만, 16비트 PNG는 최댓값을 255로 맞춰 줄인다.
    """
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValidationError("빈 파일입니다.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValidationError(f"파일이 {MAX_UPLOAD_BYTES // (1024 * 1024)}MB를 넘습니다.")
    if data.startswith(b"\x89PNG\r\n\x1a\n") or data.startswith(b"\xff\xd8\xff"):
        try:
            with Image.open(io.BytesIO(data)) as img:
                img.load()
                if img.mode in ("I;16", "I;16B", "I;16L", "I", "F"):
                    values = np.asarray(img, dtype=np.float64)
                    peak = values.max()
                    gray = np.clip(values / peak * 255.0 if peak > 0 else values, 0, 255).astype(np.uint8)
                else:
                    gray = np.asarray(img.convert("L"), dtype=np.uint8).copy()
        except (UnidentifiedImageError, OSError, ValueError) as err:
            raise ValidationError("영상 파일을 읽을 수 없습니다. 손상되었거나 지원하지 않는 형식입니다.") from err
    elif dicom_io.is_dicom(bytes(data)):
        gray = dicom_io.to_gray(bytes(data))
    else:
        raise ValidationError("DICOM(.dcm)·PNG·JPEG 파일만 점검할 수 있습니다.")
    if min(gray.shape) < MIN_SIDE:
        raise ValidationError(f"영상이 너무 작습니다 (가로·세로 {MIN_SIDE}px 이상이어야 합니다).")
    return gray


def overall_status(quality_reasons: list, capture_status: str | None) -> str:
    """화질 점검 사유와 AI 촬영 점검 상태로 종합 결과를 정한다.

    - 화질 경고가 있거나 폐 잘림이 의심되면 REVIEW (사람이 열어 본다)
    - 그게 없는데 AI가 폐·심장을 찾지 못했으면 UNAVAILABLE
    - 둘 다 아니면 PASS. capture_status가 None이면(AI를 실행하지 않음) 화질 점검만으로 정한다.
    """
    if quality_reasons or capture_status == segment.CAPTURE_REVIEW:
        return REVIEW
    return UNAVAILABLE if capture_status == segment.CAPTURE_UNAVAILABLE else PASS


def _shrink(image: np.ndarray) -> np.ndarray:
    scale = PREVIEW_SIDE / max(image.shape[:2])
    if scale >= 1:
        return image
    size = (max(1, round(image.shape[1] * scale)), max(1, round(image.shape[0] * scale)))
    return cv2.resize(image, size, interpolation=cv2.INTER_AREA)


def _to_jpeg(image: np.ndarray) -> bytes:
    """화면 표시용 JPEG bytes. RGB 영상은 OpenCV 순서(BGR)로 바꿔 저장한다."""
    small = _shrink(image)
    if small.ndim == 3:
        small = cv2.cvtColor(small, cv2.COLOR_RGB2BGR)
    done, encoded = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, _JPEG_QUALITY])
    if not done:
        raise ValidationError("미리보기 영상을 만들지 못했습니다.")
    return encoded.tobytes()


def check_one(data: bytes, use_ai: bool = True) -> dict:
    """영상 1장을 점검한다. 예외를 내지 않고, 읽지 못한 파일은 status가 ERROR인 결과로 돌려준다.

    반환::

        {
            "status": "pass" | "review" | "unavailable" | "error",
            "quality_reasons": ["possibly_blurry"],       # check_quality의 사유 코드
            "quality": {...} 또는 None,                   # check_quality 결과 전체 (등록할 때 그대로 저장)
            "dicom": True,                                # DICOM 파일인지 (일괄 점검에서는 DICOM만 등록한다)
            "model": {...} 또는 None,                     # segment_chest 결과의 'model' (등록할 때 그대로 저장)
            "capture": {...} 또는 None,                   # check_capture 결과. AI를 실행하지 않았으면 None
            "ai_error": "" 또는 AI를 실행하지 못한 사유,  # 모델을 불러오지 못한 경우 (화질 점검 결과는 남긴다)
            "error": "" 또는 읽기 실패 사유,
            "size": "2022×2022",
            "preview": JPEG bytes 또는 None,              # 원본 (줄인 것)
            "overlay": JPEG bytes 또는 None,              # AI 윤곽선을 그린 영상 (줄인 것)
        }
    """
    row = {"status": ERROR, "quality_reasons": [], "quality": None, "capture": None, "model": None, "dicom": False,
           "ai_error": "", "error": "", "size": "", "preview": None, "overlay": None}
    try:
        row["dicom"] = isinstance(data, (bytes, bytearray)) and dicom_io.is_dicom(bytes(data))
        gray = decode_gray(data)
        row["size"] = f"{gray.shape[1]}×{gray.shape[0]}"
        row["quality"] = check_quality(gray, DEFAULT_THRESHOLDS)
        row["quality_reasons"] = list(row["quality"]["reasons"])
        row["preview"] = _to_jpeg(gray)
        if use_ai:
            try:
                result = segment.segment_chest(gray)
            except NotFoundError as err:        # 모델을 불러오지 못함: 화질 점검 결과는 그대로 보여 준다
                row["ai_error"] = str(err)
            else:
                row["capture"] = segment.check_capture(result)
                row["model"] = dict(result["model"])
                row["overlay"] = _to_jpeg(segment.draw_overlay(gray, result["masks"]))
    except AppError as err:
        row.update(status=ERROR, error=str(err) or "영상을 점검하지 못했습니다.")
        return row
    except Exception:                           # 한 장의 예상 못 한 오류로 나머지 점검이 멈추지 않게 한다
        logger.exception("일괄 점검 중 예상하지 못한 오류")
        row.update(status=ERROR, error="예상하지 못한 오류로 점검하지 못했습니다.")
        return row
    row["status"] = overall_status(row["quality_reasons"], row["capture"]["status"] if row["capture"] else None)
    return row


def quality_text(row: dict) -> str:
    """표의 '화질 점검' 칸."""
    if row["status"] == ERROR:
        return row["error"]
    return ", ".join(REASON_LABELS.get(code, code) for code in row["quality_reasons"]) or QUALITY_OK_TEXT


def capture_text(row: dict) -> str:
    """표의 'AI 촬영 점검' 칸."""
    if row["status"] == ERROR:
        return "-"
    if row["capture"] is None:
        return row.get("ai_error") or AI_OFF_TEXT
    return " ".join(row["capture"]["reasons"]) or CAPTURE_OK_TEXT


def metrics_table_markdown(quality: dict) -> str:
    """check_quality 결과 → 측정값 markdown 표 (지표, 측정값, 기준, 판정).

    판정은 다시 계산하지 않고 quality["reasons"]에서 가져온다. 그래서 표의 판정은 check_quality의 결론과 같다.
    """
    metrics, limits, reasons = quality["metrics"], quality["thresholds"], quality["reasons"]

    def verdict(*codes: str) -> str:
        hit = [REASON_LABELS.get(code, code) for code in codes if code in reasons]
        return "⚠️ " + ", ".join(hit) if hit else "기준 안"

    table = [
        ("밝기 평균", metrics["brightness_mean"],
         f'{limits["brightness_min"]:.1f} 이상, {limits["brightness_max"]:.1f} 이하', verdict(TOO_DARK, TOO_BRIGHT)),
        ("대비 (밝기 표준편차)", metrics["contrast_std"],
         f'{limits["contrast_std_min"]:.1f} 이상', verdict(LOW_CONTRAST)),
        ("선명도 (Laplacian 분산)", metrics["laplacian_variance"],
         f'{limits["laplacian_var_min"]:.1f} 이상', verdict(POSSIBLY_BLURRY)),
    ]
    lines = ["| 지표 | 측정값 | 기준 | 판정 |", "|---|---:|---|---|"]
    for name, value, criterion, result in table:
        lines.append("| " + " | ".join(html.escape(cell) for cell in (name, f"{value:.1f}", criterion, result)) + " |")
    return "\n".join(lines)


def plain_text(text: str) -> str:
    """사용자가 정한 글자(파일 이름)를 st.markdown에 적어도 글자 그대로 보이게 바꾼다.

    HTML 문자(<, &, 따옴표)와 마크다운 문자(*, _, `, [, $ 등)를 숫자 문자 참조(&#42; 꼴)로 바꾼다.
    문자 참조는 화면에 그 글자로 보이지만 굵게·기울임·링크·수식 같은 서식으로는 해석되지 않는다.
    쌍점(:)만은 문자 참조로 바꿔도 Streamlit이 `:smile:` 꼴을 이모지로 바꾸므로 <span>으로 감싸 글자를 끊는다.
    그래서 `st.markdown(..., unsafe_allow_html=True)`에만 쓴다.
    """
    def convert(char: str) -> str:
        if char == ":":
            return "<span>&#58;</span>"
        return f"&#{ord(char)};" if char in _MARKUP_CHARS else char

    return "".join(convert(char) for char in str(text))


def count_by_status(rows: list[dict]) -> dict:
    return {status: sum(row["status"] == status for row in rows) for status in STATUS_LABELS}


def results_table_markdown(rows: list[dict]) -> str:
    """점검 결과 → markdown 표 (번호, 파일, 결과, 화질 점검, AI 촬영 점검). 파일 이름은 escape한다."""
    lines = ["| 번호 | 파일 | 결과 | 화질 점검 | AI 촬영 점검 |", "|---:|---|---|---|---|"]
    for row in rows:
        cells = (str(row["number"]), row["name"], STATUS_LABELS[row["status"]][0], quality_text(row), capture_text(row))
        lines.append("| " + " | ".join(html.escape(cell).replace("|", "\\|") for cell in cells) + " |")
    return "\n".join(lines)


def content_digest(item) -> str:
    """올린 파일 내용의 SHA-256. 내용을 복사하지 않도록 가능하면 getbuffer로 읽는다."""
    if hasattr(item, "getbuffer"):
        with item.getbuffer() as view:
            return hashlib.sha256(view).hexdigest()
    return hashlib.sha256(item.getvalue()).hexdigest()


def upload_signature(files: list, cache: dict | None = None) -> list[tuple[str, str]]:
    """올린 파일 목록을 구분하는 값: 파일마다 (이름, 내용의 SHA-256).

    이름만 비교하면 같은 이름으로 내용이 다른 파일을 올렸을 때 알아채지 못한다 (PR #94 리뷰).
    화면은 누를 때마다 다시 그려지므로, cache(dict)를 주면 같은 업로드(Streamlit의 file_id)는
    한 번만 읽고 값을 다시 쓴다. 지금 목록에 없는 업로드의 값은 cache에서 지운다.
    """
    signature, seen = [], set()
    for item in files:
        file_id = getattr(item, "file_id", None)
        if cache is None or file_id is None:
            digest = content_digest(item)
        else:
            if file_id not in cache:
                cache[file_id] = content_digest(item)
            digest = cache[file_id]
            seen.add(file_id)
        signature.append((item.name, digest))
    if cache is not None:
        for stale in set(cache) - seen:
            del cache[stale]
    return signature


def dicom_metadata(data: bytes, registered_by: str) -> dict:
    """DICOM 태그로 케이스 등록 정보를 만든다 (계약 v2.11: 일괄 점검에서는 검사 정보를 `read_tags`로 자동 입력).

    DICOM이 아니면 ValidationError (PNG·JPG는 케이스 등록 화면에서 등록한다). 태그를 읽지 못해도 ValidationError.
    """
    if not dicom_io.is_dicom(data):
        raise ValidationError(NOT_DICOM_NOTE)
    tags = dicom_io.read_tags(data)
    exam_type = tags.get("exam_type")
    return {"case_label": tags.get("case_label") or "", "exam_type": exam_type if exam_type in EXAM_TYPES else "Other",
            "description": tags.get("description") or "", "registered_by": registered_by}


def register_checked(metadata: dict, data: bytes, row: dict) -> dict:
    """점검을 마친 영상 1장을 케이스로 등록하고, 이미 실행한 점검 결과를 그대로 저장한다 (계약 v2.10).

    순서: save_case → save_quality_check → save_ai_check. 점검과 AI는 **다시 실행하지 않는다.**
    row는 check_one()의 반환값이다. 등록 자체가 실패하면(중복 파일, 권한 없음 등) AppError를 그대로 올린다.
    점검 결과 저장이 실패해도 등록은 유지하고 notes에 안내만 남긴다 (영상 등록 화면과 같은 규칙).
    AI 결과는 검사 종류가 X-ray일 때만 저장한다 (AI 촬영 점검은 흉부 X-ray 전용).

    반환: {"case_id", "image_id", "case_label", "quality_saved": bool, "ai_saved": bool, "notes": [안내 문장]}
    """
    case_id, image_id = cases.save_case(metadata, data)
    outcome = {"case_id": case_id, "image_id": image_id, "case_label": str(metadata.get("case_label") or "").strip(),
               "quality_saved": False, "ai_saved": False, "notes": []}

    def save(label: str, call) -> bool:
        try:
            call()
        except AppError as err:
            outcome["notes"].append(f"{label} 결과를 저장하지 못했습니다: {err}")
        except Exception:
            logger.exception("일괄 점검 등록 중 %s 결과 저장 실패", label)
            outcome["notes"].append(f"{label} 결과를 저장하는 중 예상하지 못한 오류가 발생했습니다.")
        else:
            return True
        return False

    if row.get("quality"):   # actor_uid=None: 사람이 누른 재점검이 아니라 등록에 딸린 시스템 점검 결과
        outcome["quality_saved"] = save("화질 점검", lambda: cases.save_quality_check(image_id, row["quality"], actor_uid=None))
    if not row.get("capture"):
        outcome["notes"].append("AI 촬영 점검을 실행하지 않은 영상이라 AI 결과는 저장하지 않았습니다.")
    elif metadata.get("exam_type") != AI_EXAM_TYPE:
        outcome["notes"].append("AI 촬영 점검은 흉부 X-ray만 대상이라, 이 검사 종류에는 AI 결과를 저장하지 않았습니다.")
    else:
        outcome["ai_saved"] = save("AI 촬영 점검",
                                   lambda: cases.save_ai_check(image_id, row["capture"], row.get("model") or {}, actor_uid=None))
    return outcome


def register_many(items: list, registered_by: str) -> list[dict]:
    """고른 DICOM 영상 여러 장을 차례로 등록한다. 한 장이 실패해도 나머지는 계속한다 (계약 v2.11).

    items: [(row, 파일)] — row는 check_one()의 결과(번호·이름·digest 포함), 파일은 getvalue()로 내용을 읽는 객체.
    내용은 한 장씩 읽는다. 내용이 같은 파일이 두 번 들어 있으면 한 번만 등록한다.
    반환: 장마다 {"number", "name", "digest", "ok": bool, "error": 실패 사유 또는 "",
                  + 성공하면 register_checked()의 결과(case_id, image_id, case_label, notes ...)}
    """
    outcomes, seen = [], set()
    for row, item in items:
        base = {"number": row.get("number"), "name": row.get("name", ""), "digest": row.get("digest"), "ok": False, "error": ""}
        if base["digest"] in seen:
            continue
        seen.add(base["digest"])
        try:
            data = item.getvalue()
            outcome = register_checked(dicom_metadata(data, registered_by), data, row)
        except AppError as err:          # 중복 파일, 태그 없음, 권한 없음 등: 이 장만 등록되지 않는다
            outcomes.append({**base, "error": str(err) or "등록하지 못했습니다."})
        except Exception:
            logger.exception("일괄 점검 등록 중 예상하지 못한 오류")
            outcomes.append({**base, "error": "예상하지 못한 오류로 등록하지 못했습니다."})
        else:
            outcomes.append({**base, **outcome, "ok": True})
    return outcomes


def status_badge(status: str) -> str:
    label, color = STATUS_LABELS.get(status, (str(status), "gray"))
    return f'<span class="pacs-badge {color}">{html.escape(label)}</span>'


# ---------------------------------------------------------------------------
# 화면
# ---------------------------------------------------------------------------

def _to_list() -> None:
    st.session_state["nav_screen"] = "list"


def _run_checks(files: list, use_ai: bool, signature: list[tuple[str, str]]) -> None:
    """올린 파일을 차례로 점검해 세션에 둔다. 내용이 같은 파일은 한 번만 점검한다.

    파일 내용은 한 장씩 읽는다 (여러 장을 한꺼번에 읽어 메모리가 늘지 않게).
    signature는 upload_signature(files) 값이다. 결과와 함께 두어, 나중에 올린 파일이 바뀌었는지 비교한다.
    """
    done: dict[str, dict] = {}
    rows = []
    started = time.perf_counter()
    progress = st.progress(0.0, text="점검 중입니다")
    for number, (item, (name, digest)) in enumerate(zip(files, signature), start=1):
        if digest not in done:
            done[digest] = check_one(item.getvalue(), use_ai=use_ai)
        rows.append({"number": number, "name": name, "digest": digest, **done[digest]})
        progress.progress(number / len(files), text=f"점검 중입니다 ({number}/{len(files)})")
    progress.empty()
    st.session_state["batch_results"] = {
        "rows": rows,
        "signature": list(signature),
        "seconds": time.perf_counter() - started,
        "used_ai": use_ai,
    }


def _open_case(case_id: str, image_id: str) -> None:
    """등록한 케이스를 케이스 화면에서 연다 (탭이 함께 쓰는 선택 키, §7)."""
    st.session_state["selected_case_id"] = case_id
    st.session_state["selected_image_id"] = image_id
    st.session_state["nav_screen"] = "case"


def _row_title(row: dict) -> str:
    return f'{row["number"]}. {row["name"]}'


def _row_label(row: dict) -> str:
    return f'{_row_title(row)} ({STATUS_LABELS[row["status"]][0]})'


def _register_picked(eligible: list[dict], labels: list[str], uploads: dict, registered_by: str) -> None:
    """[등록하기] 버튼의 on_click 콜백. 누른 그 한 번만 실행된다.

    버튼 값으로 등록한 뒤 화면을 다시 그리면, 다시 그리는 동안에도 버튼이 눌린 것으로 남아 남은 영상까지
    이어서 등록됐다 (자동 점검 탭의 저장 버튼과 같은 문제, #46). 결과 안내는 다음 화면에서 한 번 보여 준다.
    """
    picked = st.session_state.get("batch_reg_pick") or []
    chosen = [(row, uploads[row["digest"]]) for row, label in zip(eligible, labels) if label in picked]
    outcomes = register_many(chosen, registered_by)
    st.session_state.setdefault("batch_registered", {}).update({o["digest"]: o for o in outcomes if o["ok"]})
    st.session_state["batch_reg_last"] = outcomes


def _render_register(rows: list[dict], uploads: dict, user: dict) -> None:
    """[등록하기] 구역 (계약 v2.10·v2.11). uploads는 지금 올라와 있는 파일 {내용의 SHA-256: 파일}이다.

    DICOM 줄만 고를 수 있다. 검사 정보는 태그로 자동 입력하므로 입력칸 없이 여러 장을 한 번에 등록한다.
    """
    st.markdown("**케이스로 등록하기 (DICOM)**")
    registered = st.session_state.setdefault("batch_registered", {})
    last = st.session_state.pop("batch_reg_last", None)        # 방금 누른 [등록하기]의 결과는 한 번만 보여 준다
    if last:
        done = [o for o in last if o["ok"]]
        if done:
            st.success(f"{len(done)}장을 케이스로 등록했습니다. 점검 결과도 함께 저장했습니다: "
                       + ", ".join(f'{o["name"]} → {o["case_label"]}' for o in done))
        for outcome in last:
            for note in outcome.get("notes", []):
                st.info(f'{outcome["name"]}: {note}')
            if not outcome["ok"]:
                st.warning(f'{outcome["name"]}: 등록하지 못했습니다. {outcome["error"]}')

    readable = [row for row in rows if row["status"] != ERROR]
    if any(not row.get("dicom") for row in readable):
        st.info(NOT_DICOM_NOTE)
    candidates = [row for row in readable if row.get("dicom") and row.get("digest") not in registered]
    eligible = [row for row in candidates if row.get("digest") in uploads]
    if candidates and not eligible:
        st.info(STALE_REGISTER_NOTE)
    already = [row for row in readable if row.get("digest") in registered]
    if already:
        st.caption("이미 등록한 영상: " + ", ".join(
            f'{row["name"]} → {registered[row["digest"]]["case_label"]}' for row in already))
    if not eligible:
        return

    labels = [_row_label(row) for row in eligible]
    if st.session_state.get("batch_reg_options") != labels:    # 고를 수 있는 영상이 바뀌면 전부 고른 상태로 시작한다
        st.session_state["batch_reg_options"] = labels
        st.session_state["batch_reg_pick"] = labels
    picked = st.multiselect("등록할 DICOM 영상", labels, key="batch_reg_pick")
    st.caption("케이스 표시명·검사 종류·검사 설명은 DICOM 태그에서 읽어 자동으로 채웁니다. 위에서 실행한 화질 점검과 "
               "AI 촬영 점검 결과를 그대로 저장합니다 (다시 실행하지 않습니다).")
    st.button(f"선택한 {len(picked)}장 등록하기", type="primary", key="batch_reg_submit", disabled=not picked,
              on_click=_register_picked, args=(eligible, labels, uploads, user.get("uid", "")))


def _show_results(results: dict, uploads: dict, user: dict) -> None:
    rows = results["rows"]
    counts = count_by_status(rows)
    for col, (status, (label, _)) in zip(st.columns(len(STATUS_LABELS)), STATUS_LABELS.items()):
        col.metric(label, f"{counts[status]}장")
    st.caption(f'전체 {len(rows)}장 · 걸린 시간 {results["seconds"]:.0f}초 · {RESULT_NOTE}')
    if not results["used_ai"]:
        st.info(AI_OFF_NOTE)

    only_review = st.checkbox("확인 필요만 보기", key="batch_only_review")
    shown = [row for row in rows if row["status"] == REVIEW] if only_review else rows
    if not shown:
        st.success("확인 필요로 나온 영상이 없습니다.")
        return
    st.markdown(results_table_markdown(shown))
    _render_register(rows, uploads, user)

    viewable = [row for row in shown if row["status"] != ERROR]
    if not viewable:
        return
    st.markdown("**영상 열어 보기**")
    labels = [_row_label(row) for row in viewable]
    picked = st.selectbox("영상 선택", labels, key="batch_pick")
    _render_detail(viewable[labels.index(picked)] if picked in labels else viewable[0])


def _render_detail(row: dict) -> None:
    """고른 영상 한 장: 왼쪽에 원본과 AI 윤곽선을 붙여 놓고, 오른쪽 남는 칸에 그 영상의 점검 결과를 쓴다.

    윤곽선이 없으면(AI를 실행하지 않았거나 모델을 불러오지 못함) 원본 한 장과 결과 칸만 그린다.
    """
    st.markdown(LAYOUT_CSS, unsafe_allow_html=True)
    pictures = [(row["preview"], f'원본 · {row["size"]}px')]
    if row["overlay"]:
        pictures.append((row["overlay"], "AI가 찾은 폐·심장 윤곽선"))
    *picture_cols, info = st.columns(len(pictures) + 1)      # 실제 너비는 LAYOUT_CSS가 정한다
    for col, (picture, caption) in zip(picture_cols, pictures):
        with col:
            st.markdown(_IMAGE_COLUMN_MARK, unsafe_allow_html=True)
            st.image(picture, caption=caption, use_column_width=True)

    with info:
        st.markdown(f'**{plain_text(_row_title(row))}** · 결과 {status_badge(row["status"])}', unsafe_allow_html=True)
        st.caption(f'영상 크기 {row["size"]}px')

        st.markdown("**화질 점검**")
        if row["quality_reasons"]:
            st.warning(quality_text(row))
        else:
            st.success(QUALITY_OK_TEXT)
        if row["quality"]:
            st.markdown(metrics_table_markdown(row["quality"]))

        st.markdown("**AI 촬영 점검**")
        capture_status = row["capture"]["status"] if row["capture"] else None
        if capture_status == segment.CAPTURE_PASS:
            st.success(CAPTURE_OK_TEXT)
        elif capture_status == segment.CAPTURE_REVIEW:
            st.warning(capture_text(row))
        else:                          # AI가 폐·심장을 찾지 못했거나, 실행하지 않았거나, 모델을 불러오지 못했다
            st.info(capture_text(row))
        if row["overlay"]:
            st.caption(OVERLAY_LEGEND)

        done = st.session_state.get("batch_registered", {}).get(row.get("digest"))
        if done:                       # 등록한 영상이면 그 케이스를 바로 열 수 있다
            st.caption(f'"{done["case_label"]}" 케이스로 등록한 영상입니다.')
            st.button("이 케이스 열기", key="batch_reg_open", on_click=_open_case,
                      args=(done["case_id"], done["image_id"]))


def render() -> None:
    # 제목 줄 오른쪽에 [← 목록] (케이스 화면·작업 화면과 같은 자리, 헤더 버튼과 같은 폭 — style.action_row, #127)
    title_col, (back_col,) = style.action_row(1)
    with title_col:
        style.page_header("영상 일괄 자동 점검", INTRO)
    back_col.button("← 목록", key="batch_back", on_click=_to_list, use_container_width=True)

    user = st.session_state.get("auth_user") or {}
    if user.get("role") not in BATCH_ROLES:
        st.info("접수 담당자 또는 관리자만 영상 일괄 점검을 쓸 수 있습니다.")
        return

    st.warning("실제 환자정보가 담긴 파일은 올리지 마세요. 공개·비식별 데이터 또는 모의 영상만 사용합니다.")
    uploaded = st.file_uploader(
        f"영상 파일 여러 장 선택 (DICOM·PNG·JPEG, 한 장에 25MB 이하, 한 번에 {MAX_FILES}장까지)",
        type=["dcm", "png", "jpg", "jpeg"], accept_multiple_files=True, key="batch_upload",
    )
    files = list(uploaded or [])
    if len(files) > MAX_FILES:
        st.warning(f"{len(files)}장 중 앞의 {MAX_FILES}장만 점검합니다.")
        files = files[:MAX_FILES]

    use_ai = segment.is_available()
    if not use_ai:
        st.info(AI_OFF_NOTE)
    signature = upload_signature(files, st.session_state.setdefault("batch_digests", {}))
    if st.button("점검 시작", type="primary", key="batch_run", disabled=not files):
        _run_checks(files, use_ai, signature)
    st.caption(NOT_SAVED_NOTE)

    results = st.session_state.get("batch_results")
    if not results:
        return
    if results["signature"] != signature:   # 이름이 같아도 내용이 다르면 바뀐 것으로 본다
        st.info("올린 파일이 바뀌었습니다. 아래는 이전에 점검한 결과입니다. [점검 시작]을 누르면 다시 점검합니다.")
    # 등록할 때 쓸 파일: 점검한 내용(SHA-256)과 같은 파일이 지금도 올라와 있을 때만 등록할 수 있다
    uploads = {digest: item for item, (_name, digest) in zip(files, signature)}
    _show_results(results, uploads, user)
