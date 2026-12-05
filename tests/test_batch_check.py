"""영상 일괄 자동 점검 화면 테스트 (C 소유, src/ui/batch_check.py).

- 판정 함수(decode_gray·overall_status·check_one·표 만들기)는 Streamlit 없이 부른다.
- 화면은 streamlit AppTest로 그린다. AppTest(1.32)는 파일 올리기를 흉내 내지 못하므로
  `st.file_uploader`를 가짜 파일 목록을 돌려주는 함수로 바꿔 끼운다.
- AI 모델 추론(`segment._predict`)은 가짜 확률로 바꿔 끼운다. 실제 모델 테스트는 맨 아래 (설치·LIDC가 있을 때만).
"""

import hashlib
import io
from pathlib import Path

import cv2
import numpy as np
import pytest
import streamlit as st
from PIL import Image
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, SecondaryCaptureImageStorage, generate_uid
from streamlit.testing.v1 import AppTest

from sample_data.generate_samples import make_samples
from src.ai import segment
from src.errors import NotFoundError, ValidationError
from src.ui import batch_check as bc

NAMES = list(segment.STRUCTURE_LABELS)
LIDC_DCM = sorted(Path(__file__).resolve().parents[1].glob("dicom_data/**/*.dcm"))
needs_model = pytest.mark.skipif(
    not segment.is_available() or len(LIDC_DCM) < 23,
    reason="torch·torchxrayvision 설치와 dicom_data/의 LIDC-IDRI 23장이 필요함",
)


def fake_probs(lung_bottom: int = 400, heart: bool = True) -> np.ndarray:
    probs = np.zeros((len(NAMES), 512, 512), np.float32)
    probs[NAMES.index("Right Lung"), 120:lung_bottom, 80:230] = 0.9
    probs[NAMES.index("Left Lung"), 120:lung_bottom, 290:440] = 0.9
    if heart:
        probs[NAMES.index("Heart"), 280:400, 200:340] = 0.9
    return probs


@pytest.fixture
def fake_model(monkeypatch):
    """가짜 AI 모델. state["probs"]를 바꾸면 다음 추론 결과가 바뀌고, state["calls"]로 실행 횟수를 센다."""
    state = {"probs": fake_probs(), "calls": 0}

    def predict(gray):
        state["calls"] += 1
        return NAMES, state["probs"]

    monkeypatch.setattr(segment, "is_available", lambda: True)
    monkeypatch.setattr(segment, "_predict", predict)
    return state


def png(gray: np.ndarray) -> bytes:
    buffer = io.BytesIO()
    Image.fromarray(gray).save(buffer, format="PNG")
    return buffer.getvalue()


def dicom(pixels: np.ndarray) -> bytes:
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = SecondaryCaptureImageStorage
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = Dataset()
    ds.file_meta = meta
    ds.SOPClassUID, ds.SOPInstanceUID = meta.MediaStorageSOPClassUID, meta.MediaStorageSOPInstanceUID
    ds.Modality = "DX"
    ds.Rows, ds.Columns = pixels.shape
    ds.SamplesPerPixel, ds.PhotometricInterpretation = 1, "MONOCHROME2"
    ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 16, 14, 13, 0
    ds.PixelData = pixels.astype(np.uint16).tobytes()
    buffer = io.BytesIO()
    ds.save_as(buffer, enforce_file_format=True)
    return buffer.getvalue()


@pytest.fixture(scope="module")
def sample_png() -> dict:
    """합성 샘플(256×256)을 PNG bytes로. 예: sample_png["normal"]."""
    return {name: png(gray) for name, gray in make_samples(seed=0).items()}


# ---------------------------------------------------------------------------
# decode_gray
# ---------------------------------------------------------------------------
def test_decode_gray_reads_png_jpeg_and_dicom_as_uint8_gray():
    gray = np.tile(np.arange(64, dtype=np.uint8) * 4, (48, 1))
    assert np.array_equal(bc.decode_gray(png(gray)), gray)

    rgb = io.BytesIO()
    Image.fromarray(np.dstack([gray, gray, gray])).save(rgb, format="PNG")
    assert bc.decode_gray(rgb.getvalue()).shape == (48, 64)

    jpeg = cv2.imencode(".jpg", gray)[1].tobytes()
    decoded = bc.decode_gray(jpeg)
    assert decoded.shape == (48, 64) and decoded.dtype == np.uint8

    from_dicom = bc.decode_gray(dicom(np.tile(np.linspace(0, 16383, 64), (48, 1))))
    assert from_dicom.shape == (48, 64) and from_dicom.dtype == np.uint8
    assert from_dicom[0, 0] < 10 and from_dicom[0, -1] > 245


def test_decode_gray_scales_16bit_png_by_its_peak():
    deep = np.tile(np.linspace(0, 4000, 64), (48, 1)).astype(np.uint16)
    buffer = io.BytesIO()
    Image.fromarray(deep).save(buffer, format="PNG")
    decoded = bc.decode_gray(buffer.getvalue())
    assert decoded.dtype == np.uint8 and decoded.max() == 255 and decoded.min() == 0


@pytest.mark.parametrize("data, message", [
    (b"", "빈 파일"),
    (None, "빈 파일"),
    (b"not an image", "DICOM(.dcm)·PNG·JPEG"),
    (b"\x89PNG\r\n\x1a\n" + b"broken", "읽을 수 없습니다"),
    (png(np.zeros((8, 8), np.uint8)), "너무 작습니다"),
])
def test_decode_gray_rejects_unreadable_files(data, message):
    with pytest.raises(ValidationError, match=message.replace("(", r"\(").replace(")", r"\)")):
        bc.decode_gray(data)


def test_decode_gray_rejects_file_over_size_limit(monkeypatch):
    monkeypatch.setattr(bc, "MAX_UPLOAD_BYTES", 1024 * 1024)
    with pytest.raises(ValidationError, match="1MB를 넘습니다"):
        bc.decode_gray(b"\x00" * (1024 * 1024 + 1))


# ---------------------------------------------------------------------------
# overall_status
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("reasons, capture, expected", [
    ([], "pass", bc.PASS),
    ([], None, bc.PASS),                              # AI를 실행하지 않음: 화질 점검만으로 정한다
    (["possibly_blurry"], "pass", bc.REVIEW),
    ([], "review", bc.REVIEW),
    ([], "unavailable", bc.UNAVAILABLE),
    (["too_dark"], "unavailable", bc.REVIEW),         # 화질 경고가 있으면 AI가 못 찾았어도 사람이 본다
    (["too_dark"], None, bc.REVIEW),
])
def test_overall_status(reasons, capture, expected):
    assert bc.overall_status(reasons, capture) == expected


