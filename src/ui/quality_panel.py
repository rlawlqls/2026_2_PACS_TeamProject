"""자동 점검 결과 탭 (C 소유, TEAM_CONTRACT §7). 외부에는 render()만 내보낸다.

보여 주는 것 (§7): 점수 3종, 적용 임계값, 경고 사유, 교육용 문구.

데이터 흐름
1. 케이스 목록 탭이 고른 `st.session_state["selected_case_id"]`로 `load_case`를 부른다.
   조회 권한(§6.1)은 A의 함수가 검사하므로, 여기서는 받은 케이스의 `image_id`만 쓴다.
2. 저장된 최근 점검 상태는 `load_case` 결과의 `latest_quality_status`로 보여 준다.
3. 측정값·사유는 같은 표시용 영상(`load_image`, §5)에 지금 기준(`DEFAULT_THRESHOLDS`)으로
   `check_quality`를 다시 실행해 보여 준다. 저장된 점검 기록을 읽는 함수는 아직 계약에 없다 (#45).
4. "현재 결과로 점검 기록 저장" 버튼은 `save_quality_check`로 결과를 저장한다.
5. 아래쪽 "AI 촬영 점검"은 버튼을 누르면 같은 표시용 영상에 분할 모델(`src/ai/segment.py`)을 실행해
   폐·심장 윤곽선과 폐 잘림 여부를 보여 주고, 결과를 `save_ai_check`로 저장한다 (계약 v2.10).
   저장된 최근 AI 점검 상태는 `load_case` 결과의 `latest_ai_status`로 보여 준다. 등록할 때 이미 한 번
   자동으로 실행되므로(A의 등록 화면), 이 버튼은 다시 실행해 결과를 고쳐 저장하는 용도다.

화면 문구·표를 만드는 함수는 Streamlit을 쓰지 않아 테스트에서 바로 부를 수 있다.
`st.session_state` 키는 `quality_` 접두사만 쓴다 (§7).
"""

import html
import time

import cv2
import numpy as np
import streamlit as st

from src.ai import segment
from src.errors import AppError
from src.quality.checker import (
    CHECKER_VERSION,
    LOW_CONTRAST,
    POSSIBLY_BLURRY,
    REASON_LABELS,
    SHARPNESS_MAX_SIDE,
    TOO_BRIGHT,
    TOO_DARK,
    check_quality,
)
from src.quality.thresholds import DEFAULT_THRESHOLDS
from src.services import cases
from src.ui import style

# ---------------------------------------------------------------------------
# 화면 문구 (Streamlit 없이 쓰는 값)
# ---------------------------------------------------------------------------

#: 자동 점검 상태 → (화면 표시, 배지 색). 업무 상태(style.STATUS_LABELS)와 다른 값이다.
QUALITY_STATUS_LABELS = {
    "pass": ("경고 없음", "green"),
    "needs_check": ("확인 필요", "orange"),
    "error": ("점검 실패", "orange"),
}
NO_RECORD_LABEL = ("기록 없음", "gray")

#: 경고 사유마다 사용자에게 보여 줄 쉬운 설명
REASON_HELP = {
    TOO_DARK: "영상 전체의 평균 밝기가 기준보다 낮습니다. 노출이 부족했거나 저장 과정에서 어두워졌을 수 있습니다.",
    TOO_BRIGHT: "영상 전체의 평균 밝기가 기준보다 높습니다. 노출이 과했거나 저장 과정에서 밝아졌을 수 있습니다.",
    LOW_CONTRAST: "밝기가 좁은 범위에 몰려 있어 구조 사이의 차이가 잘 드러나지 않습니다.",
    POSSIBLY_BLURRY: "경계(밝기가 급하게 바뀌는 곳)가 적어 흐린 영상일 수 있습니다.",
}

EDUCATION_NOTE = (
    "교육용 시연 기능입니다. '경고 없음'은 팀이 정한 기준에서 경고가 없다는 뜻일 뿐, "
    "의학적으로 적합하다는 판정이 아닙니다. 기준값은 공개 데이터(LIDC-IDRI)와 합성 샘플로 정한 교육용 값입니다."
)

