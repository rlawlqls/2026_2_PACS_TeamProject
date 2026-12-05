"""영상 등록 화면 (A 소유, TEAM_CONTRACT §7). 외부에는 render()만 내보낸다.

흐름 (§7 영상 등록):
  파일 선택 → (DICOM이면) read_tags로 검사 정보 자동 입력 → 사용자가 확인·수정
  → save_case → load_image → check_quality → save_quality_check
  → (AI가 설치돼 있으면) segment_chest → check_capture → save_ai_check → 결과 표시 (계약 v2.10)

- 권한: registrar·admin만 등록 폼을 본다. save_case 안에서도 다시 검사한다 (§6.1).
- 자동 점검·AI 촬영 점검이 실패해도 등록된 원본·케이스는 그대로 둔다 (§4 A·C 조율). 다시 점검은 자동 점검 탭(C)에서 한다.
- AI 모델은 서버 프로세스에서 한 번만 불러온다(C). 서버가 켜진 뒤 첫 등록만 약 20초 걸린다 (§11.2).
- DICOM 여부는 파일 이름이 아니라 내용(dicom_io.is_dicom)으로 판단한다 (§7 호출 순서).
- session_state 키: register_* (이 탭 전용), selected_case_id·selected_image_id (탭 공유, §7)
"""

import streamlit as st

from src import dicom_io
from src.config import DEFAULT_THRESHOLDS
from src.errors import AppError
from src.quality.checker import REASON_LABELS, check_quality  # 사유 코드 → 한글 표시는 C의 표 하나만 쓴다
from src.ai import segment
from src.services.cases import load_image, save_ai_check, save_case, save_quality_check
from src.ui import style

REGISTER_ROLES = ("registrar", "admin")
EXAM_TYPES = ["X-ray", "CT", "MRI", "Other"]
EXAM_LABELS = {"X-ray": "X-ray", "CT": "CT", "MRI": "MRI", "Other": "기타"}
# 등록 담당자는 자동 점검 탭을 열 수 없으므로(계약 v2.7 §6.1) 다시 점검할 사람을 알려 준다 (PR #81 리뷰)
RECHECK_HINT = "관리자나 검토자가 작업 화면의 자동 점검 탭에서 다시 점검하고 저장할 수 있습니다."
AI_NOT_INSTALLED = "AI 모델 라이브러리가 설치되어 있지 않아 AI 촬영 점검은 건너뛰었습니다. 화질 점검 결과는 저장했습니다."
#: AI 촬영 점검 모델은 정면 흉부 X-ray 전용이다 (§4 C). 다른 검사는 실행하지 않는다 (20초 기다린 뒤 '점검 불가'가 되지 않게).
AI_EXAM_TYPES = ("X-ray",)
AI_NOT_XRAY = "AI 촬영 점검은 흉부 X-ray만 대상이라 이 검사는 건너뛰었습니다."


def _read_dicom_tags(data: bytes) -> tuple[dict, str | None]:
    """DICOM이면 태그로 채울 값과 안내 문구를 돌려준다. 일반 영상이면 ({}, None).

    파일 이름(확장자)이 아니라 내용으로 판단하므로, 이름이 다른 DICOM도 자동 입력된다.
    """
    if not dicom_io.is_dicom(data):
        return {}, None
    try:
        tags = dicom_io.read_tags(data)
    except AppError as err:
        return {}, f"DICOM 태그를 읽지 못했습니다: {err} 검사 정보를 직접 입력해 주세요."
    filled = {key: tags.get(key) or "" for key in ("case_label", "exam_type", "description")}
    return filled, "DICOM 태그에서 검사 정보를 자동으로 채웠습니다. 확인하고 필요하면 고쳐 주세요."