# ---------------------------------------------------------------------------
# check_one
# ---------------------------------------------------------------------------
def test_check_one_passes_normal_image(fake_model, sample_png):
    row = bc.check_one(sample_png["normal"])
    assert row["status"] == bc.PASS and row["quality_reasons"] == [] and row["error"] == ""
    assert row["capture"]["status"] == "pass" and row["size"] == "256×256"
    for key in ("preview", "overlay"):                  # 화면에 보여 줄 JPEG
        assert row[key].startswith(b"\xff\xd8\xff")
    overlay = cv2.imdecode(np.frombuffer(row["overlay"], np.uint8), cv2.IMREAD_COLOR)
    assert overlay.shape == (256, 256, 3)
    assert bc.quality_text(row) == bc.QUALITY_OK_TEXT and bc.capture_text(row) == bc.CAPTURE_OK_TEXT


def test_check_one_needs_review_when_quality_check_warns(fake_model, sample_png):
    row = bc.check_one(sample_png["blur"])
    assert row["status"] == bc.REVIEW and row["quality_reasons"] == ["possibly_blurry"]
    assert bc.quality_text(row) == "흐림 의심"


def test_check_one_needs_review_when_lung_is_clipped(fake_model, sample_png):
    fake_model["probs"] = fake_probs(lung_bottom=512)
    row = bc.check_one(sample_png["normal"])
    assert row["status"] == bc.REVIEW and row["quality_reasons"] == []
    assert row["capture"]["clipped_sides"] == ["bottom"]
    assert bc.capture_text(row) == "폐가 영상 아래쪽에서 잘렸을 수 있습니다."


def test_check_one_is_unavailable_when_ai_cannot_find_heart(fake_model, sample_png):
    fake_model["probs"] = fake_probs(heart=False)
    row = bc.check_one(sample_png["normal"])
    assert row["status"] == bc.UNAVAILABLE and "찾지 못했습니다" in bc.capture_text(row)


def test_check_one_returns_error_row_for_unreadable_file(fake_model):
    row = bc.check_one(b"not an image")
    assert row["status"] == bc.ERROR and "PNG" in row["error"] and row["preview"] is None
    assert fake_model["calls"] == 0
    assert bc.quality_text(row) == row["error"] and bc.capture_text(row) == "-"


def test_check_one_without_ai_runs_quality_check_only(fake_model, sample_png):
    row = bc.check_one(sample_png["dark"], use_ai=False)
    assert fake_model["calls"] == 0
    assert row["status"] == bc.REVIEW and "too_dark" in row["quality_reasons"]
    assert row["capture"] is None and row["overlay"] is None and bc.capture_text(row) == bc.AI_OFF_TEXT


def test_check_one_keeps_quality_result_when_model_cannot_be_loaded(monkeypatch, sample_png):
    def broken(gray):
        raise NotFoundError("AI 모델 파일을 불러오지 못했습니다.")

    monkeypatch.setattr(segment, "_predict", broken)
    row = bc.check_one(sample_png["blur"])
    assert row["status"] == bc.REVIEW and row["quality_reasons"] == ["possibly_blurry"]
    assert row["capture"] is None and bc.capture_text(row) == "AI 모델 파일을 불러오지 못했습니다."


def test_check_one_returns_error_row_on_unexpected_failure(monkeypatch, sample_png):
    def boom(gray):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(segment, "_predict", boom)
    row = bc.check_one(sample_png["normal"])
    assert row["status"] == bc.ERROR and row["error"] == "예상하지 못한 오류로 점검하지 못했습니다."


# ---------------------------------------------------------------------------
# 요약·표
# ---------------------------------------------------------------------------
def test_count_by_status_and_table(fake_model, sample_png):
    rows = [{"number": 1, "name": "a.png", **bc.check_one(sample_png["normal"])},
            {"number": 2, "name": "b|<i>.png", **bc.check_one(sample_png["blur"])},
            {"number": 3, "name": "c.txt", **bc.check_one(b"text")}]
    assert bc.count_by_status(rows) == {bc.PASS: 1, bc.REVIEW: 1, bc.UNAVAILABLE: 0, bc.ERROR: 1}
    lines = bc.results_table_markdown(rows).split("\n")
    assert lines[0] == "| 번호 | 파일 | 결과 | 화질 점검 | AI 촬영 점검 |"
    assert lines[2] == "| 1 | a.png | 통과 | 경고 없음 | 폐 잘림 없음 |"
    assert "b\\|&lt;i&gt;.png" in lines[3] and "| 확인 필요 | 흐림 의심 |" in lines[3]
    assert "| 읽기 실패 |" in lines[4]


def test_status_badge_escapes_unknown_value():
    assert "통과" in bc.status_badge(bc.PASS) and "green" in bc.status_badge(bc.PASS)
    assert "<b>" not in bc.status_badge("<b>x</b>")


# ---------------------------------------------------------------------------
# 화면 (AppTest)
# ---------------------------------------------------------------------------
class FakeUpload:
    def __init__(self, name: str, data: bytes):
        self.name, self._data = name, data

    def getvalue(self) -> bytes:
        return self._data


SCREEN_SCRIPT = """
import streamlit as st
from src.ui import batch_check
st.session_state.setdefault("auth_user", {"uid": "u1", "role": "{role}"})
batch_check.render()
"""


def run_screen(role: str = "registrar") -> AppTest:
    return AppTest.from_string(SCREEN_SCRIPT.replace("{role}", role), default_timeout=30).run()


def texts(elements) -> list[str]:
    return [element.value for element in elements]


@pytest.fixture
def uploads(monkeypatch, fake_model, sample_png):
    """화면에 올린 것으로 칠 파일 목록 (리스트를 바꾸면 다음 실행에 반영된다)."""
    files = [FakeUpload("normal.png", sample_png["normal"]), FakeUpload("blur.png", sample_png["blur"]),
             FakeUpload("memo.png", b"not an image")]
    monkeypatch.setattr(st, "file_uploader", lambda *args, **kwargs: files)
    return files


def test_screen_is_only_for_registrar_and_admin(monkeypatch):
    monkeypatch.setattr(st, "file_uploader", lambda *args, **kwargs: [])
    at = run_screen("reviewer")
    assert not at.exception
    assert "접수 담당자 또는 관리자만 영상 일괄 점검을 쓸 수 있습니다." in texts(at.info)
    assert "batch_run" not in {b.key for b in at.button}
    assert "batch_run" in {b.key for b in run_screen("admin").button}