LIMITATION_NOTES = (
    f"선명도는 긴 변이 {SHARPNESS_MAX_SIDE}px보다 크면 {SHARPNESS_MAX_SIDE}px로 줄인 영상에서 잽니다 "
    "(화면에 보이는 크기 기준). 밝기·대비는 줄이지 않은 영상에서 잽니다.",
    "DICOM은 화면 표시용으로 바꿀 때 밝기 범위를 자동으로 펼치기 때문에, 노출이 잘못돼도 "
    "'어두움'·'너무 밝음'·'낮은 대비' 경고가 거의 나오지 않습니다. 이 세 경고는 주로 PNG/JPEG에서 의미가 있습니다.",
    "흐림은 인위적으로 만든 Gaussian 흐림으로만 기준을 정했습니다. 움직임으로 생긴 흐림은 확인하지 않았습니다.",
)

SMALL_IMAGE_NOTE = (
    f"이 영상은 긴 변이 {SHARPNESS_MAX_SIDE}px 이하라 줄이지 않고 그대로 쟀습니다. "
    "작은 영상은 약한 흐림을 놓칠 수 있습니다 (정상 영상을 흐림으로 잘못 판정한 경우는 확인되지 않았습니다)."
)

#: 미리보기 영상의 긴 변 (점검은 원래 크기로 한다). 전체화면(⛶)은 영상을 이 크기까지만 키우므로,
#: 320이면 화면 한쪽에 작게 보였다.
_THUMBNAIL_SIDE = 1024
#: 영상 칸의 너비(px). 영상은 이 칸에 칸 너비로 그린다. 칸 너비를 px로 고정하므로 브라우저에서 화면을
#: 축소·확대하면 영상도 글자와 같은 비율로 커지고 작아진다 (칸을 창 너비의 비율로 두면 영상만 그대로였다).
#: st.image에 너비를 숫자로 주지 않는 이유: Streamlit이 영상 자체를 그 크기로 줄여 보내서 전체화면에서도 작게 보인다.
_PREVIEW_WIDTH = 400
#: 영상 칸과 설명 칸의 너비 비율. 아래 LAYOUT_CSS가 영상 칸을 영상 너비에 맞추므로, 이 비율은
#: 그 CSS를 지원하지 않는 브라우저에서만 쓰인다.
_IMAGE_INFO_COLUMNS = [2, 5]
#: 영상 칸 표시. 이 표시가 든 칸만 LAYOUT_CSS가 영상 너비로 고정한다 (표시 자체는 화면에 보이지 않는다).
_IMAGE_COLUMN_MARK = '<span class="pacs-quality-image-col"></span>'
#: 화면 배치 CSS (자동 점검 탭의 표시가 든 영상 칸에만 적용)
#: 1. 영상 칸을 영상 너비로 고정한다: 영상이 왼쪽에 고정 크기로 있어도 설명이 바로 옆에서 시작한다.
#:    좁은 화면(640px 이하)에서는 Streamlit이 칸을 위아래로 쌓으므로 넓은 화면에서만 적용한다.
#: 2. 전체화면(⛶)에서 영상을 화면 가운데에 둔다. Streamlit은 전체화면 영상을 왼쪽에 붙여 그린다.
#:    전체화면일 때만 적용되도록 "전체화면 닫기" 버튼이 있는 틀로 한정했고, 표시가 든 영상 칸 안의
#:    영상에만 건다 (영상 뷰어 등 다른 화면의 전체화면은 건드리지 않는다).
LAYOUT_CSS = (
    "<style>"
    "@media (min-width: 641px) {"
    ' div[data-testid="column"]:has(span.pacs-quality-image-col)'
    f" {{ flex: 0 0 {_PREVIEW_WIDTH}px !important; width: {_PREVIEW_WIDTH}px !important;"
    " min-width: 0 !important; }"
    # 나머지 칸은 남는 너비를 나눠 갖는다. 원래 비율(%)을 그대로 두면 합이 줄 너비를 넘어 칸이 아래로 내려간다.
    ' div[data-testid="stHorizontalBlock"]:has(> div[data-testid="column"] span.pacs-quality-image-col)'
    ' > div[data-testid="column"]:not(:has(span.pacs-quality-image-col))'
    " { flex: 1 1 0 !important; width: auto !important; min-width: 0 !important; } }"
    ' div[data-testid="element-container"]:has(span.pacs-quality-image-col) { display: none; }'
    ' div[data-testid="column"]:has(span.pacs-quality-image-col)'
    ' [data-testid="stFullScreenFrame"]:has(button[title="Exit fullscreen"]) > div { justify-content: center; }'
    "</style>"
)

