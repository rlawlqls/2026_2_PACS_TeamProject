"""영상 등록 흐름 테스트 (A 소유) — 개발 모드에서 등록 → 목록·영상 조회 → 자동 점검.

C의 실제 check_quality·dicom_io와 함께 동작하는지, 그리고 점검·태그 읽기가 실패했을 때
(가짜 함수로 흉내)도 등록이 유지되는지 확인한다.
"""

import io
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from streamlit.testing.v1 import AppTest

from src.config import DEV_USER
from src.errors import PermissionDeniedError, StorageError, ValidationError
from src.services import cases
from src.ui import register

APP_PATH = str(Path(__file__).resolve().parents[1] / "app.py")

PASS_RESULT = {
    "status": "pass",
    "metrics": {"brightness_mean": 128.0, "contrast_std": 55.0, "laplacian_variance": 900.0},
    "reasons": [],
    "thresholds": {"brightness_min": 50.0, "brightness_max": 205.0, "contrast_std_min": 35.0,
                   "laplacian_var_min": 80.0, "version": "demo-v1"},
    "checker_version": "1.0.0",
}


@pytest.fixture
def dev(monkeypatch):
    """개발 모드 + 테스트마다 비어 있는 메모리 저장소."""
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setattr(cases, "_DEV_REGISTERED_CASES", [])
    monkeypatch.setattr(cases, "_DEV_REGISTERED_IMAGES", {})
    monkeypatch.setattr(cases, "_DEV_QUALITY", {})
    monkeypatch.setattr(cases, "_DEV_AI", {})
    # 실제 AI 모델은 느리고 설치 여부가 사람마다 달라, 기본은 '설치 안 됨'으로 두고 필요한 테스트만 가짜 모델을 쓴다
    monkeypatch.setattr(register.segment, "is_available", lambda: False)


def _dicom(**tags) -> bytes:
    """태그만 있는 작은 테스트용 DICOM (태그 자동 입력 확인용, 픽셀 없음)."""
    from pydicom.dataset import Dataset, FileMetaDataset
    from pydicom.uid import ExplicitVRLittleEndian, SecondaryCaptureImageStorage, generate_uid

    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = SecondaryCaptureImageStorage
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = Dataset()
    ds.file_meta = meta
    ds.SOPClassUID = meta.MediaStorageSOPClassUID
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    for keyword, value in {"PatientID": "LIDC-IDRI-0001", "Modality": "DX", "BodyPartExamined": "CHEST",
                           **tags}.items():
        setattr(ds, keyword, value)
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    return buf.getvalue()


def _png(gray):
    buf = io.BytesIO()
    Image.fromarray(gray, mode="L").save(buf, format="PNG")
    return buf.getvalue()


def _meta(uid=DEV_USER["uid"]):
    return {"case_label": "LIDC-IDRI-0001", "exam_type": "X-ray", "description": "CHEST", "registered_by": uid}


# --- 정상 ---------------------------------------------------------------------

def test_dev_registration_appears_in_list_and_viewer(dev, samples, monkeypatch):
    monkeypatch.setattr(register, "check_quality", lambda gray, thresholds: PASS_RESULT)
    outcome = register._register_and_check(_meta(), _png(samples["normal"]))

    newest = cases.search_cases(actor_uid=DEV_USER["uid"])[0]
    assert newest["case_id"] == outcome["case_id"] and newest["case_label"] == "LIDC-IDRI-0001"
    assert newest["latest_quality_status"] == "pass"  # 자동 점검 결과가 목록에 반영
    assert np.array_equal(cases.load_image(outcome["image_id"]), samples["normal"])  # 뷰어가 받을 영상
    assert outcome["quality"] == PASS_RESULT and outcome["quality_error"] is None


def test_registration_runs_real_quality_check(dev, samples):
    # C의 실제 check_quality와 연결: 결과가 계약 형식으로 저장되고 목록에 반영된다
    outcome = register._register_and_check(_meta(), _png(samples["blur"]))
    assert outcome["quality_error"] is None
    assert outcome["quality"]["status"] == "needs_check"
    assert "possibly_blurry" in outcome["quality"]["reasons"]
    case = cases.load_case(outcome["case_id"], actor_uid=DEV_USER["uid"])
    assert case["latest_quality_status"] == "needs_check"