def test_screen_start_button_is_disabled_without_files(monkeypatch, fake_model):
    monkeypatch.setattr(st, "file_uploader", lambda *args, **kwargs: [])
    at = run_screen()
    assert not at.exception and at.button(key="batch_run").disabled
    assert bc.NOT_SAVED_NOTE in texts(at.caption)


def test_screen_checks_each_file_and_shows_table(uploads, fake_model):
    at = run_screen()
    assert not at.button(key="batch_run").disabled and "batch_results" not in at.session_state
    at = at.button(key="batch_run").click().run()
    assert not at.exception and fake_model["calls"] == 2            # 읽지 못한 파일에는 모델을 실행하지 않는다
    assert {m.label: m.value for m in at.metric} == {"통과": "1장", "확인 필요": "1장",
                                                      "AI 점검 불가": "0장", "읽기 실패": "1장"}
    table = next(m for m in texts(at.markdown) if m.startswith("| 번호 |"))
    assert "| 1 | normal.png | 통과 |" in table and "| 2 | blur.png | 확인 필요 | 흐림 의심 |" in table
    assert "| 3 | memo.png | 읽기 실패 |" in table
    assert [o for o in at.selectbox(key="batch_pick").options] == ["1. normal.png (통과)", "2. blur.png (확인 필요)"]
    at = at.run()                                                   # 다시 그려도 다시 점검하지 않는다
    assert fake_model["calls"] == 2


def test_screen_filters_to_images_that_need_review(uploads):
    at = run_screen().button(key="batch_run").click().run()
    at = at.checkbox(key="batch_only_review").check().run()
    table = next(m for m in texts(at.markdown) if m.startswith("| 번호 |"))
    assert "blur.png" in table and "normal.png" not in table and "memo.png" not in table
    assert at.selectbox(key="batch_pick").options == ["2. blur.png (확인 필요)"]


def test_screen_says_so_when_nothing_needs_review(uploads):
    del uploads[1:]                                                 # 정상 영상 1장만
    at = run_screen().button(key="batch_run").click().run()
    at = at.checkbox(key="batch_only_review").check().run()
    assert "확인 필요로 나온 영상이 없습니다." in texts(at.success)


def test_screen_checks_same_content_only_once(uploads, fake_model, sample_png):
    uploads.append(FakeUpload("copy.png", sample_png["normal"]))
    at = run_screen().button(key="batch_run").click().run()
    assert fake_model["calls"] == 2
    assert "| 4 | copy.png | 통과 |" in next(m for m in texts(at.markdown) if m.startswith("| 번호 |"))


def test_screen_notes_when_uploaded_files_changed_after_check(uploads):
    at = run_screen().button(key="batch_run").click().run()
    assert not any("올린 파일이 바뀌었습니다" in m for m in texts(at.info))
    uploads.pop()
    at = at.run()
    assert any("올린 파일이 바뀌었습니다" in m for m in texts(at.info))


def test_screen_notes_when_same_name_has_different_content(uploads, sample_png):
    """같은 이름으로 내용이 다른 파일을 올리면 이전 결과라는 안내가 나온다 (PR #94 리뷰)."""
    at = run_screen().button(key="batch_run").click().run()
    assert "| 1 | normal.png | 통과 |" in next(m for m in texts(at.markdown) if m.startswith("| 번호 |"))

    uploads[0] = FakeUpload("normal.png", sample_png["blur"])      # 이름은 같고 내용만 다르다
    at = at.run()
    assert not at.exception
    assert any("올린 파일이 바뀌었습니다" in m and "이전에 점검한 결과" in m for m in texts(at.info))
    assert "| 1 | normal.png | 통과 |" in next(m for m in texts(at.markdown) if m.startswith("| 번호 |"))

    at = at.button(key="batch_run").click().run()                   # 다시 점검하면 새 내용의 결과로 바뀐다
    assert not any("올린 파일이 바뀌었습니다" in m for m in texts(at.info))
    assert "| 1 | normal.png | 확인 필요 | 흐림 의심 |" in next(m for m in texts(at.markdown) if m.startswith("| 번호 |"))


def test_screen_does_not_note_when_same_content_is_uploaded_again(uploads, sample_png):
    at = run_screen().button(key="batch_run").click().run()
    uploads[0] = FakeUpload("normal.png", sample_png["normal"])    # 같은 이름, 같은 내용을 다시 올림
    at = at.run()
    assert not any("올린 파일이 바뀌었습니다" in m for m in texts(at.info))


def test_upload_signature_tells_same_name_with_different_content(sample_png):
    first = bc.upload_signature([FakeUpload("a.png", sample_png["normal"]), FakeUpload("b.png", sample_png["blur"])])
    assert [name for name, _ in first] == ["a.png", "b.png"] and all(len(digest) == 64 for _, digest in first)
    same = bc.upload_signature([FakeUpload("a.png", sample_png["normal"]), FakeUpload("b.png", sample_png["blur"])])
    replaced = bc.upload_signature([FakeUpload("a.png", sample_png["dark"]), FakeUpload("b.png", sample_png["blur"])])
    reordered = bc.upload_signature([FakeUpload("b.png", sample_png["blur"]), FakeUpload("a.png", sample_png["normal"])])
    assert same == first and replaced != first and reordered != first
    assert bc.upload_signature([]) == []


def test_upload_signature_reads_each_upload_once_with_cache(sample_png):
    """화면이 다시 그려질 때마다 모든 파일을 다시 읽지 않는다: 같은 업로드(file_id)는 한 번만 읽는다."""
    class CountingUpload(FakeUpload):
        def __init__(self, name, data, file_id):
            super().__init__(name, data)
            self.file_id, self.reads = file_id, 0

        def getvalue(self):
            self.reads += 1
            return super().getvalue()

    old, kept = CountingUpload("a.png", sample_png["normal"], "id-1"), CountingUpload("b.png", sample_png["blur"], "id-2")
    cache = {}
    first = bc.upload_signature([old, kept], cache)
    assert bc.upload_signature([old, kept], cache) == first
    assert (old.reads, kept.reads) == (1, 1) and set(cache) == {"id-1", "id-2"}

    new = CountingUpload("a.png", sample_png["dark"], "id-3")       # 같은 이름으로 다시 올리면 file_id가 새로 생긴다
    second = bc.upload_signature([new, kept], cache)
    assert second != first and second[1] == first[1]
    assert (new.reads, kept.reads) == (1, 1) and set(cache) == {"id-2", "id-3"}   # 없어진 업로드의 값은 지운다