# --- AI 촬영 점검 (분할 모델) ---------------------------------------------------

#: AI 촬영 점검 상태 → (화면 표시, 배지 색)
AI_STATUS_LABELS = {
    segment.CAPTURE_PASS: ("폐 잘림 없음", "green"),
    segment.CAPTURE_REVIEW: ("확인 필요", "orange"),
    segment.CAPTURE_UNAVAILABLE: ("AI 점검 불가", "gray"),
}

AI_INTRO = (
    "분할 모델이 영상에서 폐와 심장을 찾고, 폐가 영상 밖으로 잘렸는지 확인합니다. "
    "화질 점검(밝기·대비·흐림)이 보지 못하는 촬영 범위를 봅니다. 정면 흉부 X-ray 전용입니다."
)

AI_NOT_INSTALLED = (
    "AI 모델 라이브러리(torch, torchxrayvision)가 설치되어 있지 않아 AI 촬영 점검을 쓸 수 없습니다. "
    "화질 점검은 그대로 쓸 수 있습니다."
)

AI_COLOR_NOTE = (
    "윤곽선: 파랑 = 오른쪽 폐, 초록 = 왼쪽 폐, 빨강 = 심장. "
    "X-ray는 환자를 마주 보는 방향이라 영상의 오른쪽이 환자의 왼쪽입니다."
)

AI_LIMITATION_NOTES = (
    "모델은 공개 사전학습 분할 모델(TorchXRayVision의 ChestX-Det PSPNet)이며, 이 프로젝트에서 따로 학습하지 않았습니다.",
    "정면 흉부 X-ray로 학습된 모델입니다. 측면 영상, 뼈 강조 영상, 흉부가 아닌 영상에서는 폐·심장을 찾지 못해 "
    "'AI 점검 불가'로 표시하고 폐 잘림을 판단하지 않습니다.",
    "폐 잘림 기준은 폐를 인위적으로 잘라 낸 정면 영상(LIDC-IDRI 12장)으로 정했습니다. "
    "실제로 잘못 촬영된 영상이나 다른 병원 영상에서는 확인하지 않았습니다.",
    "영상이 많이 흐리거나 어두우면 분할 결과도 달라질 수 있습니다. 화질 경고가 있으면 윤곽선을 직접 확인해 주세요.",
    "'폐 잘림 없음'은 폐가 영상 경계에 닿지 않았다는 뜻일 뿐, 영상이 좋다거나 진단할 수 있다는 판정이 아닙니다.",
)

_AI_OVERLAY_SIDE = 1024  # 윤곽선을 그린 영상의 긴 변 (세션에 두는 크기. 전체화면에서는 이 크기까지 커진다)


def status_badge(status: str | None) -> str:
    """자동 점검 상태를 색 배지 HTML로 바꾼다. None이면 '기록 없음'.

    모르는 값이 와도 화면이 멈추지 않게 회색 배지에 값을 그대로(escape해서) 보여 준다.
    """
    if status is None:
        label, color = NO_RECORD_LABEL
    else:
        label, color = QUALITY_STATUS_LABELS.get(status, (str(status), "gray"))
    return f'<span class="pacs-badge {color}">{html.escape(label)}</span>'


def _fmt(value: float) -> str:
    return f"{value:.1f}"