def test_dicom_tags_fill_form_by_content_not_file_name(samples):
    # 실제 dicom_io: 파일 이름과 상관없이 내용이 DICOM이면 태그로 채운다 (C 리뷰 #49)
    filled, notice = register._read_dicom_tags(_dicom())
    assert filled == {"case_label": "LIDC-IDRI-0001", "exam_type": "X-ray", "description": "CHEST"}
    assert "자동으로 채웠습니다" in notice
    assert register._read_dicom_tags(_png(samples["normal"])) == ({}, None)  # 일반 영상은 직접 입력


def test_reason_labels_come_from_checker():
    from src.quality import checker

    assert register.REASON_LABELS is checker.REASON_LABELS  # 한글 표시 표는 한 곳(C)에만 둔다


def test_register_tab_shows_form_for_admin_in_dev_mode(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    at.button(key="case_list_add").click().run()   # 목록의 [+ 케이스 등록]
    assert not at.exception
    assert at.session_state["nav_screen"] == "register"
    assert any(e.value == "영상 등록" for e in at.subheader)  # 등록 화면이 보인다
    assert not any("실제 환자정보" in w.value for w in at.warning)  # 환자정보 경고 문구는 뺐다


# --- 오류 ---------------------------------------------------------------------

def test_registration_kept_when_quality_check_fails(dev, samples, monkeypatch):
    # 자동 점검이 실패해도 등록은 유지되고, 다시 점검할 수 있다는 안내가 나온다 (§4, C 리뷰 #49)
    def broken(gray, thresholds):
        raise StorageError("점검 결과를 저장하지 못했습니다.")

    monkeypatch.setattr(register, "check_quality", broken)
    outcome = register._register_and_check(_meta(), _png(samples["normal"]))
    assert outcome["quality"] is None and "완료하지 못했습니다" in outcome["quality_error"]
    case = cases.load_case(outcome["case_id"], actor_uid=DEV_USER["uid"])
    assert case["latest_quality_status"] is None
    assert "자동 점검 탭" in register.RECHECK_HINT and "관리자나 검토자" in register.RECHECK_HINT  # 등록 담당은 탭을 못 연다


def test_unreadable_dicom_tags_show_manual_input_notice(monkeypatch):
    # DICOM이지만 태그를 읽지 못하면 예외로 멈추지 않고 직접 입력 안내
    def broken(data):
        raise ValidationError("DICOM 파일을 읽을 수 없습니다.")

    monkeypatch.setattr(register.dicom_io, "read_tags", broken)
    filled, notice = register._read_dicom_tags(_dicom())
    assert filled == {} and "읽지 못했습니다" in notice and "직접 입력" in notice


def test_only_session_dev_user_can_register_in_dev_mode(dev, samples):
    with pytest.raises(PermissionDeniedError):
        register._register_and_check(_meta(uid="someone_else"), _png(samples["normal"]))
    assert cases._DEV_REGISTERED_CASES == []


def test_broken_file_is_rejected_in_dev_mode(dev, monkeypatch):
    monkeypatch.setattr(cases.dicom_io, "is_dicom", lambda data: False)
    with pytest.raises(ValidationError):
        register._register_and_check(_meta(), b"not an image")


def test_reviewer_sees_no_register_form(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    at = AppTest.from_file(APP_PATH, default_timeout=30)
    at.session_state["auth_user"] = {"uid": "uid_rev", "role": "reviewer", "display_name": "김검토", "id_token": ""}
    at.session_state["nav_screen"] = "register"   # 주소를 바꿔 억지로 들어가려 해도
    at.run()
    assert not at.exception
    assert not any(b.key == "case_list_add" for b in at.button)          # 등록 버튼이 없고
    assert not any(e.value == "영상 등록" for e in at.subheader)          # 등록 화면 대신 목록이 보인다
    assert any(e.value == "케이스 목록" for e in at.subheader)


# --- 중복 등록 방지 (계약 v2.7, #82) ----------------------------------------------

def test_same_file_twice_is_refused_with_message(dev, samples, monkeypatch):
    monkeypatch.setattr(register, "check_quality", lambda gray, thresholds: PASS_RESULT)
    data = _png(samples["normal"])
    register._register_and_check(_meta(), data)
    with pytest.raises(ValidationError, match="이미 등록된 영상"):  # 등록 화면은 이 안내를 그대로 보여 준다
        register._register_and_check(_meta(), data)
    assert len(cases._DEV_REGISTERED_CASES) == 1  # 두 번째 케이스는 만들어지지 않는다
    register._register_and_check(_meta(), _png(samples["dark"]))  # 다른 파일은 등록된다
    assert len(cases._DEV_REGISTERED_CASES) == 2


# --- 등록 때 AI 촬영 점검 자동 실행 (계약 v2.10, #103) ------------------------------
# 실제 모델은 C의 test_ai_segment.py가 확인한다. 여기서는 등록 흐름과 저장만 가짜 모델로 확인한다.

FAKE_MODEL = {"model_name": "chestx-det-pspnet", "segment_version": "1.0.0"}


@pytest.fixture
def fake_ai(monkeypatch):
    calls = []

    def fake_segment(gray):
        calls.append(gray.shape)
        return {"masks": {}, "area_fraction": {}, "confidence": "ok", "confidence_reasons": [], "model": FAKE_MODEL}

    monkeypatch.setattr(register.segment, "is_available", lambda: True)
    monkeypatch.setattr(register.segment, "segment_chest", fake_segment)
    monkeypatch.setattr(register.segment, "check_capture", lambda result: {
        "status": "review", "reasons": ["폐가 영상 아래쪽에서 잘렸을 수 있습니다."],
        "clipped_sides": ["bottom"], "border_touch": {"bottom": 0.4}})
    monkeypatch.setattr(register, "check_quality", lambda gray, thresholds: PASS_RESULT)
    return calls


def test_registration_runs_ai_and_list_shows_status(dev, samples, fake_ai):
    outcome = register._register_and_check(_meta(), _png(samples["normal"]))
    assert fake_ai == [samples["normal"].shape]  # 등록한 영상으로 한 번 실행
    assert outcome["ai"]["status"] == "review" and outcome["ai_error"] is None
    newest = cases.search_cases(actor_uid=DEV_USER["uid"])[0]
    assert newest["case_id"] == outcome["case_id"] and newest["latest_ai_status"] == "review"
    assert newest["latest_quality_status"] == "pass"  # 화질 점검과 따로 저장된다


def test_registration_without_ai_library_keeps_case(dev, samples, monkeypatch):
    monkeypatch.setattr(register.segment, "is_available", lambda: False)
    monkeypatch.setattr(register, "check_quality", lambda gray, thresholds: PASS_RESULT)
    outcome = register._register_and_check(_meta(), _png(samples["normal"]))
    assert outcome["ai"] is None and "설치되어 있지 않아" in outcome["ai_error"]
    assert outcome["quality"] == PASS_RESULT
    assert cases.load_case(outcome["case_id"], actor_uid=DEV_USER["uid"])["latest_ai_status"] is None


@pytest.mark.parametrize("error", [MemoryError(), RuntimeError("secret-detail"), ValidationError("잘못된 영상")],
                         ids=["memory", "unexpected", "validation"])
def test_ai_failure_keeps_registration(dev, samples, fake_ai, monkeypatch, error):
    def broken(gray):
        raise error

    monkeypatch.setattr(register.segment, "segment_chest", broken)
    outcome = register._register_and_check(_meta(), _png(samples["normal"]))
    assert outcome["ai"] is None and outcome["ai_error"] and "secret-detail" not in outcome["ai_error"]
    assert outcome["quality"] == PASS_RESULT  # 화질 점검은 저장됐다
    assert any(c["case_id"] == outcome["case_id"] for c in cases._DEV_REGISTERED_CASES)  # 등록은 유지


# --- PR #105 리뷰 반영 -----------------------------------------------------------

def test_non_xray_exam_skips_ai(dev, samples, fake_ai):
    meta = {**_meta(), "exam_type": "CT"}
    outcome = register._register_and_check(meta, _png(samples["normal"]))
    assert fake_ai == []  # 모델을 부르지 않는다 (20초 기다리지 않음)
    assert outcome["ai"] is None and outcome["ai_error"] is None and "X-ray만" in outcome["ai_skipped"]
    assert cases.load_case(outcome["case_id"], actor_uid=DEV_USER["uid"])["latest_ai_status"] is None


def test_unexpected_image_load_error_keeps_registration(dev, samples, monkeypatch):
    def broken(image_id):
        raise RuntimeError("secret-detail")

    monkeypatch.setattr(register, "load_image", broken)
    outcome = register._register_and_check(_meta(), _png(samples["normal"]))  # 예외가 화면까지 올라가지 않는다
    assert "secret-detail" not in outcome["quality_error"] and outcome["ai_error"]
    assert any(c["case_id"] == outcome["case_id"] for c in cases._DEV_REGISTERED_CASES)