def test_content_digest_reads_real_upload_buffer_without_copy(sample_png):
    stream = io.BytesIO(sample_png["normal"])                       # Streamlit의 UploadedFile은 BytesIO다
    assert bc.content_digest(stream) == hashlib.sha256(sample_png["normal"]).hexdigest()
    assert stream.getvalue() == sample_png["normal"]                # 읽은 뒤에도 그대로 쓸 수 있다
    stream.write(b"")                                               # 버퍼를 잡은 채로 두지 않는다
    assert bc.content_digest(FakeUpload("a.png", sample_png["normal"])) == bc.content_digest(stream)


def test_screen_checks_only_first_files_over_limit(uploads, monkeypatch):
    monkeypatch.setattr(bc, "MAX_FILES", 2)
    at = run_screen()
    assert "3장 중 앞의 2장만 점검합니다." in texts(at.warning)
    at = at.button(key="batch_run").click().run()
    assert len(at.session_state["batch_results"]["rows"]) == 2


def test_screen_runs_quality_check_only_when_ai_is_not_installed(uploads, fake_model, monkeypatch):
    monkeypatch.setattr(segment, "is_available", lambda: False)
    at = run_screen().button(key="batch_run").click().run()
    assert not at.exception and fake_model["calls"] == 0
    assert bc.AI_OFF_NOTE in texts(at.info)
    table = next(m for m in texts(at.markdown) if m.startswith("| 번호 |"))
    assert "| 1 | normal.png | 통과 | 경고 없음 | 실행 안 함 |" in table


# ---------------------------------------------------------------------------
# 영상 열어 보기: 영상 두 장을 왼쪽에 붙이고 오른쪽에 그 영상의 결과를 쓴다
# ---------------------------------------------------------------------------
def test_metrics_table_markdown_takes_verdict_from_check_quality(fake_model, sample_png):
    normal = bc.metrics_table_markdown(bc.check_one(sample_png["normal"])["quality"]).splitlines()
    assert normal[0] == "| 지표 | 측정값 | 기준 | 판정 |" and len(normal) == 5
    assert [line.split(" | ")[0] for line in normal[2:]] == ["| 밝기 평균", "| 대비 (밝기 표준편차)",
                                                              "| 선명도 (Laplacian 분산)"]
    assert all(line.endswith("| 기준 안 |") for line in normal[2:])

    quality = bc.check_one(sample_png["blur"])["quality"]
    blur = bc.metrics_table_markdown(quality).splitlines()
    assert blur[4].endswith("| ⚠️ 흐림 의심 |") and blur[2].endswith("| 기준 안 |")
    assert f'| {quality["metrics"]["laplacian_variance"]:.1f} |' in blur[4]          # 측정값과 기준은 결과 그대로
    assert f'| {quality["thresholds"]["laplacian_var_min"]:.1f} 이상 |' in blur[4]
    assert bc.metrics_table_markdown(bc.check_one(sample_png["dark"])["quality"]).splitlines()[2].endswith("| ⚠️ 어두움 |")


def test_metrics_table_markdown_does_not_recalculate_verdict(fake_model, sample_png):
    """판정은 다시 계산하지 않는다: 측정값이 기준 밖이어도 reasons에 없으면 '기준 안'으로 쓴다."""
    quality = dict(bc.check_one(sample_png["blur"])["quality"], reasons=[])
    assert all(line.endswith("| 기준 안 |") for line in bc.metrics_table_markdown(quality).splitlines()[2:])


def spy_layout(monkeypatch) -> dict:
    """st.image와 st.columns에 넘긴 값을 모은다 (AppTest는 영상과 칸 너비를 보여 주지 않는다)."""
    seen = {"images": [], "columns": []}
    real_image, real_columns = st.image, st.columns

    def image(picture, *args, **kwargs):
        seen["images"].append(kwargs)
        return real_image(picture, *args, **kwargs)

    def columns(spec, *args, **kwargs):
        seen["columns"].append(spec)
        return real_columns(spec, *args, **kwargs)

    monkeypatch.setattr(st, "image", image)
    monkeypatch.setattr(st, "columns", columns)
    return seen


def test_screen_puts_two_pictures_together_and_results_beside_them(uploads, monkeypatch):
    seen = spy_layout(monkeypatch)
    at = run_screen().button(key="batch_run").click().run()
    assert not at.exception
    assert bc.LAYOUT_CSS in texts(at.markdown)
    assert texts(at.markdown).count(bc._IMAGE_COLUMN_MARK) == 2                 # 원본, AI 윤곽선
    assert seen["columns"][-1] == 3                                             # 영상 두 칸 + 결과 칸
    assert [k["caption"] for k in seen["images"]] == ["원본 · 256×256px", "AI가 찾은 폐·심장 윤곽선"]
    # 영상은 칸 너비로 그린다 (너비를 숫자로 주면 Streamlit이 영상을 줄여 보내 전체화면에서도 작다)
    assert all(k.get("use_column_width") is True and "width" not in k for k in seen["images"])
    assert any(m.startswith("**1. normal.png** · 결과 ") and "통과" in m for m in texts(at.markdown))
    assert "영상 크기 256×256px" in texts(at.caption) and bc.OVERLAY_LEGEND in texts(at.caption)
    assert {bc.QUALITY_OK_TEXT, bc.CAPTURE_OK_TEXT} <= set(texts(at.success))
    table = next(m for m in texts(at.markdown) if m.startswith("| 지표 |"))
    assert table.count("| 기준 안 |") == 3

    at = at.selectbox(key="batch_pick").select("2. blur.png (확인 필요)").run()   # 화질 경고가 있는 영상
    assert "흐림 의심" in texts(at.warning) and bc.QUALITY_OK_TEXT not in texts(at.success)
    assert "| ⚠️ 흐림 의심 |" in next(m for m in texts(at.markdown) if m.startswith("| 지표 |"))
    assert any(m.startswith("**2. blur.png** · 결과 ") and "확인 필요" in m for m in texts(at.markdown))


@pytest.mark.parametrize("probs, kind, message", [
    ({"lung_bottom": 512}, "warning", "폐가 영상 아래쪽에서 잘렸을 수 있습니다."),
    ({"heart": False}, "info", "AI가 폐나 심장을 찾지 못했습니다. 정면 흉부 영상이 아닐 수 있습니다."),
])
def test_screen_shows_ai_capture_result_by_kind(uploads, fake_model, probs, kind, message):
    del uploads[1:]
    fake_model["probs"] = fake_probs(**probs)
    at = run_screen().button(key="batch_run").click().run()
    assert not at.exception and message in texts(getattr(at, kind))
    assert bc.CAPTURE_OK_TEXT not in texts(at.success) and bc.OVERLAY_LEGEND in texts(at.caption)