def metric_rows(result: dict) -> list[dict]:
    """check_quality 결과 → 표 행 3개 (지표, 측정값, 기준, 판정).

    판정은 다시 계산하지 않고 result["reasons"]에서 가져온다.
    그래서 화면의 판정은 check_quality가 낸 결론과 항상 같다.
    """
    metrics, limits, reasons = result["metrics"], result["thresholds"], result["reasons"]

    def verdict(*codes: str) -> str:
        hit = [REASON_LABELS[c] for c in codes if c in reasons]
        return "⚠️ " + ", ".join(hit) if hit else "기준 안"

    return [
        {
            "metric": "밝기 평균",
            "value": _fmt(metrics["brightness_mean"]),
            "criterion": f'{_fmt(limits["brightness_min"])} 이상, {_fmt(limits["brightness_max"])} 이하',
            "verdict": verdict(TOO_DARK, TOO_BRIGHT),
        },
        {
            "metric": "대비 (밝기 표준편차)",
            "value": _fmt(metrics["contrast_std"]),
            "criterion": f'{_fmt(limits["contrast_std_min"])} 이상',
            "verdict": verdict(LOW_CONTRAST),
        },
        {
            "metric": "선명도 (Laplacian 분산)",
            "value": _fmt(metrics["laplacian_variance"]),
            "criterion": f'{_fmt(limits["laplacian_var_min"])} 이상',
            "verdict": verdict(POSSIBLY_BLURRY),
        },
    ]


def metrics_table_markdown(rows: list[dict]) -> str:
    """표 행 → markdown 표 (st.dataframe은 현재 requirements 조합에서 오류가 나서 쓰지 않는다)."""
    lines = ["| 지표 | 측정값 | 기준 | 판정 |", "|---|---:|---|---|"]
    for row in rows:
        cells = (row["metric"], row["value"], row["criterion"], row["verdict"])
        lines.append("| " + " | ".join(html.escape(c) for c in cells) + " |")
    return "\n".join(lines)


def reason_messages(reasons: list[str]) -> list[str]:
    """경고 사유 코드 → '이름: 설명' 문장 (계약 §4 순서 그대로)."""
    return [f"{REASON_LABELS.get(r, r)}: {REASON_HELP.get(r, '')}".rstrip(": ") for r in reasons]


def saved_status_message(saved_status: str | None, current_status: str) -> tuple[str, str] | None:
    """저장된 최근 점검 상태와 지금 결과를 비교한 안내 (종류, 문장). 같으면 None.

    종류는 Streamlit 표시 함수 이름: "info" 또는 "warning".
    """
    if saved_status is None:
        return ("info", "저장된 점검 기록이 없습니다. 아래 버튼으로 지금 결과를 저장할 수 있습니다.")
    if saved_status == "error":
        return ("warning", "최근 점검이 실패한 기록이 있습니다. 지금 결과를 확인한 뒤 다시 저장해 주세요.")
    if saved_status != current_status:
        return ("warning",
                f"저장된 결과({QUALITY_STATUS_LABELS.get(saved_status, (saved_status,))[0]})와 "
                f"현재 기준으로 다시 잰 결과({QUALITY_STATUS_LABELS[current_status][0]})가 다릅니다. "
                "기준값이 바뀐 뒤 저장된 기록일 수 있습니다. 확인한 뒤 다시 저장해 주세요.")
    return None


def is_small_image(shape: tuple[int, ...]) -> bool:
    """선명도를 줄이지 않고 재는 크기인지 (긴 변이 512px 이하)."""
    return max(shape[:2]) <= SHARPNESS_MAX_SIDE


def make_thumbnail(gray: np.ndarray, side: int = _THUMBNAIL_SIDE) -> np.ndarray:
    """화면 미리보기용 축소본. 점검 결과에는 쓰지 않는다 (원본을 바꾸지 않는다)."""
    height, width = gray.shape[:2]
    scale = side / max(height, width)
    if scale >= 1:
        return gray.copy()
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    return cv2.resize(gray, size, interpolation=cv2.INTER_AREA)


def ai_status_badge(status: str) -> str:
    """AI 촬영 점검 상태를 색 배지 HTML로 바꾼다. 모르는 값은 회색 배지에 그대로(escape해서) 보여 준다."""
    label, color = AI_STATUS_LABELS.get(status, (str(status), "gray"))
    return f'<span class="pacs-badge {color}">{html.escape(label)}</span>'


