"""케이스·영상 조회 테스트 (A 소유).

개발 모드(§7.1) 동작과, 가짜 Firestore로 실제 모드 저장·조회·조회 범위(§6.1)를 검사한다.
"""

import numpy as np
import pytest

from src.config import DEV_USER, is_dev_mode
from src.errors import NotFoundError
from src.services.cases import load_case, load_image, search_cases

DEV_UID = DEV_USER["uid"]


@pytest.fixture
def dev_env(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")


@pytest.fixture
def prod_env(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")


# --- 개발 모드 켜기/끄기 ---------------------------------------------------

def test_dev_mode_on_only_for_development(dev_env):
    assert is_dev_mode() is True


@pytest.mark.parametrize("value", ["production", "", "dev", "Production "])
def test_dev_mode_off_for_other_values(monkeypatch, value):
    monkeypatch.setenv("APP_ENV", value)
    assert is_dev_mode() is False


def test_dev_mode_off_when_app_env_missing(monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    assert is_dev_mode() is False


# --- 개발 모드 정상 동작 -----------------------------------------------------

def test_dev_search_cases_returns_sample_cases(dev_env):
    cases = search_cases(actor_uid=DEV_UID)
    assert len(cases) >= 1
    assert all(case["case_id"].startswith("case_") for case in cases)
    assert all(case["image_id"].startswith("img_") for case in cases)


def test_dev_load_image_follows_image_spec(dev_env):
    case = search_cases(actor_uid=DEV_UID)[0]
    gray = load_image(case["image_id"])
    assert gray.ndim == 2
    assert gray.dtype == np.uint8
    assert min(gray.shape) >= 32


def test_dev_load_image_returns_copy(dev_env):
    image_id = search_cases(actor_uid=DEV_UID)[0]["image_id"]
    first = load_image(image_id)
    first[:] = 0
    assert load_image(image_id).any()


def test_dev_load_case_matches_search(dev_env):
    case = search_cases(actor_uid=DEV_UID)[0]
    assert load_case(case["case_id"], actor_uid=DEV_UID) == case


# --- 오류 입력 -----------------------------------------------------------------

def test_dev_load_case_unknown_raises_not_found(dev_env):
    with pytest.raises(NotFoundError):
        load_case("case_does_not_exist", actor_uid=DEV_UID)


def test_dev_load_image_unknown_raises_not_found(dev_env):
    with pytest.raises(NotFoundError):
        load_image("img_does_not_exist")


def test_production_does_not_return_dev_cases(env):
    # 실제 모드에서는 Firestore만 본다: 비어 있으면 개발용 샘플 케이스가 새어 나오지 않는다.
    assert search_cases(actor_uid="uid_admin") == []


# --- 조회 범위 (§6.1, 계약 v2.3 actor_uid) --------------------------------------

@pytest.mark.parametrize("actor_uid", ["", "   ", None])
def test_dev_mode_still_requires_actor_uid(dev_env, actor_uid):
    with pytest.raises(PermissionDeniedError):
        search_cases(actor_uid=actor_uid)
    with pytest.raises(PermissionDeniedError):
        load_case("case_dev_normal", actor_uid=actor_uid)


def test_actor_uid_is_keyword_only_and_required(dev_env):
    with pytest.raises(TypeError):
        search_cases()
    with pytest.raises(TypeError):
        load_case("case_dev_normal")
    with pytest.raises(TypeError):
        load_case("case_dev_normal", DEV_UID)


# =============================================================================
# 실제 모드: save_case / load_case / load_image (가짜 Firestore + 임시 폴더)
# =============================================================================

import io

from PIL import Image

from src import dicom_io
from src.errors import PermissionDeniedError, StorageError, ValidationError
from src.services import auth, cases, storage
from src.services.cases import save_case

REGISTRAR = "uid_registrar"
REVIEWER = "uid_reviewer"
ROLES = {REGISTRAR: "registrar", REVIEWER: "reviewer", "uid_admin": "admin",
         "uid_other_registrar": "registrar", "uid_other_reviewer": "reviewer"}


def _png_bytes(gray):
    buf = io.BytesIO()
    Image.fromarray(gray, mode="L").save(buf, format="PNG")
    return buf.getvalue()


def _jpeg_rgb_bytes(gray):
    buf = io.BytesIO()
    Image.fromarray(gray, mode="L").convert("RGB").save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def _meta(uid=REGISTRAR, **extra):
    return {"case_label": "DEMO-001", "exam_type": "X-ray", "description": "모의 흉부", "registered_by": uid, **extra}


@pytest.fixture
def env(fake_db, local_storage, monkeypatch):
    """실제 모드 준비: 가짜 Firestore + 임시 저장소 + 역할 조회 대체 (auth는 Day 2 작업)."""
    def fake_role(uid):
        if uid not in ROLES:
            raise PermissionDeniedError("권한 없음")
        return ROLES[uid]

    monkeypatch.setattr(auth, "get_user_role", fake_role)
    return fake_db, local_storage


@pytest.fixture
def fake_dicom(monkeypatch, samples):
    """C의 dicom_io가 아직 stub이므로 계약(§4 docstring) 형식대로 대체한다."""
    marker = b"\0" * 128 + b"DICM"
    gray = samples["normal"]
    monkeypatch.setattr(dicom_io, "is_dicom", lambda data: data.startswith(marker))
    monkeypatch.setattr(dicom_io, "read_tags", lambda data: {
        "case_label": "LIDC-IDRI-0001", "exam_type": "X-ray", "description": "CHEST",
        "dicom": {"modality": "DX", "body_part": "CHEST", "manufacturer": "GE MEDICAL SYSTEMS",
                  "rows": gray.shape[0], "cols": gray.shape[1], "bits_stored": 14},
    })
    monkeypatch.setattr(dicom_io, "to_gray", lambda data: gray.copy())
    return marker + b"fake-dicom-body"


# --- 정상 ---------------------------------------------------------------------

def test_save_png_creates_files_and_documents(env, samples):
    db, root = env
    gray = samples["normal"]
    case_id, image_id = save_case(_meta(), _png_bytes(gray))

    assert case_id.startswith("case_") and image_id.startswith("img_")
    case = db.data["cases"][case_id]
    assert case["status"] == "registered" and case["registered_by"] == REGISTRAR
    assert case["case_label"] == "DEMO-001" and case["latest_quality_status"] is None
    image = db.data["images"][image_id]
    assert image["source_format"] == "png" and image["kind"] == "original"
    assert (image["width"], image["height"]) == (gray.shape[1], gray.shape[0])
    assert (root / f"originals/{case_id}/{image_id}.png").is_file()
    assert (root / f"display/{case_id}/{image_id}.png").is_file()


def test_load_image_returns_same_gray_after_save(env, samples):
    gray = samples["normal"]
    _, image_id = save_case(_meta(), _png_bytes(gray))
    loaded = cases.load_image(image_id)
    assert loaded.dtype == np.uint8 and loaded.ndim == 2
    assert np.array_equal(loaded, gray)


def test_load_case_includes_original_image_id(env, samples):
    case_id, image_id = save_case(_meta(uid="uid_admin"), _png_bytes(samples["normal"]))
    case = cases.load_case(case_id, actor_uid="uid_admin")
    assert case["case_id"] == case_id and case["image_id"] == image_id
    assert case["registered_by"] == "uid_admin"


def test_save_rgb_jpeg_is_stored_as_gray(env, samples):
    db, root = env
    _, image_id = save_case(_meta(), _jpeg_rgb_bytes(samples["normal"]))
    image = db.data["images"][image_id]
    assert image["mime_type"] == "image/jpeg" and image["storage_path"].endswith(".jpg")
    assert cases.load_image(image_id).ndim == 2


def test_save_dicom_keeps_original_and_tags(env, fake_dicom, samples):
    db, root = env
    case_id, image_id = save_case(_meta(), fake_dicom)
    image = db.data["images"][image_id]
    assert image["source_format"] == "dicom" and image["mime_type"] == "application/dicom"
    assert image["dicom"]["bits_stored"] == 14
    assert (root / f"originals/{case_id}/{image_id}.dcm").read_bytes() == fake_dicom  # 원본 그대로 보관
    assert np.array_equal(cases.load_image(image_id), samples["normal"])  # B·C·D는 uint8만 받는다


def test_save_case_does_not_modify_metadata(env, samples):
    meta = _meta(description="  공백  ")
    before = dict(meta)
    save_case(meta, _png_bytes(samples["normal"]))
    assert meta == before


# --- 오류 ---------------------------------------------------------------------

def test_reviewer_cannot_register(env, samples):
    db, root = env
    with pytest.raises(PermissionDeniedError):
        save_case(_meta(uid=REVIEWER), _png_bytes(samples["normal"]))
    assert not db.data and not any(root.rglob("*.png"))


@pytest.mark.parametrize("uid", [None, "", "uid_unknown"])
def test_missing_or_unknown_user_cannot_register(env, samples, uid):
    with pytest.raises(PermissionDeniedError):
        save_case(_meta(uid=uid), _png_bytes(samples["normal"]))


def test_file_over_25mb_is_rejected(env):
    with pytest.raises(ValidationError):
        save_case(_meta(), b"\x89PNG\r\n\x1a\n" + b"\0" * (25 * 1024 * 1024))


@pytest.mark.parametrize("data", [b"", b"just text, not an image", b"\x89PNG\r\n\x1a\nbroken"])
def test_unsupported_or_broken_file_is_rejected(env, monkeypatch, data):
    monkeypatch.setattr(dicom_io, "is_dicom", lambda d: False)
    with pytest.raises(ValidationError):
        save_case(_meta(), data)


def test_image_smaller_than_32px_is_rejected(env):
    with pytest.raises(ValidationError):
        save_case(_meta(), _png_bytes(np.zeros((20, 40), dtype=np.uint8)))


@pytest.mark.parametrize("bad", [{"case_label": ""}, {"case_label": "   "}, {"exam_type": "Ultrasound"}])
def test_invalid_metadata_is_rejected(env, samples, bad):
    with pytest.raises(ValidationError):
        save_case(_meta(**bad), _png_bytes(samples["normal"]))


def test_firestore_failure_removes_uploaded_files(env, samples):
    db, root = env
    db.fail_commit = True
    with pytest.raises(StorageError):
        save_case(_meta(), _png_bytes(samples["normal"]))
    assert not [p for p in root.rglob("*") if p.is_file()]  # 원본·표시용 모두 정리됨
    assert "cases" not in db.data


def test_cleanup_failure_is_recorded_as_orphan(env, samples, monkeypatch):
    db, root = env
    db.fail_commit = True

    def broken_delete(path):
        raise StorageError("삭제 실패 (테스트)")

    monkeypatch.setattr(storage, "delete_image", broken_delete)
    with pytest.raises(StorageError):
        save_case(_meta(), _png_bytes(samples["normal"]))
    log = (root / cases.ORPHAN_LOG_NAME).read_text(encoding="utf-8")
    assert "originals/case_" in log and "display/case_" in log


def test_load_case_and_image_not_found(env):
    with pytest.raises(NotFoundError):
        cases.load_case("case_does_not_exist", actor_uid="uid_admin")
    with pytest.raises(NotFoundError):
        cases.load_image("img_does_not_exist")


# --- load_case 조회 범위 (§6.1) ------------------------------------------------

def _saved_case(db, samples, assigned_reviewer=None):
    case_id, _ = save_case(_meta(), _png_bytes(samples["normal"]))  # REGISTRAR가 등록
    db.data["cases"][case_id]["assigned_reviewer_uid"] = assigned_reviewer
    return case_id


@pytest.mark.parametrize("actor_uid", [REGISTRAR, REVIEWER, "uid_admin"],
                         ids=["own_registrar", "assigned_reviewer", "admin"])
def test_load_case_allows_actor_in_scope(env, samples, actor_uid):
    db, _ = env
    case_id = _saved_case(db, samples, assigned_reviewer=REVIEWER)
    assert cases.load_case(case_id, actor_uid=actor_uid)["case_id"] == case_id


@pytest.mark.parametrize("actor_uid, assigned", [
    ("uid_other_registrar", REVIEWER),   # 다른 접수 담당자가 등록한 케이스
    ("uid_other_reviewer", REVIEWER),    # 다른 검토자에게 배정된 케이스
    (REVIEWER, None),                    # 아직 배정 전
], ids=["other_registrar", "other_reviewer", "reviewer_before_assign"])
def test_load_case_rejects_actor_out_of_scope(env, samples, actor_uid, assigned):
    db, _ = env
    case_id = _saved_case(db, samples, assigned_reviewer=assigned)
    with pytest.raises(PermissionDeniedError):
        cases.load_case(case_id, actor_uid=actor_uid)


@pytest.mark.parametrize("actor_uid", ["", None, "uid_unknown"], ids=["empty", "none", "unknown"])
def test_load_case_rejects_not_logged_in_or_unknown_user(env, samples, actor_uid):
    db, _ = env
    case_id = _saved_case(db, samples)
    with pytest.raises(PermissionDeniedError):
        cases.load_case(case_id, actor_uid=actor_uid)


def test_unknown_user_cannot_learn_whether_case_exists(env):
    # 권한 확인이 먼저라서, 없는 케이스여도 NotFoundError 대신 PermissionDeniedError가 난다.
    with pytest.raises(PermissionDeniedError):
        cases.load_case("case_does_not_exist", actor_uid="uid_unknown")


@pytest.mark.parametrize("actor_uid", ["", "uid_unknown"], ids=["empty", "unknown"])
def test_search_cases_rejects_not_logged_in_or_unknown_user(env, actor_uid):
    with pytest.raises(PermissionDeniedError):
        search_cases(actor_uid=actor_uid)


# --- search_cases 실제 조회 (§4·§6.1) ------------------------------------------

def _case_set(db, samples):
    """접수 담당자 2명이 등록한 케이스 3개. 하나만 REVIEWER에게 배정, 등록 시각은 서로 다르게."""
    from datetime import datetime, timedelta, timezone

    base = datetime(2026, 11, 28, tzinfo=timezone.utc)
    ids = {}
    for n, (name, (uid, label, desc, minutes)) in enumerate({
        "mine_old": (REGISTRAR, "LIDC-0001", "CHEST", 0),
        "mine_new": (REGISTRAR, "LIDC-0002", "흉부 측면", 10),
        "other": ("uid_other_registrar", "DEMO-9", "HAND", 5),
    }.items()):
        gray = samples["normal"].copy()
        gray[0, 0] = n  # 케이스마다 다른 파일 (같은 파일은 중복 등록으로 막힌다, v2.7)
        case_id, image_id = save_case(_meta(uid=uid, case_label=label, description=desc), _png_bytes(gray))
        db.data["cases"][case_id]["created_at"] = base + timedelta(minutes=minutes)
        ids[name] = (case_id, image_id)
    db.data["cases"][ids["other"][0]]["assigned_reviewer_uid"] = REVIEWER
    db.data["cases"][ids["other"][0]]["status"] = "assigned"
    return ids


@pytest.mark.parametrize("actor_uid, expected", [
    (REGISTRAR, ["mine_new", "mine_old"]),            # 본인 등록만, 최신순
    ("uid_other_registrar", ["other"]),
    (REVIEWER, ["other"]),                            # 본인 배정만
    ("uid_other_reviewer", []),
    ("uid_admin", ["mine_new", "other", "mine_old"]),  # 전체, 최신순
])
def test_search_cases_returns_only_cases_in_scope_newest_first(env, samples, actor_uid, expected):
    db, _ = env
    ids = _case_set(db, samples)
    found = search_cases(actor_uid=actor_uid)
    assert [c["case_id"] for c in found] == [ids[name][0] for name in expected]
    for case in found:  # 목록에서 바로 뷰어로 열 수 있게 원본 영상 id가 있다
        assert case["image_id"] == next(img for cid, img in ids.values() if cid == case["case_id"])


def test_search_cases_filters_by_query_and_status(env, samples):
    db, _ = env
    ids = _case_set(db, samples)
    by_label = search_cases("lidc-0002", actor_uid="uid_admin")      # 대소문자 무시, 표시명
    by_desc = search_cases("측면", actor_uid="uid_admin")             # 설명
    by_status = search_cases(status="assigned", actor_uid="uid_admin")
    assert [c["case_id"] for c in by_label] == [ids["mine_new"][0]]
    assert [c["case_id"] for c in by_desc] == [ids["mine_new"][0]]
    assert [c["case_id"] for c in by_status] == [ids["other"][0]]
    assert search_cases("없는검색어", actor_uid="uid_admin") == []


def test_search_cases_firestore_failure_raises_storage_error(env, monkeypatch):
    from src.errors import StorageError
    from src.services import firebase_client

    def broken():
        raise RuntimeError("network down")

    monkeypatch.setattr(firebase_client, "get_db", broken)
    with pytest.raises(StorageError):
        search_cases(actor_uid="uid_admin")


# =============================================================================
# save_quality_check (C의 check_quality 결과 저장, §4)
# =============================================================================

def _qc_result(**override):
    result = {
        "status": "needs_check",
        "metrics": {"brightness_mean": np.float64(42.8), "contrast_std": 29.4, "laplacian_variance": 50.2},
        "reasons": ["too_dark", "low_contrast", "possibly_blurry"],
        "thresholds": {"brightness_min": 50.0, "brightness_max": 205.0, "contrast_std_min": 35.0,
                       "laplacian_var_min": 80.0, "version": "demo-v1"},
        "checker_version": "1.0.0",
    }
    result.update(override)
    return result


PASS_RESULT = {"status": "pass", "reasons": []}


# --- 정상 ---------------------------------------------------------------------

def test_save_quality_check_stores_and_updates_case(env, samples):
    db, _ = env
    case_id, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    check_id = cases.save_quality_check(image_id, _qc_result())

    assert check_id.startswith("qc_")
    saved = db.data["quality_checks"][check_id]
    assert saved["case_id"] == case_id and saved["image_id"] == image_id
    assert saved["reasons"] == ["too_dark", "low_contrast", "possibly_blurry"]
    assert type(saved["metrics"]["brightness_mean"]) is float  # numpy 숫자 → float
    assert saved["actor_uid"] is None  # 등록 직후 자동 점검
    case = cases.load_case(case_id, actor_uid=REGISTRAR)
    assert case["latest_check_id"] == check_id and case["latest_quality_status"] == "needs_check"
    assert case["status"] == "registered"  # 업무 상태는 건드리지 않는다 (§5)


def test_latest_check_is_replaced_by_new_check(env, samples):
    db, _ = env
    case_id, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    db.data["cases"][case_id]["assigned_reviewer_uid"] = REVIEWER  # 배정된 검토자가 다시 점검해 저장
    cases.save_quality_check(image_id, _qc_result())
    second = cases.save_quality_check(image_id, _qc_result(**PASS_RESULT), actor_uid=REVIEWER)
    case = cases.load_case(case_id, actor_uid=REGISTRAR)
    assert case["latest_check_id"] == second and case["latest_quality_status"] == "pass"


def test_dev_mode_quality_check_shows_in_case_list(dev_env, monkeypatch):
    monkeypatch.setattr(cases, "_DEV_QUALITY", {})  # 다른 테스트와 메모리를 공유하지 않게
    image_id = search_cases(actor_uid=DEV_UID)[0]["image_id"]
    check_id = cases.save_quality_check(image_id, _qc_result(**PASS_RESULT))
    case = search_cases(actor_uid=DEV_UID)[0]
    assert case["latest_check_id"] == check_id and case["latest_quality_status"] == "pass"


# --- 오류 ---------------------------------------------------------------------

@pytest.mark.parametrize("override", [
    {"status": "ok"},                                             # 모르는 status
    {"status": "pass"},                                           # pass인데 사유 있음
    {"reasons": []},                                              # needs_check인데 사유 없음
    {"reasons": ["low_contrast", "too_dark"]},                    # 순서가 표준과 다름
    {"reasons": ["too_dark", "noisy"]},                           # 모르는 사유
    {"metrics": {"brightness_mean": 1.0, "contrast_std": 2.0}},   # 지표 누락
    {"metrics": {"brightness_mean": "밝음", "contrast_std": 2.0, "laplacian_variance": 3.0}},
    {"metrics": {"brightness_mean": float("nan"), "contrast_std": 2.0, "laplacian_variance": 3.0}},
    {"thresholds": {"brightness_min": 50.0}},                     # version 없음
    {"checker_version": ""},
])
def test_invalid_quality_result_is_rejected(env, samples, override):
    db, _ = env
    _, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    with pytest.raises(ValidationError):
        cases.save_quality_check(image_id, _qc_result(**override))
    assert "quality_checks" not in db.data


def test_quality_check_for_unknown_image_raises_not_found(env):
    with pytest.raises(NotFoundError):
        cases.save_quality_check("img_does_not_exist", _qc_result())


@pytest.mark.parametrize("actor_uid", [REGISTRAR, "uid_admin"], ids=["own_registrar", "admin"])
def test_person_in_scope_can_save_quality_check(env, samples, actor_uid):
    db, _ = env
    _, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    check_id = cases.save_quality_check(image_id, _qc_result(), actor_uid=actor_uid)
    assert db.data["quality_checks"][check_id]["actor_uid"] == actor_uid


@pytest.mark.parametrize("actor_uid", ["uid_other_registrar", "uid_other_reviewer", REVIEWER],
                         ids=["other_registrar", "other_reviewer", "reviewer_before_assign"])
def test_person_out_of_scope_cannot_save_quality_check(env, samples, actor_uid):
    # #44 체크리스트 11번: 사람이 저장할 때는 §6.1 조회 범위를 확인한다
    db, _ = env
    case_id, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    with pytest.raises(PermissionDeniedError):
        cases.save_quality_check(image_id, _qc_result(), actor_uid=actor_uid)
    assert "quality_checks" not in db.data
    assert db.data["cases"][case_id]["latest_check_id"] is None


@pytest.mark.parametrize("actor_uid", ["", "   ", "uid_unknown"], ids=["empty", "blank", "unknown"])
def test_not_logged_in_cannot_save_quality_check(env, samples, actor_uid):
    # None(시스템 자동 점검)과 달리 빈 uid·미등록 계정은 거절한다
    _, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    with pytest.raises(PermissionDeniedError):
        cases.save_quality_check(image_id, _qc_result(), actor_uid=actor_uid)


def test_unknown_user_cannot_learn_whether_image_exists(env):
    with pytest.raises(PermissionDeniedError):
        cases.save_quality_check("img_does_not_exist", _qc_result(), actor_uid="uid_unknown")


def test_quality_save_failure_keeps_registered_case(env, samples):
    db, root = env
    case_id, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    db.fail_commit = True
    with pytest.raises(StorageError):
        cases.save_quality_check(image_id, _qc_result())
    db.fail_commit = False
    assert cases.load_case(case_id, actor_uid=REGISTRAR)["latest_check_id"] is None  # 케이스는 그대로
    assert (root / f"originals/{case_id}/{image_id}.png").is_file()  # 원본도 그대로


# =============================================================================
# save_processing_run (뷰어 "처리 결과 저장", §4·§5 processing_runs)
# =============================================================================

def _processed(gray):
    return (255 - gray).astype(np.uint8)  # 원본과 같은 크기의 "처리 결과"


def test_save_processing_run_stores_file_and_documents(env, samples):
    db, root = env
    case_id, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    result = _processed(samples["normal"])
    roi = {"x": 1, "y": 2, "width": 10, "height": 8}
    run_id = cases.save_processing_run(image_id, "clahe", {"clip_limit": np.float64(2.0), "tile_grid_size": (8, 8)},
                                       result, REGISTRAR, roi=roi)

    run = db.data["processing_runs"][run_id]
    assert run_id.startswith("run_") and run["case_id"] == case_id and run["source_image_id"] == image_id
    assert run["algorithm"] == "clahe" and run["algorithm_version"] == "1.0.0"
    assert run["params"] == {"clip_limit": 2.0, "tile_grid_size": [8, 8]}  # numpy·튜플 → Firestore 저장 형식
    assert type(run["params"]["clip_limit"]) is float
    assert run["roi"] == roi and run["actor_uid"] == REGISTRAR
    result_doc = db.data["images"][run["result_image_id"]]
    assert result_doc["kind"] == "processed" and result_doc["parent_image_id"] == image_id
    assert (root / f"processed/{case_id}/{run_id}.png").is_file()
    assert (root / f"originals/{case_id}/{image_id}.png").is_file()  # 원본은 그대로
    # 결과 영상을 다시 열면 저장한 영상과 같다 (이력 탭의 "결과 재열기")
    assert np.array_equal(load_image(run["result_image_id"]), result)


def test_assigned_reviewer_and_admin_can_save_run(env, samples):
    db, _ = env
    case_id, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    db.data["cases"][case_id]["assigned_reviewer_uid"] = REVIEWER
    for uid in (REVIEWER, "uid_admin"):
        assert cases.save_processing_run(image_id, "median", {"kernel_size": 3},
                                         _processed(samples["normal"]), uid).startswith("run_")


def test_dev_mode_save_processing_run_keeps_result(dev_env, monkeypatch, samples):
    monkeypatch.setattr(cases, "_DEV_RUNS", [])
    monkeypatch.setattr(cases, "_DEV_REGISTERED_IMAGES", {})
    image_id = search_cases(actor_uid=DEV_UID)[0]["image_id"]
    gray = load_image(image_id)
    run_id = cases.save_processing_run(image_id, "gaussian", {"kernel_size": 5, "sigma": 0.0},
                                       _processed(gray), DEV_UID)
    run = cases._DEV_RUNS[0]
    assert run["run_id"] == run_id and run["algorithm_version"] == "1.0.0"
    assert np.array_equal(load_image(run["result_image_id"]), _processed(gray))


@pytest.mark.parametrize("actor_uid", ["uid_other_registrar", "uid_other_reviewer", REVIEWER],
                         ids=["other_registrar", "other_reviewer", "reviewer_before_assign"])
def test_save_processing_run_rejects_actor_out_of_scope(env, samples, actor_uid):
    db, root = env
    case_id, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    with pytest.raises(PermissionDeniedError):
        cases.save_processing_run(image_id, "clahe", {}, _processed(samples["normal"]), actor_uid)
    assert "processing_runs" not in db.data and not (root / "processed").exists()


@pytest.mark.parametrize("actor_uid", ["", None, "uid_unknown"], ids=["empty", "none", "unknown"])
def test_save_processing_run_rejects_not_logged_in(env, samples, actor_uid):
    _, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    with pytest.raises(PermissionDeniedError):
        cases.save_processing_run(image_id, "clahe", {}, _processed(samples["normal"]), actor_uid)


@pytest.mark.parametrize("algorithm, params, gray, roi", [
    ("sharpen", {}, None, None),                                          # 모르는 알고리즘
    ("clahe", "clip=2", None, None),                                      # params가 dict 아님
    ("clahe", {"clip_limit": float("nan")}, None, None),                  # 저장할 수 없는 값
    ("clahe", {"f": object()}, None, None),
    ("clahe", {}, np.zeros((4, 4, 3), np.uint8), None),                   # 컬러
    ("clahe", {}, np.zeros((64, 64), np.float32), None),                  # dtype
    ("clahe", {}, None, {"x": 0, "y": 0, "width": 0, "height": 5}),       # 빈 ROI
    ("clahe", {}, None, {"x": 250, "y": 0, "width": 10, "height": 5}),    # 영상 밖
    ("clahe", {}, None, {"x": 0, "y": 0, "width": 5}),                    # 키 누락
], ids=["algorithm", "params_type", "nan", "object", "color", "dtype", "empty_roi", "roi_outside", "roi_keys"])
def test_save_processing_run_rejects_bad_input(env, samples, algorithm, params, gray, roi):
    db, _ = env
    _, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    gray = _processed(samples["normal"]) if gray is None else gray
    with pytest.raises(ValidationError):
        cases.save_processing_run(image_id, algorithm, params, gray, REGISTRAR, roi=roi)
    assert "processing_runs" not in db.data


def test_save_processing_run_rejects_size_mismatch_and_unknown_image(env, samples):
    _, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    with pytest.raises(ValidationError):  # 처리 결과는 원본과 같은 크기여야 한다 (§3.1)
        cases.save_processing_run(image_id, "clahe", {}, np.zeros((40, 40), np.uint8), REGISTRAR)
    with pytest.raises(NotFoundError):
        cases.save_processing_run("img_missing", "clahe", {}, _processed(samples["normal"]), REGISTRAR)


def test_save_processing_run_firestore_failure_removes_file(env, samples):
    db, root = env
    case_id, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    db.fail_commit = True
    with pytest.raises(StorageError):
        cases.save_processing_run(image_id, "clahe", {}, _processed(samples["normal"]), REGISTRAR)
    assert list((root / f"processed/{case_id}").glob("*.png")) == []  # 올린 결과 파일은 정리됨


# =============================================================================
# get_processing_runs (이력 탭, §4·§7)
# =============================================================================

def test_get_processing_runs_returns_newest_first(env, samples):
    from datetime import datetime, timedelta, timezone

    db, _ = env
    _, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    first = cases.save_processing_run(image_id, "clahe", {"clip_limit": 2.0}, _processed(samples["normal"]), REGISTRAR)
    second = cases.save_processing_run(image_id, "median", {"kernel_size": 3}, samples["normal"], REGISTRAR)
    base = datetime(2026, 11, 29, tzinfo=timezone.utc)
    db.data["processing_runs"][first]["created_at"] = base
    db.data["processing_runs"][second]["created_at"] = base + timedelta(minutes=1)

    runs = cases.get_processing_runs(image_id)
    assert [r["run_id"] for r in runs] == [second, first]
    assert runs[1]["algorithm"] == "clahe" and runs[1]["params"] == {"clip_limit": 2.0}
    # 이력에서 결과를 다시 열 수 있다
    assert np.array_equal(load_image(runs[1]["result_image_id"]), _processed(samples["normal"]))


def test_get_processing_runs_only_for_that_image(env, samples):
    _, image_a = save_case(_meta(), _png_bytes(samples["normal"]))
    _, image_b = save_case(_meta(), _png_bytes(samples["dark"]))
    cases.save_processing_run(image_a, "clahe", {}, _processed(samples["normal"]), REGISTRAR)
    assert cases.get_processing_runs(image_b) == []


def test_dev_mode_get_processing_runs(dev_env, monkeypatch):
    monkeypatch.setattr(cases, "_DEV_RUNS", [])
    monkeypatch.setattr(cases, "_DEV_REGISTERED_IMAGES", {})
    image_id = search_cases(actor_uid=DEV_UID)[0]["image_id"]
    run_id = cases.save_processing_run(image_id, "clahe", {}, load_image(image_id), DEV_UID)
    assert [r["run_id"] for r in cases.get_processing_runs(image_id)] == [run_id]


@pytest.mark.parametrize("image_id", ["img_missing", "", None], ids=["missing", "empty", "none"])
def test_get_processing_runs_unknown_image_raises_not_found(env, image_id):
    with pytest.raises(NotFoundError):
        cases.get_processing_runs(image_id)


def test_get_processing_runs_firestore_failure_raises_storage_error(env, monkeypatch):
    from src.services import firebase_client

    def broken():
        raise RuntimeError("network down")

    monkeypatch.setattr(firebase_client, "get_db", broken)
    with pytest.raises(StorageError):
        cases.get_processing_runs("img_any")


# --- 케이스 삭제 (계약 v2.7 §4·§5·§6.1, #83) --------------------------------------

from src.errors import StateConflictError  # noqa: E402


def _registered_case_with_records(samples):
    """접수 상태 케이스 + 자동 점검 기록 + 처리 기록(결과 파일)."""
    case_id, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    cases.save_quality_check(image_id, _qc_result())
    cases.save_processing_run(image_id, "median", {"kernel_size": 3}, _processed(samples["normal"]), REGISTRAR)
    return case_id, image_id


def _files(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and p.suffix != ".log")


@pytest.mark.parametrize("actor", [REGISTRAR, "uid_admin"])
def test_delete_case_removes_documents_and_files(env, samples, actor):
    db, root = env
    case_id, image_id = _registered_case_with_records(samples)
    other_id, other_image = save_case(_meta(uid="uid_other_registrar"), _png_bytes(samples["dark"]))
    assert any(case_id in f for f in _files(root))

    cases.delete_case(case_id, actor_uid=actor)
    assert case_id not in db.data["cases"]
    for name in ("images", "quality_checks", "processing_runs"):
        assert not any(d.get("case_id") == case_id for d in db.data.get(name, {}).values())
    assert not any(case_id in f for f in _files(root))  # 원본·표시용·처리 결과 파일까지
    assert other_id in db.data["cases"] and any(other_id in f for f in _files(root))  # 다른 케이스는 그대로
    with pytest.raises(NotFoundError):
        load_case(case_id, actor_uid="uid_admin")


def test_deleted_file_can_be_registered_again(env, samples):
    data = _png_bytes(samples["normal"])
    case_id, _ = save_case(_meta(), data)
    cases.delete_case(case_id, actor_uid=REGISTRAR)
    save_case(_meta(), data)  # 지운 케이스의 영상은 다시 등록할 수 있다 (중복 방지와 함께, v2.7)


@pytest.mark.parametrize("actor", [REVIEWER, "uid_other_registrar", "uid_unknown", ""])
def test_delete_case_rejects_actor_without_permission(env, samples, actor):
    db, root = env
    case_id, _ = save_case(_meta(), _png_bytes(samples["normal"]))
    with pytest.raises(PermissionDeniedError):
        cases.delete_case(case_id, actor_uid=actor)
    assert case_id in db.data["cases"] and any(case_id in f for f in _files(root))


@pytest.mark.parametrize("status", ["assigned", "reviewing", "needs_review", "completed"])
def test_delete_case_only_when_registered(env, samples, status):
    db, root = env
    case_id, _ = save_case(_meta(), _png_bytes(samples["normal"]))
    db.data["cases"][case_id]["status"] = status
    with pytest.raises(StateConflictError):
        cases.delete_case(case_id, actor_uid="uid_admin")
    assert case_id in db.data["cases"] and any(case_id in f for f in _files(root))


def test_delete_case_unknown_and_storage_error(env, samples, monkeypatch):
    db, root = env
    with pytest.raises(NotFoundError):
        cases.delete_case("case_nope", actor_uid="uid_admin")
    case_id, _ = save_case(_meta(), _png_bytes(samples["normal"]))
    db.fail_commit = True
    with pytest.raises(StorageError):
        cases.delete_case(case_id, actor_uid="uid_admin")
    assert case_id in db.data["cases"] and any(case_id in f for f in _files(root))  # 문서가 안 지워지면 파일도 남긴다


def test_delete_case_records_orphan_when_file_delete_fails(env, samples, monkeypatch):
    db, root = env
    case_id, _ = save_case(_meta(), _png_bytes(samples["normal"]))

    def broken(path):
        raise StorageError("disk busy")

    monkeypatch.setattr(cases.storage, "delete_image", broken)
    cases.delete_case(case_id, actor_uid=REGISTRAR)  # 문서는 지워졌으므로 성공으로 본다
    assert case_id not in db.data["cases"]
    log = (root / cases.ORPHAN_LOG_NAME).read_text(encoding="utf-8")
    assert case_id in log  # 지우지 못한 파일 경로가 고아 로그에 남는다


def test_dev_mode_delete_registered_case_only(dev_env, samples, monkeypatch):
    monkeypatch.setattr(cases, "_DEV_REGISTERED_CASES", [])
    monkeypatch.setattr(cases, "_DEV_REGISTERED_IMAGES", {})
    case_id, image_id = save_case(_meta(uid=DEV_UID), _png_bytes(samples["normal"]))
    cases.delete_case(case_id, actor_uid=DEV_UID)
    assert cases._DEV_REGISTERED_CASES == [] and image_id not in cases._DEV_REGISTERED_IMAGES
    with pytest.raises(ValidationError, match="샘플"):
        cases.delete_case("case_dev_normal", actor_uid=DEV_UID)  # 코드로 만든 샘플은 지울 수 없다
    with pytest.raises(NotFoundError):
        cases.delete_case("case_nope", actor_uid=DEV_UID)


# --- 중복 등록 방지 (계약 v2.7 §4·§5, #82) -------------------------------------------

def test_save_case_records_file_hash(env, samples):
    import hashlib

    db, _ = env
    data = _png_bytes(samples["normal"])
    _, image_id = save_case(_meta(), data)
    assert db.data["images"][image_id]["file_hash"] == hashlib.sha256(data).hexdigest()


def test_same_file_cannot_be_registered_twice_by_anyone(env, samples):
    db, storage_dir = env
    data = _png_bytes(samples["normal"])
    save_case(_meta(), data)
    files_before = sorted(str(p) for p in storage_dir.rglob("*") if p.is_file())
    with pytest.raises(ValidationError, match="이미 등록된 영상") as err:
        save_case(_meta(uid="uid_other_registrar", case_label="SECRET-LABEL"), data)  # 다른 등록자도 막힌다
    assert "LIDC" not in str(err.value) and "case_" not in str(err.value)  # 다른 케이스 정보는 알려 주지 않는다
    assert len(db.data["cases"]) == 1
    assert sorted(str(p) for p in storage_dir.rglob("*") if p.is_file()) == files_before  # 업로드 전에 막는다


def test_different_file_and_processed_result_are_not_duplicates(env, samples):
    import hashlib

    db, _ = env
    data = _png_bytes(samples["normal"])
    db.data.setdefault("images", {})["img_processed"] = {"kind": "processed",
                                                         "file_hash": hashlib.sha256(data).hexdigest()}
    save_case(_meta(), data)  # 처리 결과와 같은 해시는 중복이 아니다 (원본끼리만 비교)
    save_case(_meta(), _png_bytes(samples["dark"]))  # 다른 영상은 그대로 등록
    assert len(db.data["cases"]) == 2


def test_duplicate_check_storage_error(env, samples, monkeypatch):
    from conftest import FakeQuery

    def broken(self):
        raise RuntimeError("firestore down")

    monkeypatch.setattr(FakeQuery, "stream", broken)
    with pytest.raises(StorageError):
        save_case(_meta(), _png_bytes(samples["normal"]))


def test_dev_mode_blocks_same_file(dev_env, samples):
    data = _png_bytes(samples["blur"])
    save_case(_meta(uid=DEV_USER["uid"]), data)
    with pytest.raises(ValidationError, match="이미 등록된 영상"):
        save_case(_meta(uid=DEV_USER["uid"]), data)


# --- AI 촬영 점검 결과 저장 (계약 v2.10 §4·§5, #103) ---------------------------------

AI_MODEL = {"model_name": "chestx-det-pspnet", "segment_version": "1.0.0", "threshold": np.float64(0.5)}


def _capture(**override):
    capture = {"status": "review", "reasons": ["폐가 영상 아래쪽에서 잘렸을 수 있습니다."],
               "clipped_sides": ["bottom"], "border_touch": {"top": 0.0, "bottom": np.float64(0.41)}}
    capture.update(override)
    return capture


def test_save_ai_check_stores_result_and_updates_case(env, samples):
    db, _ = env
    case_id, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    assert db.data["cases"][case_id]["latest_ai_status"] is None  # 등록 직후는 점검 전

    ai_id = cases.save_ai_check(image_id, _capture(), AI_MODEL)
    doc = db.data["ai_checks"][ai_id]
    assert ai_id.startswith("ai_") and doc["case_id"] == case_id and doc["image_id"] == image_id
    assert doc["status"] == "review" and doc["clipped_sides"] == ["bottom"] and doc["actor_uid"] is None
    assert doc["border_touch"]["bottom"] == 0.41 and type(doc["model"]["threshold"]) is float  # numpy → float
    assert "masks" not in doc
    case = db.data["cases"][case_id]
    assert case["latest_ai_check_id"] == ai_id and case["latest_ai_status"] == "review"

    second = cases.save_ai_check(image_id, _capture(status="pass", reasons=[], clipped_sides=[]), AI_MODEL,
                                 actor_uid=REGISTRAR)  # 사람이 다시 실행해 저장
    assert db.data["cases"][case_id]["latest_ai_status"] == "pass" and len(db.data["ai_checks"]) == 2
    assert load_case(case_id, actor_uid=REGISTRAR)["latest_ai_status"] == "pass"
    assert second != ai_id


@pytest.mark.parametrize("capture, model", [
    (_capture(status="needs_check"), AI_MODEL),           # 화질 점검 값과 섞지 않는다
    (_capture(clipped_sides=["middle"]), AI_MODEL),
    (_capture(clipped_sides=[]), AI_MODEL),               # review인데 잘린 방향 없음
    (_capture(reasons="잘림"), AI_MODEL),
    (_capture(border_touch={"bottom": "많이"}), AI_MODEL),
    (_capture(), {}),                                     # 모델 정보 없음
    ("review", AI_MODEL),
], ids=["status", "side", "review_without_side", "reasons", "touch", "no_model", "not_dict"])
def test_save_ai_check_rejects_bad_result(env, samples, capture, model):
    db, _ = env
    case_id, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    with pytest.raises(ValidationError):
        cases.save_ai_check(image_id, capture, model)
    assert not db.data.get("ai_checks") and db.data["cases"][case_id]["latest_ai_status"] is None


def test_save_ai_check_scope_and_errors(env, samples):
    db, _ = env
    _, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    with pytest.raises(PermissionDeniedError):
        cases.save_ai_check(image_id, _capture(), AI_MODEL, actor_uid="uid_other_registrar")  # 남의 케이스
    with pytest.raises(PermissionDeniedError):
        cases.save_ai_check(image_id, _capture(), AI_MODEL, actor_uid="")
    with pytest.raises(NotFoundError):
        cases.save_ai_check("img_nope", _capture(), AI_MODEL)
    db.fail_commit = True
    with pytest.raises(StorageError):
        cases.save_ai_check(image_id, _capture(), AI_MODEL)


def test_delete_case_also_removes_ai_checks(env, samples):
    db, _ = env
    case_id, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    cases.save_ai_check(image_id, _capture(), AI_MODEL)
    cases.delete_case(case_id, actor_uid=REGISTRAR)
    assert not any(d["case_id"] == case_id for d in db.data["ai_checks"].values())


def test_dev_mode_ai_check_shows_in_list(dev_env, samples, monkeypatch):
    monkeypatch.setattr(cases, "_DEV_AI", {})
    cases.save_ai_check("img_dev_normal", _capture(status="pass", reasons=[], clipped_sides=[]), AI_MODEL)
    case = next(c for c in search_cases(actor_uid=DEV_UID) if c["image_id"] == "img_dev_normal")
    assert case["latest_ai_status"] == "pass"
    other = next(c for c in search_cases(actor_uid=DEV_UID) if c["image_id"] == "img_dev_dark")
    assert other["latest_ai_status"] is None


def test_save_ai_check_keeps_integers_and_drops_nan_in_model(env, samples):
    db, _ = env
    _, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    model = {"input_size": np.int64(512), "threshold": np.float32(0.5), "score": float("nan"), "ok": np.bool_(True)}
    ai_id = cases.save_ai_check(image_id, _capture(), model)
    saved = db.data["ai_checks"][ai_id]["model"]
    assert saved["input_size"] == 512 and type(saved["input_size"]) is int  # 3.0이 아닌 3 (PR #105 리뷰)
    assert saved["threshold"] == 0.5 and saved["score"] is None and saved["ok"] is True


@pytest.mark.parametrize("touch", [{"bottom": float("nan")}, {"bottom": 1.5}, {"top": -0.1}],
                         ids=["nan", "over_one", "negative"])
def test_save_ai_check_rejects_bad_border_touch(env, samples, touch):
    db, _ = env
    _, image_id = save_case(_meta(), _png_bytes(samples["normal"]))
    with pytest.raises(ValidationError, match="0~1"):
        cases.save_ai_check(image_id, _capture(border_touch=touch), AI_MODEL)
    assert not db.data.get("ai_checks")
