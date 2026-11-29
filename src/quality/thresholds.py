"""화질 점검 임계값 (C 소유, TEAM_CONTRACT §4 thresholds 표준).

단위는 8-bit grayscale 기준. LIDC-IDRI DX 23장과 합성 샘플로 정한 교육용 데모 값이며,
다른 장비·데이터에서는 다시 보정해야 한다. 근거와 한계: docs/experiments/quality_thresholds.md (#63)

- brightness_min / brightness_max / contrast_std_min: LIDC 원본 범위(평균 97.4–176.3, 표준편차 57.5–92.4)와
  겹치지 않게 두어 정상 영상 오탐을 피한다. 대신 약한 밝기·대비 변화는 놓친다.
- laplacian_var_min 65 = √(97.4 × 43.2) ≈ 64.9: LIDC 원본 23장의 최솟값(97.4)과 화면 기준 1px 흐림
  23장의 최댓값(43.2)의 기하평균. 선명도는 긴 변을 512px로 줄인 뒤 잰 값이다 (#28).
- 값이나 판정 방식을 바꾸면 version을 올리고 위 문서의 실험을 다시 돌린다.
"""

DEFAULT_THRESHOLDS = {
    "brightness_min": 50.0,       # mean < 50 → too_dark
    "brightness_max": 205.0,      # mean > 205 → too_bright
    "contrast_std_min": 35.0,     # std < 35 → low_contrast
    "laplacian_var_min": 65.0,    # Laplacian variance(긴 변 512px 축소 후) < 65 → possibly_blurry (#28)
    "version": "demo-v2",
}