def saved_ai_badge(status: str | None) -> str:
    """케이스에 저장된 최근 AI 촬영 점검 상태(latest_ai_status)의 배지. None이면 'AI 점검 전'.

    아래 실행 결과와 같은 말('폐 잘림 없음')로 보여 준다. '경고 없음'이라고만 쓰면 바로 위 화질 점검의
    '확인 필요'와 서로 어긋나 보인다 (둘은 다른 것을 본다: 화질 점검은 밝기·대비·흐림, AI는 폐 잘림).
    """
    if status is None:
        return '<span class="pacs-badge gray">AI 점검 전</span>'
    return ai_status_badge(status)


def ai_touch_rows(capture: dict) -> list[dict]:
    """check_capture 결과 → 표 행 4개 (영상의 변, 경계에 닿은 폐 길이, 기준, 판정).

    판정은 다시 계산하지 않고 capture["clipped_sides"]에서 가져온다.
    """
    limit = f'{segment.CONFIG["clip_min_touch"] * 100:.0f}% 미만'
    return [
        {
            "side": label,
            "touch": f'{capture["border_touch"][side] * 100:.1f}%',
            "criterion": limit,
            "verdict": "⚠️ 잘림 의심" if side in capture["clipped_sides"] else "기준 안",
        }
        for side, label in segment.SIDE_LABELS.items()
    ]


def ai_touch_table_markdown(rows: list[dict]) -> str:
    lines = ["| 영상의 변 | 경계에 닿은 폐 길이 (변 길이 대비) | 기준 | 판정 |", "|---|---:|---|---|"]
    for row in rows:
        cells = (row["side"], row["touch"], row["criterion"], row["verdict"])
        lines.append("| " + " | ".join(html.escape(c) for c in cells) + " |")
    return "\n".join(lines)


def ai_area_text(result: dict) -> str:
    """찾은 폐·심장이 영상에서 차지하는 넓이를 한 줄로."""
    parts = [f'{segment.STRUCTURE_LABELS[name]} {result["area_fraction"][name] * 100:.1f}%'
             for name in ("Right Lung", "Left Lung", "Heart")]
    return "찾은 구조의 넓이 (영상 전체 대비): " + " · ".join(parts)


def run_ai_check(gray: np.ndarray) -> dict:
    """영상 1장에 분할 모델을 실행하고, 화면에 보여 줄 값만 추려 돌려준다 (마스크 원본은 담지 않는다)."""
    started = time.perf_counter()
    result = segment.segment_chest(gray)
    capture = segment.check_capture(result)
    overlay = segment.draw_overlay(gray, result["masks"])
    return {
        "capture": capture,
        "area_text": ai_area_text(result),
        "confidence_reasons": result["confidence_reasons"],
        "overlay": make_thumbnail(overlay, _AI_OVERLAY_SIDE),
        "model": result["model"],
        "seconds": time.perf_counter() - started,
    }


# ---------------------------------------------------------------------------
# 화면
# ---------------------------------------------------------------------------

def _current_check(image_id: str) -> dict:
    """선택 영상의 현재 점검 결과. 같은 영상·같은 기준이면 다시 계산하지 않는다.

    Streamlit은 버튼을 누를 때마다 모든 탭을 다시 그리므로, 매번 영상을 내려받지 않도록
    `quality_cache`에 저장한다. 영상이나 기준 버전이 바뀌면 캐시를 버린다 (§7).
    """
    key = (image_id, DEFAULT_THRESHOLDS.get("version"), CHECKER_VERSION, _THUMBNAIL_SIDE)   # 미리보기 크기가 바뀌면 다시 만든다
    cache = st.session_state.get("quality_cache")
    if cache and cache["key"] == key:
        return cache
    if cache and cache["key"][0] != image_id:
        st.session_state.pop("quality_notice", None)   # 다른 영상의 저장 안내는 지운다
    gray = cases.load_image(image_id)
    cache = {
        "key": key,
        "result": check_quality(gray, DEFAULT_THRESHOLDS),
        "shape": gray.shape,
        "thumbnail": make_thumbnail(gray),
    }
    st.session_state["quality_cache"] = cache
    return cache


def _save(image_id: str, result: dict, actor_uid: str) -> None:
    """저장 버튼의 on_click 콜백. 화면을 다시 그리기 전에 실행되므로, 이어서 부르는
    load_case가 방금 저장한 최근 점검 상태를 읽는다. 결과 안내는 다음 화면에서 한 번 보여 준다.
    """
    try:
        check_id = cases.save_quality_check(image_id, result, actor_uid=actor_uid)
    except AppError as err:
        st.session_state["quality_save_error"] = err
        return
    st.session_state["quality_notice"] = f"점검 기록을 저장했습니다 ({check_id})."