def test_screen_shows_one_picture_and_says_ai_did_not_run(uploads, fake_model, monkeypatch):
    monkeypatch.setattr(segment, "is_available", lambda: False)
    seen = spy_layout(monkeypatch)
    at = run_screen().button(key="batch_run").click().run()
    assert not at.exception
    assert texts(at.markdown).count(bc._IMAGE_COLUMN_MARK) == 1 and seen["columns"][-1] == 2   # 원본 + 결과 칸
    assert [k["caption"] for k in seen["images"]] == ["원본 · 256×256px"]
    assert bc.AI_OFF_TEXT in texts(at.info) and bc.OVERLAY_LEGEND not in texts(at.caption)
    assert bc.QUALITY_OK_TEXT in texts(at.success)                              # 화질 점검 결과는 그대로 보여 준다


def test_screen_shows_model_load_error_in_result_column(uploads, monkeypatch):
    def broken(gray):
        raise NotFoundError("AI 모델 파일을 불러오지 못했습니다.")

    monkeypatch.setattr(segment, "is_available", lambda: True)
    monkeypatch.setattr(segment, "segment_chest", broken)
    at = run_screen().button(key="batch_run").click().run()
    assert not at.exception and "AI 모델 파일을 불러오지 못했습니다." in texts(at.info)
    assert texts(at.markdown).count(bc._IMAGE_COLUMN_MARK) == 1


def test_plain_text_turns_html_and_markdown_characters_into_references():
    assert bc.plain_text("normal-01.png") == "normal-01.png"                     # 보통 이름은 그대로
    assert bc.plain_text("a_b_*c*.png") == "a&#95;b&#95;&#42;c&#42;.png"         # 기울임·굵게로 읽히지 않게
    assert bc.plain_text("<b>&\"'") == "&#60;b&#62;&#38;&#34;&#39;"              # HTML로 읽히지 않게
    assert bc.plain_text("[x](y) `k` $1$ ~~z~~ a|b \\ #") == (
        "&#91;x&#93;&#40;y&#41; &#96;k&#96; &#36;1&#36; &#126;&#126;z&#126;&#126; a&#124;b &#92; &#35;")
    assert bc.plain_text(":smile:") == "<span>&#58;</span>smile<span>&#58;</span>"   # 이모지로 바뀌지 않게 글자를 끊는다
    assert bc.plain_text(12) == "12" and bc.plain_text("") == ""


def test_screen_shows_file_name_as_typed_in_result_title(uploads, sample_png):
    """파일 이름의 HTML·마크다운 문자가 서식으로 읽히지 않는다 (PR #125 리뷰)."""
    uploads[:] = [FakeUpload("<b>x</b>_a_*b*.png", sample_png["normal"])]
    at = run_screen().button(key="batch_run").click().run()
    assert not at.exception
    title = next(m for m in texts(at.markdown) if m.startswith("**1. "))
    assert title.startswith("**1. &#60;b&#62;x&#60;/b&#62;&#95;a&#95;&#42;b&#42;.png** · 결과 ")
    assert "<b>" not in title and "_a_" not in title and "*b*" not in title


def test_check_one_keeps_preview_large_enough_for_fullscreen(fake_model):
    """전체화면(⛶)은 영상을 세션에 둔 크기까지만 키운다. 큰 영상은 긴 변 PREVIEW_SIDE로 줄이고 작은 영상은 늘리지 않는다."""
    assert bc.PREVIEW_SIDE >= 1024
    big = np.tile(np.linspace(30, 220, 2000, dtype=np.uint8), (1500, 1))        # 가로 2000 × 세로 1500
    row = bc.check_one(png(big))
    for key in ("preview", "overlay"):
        shown = cv2.imdecode(np.frombuffer(row[key], np.uint8), cv2.IMREAD_UNCHANGED)
        assert shown.shape[:2] == (round(1500 * bc.PREVIEW_SIDE / 2000), bc.PREVIEW_SIDE)
    assert row["size"] == "2000×1500"                                           # 화면에 쓰는 크기는 원래 크기
    assert len(row["preview"]) + len(row["overlay"]) < 1024 * 1024              # 한 장에 1MB를 넘지 않는다 (20장을 세션에 둔다)


def test_layout_css_shows_fullscreen_picture_centered_with_room_for_caption():
    css = bc.LAYOUT_CSS
    rule = next(part for part in css.split("}") if "max-height" in part)
    assert rule.strip().startswith(f"{bc._IMAGE_COLUMN} {bc._FULLSCREEN} img ")  # 표시가 든 칸의 전체화면 영상에만
    assert f"max-height: calc(100vh - {bc.FULLSCREEN_MARGIN}px) !important" in rule   # Streamlit이 직접 적은 높이를 덮는다
    assert bc.FULLSCREEN_MARGIN >= 64                                           # 영상 틀 여백 16px + 캡션 한 줄
    assert f"{bc._IMAGE_COLUMN} {bc._FULLSCREEN} > div {{ justify-content: center; }}" in css


def test_layout_css_only_touches_marked_picture_row():
    css = bc.LAYOUT_CSS
    assert f"flex: 0 1 {bc.DISPLAY_WIDTH}px" in css                             # 영상 칸은 이 너비까지만 커진다
    assert f"flex: 1 0 {bc.INFO_MIN_WIDTH}px" in css                            # 결과 칸이 남는 너비를 쓴다
    assert f"@media (min-width: {bc.SIDE_BY_SIDE_FROM}px)" in css and "flex-wrap: nowrap" in css
    assert f"(max-width: {bc.SIDE_BY_SIDE_FROM - 1}px)" in css                  # 좁은 창에서는 결과 칸을 아래로 내린다
    assert "@media (min-width: 641px)" in css                                   # 640px 이하는 Streamlit 동작 그대로
    assert bc.DISPLAY_WIDTH <= bc.PREVIEW_SIDE                                  # 세션에 둔 영상보다 크게 늘리지 않는다
    assert bc.SIDE_BY_SIDE_FROM > 641
    # 모든 규칙을 표시가 든 칸으로 한정한다 (자동 점검 탭·영상 뷰어 등 다른 화면의 칸과 영상은 건드리지 않는다)
    body = css.removeprefix("<style>").removesuffix("</style>")
    selectors = [part.split("{")[-2] for part in body.split("}") if "{" in part and "@media" not in part.split("{")[-2]]
    assert selectors and all("span.pacs-batch-image-col" in selector for selector in selectors)
    assert "pacs-quality-image-col" not in css
    frame_rules = [rule for rule in body.split("}") if "justify-content: center" in rule]
    assert len(frame_rules) == 1 and 'button[title="Exit fullscreen"]' in frame_rules[0]   # 전체화면일 때만 가운데