def _register_and_check(metadata: dict, data: bytes) -> dict:
    """저장 → 자동 점검까지 실행하고 결과를 돌려준다 (Streamlit을 쓰지 않아 테스트하기 쉽다).

    반환: {"case_id", "image_id", "quality": 점검 결과 dict 또는 None, "quality_error": 안내 문구 또는 None,
           "ai": check_capture 결과 또는 None, "ai_error": 안내 문구 또는 None}
    등록 자체가 실패하면 AppError를 그대로 올린다. 점검·AI 실패는 안내로만 남기고 등록은 유지한다.
    """
    case_id, image_id = save_case(metadata, data)
    outcome = {"case_id": case_id, "image_id": image_id, "quality": None, "quality_error": None,
               "ai": None, "ai_error": None, "ai_skipped": None}
    try:
        gray = load_image(image_id)
    except Exception as err:  # 예상 못 한 오류도 잡는다: 등록은 이미 끝났으므로 화면이 깨지면 안 된다 (PR #105 리뷰)
        detail = f": {err}" if isinstance(err, AppError) else " (예상하지 못한 오류)"
        outcome["quality_error"] = f"자동 화질 점검을 완료하지 못했습니다{detail}"
        outcome["ai_error"] = "영상을 읽지 못해 AI 촬영 점검을 하지 못했습니다."
        return outcome
    try:
        result = check_quality(gray, DEFAULT_THRESHOLDS)
        save_quality_check(image_id, result, actor_uid=None)  # None = 등록 직후 시스템 자동 점검
        outcome["quality"] = result
    except AppError as err:
        outcome["quality_error"] = f"자동 화질 점검을 완료하지 못했습니다: {err}"
    except Exception:
        outcome["quality_error"] = "자동 화질 점검 중 예상하지 못한 오류가 발생했습니다."
    if metadata.get("exam_type") in AI_EXAM_TYPES:
        _run_ai_check(image_id, gray, outcome)
    else:
        outcome["ai_skipped"] = AI_NOT_XRAY
    return outcome


def _run_ai_check(image_id: str, gray, outcome: dict) -> None:
    """AI 촬영 점검을 실행하고 저장한다 (계약 v2.10). 실패해도 예외를 올리지 않고 outcome에 안내만 남긴다."""
    if not segment.is_available():
        outcome["ai_error"] = AI_NOT_INSTALLED
        return
    try:
        result = segment.segment_chest(gray)
        capture = segment.check_capture(result)
        save_ai_check(image_id, capture, result.get("model") or {}, actor_uid=None)
        outcome["ai"] = capture
    except AppError as err:
        outcome["ai_error"] = f"AI 촬영 점검을 완료하지 못했습니다: {err}"
    except MemoryError:
        outcome["ai_error"] = "서버 메모리가 부족해 AI 촬영 점검을 하지 못했습니다."
    except Exception:
        outcome["ai_error"] = "AI 촬영 점검 중 예상하지 못한 오류가 발생했습니다."


def _show_quality(outcome: dict) -> None:
    if outcome["quality_error"]:
        st.warning(f'{outcome["quality_error"]} 등록은 완료되었고, 원본은 그대로 보관됩니다. {RECHECK_HINT}')
        return
    result = outcome["quality"]
    if result["status"] == "pass":
        st.success("자동 점검 기준상 경고가 없습니다. (교육용 점검이며 의료적 판정이 아닙니다)")
    else:
        reasons = " · ".join(REASON_LABELS.get(r, r) for r in result["reasons"])
        st.warning(f"영상 확인이 필요합니다: {reasons}")
    metrics = result["metrics"]
    c1, c2, c3 = st.columns(3)
    c1.metric("밝기 평균", f'{metrics["brightness_mean"]:.1f}')
    c2.metric("대비 (표준편차)", f'{metrics["contrast_std"]:.1f}')
    c3.metric("선명도 (라플라시안 분산)", f'{metrics["laplacian_variance"]:.1f}')


def _show_ai(outcome: dict) -> None:
    """AI 촬영 점검 결과 (폐 잘림 없음 / 확인 필요 / AI 점검 불가). 교육용 참고이며 진단이 아니다."""
    if outcome.get("ai_skipped"):
        st.caption(outcome["ai_skipped"])
        return
    if outcome.get("ai_error"):
        st.info(f'{outcome["ai_error"]} 등록은 완료되었습니다. {RECHECK_HINT}')
        return
    capture = outcome.get("ai")
    if not capture:
        return
    if capture["status"] == "pass":
        st.success("AI 촬영 점검: 폐가 잘린 곳을 찾지 못했습니다. (교육용 참고)")
    elif capture["status"] == "review":
        st.warning("AI 촬영 점검 확인 필요: " + " ".join(capture.get("reasons", [])))
    else:
        st.info("AI 점검 불가: " + " ".join(capture.get("reasons", [])) + " 정면 흉부 X-ray만 점검할 수 있습니다.")