def render() -> None:
    style.page_header("자동 화질 점검", "밝기·대비·흐림 지표와 경고 사유 (교육용 기준)")

    case_id = st.session_state.get("selected_case_id")
    if not case_id:
        st.info("케이스 목록 탭에서 케이스를 먼저 선택해 주세요.")
        return
    actor_uid = st.session_state.get("auth_user", {}).get("uid", "")

    try:
        case = cases.load_case(case_id, actor_uid=actor_uid)
        image_id = case.get("image_id")
        if not image_id:
            st.info("이 케이스에는 점검할 영상이 없습니다.")
            return
        check = _current_check(image_id)
    except AppError as err:
        style.show_app_error(err)
        return

    result = check["result"]
    notice = st.session_state.pop("quality_notice", None)
    if notice:
        st.success(notice)
    save_error = st.session_state.pop("quality_save_error", None)
    if save_error:
        style.show_app_error(save_error)

    st.markdown(LAYOUT_CSS, unsafe_allow_html=True)
    picture, info = st.columns(_IMAGE_INFO_COLUMNS, gap="large")
    with picture:
        st.markdown(_IMAGE_COLUMN_MARK, unsafe_allow_html=True)
        st.image(check["thumbnail"], caption="점검한 표시용 영상 (미리보기)", use_column_width=True)
    with info:
        st.markdown(
            f'**{html.escape(str(case.get("case_label", case_id)))}** · '
            f'저장된 최근 점검 {status_badge(case.get("latest_quality_status"))} · '
            f'현재 기준 결과 {status_badge(result["status"])}',
            unsafe_allow_html=True,
        )
        compare = saved_status_message(case.get("latest_quality_status"), result["status"])
        if compare:
            getattr(st, compare[0])(compare[1])

        if result["reasons"]:
            for message in reason_messages(result["reasons"]):
                st.warning(message)
        else:
            st.success("팀 기준상 경고 없음 (의학적 판정 아님)")

        st.markdown(metrics_table_markdown(metric_rows(result)))
        st.caption(
            f'기준값 버전 {result["thresholds"]["version"]} · 점검 로직 버전 {result["checker_version"]} · '
            f'영상 크기 {check["shape"][1]}×{check["shape"][0]}px'
        )
        if is_small_image(check["shape"]):
            st.info(SMALL_IMAGE_NOTE)

        st.button("현재 결과로 점검 기록 저장", key="quality_save",
                  on_click=_save, args=(image_id, result, actor_uid))
        st.caption("저장하면 케이스 목록의 자동 점검 상태가 이 결과로 바뀝니다.")

    with st.expander("이 점검의 의미와 한계"):
        st.markdown(EDUCATION_NOTE)
        st.markdown("\n".join(f"- {note}" for note in LIMITATION_NOTES))

    _render_ai(image_id, case.get("latest_ai_status"), actor_uid)


def save_ai_result(image_id: str, result: dict, actor_uid: str) -> dict:
    """AI 촬영 점검 결과를 저장하고, 화면에 보여 줄 저장 결과를 돌려준다 (계약 v2.10).

    result는 run_ai_check()의 반환값이다. 저장하는 것은 check_capture 결과와 모델 정보뿐이다 (마스크 없음).
    반환: {"saved": ai_check_id 또는 None, "save_error": 예외 또는 None}. 저장에 실패해도 예외를 올리지 않는다
    (방금 실행한 결과는 화면에 그대로 보여 줘야 한다).
    """
    try:
        ai_check_id = cases.save_ai_check(image_id, result["capture"], result["model"], actor_uid=actor_uid)
    except Exception as err:   # 저장 실패 사유는 화면에서 style.show_app_error로 안내한다
        return {"saved": None, "save_error": err}
    return {"saved": ai_check_id, "save_error": None}