def test_screen_back_button_returns_to_list(monkeypatch):
    monkeypatch.setattr(st, "file_uploader", lambda *args, **kwargs: [])
    at = run_screen().button(key="batch_back").click().run()
    assert at.session_state["nav_screen"] == "list"


def test_back_button_sits_in_title_row_like_other_screens(monkeypatch):
    """[← 목록]은 제목 줄 오른쪽의 버튼 칸에 있다 (케이스·작업 화면과 같은 style.action_row, #127)."""
    monkeypatch.setattr(st, "file_uploader", lambda *args, **kwargs: [])
    at = run_screen()
    title_col, back_col = at.columns[0], at.columns[1]
    assert any("pacs-actions-mark" in m.value for m in title_col.markdown)   # 버튼 칸 폭을 맞추는 표시
    assert [h.value for h in title_col.subheader] == ["영상 일괄 자동 점검"]
    assert [b.key for b in back_col.button] == ["batch_back"]
    back = back_col.button[0]
    assert back.label == "← 목록" and back.proto.use_container_width          # 칸 폭을 채운다 (다른 화면과 같은 폭)
    assert not title_col.button                                               # 제목 칸에는 버튼이 없다


def test_back_button_stays_for_role_without_access(monkeypatch):
    """일괄 점검을 쓸 수 없는 역할도 안내만 보고 갇히지 않게 [← 목록]은 그대로 보이고 동작한다."""
    monkeypatch.setattr(st, "file_uploader", lambda *args, **kwargs: [])
    at = run_screen("reviewer")
    assert "batch_run" not in {b.key for b in at.button}
    at = at.button(key="batch_back").click().run()
    assert not at.exception and at.session_state["nav_screen"] == "list"


# ---------------------------------------------------------------------------
# 실제 모델 (LIDC-IDRI, 설치·데이터가 있을 때만)
# ---------------------------------------------------------------------------
@needs_model
def test_real_model_passes_frontal_and_marks_lateral_unavailable():
    frontal = bc.check_one(LIDC_DCM[2].read_bytes())      # LIDC-IDRI-0002 정면
    assert frontal["status"] == bc.PASS and frontal["capture"]["status"] == "pass"
    lateral = bc.check_one(LIDC_DCM[4].read_bytes())      # LIDC-IDRI-0003 측면
    assert lateral["capture"]["status"] == "unavailable"
    assert lateral["status"] in (bc.UNAVAILABLE, bc.REVIEW)   # 화질 경고가 함께 있으면 확인 필요


# ---------------------------------------------------------------------------
# [등록하기] (계약 v2.10·v2.11): DICOM만, 이미 실행한 점검 결과 그대로
# save_case → save_quality_check → save_ai_check. 검사 정보는 태그로 자동 입력, 여러 장을 한 번에.
# 저장 함수(A의 src/services/cases.py)는 가짜로 바꿔 호출 내용만 확인한다.
# ---------------------------------------------------------------------------
from src.errors import PermissionDeniedError, StorageError  # noqa: E402
from src.services import cases  # noqa: E402


@pytest.fixture
def store(monkeypatch):
    """가짜 저장소. state["calls"]에 호출 순서대로 (함수 이름, 인자)를 모은다.
    state["fail"]에 {함수 이름: 예외}를 넣으면 그 함수가 그 예외로 실패한다.
    state["fail_labels"]에 케이스 표시명을 넣으면 그 케이스의 save_case만 실패한다 (중복 파일 흉내)."""
    state = {"calls": [], "fail": {}, "fail_labels": set()}

    def record(name, value):
        def call(*args, **kwargs):
            state["calls"].append((name, args, kwargs))
            if name in state["fail"]:
                raise state["fail"][name]
            if name == "save_case":
                label = args[0]["case_label"]
                if label in state["fail_labels"]:
                    raise ValidationError("이미 등록된 영상입니다.")
                return (f"case_{label}", f"img_{label}")
            return value
        return call

    monkeypatch.setattr(cases, "save_case", record("save_case", None))
    monkeypatch.setattr(cases, "save_quality_check", record("save_quality_check", "chk_1"))
    monkeypatch.setattr(cases, "save_ai_check", record("save_ai_check", "ai_1"))
    return state


def dicom_with_tags(patient_id: str = "LIDC-IDRI-0002", body_part: str = "CHEST", modality: str = "DX") -> bytes:
    """검사 정보 태그가 든 DICOM (태그 자동 입력 확인용)."""
    import pydicom
    ds = pydicom.dcmread(io.BytesIO(dicom(np.random.default_rng(0).integers(0, 16000, (64, 64)))))
    ds.PatientID, ds.BodyPartExamined, ds.Modality = patient_id, body_part, modality
    buffer = io.BytesIO()
    ds.save_as(buffer, enforce_file_format=True)
    return buffer.getvalue()


META = {"case_label": " 케이스 A ", "exam_type": "X-ray", "description": "CHEST", "registered_by": "u1"}


def names(store) -> list[str]:
    return [name for name, _, _ in store["calls"]]


def numbered(*uploads_) -> list:
    """화면이 하는 것처럼 점검 결과에 번호·이름·digest를 붙여 [(row, 파일)]로 만든다."""
    return [({"number": n, "name": u.name, "digest": bc.content_digest(u), **bc.check_one(u.getvalue())}, u)
            for n, u in enumerate(uploads_, start=1)]


def test_check_one_keeps_full_results_and_dicom_flag_for_registration(fake_model, sample_png):
    row = bc.check_one(sample_png["blur"])
    assert row["quality"]["status"] == "needs_check" and row["quality"]["reasons"] == row["quality_reasons"]
    assert set(row["quality"]) >= {"status", "metrics", "reasons", "thresholds", "checker_version"}
    assert row["model"]["model_name"] == "chestx-det-pspnet" and row["capture"]["status"] == "pass"
    assert row["dicom"] is False and bc.check_one(dicom_with_tags())["dicom"] is True
    unreadable = bc.check_one(b"text")
    assert unreadable["quality"] is None and unreadable["model"] is None and unreadable["dicom"] is False