def _to_list() -> None:
    st.session_state["nav_screen"] = "list"


def _to_case() -> None:
    st.session_state["nav_screen"] = "case"  # 방금 등록한 케이스 (selected_case_id는 등록할 때 정해 둠)


def render() -> None:
    st.button("← 목록", key="register_back", on_click=_to_list)
    style.page_header(
        "영상 등록",
        "DICOM(.dcm)·PNG·JPEG, 25MB 이하. 등록하면 원본을 보관하고 자동 화질 점검을 실행합니다.",
    )

    user = st.session_state.get("auth_user") or {}
    if user.get("role") not in REGISTER_ROLES:
        st.info("접수 담당자 또는 관리자만 영상을 등록할 수 있습니다.")
        return

    st.warning("실제 환자정보가 담긴 파일은 올리지 마세요. 공개·비식별 데이터 또는 모의 영상만 사용합니다.")

    uploaded = st.file_uploader(
        "영상 파일 선택", type=["dcm", "png", "jpg", "jpeg"], key="register_upload",
        help="DICOM은 검사 정보를 자동으로 읽어 옵니다. 일반 영상은 아래에 직접 입력합니다.",
    )
    if uploaded is None:
        return

    data = uploaded.getvalue()
    file_key = f"{uploaded.name}:{uploaded.size}"
    if st.session_state.get("register_file_key") != file_key:
        # 새 파일을 고르면 입력칸을 그 파일 기준으로 다시 채운다.
        filled, notice = _read_dicom_tags(data)
        st.session_state["register_file_key"] = file_key
        st.session_state["register_notice"] = notice
        st.session_state["register_case_label"] = filled.get("case_label", "")
        exam = filled.get("exam_type")
        st.session_state["register_exam_type"] = exam if exam in EXAM_TYPES else "X-ray"
        st.session_state["register_description"] = filled.get("description", "")
        st.session_state.pop("register_outcome", None)

    if st.session_state.get("register_notice"):
        st.info(st.session_state["register_notice"])

    with st.form("register_form"):
        st.text_input("케이스 표시명 / 비식별 환자 ID", key="register_case_label", placeholder="예: LIDC-IDRI-0001")
        st.selectbox("검사 종류", EXAM_TYPES, key="register_exam_type", format_func=EXAM_LABELS.get)
        st.text_input("검사 설명 / 촬영 부위", key="register_description", placeholder="예: CHEST")
        st.caption("등록일과 저장 경로는 시스템이 만듭니다. 업로드한 원본은 덮어쓰지 않습니다.")
        submitted = st.form_submit_button("검사 등록 및 화질 확인", type="primary")

    if submitted:
        metadata = {
            "case_label": st.session_state["register_case_label"],
            "exam_type": st.session_state["register_exam_type"],
            "description": st.session_state["register_description"],
            "registered_by": user.get("uid", ""),
        }
        with st.spinner("등록하고 화질과 AI 촬영 점검을 하는 중입니다... (서버가 켜진 뒤 첫 등록은 20초쯤 걸려요)"):
            try:
                outcome = _register_and_check(metadata, data)
            except AppError as err:
                style.show_app_error(err)
                return
        st.session_state["register_outcome"] = {**outcome, "case_label": metadata["case_label"].strip()}
        # 방금 등록한 케이스를 다른 탭(뷰어·자동 점검·검토)에서 바로 열 수 있게 선택해 둔다 (§7 공유 키).
        st.session_state["selected_case_id"] = outcome["case_id"]
        st.session_state["selected_image_id"] = outcome["image_id"]
        st.rerun()  # 등록 결과를 새 화면 상태로 다시 그린다

    outcome = st.session_state.get("register_outcome")
    if outcome:
        st.success(f'"{outcome["case_label"]}" 검사를 등록했습니다 (상태: 접수).')
        _show_quality(outcome)
        _show_ai(outcome)
        st.image(load_image(outcome["image_id"]), caption="표시용 영상", width=360)
        st.button("이 케이스 열기", type="primary", key="register_open", on_click=_to_case)
