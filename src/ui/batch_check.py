"""영상 일괄 자동 점검 화면 (C 소유). 외부에는 render()만 내보낸다.

사람이 영상을 한 장씩 열어 잘 나왔는지 확인하기 어려우므로, 여러 장을 한 번에 올리면 장마다 자동으로 점검하고
"확인 필요"로 나온 영상만 사람이 열어 보게 한다.

흐름
1. 영상 여러 장 선택 (DICOM·PNG·JPEG, 한 번에 MAX_FILES장까지)
2. [점검 시작] → 장마다
   - 화질 점검: `check_quality` (밝기·대비·흐림)
   - AI 촬영 점검: `segment_chest` → `check_capture` (폐 잘림, 정면 흉부 X-ray 전용)
3. 결과 표: 통과 / 확인 필요 / AI 점검 불가 / 읽기 실패 + 사유
4. 표에서 고른 영상을 원본과 AI 윤곽선으로 나란히 본다

이 화면은 점검만 한다. 케이스를 만들거나 결과를 저장하지 않으며, 등록은 영상 등록 화면에서 한다.
영상을 읽는 규칙은 등록(`save_case`)과 같게 맞췄다 (25MB 이하, 파일 내용으로 형식 판별, 16비트 PNG는 최댓값 기준).

`check_one` 등 판정 함수는 Streamlit을 쓰지 않아 테스트에서 바로 부를 수 있다.
`st.session_state` 키는 `batch_` 접두사만 쓴다. 목록으로 돌아갈 때만 화면 전환 키 `nav_screen`을 쓴다.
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
from src.quality.checker import REASON_LABELS, check_quality
from src.quality.thresholds import DEFAULT_THRESHOLDS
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
PREVIEW_SIDE = 640                      # 화면에 보여 줄 영상의 긴 변 (세션에 두는 크기)
DISPLAY_WIDTH = 480                     # 화면에 보여 주는 너비. 넓은 화면에서 늘어나 흐려지지 않게 고정한다
_JPEG_QUALITY = 85                      # 미리보기는 JPEG로 줄여 세션에 둔다 (20장이어도 수 MB)

INTRO = ("영상 여러 장을 한 번에 올리면 장마다 화질 점검과 AI 촬영 점검을 실행합니다. "
         "사람은 '확인 필요'로 나온 영상만 열어 보면 됩니다.")
RESULT_NOTE = (
    "'통과'는 점검 항목에 걸리지 않았다는 뜻이며 영상이 좋다는 판정이 아닙니다. "
    "'AI 점검 불가'는 AI가 폐나 심장을 찾지 못한 영상입니다 (측면 영상 등 정면 흉부 X-ray가 아닐 수 있음). "
    "이때도 화질 점검은 실행됩니다. 교육용 기능이며 진단에 쓸 수 없습니다."
)
NOT_SAVED_NOTE = "이 화면의 점검 결과는 저장되지 않습니다. 케이스 등록은 영상 등록 화면에서 한 장씩 합니다."
AI_OFF_NOTE = ("AI 모델 라이브러리(torch, torchxrayvision)가 설치되어 있지 않아 화질 점검만 실행합니다. "
               "폐 잘림은 확인하지 않습니다.")
AI_OFF_TEXT = "실행 안 함"
QUALITY_OK_TEXT = "경고 없음"
CAPTURE_OK_TEXT = "폐 잘림 없음"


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
            "capture": {...} 또는 None,                   # check_capture 결과. AI를 실행하지 않았으면 None
            "ai_error": "" 또는 AI를 실행하지 못한 사유,  # 모델을 불러오지 못한 경우 (화질 점검 결과는 남긴다)
            "error": "" 또는 읽기 실패 사유,
            "size": "2022×2022",
            "preview": JPEG bytes 또는 None,              # 원본 (줄인 것)
            "overlay": JPEG bytes 또는 None,              # AI 윤곽선을 그린 영상 (줄인 것)
        }
    """
    row = {"status": ERROR, "quality_reasons": [], "capture": None, "ai_error": "", "error": "", "size": "",
           "preview": None, "overlay": None}
    try:
        gray = decode_gray(data)
        row["size"] = f"{gray.shape[1]}×{gray.shape[0]}"
        row["quality_reasons"] = list(check_quality(gray, DEFAULT_THRESHOLDS)["reasons"])
        row["preview"] = _to_jpeg(gray)
        if use_ai:
            try:
                result = segment.segment_chest(gray)
            except NotFoundError as err:        # 모델을 불러오지 못함: 화질 점검 결과는 그대로 보여 준다
                row["ai_error"] = str(err)
            else:
                row["capture"] = segment.check_capture(result)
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
        rows.append({"number": number, "name": name, **done[digest]})
        progress.progress(number / len(files), text=f"점검 중입니다 ({number}/{len(files)})")
    progress.empty()
    st.session_state["batch_results"] = {
        "rows": rows,
        "signature": list(signature),
        "seconds": time.perf_counter() - started,
        "used_ai": use_ai,
    }


def _show_results(results: dict) -> None:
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

    viewable = [row for row in shown if row["status"] != ERROR]
    if not viewable:
        return
    st.markdown("**영상 열어 보기**")
    labels = [f'{row["number"]}. {row["name"]} ({STATUS_LABELS[row["status"]][0]})' for row in viewable]
    picked = st.selectbox("영상 선택", labels, key="batch_pick")
    row = viewable[labels.index(picked)] if picked in labels else viewable[0]
    left, right = st.columns(2)
    left.image(row["preview"], caption=f'원본 · {row["size"]}px', width=DISPLAY_WIDTH)
    if row["overlay"]:
        right.image(row["overlay"], caption="AI가 찾은 폐·심장 윤곽선 (파랑 오른쪽 폐 · 초록 왼쪽 폐 · 빨강 심장, "
                                            "영상의 오른쪽이 환자의 왼쪽)", width=DISPLAY_WIDTH)
    st.markdown(f'결과 {status_badge(row["status"])} · 화질 점검: {html.escape(quality_text(row))} · '
                f'AI 촬영 점검: {html.escape(capture_text(row))}', unsafe_allow_html=True)


def render() -> None:
    st.button("← 목록", key="batch_back", on_click=_to_list)
    style.page_header("영상 일괄 자동 점검", INTRO)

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
    _show_results(results)