def test_dicom_metadata_reads_tags_and_rejects_other_images(sample_png):
    assert bc.dicom_metadata(dicom_with_tags(), "u1") == {
        "case_label": "LIDC-IDRI-0002", "exam_type": "X-ray", "description": "CHEST", "registered_by": "u1"}
    assert bc.dicom_metadata(dicom_with_tags("P-CT", "ABDOMEN", "CT"), "u2")["exam_type"] == "CT"
    for not_dicom in (sample_png["normal"], b"not an image"):
        with pytest.raises(ValidationError, match="PNG·JPG 영상은 여기서 등록하지 않습니다"):
            bc.dicom_metadata(not_dicom, "u1")


def test_register_checked_saves_existing_results_in_contract_order_without_rerun(fake_model, sample_png, store):
    data = sample_png["blur"]
    row = bc.check_one(data)
    runs = fake_model["calls"]

    outcome = bc.register_checked(META, data, row)

    assert fake_model["calls"] == runs                                       # 점검과 AI를 다시 실행하지 않는다
    assert names(store) == ["save_case", "save_quality_check", "save_ai_check"]
    assert store["calls"][0][1] == (META, data)
    image_id = "img_ 케이스 A "
    assert store["calls"][1][1] == (image_id, row["quality"]) and store["calls"][1][2] == {"actor_uid": None}
    assert store["calls"][2][1] == (image_id, row["capture"], row["model"]) and store["calls"][2][2] == {"actor_uid": None}
    assert outcome == {"case_id": "case_ 케이스 A ", "image_id": image_id, "case_label": "케이스 A",
                       "quality_saved": True, "ai_saved": True, "notes": []}


def test_register_checked_skips_ai_when_it_was_not_run(sample_png, store):
    row = bc.check_one(sample_png["normal"], use_ai=False)
    outcome = bc.register_checked(META, sample_png["normal"], row)
    assert names(store) == ["save_case", "save_quality_check"]
    assert outcome["quality_saved"] and not outcome["ai_saved"]
    assert any("AI 촬영 점검을 실행하지 않은 영상" in note for note in outcome["notes"])


def test_register_checked_does_not_save_ai_result_for_non_xray_exam(fake_model, sample_png, store):
    row = bc.check_one(sample_png["normal"])
    outcome = bc.register_checked({**META, "exam_type": "CT"}, sample_png["normal"], row)
    assert names(store) == ["save_case", "save_quality_check"]
    assert not outcome["ai_saved"] and any("흉부 X-ray만 대상" in note for note in outcome["notes"])


@pytest.mark.parametrize("error", [
    ValidationError("이미 등록된 영상입니다."),
    PermissionDeniedError("영상을 등록할 권한이 없습니다."),
    StorageError("영상을 저장하지 못했습니다."),
])
def test_register_checked_raises_when_case_is_not_saved(fake_model, sample_png, store, error):
    store["fail"]["save_case"] = error
    row = bc.check_one(sample_png["normal"])
    with pytest.raises(type(error)):
        bc.register_checked(META, sample_png["normal"], row)
    assert names(store) == ["save_case"]                                     # 등록되지 않았으면 점검 결과도 저장하지 않는다


def test_register_checked_keeps_case_when_check_results_cannot_be_saved(fake_model, sample_png, store):
    store["fail"]["save_quality_check"] = StorageError("점검 결과를 저장하지 못했습니다.")
    store["fail"]["save_ai_check"] = RuntimeError("secret detail")
    row = bc.check_one(sample_png["normal"])
    outcome = bc.register_checked(META, sample_png["normal"], row)
    assert outcome["case_id"] and not outcome["quality_saved"] and not outcome["ai_saved"]
    assert len(outcome["notes"]) == 2 and "점검 결과를 저장하지 못했습니다." in outcome["notes"][0]
    assert "secret detail" not in " ".join(outcome["notes"])                 # 내부 오류 문구는 내보내지 않는다


def test_register_many_continues_after_one_failure_and_fills_metadata_from_tags(fake_model, store):
    """한 장이 실패해도 나머지는 계속 등록한다 (계약 v2.11). 검사 정보는 장마다 태그에서 읽는다."""
    store["fail_labels"].add("P-B")
    items = numbered(FakeUpload("a.dcm", dicom_with_tags("P-A")), FakeUpload("b.dcm", dicom_with_tags("P-B")),
                     FakeUpload("c.dcm", dicom_with_tags("P-C", "ABDOMEN", "CT")))
    runs = fake_model["calls"]

    outcomes = bc.register_many(items, "u1")

    assert fake_model["calls"] == runs
    assert [(o["name"], o["ok"]) for o in outcomes] == [("a.dcm", True), ("b.dcm", False), ("c.dcm", True)]
    assert outcomes[1]["error"] == "이미 등록된 영상입니다." and "case_id" not in outcomes[1]
    assert outcomes[0]["case_label"] == "P-A" and outcomes[0]["ai_saved"]
    assert outcomes[2]["case_label"] == "P-C" and not outcomes[2]["ai_saved"]    # CT는 AI 결과를 저장하지 않는다
    saved = [args[0] for name, args, _ in store["calls"] if name == "save_case"]
    assert [m["case_label"] for m in saved] == ["P-A", "P-B", "P-C"]
    assert saved[2] == {"case_label": "P-C", "exam_type": "CT", "description": "ABDOMEN", "registered_by": "u1"}


def test_register_many_rejects_non_dicom_and_registers_same_content_once(fake_model, sample_png, store):
    same = dicom_with_tags("P-A")
    items = numbered(FakeUpload("a.dcm", same), FakeUpload("copy.dcm", same), FakeUpload("x.png", sample_png["normal"]))
    outcomes = bc.register_many(items, "u1")
    assert [(o["name"], o["ok"]) for o in outcomes] == [("a.dcm", True), ("x.png", False)]
    assert "PNG·JPG 영상은 여기서 등록하지 않습니다" in outcomes[1]["error"]
    assert names(store).count("save_case") == 1


def test_register_many_hides_unexpected_error_detail(fake_model, store):
    store["fail"]["save_case"] = RuntimeError("secret detail")
    outcomes = bc.register_many(numbered(FakeUpload("a.dcm", dicom_with_tags("P-A"))), "u1")
    assert not outcomes[0]["ok"] and "secret" not in outcomes[0]["error"]