def _render_ai(image_id: str, saved_status: str | None, actor_uid: str) -> None:
    """AI 촬영 점검 구역. 추론은 1~4초 걸리므로 버튼을 눌렀을 때만 실행하고 결과를 세션에 둔다.

    saved_status는 케이스에 저장된 최근 AI 점검 상태(latest_ai_status)다. 다시 실행하면 결과를 저장한다 (v2.10).
    """
    st.divider()
    style.page_header("AI 촬영 점검", AI_INTRO)
    if not segment.is_available():
        st.info(AI_NOT_INSTALLED)
        return

    key = (image_id, segment.SEGMENT_VERSION, _AI_OVERLAY_SIDE)
    cache = st.session_state.get("quality_ai_cache")
    if cache and cache["key"] != key:      # 다른 영상을 고르면 이전 AI 결과는 버린다 (§7)
        cache = None
        st.session_state.pop("quality_ai_cache", None)

    if st.button("AI 촬영 점검 실행", key="quality_ai_run"):
        try:
            with st.spinner("AI 모델이 영상을 분석하는 중입니다. 처음 실행할 때는 모델을 불러오느라 더 걸립니다."):
                cache = {"key": key, **run_ai_check(cases.load_image(image_id))}
        except Exception as err:   # 추론 중 메모리 부족 같은 예상 못 한 오류도 traceback 대신 안내 문구로 보여 준다
            style.show_app_error(err)
            return
        cache.update(save_ai_result(image_id, cache, actor_uid), notice=True)
        st.session_state["quality_ai_cache"] = cache
    if cache and cache.get("saved"):       # 이 화면에서 방금 저장한 결과가 케이스의 최근 AI 점검이다
        saved_status = cache["capture"]["status"]
    st.markdown(f"저장된 최근 AI 촬영 점검 {saved_ai_badge(saved_status)} · 폐가 영상 밖으로 잘렸는지만 봅니다 "
                "(흐림·밝기는 위의 화질 점검이 봅니다).", unsafe_allow_html=True)
    if not cache:
        st.caption("버튼을 누르면 이 영상에 AI 모델을 다시 실행하고 결과를 저장합니다. "
                   "저장하면 케이스 목록의 AI 촬영 점검 상태가 이 결과로 바뀝니다.")
        return
    if cache.pop("notice", False):         # 저장 안내는 실행한 직후 한 번만 보여 준다
        if cache.get("save_error"):
            style.show_app_error(cache["save_error"])
            st.warning("AI 촬영 점검 결과를 저장하지 못했습니다. 아래 결과는 화면에서만 확인할 수 있습니다.")
        else:
            st.success(f'AI 촬영 점검 결과를 저장했습니다 ({cache["saved"]}).')

    capture = cache["capture"]
    picture, info = st.columns(_IMAGE_INFO_COLUMNS, gap="large")
    with picture:
        st.markdown(_IMAGE_COLUMN_MARK, unsafe_allow_html=True)
        st.image(cache["overlay"], caption="AI가 찾은 폐·심장 윤곽선", use_column_width=True)
        st.caption(AI_COLOR_NOTE)
    with info:
        st.markdown(f'AI 촬영 점검 결과 {ai_status_badge(capture["status"])}', unsafe_allow_html=True)
        if capture["status"] == segment.CAPTURE_PASS:
            st.success("폐가 영상 경계에 닿지 않았습니다 (의학적 판정 아님).")
        elif capture["status"] == segment.CAPTURE_REVIEW:
            for reason in capture["reasons"]:
                st.warning(reason)
        else:
            st.info(" ".join(capture["reasons"] + cache["confidence_reasons"])
                    + " 이 영상에서는 폐 잘림을 판단하지 않았습니다.")
        if capture["status"] != segment.CAPTURE_UNAVAILABLE:
            st.markdown(ai_touch_table_markdown(ai_touch_rows(capture)))
        st.caption(cache["area_text"])
        model = cache["model"]
        st.caption(f'모델 {model["model_name"]} · 판정 방식 버전 {model["segment_version"]} · '
                   f'입력 {model["input_side"]}×{model["input_side"]} · 걸린 시간 {cache["seconds"]:.1f}초')

    with st.expander("AI 촬영 점검의 의미와 한계"):
        st.markdown("\n".join(f"- {note}" for note in AI_LIMITATION_NOTES))