def test_screen_registers_all_dicom_at_once_and_guides_png_to_register_screen(uploads, fake_model, sample_png, store):
    uploads[:] = [FakeUpload("a.dcm", dicom_with_tags("P-A")), FakeUpload("b.dcm", dicom_with_tags("P-B")),
                  FakeUpload("photo.png", sample_png["normal"])]
    at = run_screen().button(key="batch_run").click().run()
    assert not at.exception
    assert bc.NOT_DICOM_NOTE in texts(at.info)                               # PNG는 케이스 등록 화면으로 안내
    picker = at.multiselect(key="batch_reg_pick")
    assert len(picker.options) == 2 and all(".dcm" in option for option in picker.options)   # DICOM만 고를 수 있다
    assert picker.value == picker.options                                    # 처음에는 전부 고른 상태
    assert "text_input" not in {type(e).__name__.lower() for e in at.text_input} and len(at.text_input) == 0   # 입력칸 없음
    runs = fake_model["calls"]

    at = at.button(key="batch_reg_submit").click().run()

    assert not at.exception and fake_model["calls"] == runs                  # 다시 실행하지 않는다
    assert names(store) == ["save_case", "save_quality_check", "save_ai_check"] * 2
    assert [args[0]["case_label"] for name, args, _ in store["calls"] if name == "save_case"] == ["P-A", "P-B"]
    assert all(args[0]["registered_by"] == "u1" for name, args, _ in store["calls"] if name == "save_case")
    assert any("2장을 케이스로 등록했습니다" in m and "a.dcm → P-A" in m for m in texts(at.success))
    assert any("이미 등록한 영상" in c and "b.dcm → P-B" in c for c in texts(at.caption))
    assert "batch_reg_submit" not in {b.key for b in at.button}              # 등록할 DICOM이 더 없다

    at = at.button(key="batch_reg_open").click().run()                       # 고른 영상(1번)의 케이스 열기
    assert at.session_state["nav_screen"] == "case"
    assert at.session_state["selected_case_id"] == "case_P-A" and at.session_state["selected_image_id"] == "img_P-A"


def test_screen_registers_only_picked_dicom(uploads, fake_model, store):
    uploads[:] = [FakeUpload("a.dcm", dicom_with_tags("P-A")), FakeUpload("b.dcm", dicom_with_tags("P-B"))]
    at = run_screen().button(key="batch_run").click().run()
    picker = at.multiselect(key="batch_reg_pick")
    at = picker.set_value([picker.options[1]]).run()
    assert at.button(key="batch_reg_submit").label == "선택한 1장 등록하기"
    at = at.button(key="batch_reg_submit").click().run()
    assert [args[0]["case_label"] for name, args, _ in store["calls"] if name == "save_case"] == ["P-B"]
    assert at.multiselect(key="batch_reg_pick").options == [picker.options[0]]   # 남은 한 장은 계속 등록할 수 있다
    at = at.run()                                                            # 다시 그려도 남은 영상이 이어서 등록되지 않는다
    assert names(store).count("save_case") == 1


def test_screen_reports_failed_file_and_keeps_it_selectable(uploads, fake_model, store):
    store["fail_labels"].add("P-B")
    uploads[:] = [FakeUpload("a.dcm", dicom_with_tags("P-A")), FakeUpload("b.dcm", dicom_with_tags("P-B"))]
    at = run_screen().button(key="batch_run").click().run()
    at = at.button(key="batch_reg_submit").click().run()
    assert not at.exception
    assert any("1장을 케이스로 등록했습니다" in m for m in texts(at.success))
    assert any("b.dcm: 등록하지 못했습니다. 이미 등록된 영상입니다." in w for w in texts(at.warning))
    assert len(at.multiselect(key="batch_reg_pick").options) == 1 and "b.dcm" in at.multiselect(key="batch_reg_pick").options[0]
    assert names(store).count("save_case") == 2                              # 실패한 장을 저절로 다시 시도하지 않는다


def test_screen_does_not_offer_registration_for_png_only_or_changed_files(uploads, fake_model, sample_png, store):
    at = run_screen().button(key="batch_run").click().run()                  # 기본 올림: PNG 2장과 읽지 못하는 파일
    assert bc.NOT_DICOM_NOTE in texts(at.info)
    assert "batch_reg_submit" not in {b.key for b in at.button} and len(at.multiselect) == 0

    first = FakeUpload("a.dcm", dicom_with_tags("P-A"))
    uploads[:] = [first]
    at = run_screen().button(key="batch_run").click().run()
    assert "batch_reg_submit" in {b.key for b in at.button}
    uploads[0] = FakeUpload("a.dcm", dicom_with_tags("P-CHANGED"))            # 점검한 뒤 같은 이름으로 다른 파일을 올림
    at = at.run()
    assert bc.STALE_REGISTER_NOTE in texts(at.info)
    assert "batch_reg_submit" not in {b.key for b in at.button} and store["calls"] == []


def test_register_many_works_with_real_save_functions_in_dev_mode(fake_model, monkeypatch):
    """A의 실제 저장 함수(형식 검사 포함)와 맞물리는지 개발 모드(메모리 저장)로 확인한다.
    check_one이 만든 결과가 save_quality_check·save_ai_check의 형식 검사를 그대로 통과해야 한다."""
    from src.config import DEV_USER
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setattr(cases, "_DEV_REGISTERED_CASES", [])
    monkeypatch.setattr(cases, "_DEV_REGISTERED_IMAGES", {})
    monkeypatch.setattr(cases, "_DEV_QUALITY", {})
    monkeypatch.setattr(cases, "_DEV_AI", {})
    fake_model["probs"] = fake_probs(lung_bottom=512)                          # 폐가 아래쪽 경계에 닿는다
    items = numbered(FakeUpload("a.dcm", dicom_with_tags("BATCH-REG-TEST")))

    outcomes = bc.register_many(items, DEV_USER["uid"])

    assert outcomes[0]["ok"] and outcomes[0]["quality_saved"] and outcomes[0]["ai_saved"] and outcomes[0]["notes"] == []
    case = cases.load_case(outcomes[0]["case_id"], actor_uid=DEV_USER["uid"])
    row = items[0][0]
    assert case["case_label"] == "BATCH-REG-TEST" and case["exam_type"] == "X-ray"
    assert case["latest_quality_status"] == row["quality"]["status"]
    assert case["latest_ai_status"] == "review" == row["capture"]["status"]
    again = bc.register_many(items, DEV_USER["uid"])                           # 같은 파일은 다시 등록되지 않는다
    assert not again[0]["ok"] and again[0]["error"]
