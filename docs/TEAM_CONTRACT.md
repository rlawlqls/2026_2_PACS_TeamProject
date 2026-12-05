# 영상 품질 자동 점검 — 팀 공통 개발 규약 v2.11

> **목적:** A·B·C·D가 다른 파일에서 동시에 개발해도, 마지막에 `app.py`에서 곧바로 연결되도록 **함수 계약(API), 데이터 구조, 화면·권한·업무 상태, 저장, 검증, Git 규칙**을 고정한다.  
> **적용 대상:** 초급프로젝트 PBL 교육용 웹 PACS / 팀 4명 / Python + Streamlit + Firebase Authentication + Cloud Firestore + JCloud  
> **문서 상태:** **v2.11 확정안**. 과제 지시서에 적힌 내용은 `[과제 필수]`, 기획안에 적힌 내용은 `[기획안]`, 본 문서에서 인터페이스 충돌을 막기 위해 새로 정한 세부사항은 `[팀 합의안]`으로 구분한다. **코딩 시작 전에 네 명 모두 이 문서를 읽고 킥오프 이슈에 동의 댓글을 남긴다.**  
> **Git 규칙:** 브랜치·커밋·이슈·PR·리뷰 규칙은 [`docs/GIT_RULES.md`](GIT_RULES.md)가 최상위 규칙이다. 이 문서와 다르면 GIT_RULES를 따른다.  
> **v2.11 변경 요약:** **영상 일괄 점검의 [등록하기]는 DICOM만** (이슈 #109). DICOM은 태그로 검사 정보를 자동 입력해 여러 장을 한 번에 등록하고, PNG·JPG는 점검만 한 뒤 **[케이스 등록] 화면에서 한 장씩** 등록하도록 안내한다 (검사 정보를 장마다 입력받으면 화면이 복잡해지기 때문). 과제 안내문의 PNG/JPEG 지원은 케이스 등록 화면이 계속 맡는다 (§7). **함수·스키마는 바뀌지 않는다.**  
> **v2.10 변경 요약:** **AI 촬영 점검 결과를 저장하고 업무에 연결한다** (이슈 #103). (1) **영상 등록 때 자동 실행** — 화질 점검 다음에 `segment_chest` → `check_capture`를 실행하고 결과를 저장한다. AI가 실패하거나 설치되지 않아도 등록은 유지한다 (§7). (2) A 함수 `save_ai_check` 추가, Firestore `ai_checks` 컬렉션과 `cases.latest_ai_check_id`·`latest_ai_status` (§4, §5). (3) **케이스 목록에 'AI 촬영 점검' 칸과 필터** (§7). (4) **영상 일괄 점검에서 [등록하기]** — 이미 실행한 화질·AI 결과로 `save_case` → `save_quality_check` → `save_ai_check` (다시 실행하지 않음) (§7). (5) 자동 점검 탭에서 AI를 다시 실행하면 결과를 저장한다. `delete_case`는 `ai_checks`도 지운다. (6) 서버: 등록 때 첫 AI 실행 약 20초·메모리 약 1.6GB → 스왑·자동 재시작 (§11.2). **기존 함수 시그니처는 바뀌지 않는다. B·D 코드는 영향이 없다.**  
> **v2.9 변경 요약:** **AI 모델 추가** (교수님 12/1 공지: 분류·검출·분할 중 하나를 AI 모델로 풀고, 웹에서 "영상 입력 → AI 모델 추론 → 결과 표시"). 문제 유형은 **분할**, 모델은 공개 사전학습 모델 TorchXRayVision `chestx_det.PSPNet`(추가 학습 없음). 분할 결과로 **폐가 영상 밖으로 잘렸는지** 점검한다 (AI 촬영 점검). (1) C 파일 `src/ai/segment.py`·`src/ui/batch_check.py`와 테스트 2개 추가 (§2). (2) C 함수 `is_available`·`segment_chest`·`check_capture`·`draw_overlay` 추가 (§4). (3) 새 화면 **영상 일괄 점검**(`nav_screen="batch"`, 등록 담당자·관리자), 자동 점검 탭에 AI 촬영 점검 구역 (§6.1, §7). (4) `torch`·`torchvision`·`torchxrayvision` 추가, CPU용 설치 주소 한 줄 (§12), 배포 용량 (§11.2). **기존 함수 시그니처와 Firestore 스키마는 바뀌지 않는다** — AI 결과는 저장하지 않고 화면에서만 보여 준다. 라이브러리를 설치하지 않은 환경에서도 앱과 기존 테스트는 그대로 동작한다.  
> **v2.8 변경 요약:** **계정은 관리자가 만든다** (가입 신청 방식 대체, 실제 병원처럼 전산 담당이 계정·권한을 준다). 실제로 써 보니 가입 신청 때 비밀번호를 잘못 넣으면(한글 입력 등) 되돌릴 방법이 없었다. A 함수 `request_signup` 삭제, `create_user`·`reset_password`(비밀번호 분실 시 같은 UID로 임시 비밀번호)·`delete_user`(업무 기록 없는 계정만)·`change_password` 추가, `login` 반환에 `must_change_password`, `set_user_access`의 role은 None 불가 (§4). `users`에서 승인 대기 상태를 빼고 `must_change_password` 추가 (§5). 권한표·화면표·계정 생성 방법 (§6.1, §7, §10.2). 첫 로그인(임시 비밀번호)에는 비밀번호 변경 화면만 보인다. **B·C·D 함수와 탭 코드는 바뀌지 않는다.**  
> **v2.7 변경 요약:** 2차 회의(11/29) 결정과 새 화면 흐름(#74) 반영. (1) **화면 흐름** — 탭 나열 대신 케이스 목록 → 케이스 화면 → 작업 화면(뷰어·자동 점검·검토 탭). A 화면 파일 `ui/case_view.py`·`ui/case_work.py` 추가 (§1, §2, §7). (2) **등록 담당자 범위** — 본인 등록 건의 작업 화면에서 **영상 뷰어 탭만** 보인다 (§6.1, §7). (3) **중복 등록 방지** — 같은 파일(SHA-256)이 이미 등록돼 있으면 `save_case`가 `ValidationError`, `images.file_hash` 추가 (§4, §5). (4) **케이스 삭제** — A 함수 `delete_case` 추가, **접수(`registered`) 상태만** 등록자 본인·admin이 삭제 (§4, §5, §6.1). **B·C·D 함수 시그니처와 탭 코드는 바뀌지 않는다** — 접수 상태에는 D의 이력·메모·리포트가 없으므로 삭제가 D 데이터를 지우지 않는다.  
> **v2.6 변경 요약:** **가입 신청 → 관리자 승인** 추가 (이슈 #38, A·B·D 동의). 직원이 로그인 화면에서 가입을 신청하면 승인 대기(`role` 없음·`active` false) 계정이 생기고, 관리자가 새 **사용자 관리** 탭에서 역할을 정해 승인한다. A 함수 `request_signup`·`list_users`·`set_user_access` 추가 (§4), `users`에 `email` 필드·승인 대기 상태 (§5), 권한표 (§6.1), 화면표·세션 키 (§7), 파일 (§2), 계정 생성 방법 (§10.2). **기존 함수 시그니처와 B·C·D 코드는 바뀌지 않는다** — 승인 대기 계정은 `get_user_role`이 지금처럼 거절한다.  
> **v2.5 변경 요약:** Git 협업 규칙만 바뀜 (11/27 회의 결정, 함수·데이터 계약은 그대로). (1) 코드 PR은 그대로 **1명 이상 Approve** 후 머지 (과제 안내문). (2) **머지 직전 확인 의무화** — 머지 직전에 최신 main을 합치고 `pytest` 통과를 PR 댓글로 남긴다. (3) 열린 PR은 **팀 전체 3개까지**, 브랜치 작업은 PR 수와 상관없이 계속한다 ("열린 PR이 있으면 작업 중지" 규칙 대체). (4) 계약·규칙 변경 PR도 **1명 이상 Approve**로 머지 (영향받는 팀원 전원 리뷰 요청·채팅 알림). 상세는 `docs/GIT_RULES.md` §5 (§15 리뷰).  
> **v2.4 변경 요약:** `check_quality`의 선명도(Laplacian 분산)를 **긴 변 512px로 축소한 뒤** 잰다 (512px 이하는 그대로, 확대 안 함). 원본 해상도에서는 필름 잡음 때문에 흐린 영상도 선명하게 나와 흐림을 구분하지 못했다 (§4, 이슈 #28). 반환 예시를 `demo-v2`·`checker_version 1.1.0`으로 맞추고 DICOM 입력의 밝기·대비 점검 한계를 적었다. **함수 이름·인자·반환 형식은 바뀌지 않았다 — A·B·D의 호출 코드는 영향이 없다.**  
> **v2.3 변경 요약:** `search_cases`·`load_case`에 요청자 uid를 받는 **필수 키워드 인자 `actor_uid`** 추가 (§4, §6.1, §10.5, 이슈 #15). 서비스 함수는 Streamlit을 쓸 수 없어 `st.session_state`의 uid를 읽지 못하므로, 역할별 조회 범위(§6.1)를 서버 함수에서 검사하려면 uid를 인자로 받아야 한다. `load_image`는 그대로 — **B·C·D의 호출 코드는 영향이 없다** (`load_case`를 부르는 탭만 `actor_uid=` 한 줄 추가).  
> **v2.2 변경 요약:** (1) **DICOM 지원 추가** — 교수님 지시. `.dcm` 업로드·태그 자동 추출·원본 보관까지, 뷰어 Window/Level과 3D는 범위 밖 (§0, §3.1, §3.2, §3.3, §3.5, §5, §7). (2) `src/dicom_io.py` 신설, 담당 **C** (§2, §4, §15). `sample_data/download_lidc.py`로 LIDC-IDRI 샘플 확보 (§3.4, §8.1). (3) 업로드 제한 10MB → **25MB** (§0, §3.1). (4) `pydicom`·`pyarrow` 추가, **항목 추가는 이슈 / 버전 변경은 전원 합의**로 완화 (§12). (5) 임계값 수치를 계약서에서 빼고 `quality/thresholds.py`를 단일 출처로 (§4). 샘플 생성 방식은 C 재량 (§3.4). **§3.1 공통 이미지 규격과 §4 함수 시그니처는 바뀌지 않았다 — B·D는 영향이 없다.**  
> **v2.1 변경 요약:** (1) UI 소유권 — A는 `app.py`·공통 테마(`ui/style.py`)·로그인/목록/등록 화면, B/C/D는 자기 함수 + 자기 탭 파일 (§0, §1, §2, §7, §15). (2) 개발 모드 추가 (§7.1). (3) 팀원 시작 전 A 선행 작업 정리 (§15). (4) 영상 저장 방식(로컬 폴더로 개발, 배포 저장소는 배포 전 확정)·로그인 방식·서비스 계정 키 전달 규칙 (§0, §10, §11). (5) 테스트 방식 — 샘플은 코드로 생성, 테스트 파일을 담당별로 분리, 상태전이 순수 함수 `check_transition` (§2, §3.4, §4, §8). (6) 비교 실험·특화 기능 검증 기록 (§8.5). (7) 임계값 파일을 C 소유로 분리, `.gitignore`의 서비스 계정 키 패턴 수정.

---

## 0. 개발 전 결정표 — 전항목 확정

| 항목 | 확정 결정 | 근거 |
|---|---|---|
| 백엔드/화면 | Python 3.11 + Streamlit 1.32 단일 앱 | 안정 버전, Firebase SDK 호환 |
| 인증/DB/배포 | Firebase Authentication / Cloud Firestore / JCloud `[과제 필수]` | 변경 불가 |
| 로그인 방식 | Streamlit 서버가 Firebase Auth REST API(`accounts:signInWithPassword`, 웹 API 키)로 이메일·비밀번호 로그인 → 받은 ID token을 Admin SDK로 검증 → Firestore `users/{uid}`에서 역할 조회 (§10.5) | Admin SDK만으로는 비밀번호 로그인을 할 수 없음 |
| 실제 영상 저장 | **`services/storage.py` 인터페이스**(§10.4) 뒤에 저장한다. 개발은 로컬 폴더(`STORAGE_DIR`), 배포 저장소는 배포 담당(A)이 배포 전에 **JCloud 영구 저장 공간 또는 Firebase Storage** 중 확정한다. 경로 규칙은 §3.2·`src/models.py` 헬퍼: 원본 `originals/{case_id}/{image_id}.dcm`(또는 `.png`), 표시용 `display/{case_id}/{image_id}.png`, 처리 결과 `processed/{case_id}/{run_id}.png` | 안내문은 두 방식을 모두 허용한다. Firebase Storage는 Blaze 요금제(결제 카드 등록)가 필요하므로 JCloud 영구 저장을 먼저 확인한다 |
| 영상 입력 | **DICOM(`.dcm`) 우선** + PNG/JPG/JPEG 허용, **25MB 이하**. 팀원 함수에 전달하는 배열은 **8-bit grayscale `np.ndarray` (H,W) uint8** 유지 (§3.1). 지원 형식과 DICOM 범위는 보고서에 명시 `[팀 합의안]` | 교수님 지시로 DICOM 지원 추가. 범위는 §3.5 |
| 원본 보관 | 원본 파일 절대 덮어쓰기 금지 `[과제 필수]` | 변경 불가 |
| 필수 영상처리 3종 | B: CLAHE / C: Gaussian / D: Median `[팀 합의안]` | 확정 |
| 화질 특화 기능 | C가 밝기·대비·흐림 점수 계산, A 등록 시 실행, C의 자동 점검 탭에서 결과 표시, D 재검토로 연결 | 확정 |
| AI 모델 `[과제 필수]` | **분할(segmentation)**. C가 공개 사전학습 모델(TorchXRayVision `chestx_det.PSPNet`, 추가 학습 없음)로 흉부 X-ray의 폐·심장을 찾고, 그 결과로 폐 잘림을 점검한다 (AI 촬영 점검). 자동 점검 탭과 영상 일괄 점검 화면에서 "영상 입력 → 추론 → 결과 표시". 정면 흉부 X-ray 전용이며 측면 영상 등은 "AI 점검 불가"로 표시한다 (§4) | 교수님 12/1 공지. 모델·데이터·좋은 사례·나쁜 사례·한계는 `docs/experiments/ai_capture_check.md` |
| UI↔기능 연결 | **A가 `app.py`, 공통 테마(`ui/style.py`), 탭 틀, 로그인·케이스 목록·영상 등록 화면 담당**; **B/C/D는 자기 함수 + 자기 탭 파일(`ui/*.py`) 내부 UI 담당**; UI 코드가 Firestore에 직접 쓰지 않고 `services/` 함수만 호출 | 디자인·테마 통일은 A가 틀로 보장 |
| UI 개발 방식 | A가 공통 레이아웃·탭 구조·스타일·개발 모드(§7.1)를 **팀원 시작 전에** 만든다; 각 탭 파일은 `render()` 함수 하나만 내보낸다; `app.py`·`ui/style.py` 변경은 A만 (필요하면 PR로 A에게 요청) | A 선행 작업 |
| ID 형식 | `case_id = "case_" + uuid4().hex`, `image_id = "img_" + uuid4().hex`, `run_id = "run_" + uuid4().hex`, `check_id = "qc_" + uuid4().hex` | 확정 |
| 저장 시간 | 모든 Firestore Timestamp는 **UTC 기준 서버 시간** (`SERVER_TIMESTAMP`); 화면 표시만 KST 변환 | 확정 |
| 검토 상태 | `registered` → `assigned` → `reviewing` → `completed`; 예외 `needs_review` | 확정 |
| 점검 결과 | `pass` / `needs_check`; 저장 계층 오류 시 `error`; **의학적 적합 판정 아님** | 확정 |
| 코드 리뷰 | 작업당 Issue → `아이디/기능명` 브랜치 → 커밋 → PR → **코드 PR은 다른 팀원 1명 리뷰**(계약·소유권 변경 PR도 1명 이상 Approve, 영향받는 팀원 전원에게 리뷰 요청·채팅 알림) → 병합 (상세: `docs/GIT_RULES.md`) | `[과제 필수]` |
| Python 환경 | Python 3.11.x, venv 사용 | 확정 |
| 의존성 버전 | `requirements.txt` 버전 고정 (아래 §12 참고) | 확정 |

**참고:** 점수나 품질 경계값은 과제 PDF에 정해져 있지 않다. 아래 수치는 **교육용 시연을 위한 임시 기본값**이며 실제 샘플로 조정 후 근거·한계를 보고서에 기록한다. `pass`는 **팀 기준상 경고 없음**만 뜻한다.

---

## 1. 공통 아키텍처와 실행 흐름

```text
[Streamlit 브라우저]
   ├─ Firebase 로그인/로그아웃 (Auth)
   └─ app.py  ← A: 화면 이동(목록 → 케이스 → 작업) + 공통 테마(ui/style.py); 작업 화면의 탭은 ui/*.py의 render()를 호출
       ├─ A: ui/login.py, ui/case_list.py, ui/case_view.py, ui/case_work.py, ui/register.py, ui/admin_users.py
       │    services/cases.py, services/storage.py, services/auth.py
       │    ├─ 영상 저장소(storage.py): 이미지 바이너리 원본/결과 (로컬 폴더 또는 Firebase Storage)
       │    └─ Cloud Firestore: 메타데이터/업무/처리 기록
       ├─ B: processing/clahe.py, processing/roi.py  + ui/viewer.py (뷰어·ROI 탭)
       ├─ C: processing/gaussian.py, quality/checker.py  + ui/quality_panel.py (자동 점검 탭)
       └─ D: processing/median.py, services/workflow.py, services/reports.py  + ui/workflow_panel.py (검토·이력 탭)
```

**UI 개발 원칙:**
- A가 `app.py` 탭 구조, 공통 스타일(`ui/style.py`), 개발 모드를 **팀원 시작 전에** 만든다.
- B/C/D는 각자 함수를 구현하고, **자기 탭 파일의 `render()`**를 채운다. 모든 화면은 `ui/style.py`의 공통 테마·헬퍼를 사용해 디자인을 통일한다 (탭 UI는 Day 3~4).
- `app.py`의 탭 구조·공통 레이아웃·`ui/style.py`는 **A만 수정**; B/C/D가 건드려야 할 경우 PR로 A에게 요청.
- 처리·계산 함수(`processing/`, `quality/`, `services/`)는 Streamlit을 직접 호출하지 않는다 (순수 로직만). Streamlit 호출은 `ui/` 파일에만 둔다.

### 실제 정상 시나리오 (팀 전체가 동일한 순서로 구현)

1. **로그인**: Firebase Auth ID token을 확인하고 역할 `registrar` / `reviewer` / `admin`을 읽는다.
2. **등록**: 등록 담당자가 모의 케이스의 `metadata`와 PNG/JPEG를 업로드 → A의 `save_case`가 원본을 영구 저장 → `case_id`, `image_id` 반환.
3. **자동 화질 점검**: `load_image(image_id)` → C의 `check_quality(gray, thresholds)` → 점검 결과를 `quality_checks`에 저장하고 케이스에 최신 점검 상태를 연결. **점검 실패해도 원본 등록은 보존**하고 UI에 오류를 표시.
4. **조회/뷰어**: 검색·필터로 케이스 선택 → 원본 표시, 줌/이동/초기화, 알고리즘 처리 전후 비교.
5. **ROI**: 선택한 사각형 좌표를 B의 `get_roi_stats`로 전달 → 통계·히스토그램 표시. **통계 대상이 원본인지 결과인지 UI에 명확히 표시**.
6. **검토 업무**: 배정 후 검토자가 점검 사유를 보고, 처리 결과와 메모를 기록하고 `needs_review` 또는 `completed`로 전환.
7. **재조회**: 새로고침/앱 재시작 후 원본, 결과, 알고리즘·설정, 점검·메모·상태 이력이 동일하게 조회됨.

**중요한 분리:** (a) CLAHE·Gaussian·Median은 **사용자가 선택하는 영상처리 알고리즘 3종**, (b) 밝기·대비·Laplacian 분산은 **자동 품질 점검을 위한 측정 지표**이다. 지표 3개를 필수 영상처리 알고리즘 3종으로 잘못 계산하지 않는다.

---

## 2. 폴더 및 파일 소유권 (오늘 그대로 생성)

```text
2026_2_PACS_TeamProject/
├── AGENTS.md                   # AI 도구 공통 작업 규칙 (CLAUDE.md가 이 파일을 가리킴)
├── CLAUDE.md
├── app.py                      # A: 탭 구조·공통 레이아웃 (각 탭의 render() 임포트)
├── requirements.txt            # 공통 의존성 (버전 고정 — §12 참고)
├── .gitignore
├── .env.example                # 변수 이름만; 실제 비밀정보 금지
├── README.md                   # A가 뼈대(설치·실행·테스트·Firebase 설정·시연 데이터·JCloud), 각자 자기 절을 추가
├── conftest.py                 # A: 공통 pytest 설정, 샘플 영상 fixture (코드로 생성 — §3.4)
├── .streamlit/
│   └── config.toml             # A: 공통 테마(색·폰트). secrets.toml은 커밋 금지
├── .github/
│   ├── ISSUE_TEMPLATE/         # feature.md, bug.md, contract-change.md
│   └── pull_request_template.md
├── docs/
│   ├── TEAM_CONTRACT.md        # 이 문서: 계약 바뀌면 이슈 + PR 필수
│   ├── GIT_RULES.md            # Git 최상위 규칙 + 팀원 GitHub 아이디 표
│   ├── DEV_PLAN.md
│   ├── TEST_PLAN.md
│   ├── experiments/            # 담당별 비교 실험·특화 기능 검증 기록 (§8.5)
│   └── assets/                 # 보고서용 다이어그램/안전한 샘플
├── src/
│   ├── __init__.py             # A: 각 하위 폴더에도 빈 __init__.py를 둔다 (import 오류 방지)
│   ├── models.py               # A 작성, 전원 리뷰: TypedDict/데이터 모델·Storage 경로 헬퍼
│   ├── dicom_io.py             # C: DICOM 판별·태그 추출·표시용 변환 (§3.1·§3.5)
│   ├── config.py               # A: 설정 (DEFAULT_THRESHOLDS는 quality/thresholds.py에서 import해 노출)
│   ├── errors.py               # A: 공통 예외
│   ├── services/
│   │   ├── firebase_client.py  # A: Firebase 초기화, get_db() (Firestore 공용 클라이언트)
│   │   ├── auth.py             # A: 로그인(login), 세션, 역할 확인(get_user_role)
│   │   ├── storage.py          # A: Storage 읽기/쓰기
│   │   ├── cases.py            # A: save/load/search
│   │   ├── workflow.py         # D: 배정/상태 전환
│   │   └── reports.py          # D: 메모/리포트/이력
│   ├── processing/
│   │   ├── clahe.py            # B
│   │   ├── roi.py              # B
│   │   ├── gaussian.py         # C
│   │   └── median.py           # D
│   ├── quality/
│   │   ├── thresholds.py       # C: DEFAULT_THRESHOLDS (임계값 보정은 C가 직접 수정)
│   │   └── checker.py          # C: 화질 판정 로직
│   ├── ai/
│   │   └── segment.py          # C: 흉부 X-ray 분할 모델 추론 + AI 촬영 점검(폐 잘림) (§4)
│   └── ui/
│       ├── style.py            # A: 공통 테마·공용 UI 헬퍼 (A만 수정)
│       ├── login.py            # A: 로그인 화면 + 비밀번호 변경 화면
│       ├── admin_users.py      # A: 사용자 관리 탭 (admin 전용, 가입 승인·역할·비활성화)
│       ├── case_list.py        # A: 케이스 목록 화면
│       ├── case_view.py        # A: 케이스 화면 (진행 단계·배정·검토 시작·삭제)
│       ├── case_work.py        # A: 작업 화면 머리 부분 (아래에 B·C·D 탭이 붙음)
│       ├── register.py         # A: 영상 등록 화면 (등록 → 자동 점검 호출 흐름)
│       ├── viewer.py           # B: 뷰어·ROI 탭 (처리 알고리즘 3종 호출 포함)
│       ├── quality_panel.py    # C: 자동 점검 결과 탭 (아래쪽에 AI 촬영 점검 구역)
│       ├── batch_check.py      # C: 영상 일괄 점검 화면 (여러 장 → 화질 점검 + AI 촬영 점검 → 결과 표)
│       └── workflow_panel.py   # D: 검토·이력 탭
├── tests/                      # 담당별 파일로 분리 (여러 명이 같은 파일을 고치지 않게)
│   ├── test_clahe.py           # B
│   ├── test_roi.py             # B
│   ├── test_gaussian.py        # C
│   ├── test_quality.py         # C
│   ├── test_ai_segment.py      # C (모델 없이 도는 규칙 테스트 + LIDC·모델이 있을 때만 도는 실제 모델 테스트)
│   ├── test_batch_check.py     # C
│   ├── test_median.py          # D
│   ├── test_workflow.py        # D (check_transition 전수 + DB 래퍼)
│   ├── test_cases.py           # A
│   ├── test_auth.py            # A (비로그인·권한 없음 거절)
│   └── test_integration.py     # A 총괄, 전원 참여
└── sample_data/
    ├── README.md               # 공개·가상 영상 출처/라이선스; 민감정보 금지
    ├── generate_samples.py     # C: 합성 샘플 생성 (생성물 PNG는 커밋 안 함 — §9.2)
    ├── download_lidc.py        # C: LIDC-IDRI DICOM 샘플 다운로드 (§3.4)
    ├── normal.png
    ├── dark.png
    ├── bright.png
    ├── low_contrast.png
    ├── blur.png
    ├── gaussian_noise.png
    ├── salt_pepper.png
    └── invalid.txt
```

**규칙:**
- 다른 사람 소유 파일을 변경해야 하면 PR 설명에 이유와 영향을 기록하고 해당 담당자에게 알린다. 공통 스키마(`models.py`)와 계약 문서는 어느 한 사람의 독단으로 바꾸지 않는다.
- `ui/` 안에서는 **자기 탭 파일만** 수정한다. `ui/style.py`, `app.py`, A의 화면 파일은 A만 수정한다.
- 탭 파일은 `render()` 함수 하나만 외부에 내보내고, 다른 탭 파일을 직접 임포트하지 않는다. 탭끼리 값을 주고받을 때는 `st.session_state` 키(§7)로만 한다.

---

## 3. 팀원 간 공유 데이터 형식 — 바꾸지 말 것

### 3.1 공통 Python 이미지 규격 `[팀 합의안]`

```python
import numpy as np

# 함수에 전달하는 gray의 규격:
# type: numpy.ndarray
# shape: (height, width)  # 2차원만 허용
# dtype: np.uint8         # 0~255
# 0 = 검정, 255 = 흰색
# 1채널 grayscale; RGB/BGR은 파일을 읽을 때 한 번만 변환
# 최소 크기: 32 x 32 픽셀 (팀 시연 가이드)
```

- 함수의 결과 영상도 **입력과 같은 `(H,W), uint8`**, 특별히 다른 출력 형식을 정의한 경우에만 예외.
- 원본 배열 수정 금지: `out = gray.copy()` 또는 OpenCV가 새 배열을 반환하도록 구현.
- 영상 업로드 제한: **25 MB 이하** (DICOM 한 검사가 약 16MB), 확장자와 실제 디코딩 결과 동시 검사; 잘못된 파일이면 명확한 오류. 허용 확장자: `.dcm` `.png` `.jpg` `.jpeg`.
- **DICOM 입력:** `.dcm`은 `src/dicom_io.py`가 입구에서 위 규격(`uint8 (H,W)`)으로 바꾼다. 변환은 픽셀값의 **1~99 백분위 구간을 0~255로 펼치는 방식**이고, 파일에 적힌 `WindowCenter`/`WindowWidth`는 **쓰지 않는다** (공개 데이터에 잘못된 값이 들어 있어 화면이 흰색으로 포화된다 — `sample_data/README.md` 참고). 따라서 **B·C·D 함수는 입력이 DICOM인지 PNG인지 알 필요가 없다.**
- **이미지 방향:** Python/OpenCV 배열의 좌표 원점은 **왼쪽 위 `(x=0,y=0)`**, `x`는 오른쪽, `y`는 아래쪽. Streamlit UI 좌표를 원본 해상도로 역변환해 ROI에 전달.
- 히스토그램은 **256개 bin**으로 고정, 결과가 JSON/Firestore에 저장될 때는 `list[int]`로 바꾼다.
- `np.ndarray`와 바이너리는 **Firestore에 직접 저장하지 않음**.

### 3.2 ID, 타임스탬프, JSON 저장 규칙

| 키 | 자료형 | 생성 방법 | 예시 |
|---|---|---|---|
| `case_id` | `str` | `"case_" + uuid.uuid4().hex` | `case_7b1c3f...` |
| `image_id` | `str` | `"img_" + uuid.uuid4().hex` | `img_8d02a1...` |
| `run_id` | `str` | `"run_" + uuid.uuid4().hex` | `run_61ab9c...` |
| `check_id` | `str` | `"qc_" + uuid.uuid4().hex` | `qc_a94e7b...` |
| `note_id` | `str` | `"note_" + uuid.uuid4().hex` | `note_3c18...` |
| `event_id` | `str` | `"evt_" + uuid.uuid4().hex` | `evt_f20d...` |
| `uid` | `str` | Firebase UID (검증된 세션에서) | Firebase 자동 생성 |
| `created_at`, `updated_at` | Firestore SERVER_TIMESTAMP (UTC) | `firestore.SERVER_TIMESTAMP` | 자동 |
| 경로 | `str` | `originals/{case_id}/{image_id}.dcm` · `display/{case_id}/{image_id}.png` | `src/models.py`의 경로 헬퍼를 쓴다. 파일은 영상 저장소, 경로는 Firestore |
| `schema_version` | `int` | 상수 `1` | `1` |

**UUID 생성 표준 코드:**
```python
import uuid

def new_id(prefix: str) -> str:
    return f"{prefix}{uuid.uuid4().hex}"

# 사용 예
case_id  = new_id("case_")   # "case_7b1c3f8a..."
image_id = new_id("img_")    # "img_8d02a1..."
run_id   = new_id("run_")    # "run_61ab9c..."
check_id = new_id("qc_")     # "qc_a94e7b..."
```

### 3.3 `metadata` 표준 — A에 넘기는 입력

```python
metadata = {
    "case_label": "LIDC-IDRI-0001",   # 화면용 모의 케이스 ID, 필수
    "exam_type": "X-ray",             # X-ray / CT / MRI / Other (시연용 분류)
    "description": "CHEST",           # 선택, 없으면 ""
    "registered_by": "firebase-uid",  # 로그인 사용자 UID, 서버에서 검증
}
```

- **DICOM 업로드 시 `dicom_io.read_tags()`가 위 값을 자동으로 채운다.** `PatientID` → `case_label`, `Modality` → `exam_type`, `SeriesDescription` 또는 `BodyPartExamined` → `description`. 사용자는 등록 화면에서 고칠 수 있다. 매핑: `DX`·`CR` → `X-ray`, `CT` → `CT`, `MR` → `MRI`, 그 외 → `Other`.
- 비식별 공개 데이터는 환자 이름·성별·나이가 **빈 값**이고 촬영 방향 태그는 **아예 없다.** 없는 값은 빈 문자열로 두고 화면에서 처리한다. 검사일(`StudyDate`)도 비식별용 고정값이므로 등록일은 업로드 시각으로 따로 생성한다.
- 환자 실명·주민번호 등 **실제 개인정보는 금지**. `case_label`은 화면 표시용이며 고유한 DB 키가 아님.
- 파일명·길이·크기·등록시각은 클라이언트를 신뢰하지 않고 A가 실제 파일에서 생성·검증한다.
- `image_bytes`에는 **업로드된 파일 자체의 bytes**(`.dcm`·PNG·JPEG)를 넘김. `np.ndarray.tobytes()`와 혼동하지 않는다.

### 3.4 테스트용 샘플 영상 — 커밋하지 않고 각자 만든다

- 샘플 PNG는 커밋하지 않으므로(§9.2), 테스트가 PNG 파일을 읽으면 새로 clone한 팀원은 전부 실패한다.
- C가 `sample_data/generate_samples.py`에 `make_samples(seed=0) -> dict[str, np.ndarray]`를 만들고, 루트 `conftest.py`의 fixture가 이 함수를 호출한다. 파일 저장 기능(`python sample_data/generate_samples.py`)은 시연·개발 모드 화면 확인용이다.
- 난수는 `seed`를 고정해 같은 영상이 재현되게 한다.
- **DICOM 샘플:** 합성 영상으로는 태그 추출과 16비트 변환을 검증할 수 없다. `python sample_data/download_lidc.py`로 LIDC-IDRI 흉부 X-ray 10케이스를 `dicom_data/`에 받는다 (`.gitignore` 처리). 출처·라이선스·태그 특성은 `sample_data/README.md`에 정리돼 있다.
- 생성·다운로드 **방식의 세부는 C 재량**이다. 위 두 진입점(`make_samples()`, `download_lidc.py`)만 유지하면 계약 변경 없이 바꿀 수 있다.

### 3.5 DICOM 지원 범위 `[팀 합의안]`

과제 안내문은 DICOM 범위를 **보고서에 명시**하도록 요구한다 (01·04쪽). 이번 학기 범위는 아래와 같다.

| | 내용 |
|---|---|
| ✅ 구현 | `.dcm` 업로드, 태그 자동 추출로 등록 폼 입력, **원본 `.dcm` 보관**, 표시용 변환 |
| ❌ 범위 밖 | 뷰어 밝기·대비 조절(Window/Level), 3D·MPR, DICOM 네트워크 통신(C-STORE 등), 적합성 선언서 |

**원본을 PNG로 대체하지 않는다.** 저장소에는 `.dcm` 원본이 남고, 표시용 PNG는 원본에서 다시
만들 수 있는 파생물이다. 화면에 띄우려면 8-bit 변환을 거쳐야 하므로(모니터 한계) 변환 자체는
모든 뷰어가 하는 일이며, 여기서 금지하는 것은 *원본을 버리고 PNG만 남기는 것*이다.

범위 밖 항목은 필수 구성이 아니므로, 개발이 끝난 뒤 여유가 생기면 추가한다
(`docs/DEV_PLAN.md`의 🟢 여유 작업). 원본을 보관하므로 나중에 붙여도 구조는 바뀌지 않는다.

---

## 4. 팀원 간 함수 계약(API) — 이 시그니처로 구현

> 함수에 변경이 필요하면 **먼저 `docs/TEAM_CONTRACT.md` 수정 PR → 영향받는 팀원에게 알리고 1명 이상 승인 → 실제 코드 변경**. 아래 서명에서 `...`는 사용하지 않고 명시된 이름을 쓴다. 기본 설정값도 문서와 코드가 동일해야 한다.

### A: 케이스·영상 저장/조회 (공통 기반)

```python
def save_case(metadata: dict, image_bytes: bytes) -> tuple[str, str]:
    """원본을 영상 저장소(storage.py)에 보존하고 Firestore 케이스·영상 생성.
    반환: (case_id, image_id); 실패 시 AppError 계열 예외.
    권한: registrar 또는 admin.
    중복 등록 방지: image_bytes의 SHA-256을 images.file_hash로 저장하고, 같은 값의 원본(kind=original)이
      이미 있으면 업로드 전에 ValidationError("이미 등록된 영상입니다 ..."). 누가 올렸든 막되,
      다른 사람 케이스 정보(케이스 이름 등)는 메시지에 넣지 않는다. 삭제된 케이스의 영상은 다시 등록할 수 있다.
    Storage 업로드 성공 후 Firestore 기록 실패 시:
      - Storage 파일 삭제 시도 후 StorageError 발생
      - 삭제 실패 시 고아 파일 경로를 로그에 기록하고 StorageError 발생
    """

def delete_case(case_id: str, *, actor_uid: str) -> None:
    """접수(registered) 상태 케이스를 하드 삭제한다 (v2.7).
    권한: 등록자 본인(registrar) 또는 admin. 그 외 PermissionDeniedError, 없는 케이스 NotFoundError,
    registered가 아니면(배정된 뒤) StateConflictError, 저장소 오류 StorageError.
    지우는 것: cases 문서, 그 케이스의 images·quality_checks·ai_checks(v2.10)·processing_runs 문서, 원본·표시용·처리 결과 파일.
    Firestore 문서를 먼저 지우고 파일은 그다음에 지운다. 파일 삭제가 실패하면 고아 파일 정책(아래)을 따른다.
    """

def load_case(case_id: str, *, actor_uid: str) -> dict:
    """케이스 메타데이터/상태/최근 점검 요약 포함 dict; 없으면 NotFoundError.
    actor_uid의 역할로 §6.1 조회 범위를 검사한다. 범위 밖 케이스면 PermissionDeniedError.
    """

def load_image(image_id: str) -> np.ndarray:
    """Storage 파일을 디코딩하여 (H,W) uint8 grayscale로 반환."""

def search_cases(query: str = "", status: str | None = None, *, actor_uid: str) -> list[dict]:
    """actor_uid의 권한 범위 내 케이스 목록, 등록일 내림차순.
    registrar: 본인 등록 케이스만
    reviewer: 본인 배정 케이스만
    admin: 전체
    """

def save_processing_run(image_id: str, algorithm: str, params: dict,
                        processed_gray: np.ndarray, actor_uid: str,
                        roi: dict | None = None) -> str:
    """결과 파일 Storage 저장 + processing_runs Firestore 기록; 반환: run_id."""

def get_processing_runs(image_id: str) -> list[dict]:
    """run 이력을 최신순 반환."""

def save_quality_check(image_id: str, result: dict, actor_uid: str | None = None) -> str:
    """C의 result를 검증하고 Firestore quality_checks에 저장.
    cases/{case_id}.latest_check_id, latest_quality_status도 동시 업데이트.
    반환: check_id.
    """

def save_ai_check(image_id: str, capture: dict, model: dict, actor_uid: str | None = None) -> str:
    """AI 촬영 점검 결과를 Firestore ai_checks에 저장한다 (v2.10).
    capture: C의 check_capture() 반환값 ('status'/'reasons'/'clipped_sides'/'border_touch'),
    model: segment_chest() 반환값의 'model' dict (model_name·segment_version 등, 문자열·숫자만 저장).
    마스크(np.ndarray)는 저장하지 않는다. cases/{case_id}.latest_ai_check_id, latest_ai_status도 동시 업데이트.
    status가 'pass'/'review'/'unavailable'이 아니거나 형식이 틀리면 ValidationError, 없는 영상 NotFoundError,
    저장 실패 StorageError. actor_uid=None은 등록 직후 시스템 자동 점검 (save_quality_check와 같은 규칙).
    반환: ai_check_id ("ai_" + uuid4().hex).
    """
```

**A의 공용 기반 (B/C/D가 호출):**

```python
# src/services/firebase_client.py
def get_db(): ...   # Firestore 클라이언트. Firebase 초기화는 한 번만 수행 (§11.3)

# src/services/auth.py
def login(email: str, password: str) -> dict:
    """Firebase Auth REST 로그인(§10.5). 반환 {'uid','role','display_name','id_token','must_change_password'};
    실패하면 PermissionDeniedError (원인은 구분하지 않는 일반 메시지).
    must_change_password=True(관리자가 만든 임시 비밀번호)면 화면은 비밀번호 변경 화면만 보여 준다 (v2.8)."""

def get_user_role(uid: str) -> str:
    """users/{uid}.role ('registrar'/'reviewer'/'admin'); 문서가 없거나 active가 false면 PermissionDeniedError."""

# ── 계정 관리 (v2.8: 가입 신청 대신 관리자가 계정을 만든다) ──
def create_user(email: str, display_name: str, role: str, temp_password: str, *, actor_uid: str) -> str:
    """admin만. 서버(Admin SDK)가 Firebase Auth 계정을 만들고 users/{uid}를
    (role, active=True, must_change_password=True)로 저장한 뒤 uid 반환.
    이메일 형식·이름 1~40자·모르는 역할·임시 비밀번호 8자 미만·이미 있는 이메일 → ValidationError.
    admin이 아니면 PermissionDeniedError. 비밀번호는 저장·로그하지 않는다 (Firebase Auth에만 전달)."""

def reset_password(uid: str, temp_password: str, *, actor_uid: str) -> None:
    """admin만. 비밀번호를 잊은 직원의 비밀번호를 **같은 UID 그대로** 임시 비밀번호로 바꾸고
    must_change_password=True로 저장한다 (다음 로그인 때 본인이 다시 바꾼다).
    UID가 유지되므로 등록·배정 케이스와 이력 연결이 그대로다. 임시 비밀번호 8자 미만 → ValidationError,
    없는 uid → NotFoundError, admin이 아니면 PermissionDeniedError. 비밀번호는 저장·로그하지 않는다."""

def delete_user(uid: str, *, actor_uid: str) -> None:
    """admin만. **업무 기록이 하나도 없는 계정**(잘못 만든 계정 등)만 Firebase Auth 계정과 users/{uid} 문서를 지운다.
    기록 확인: cases.registered_by·cases.assigned_reviewer_uid·case_events.actor_uid·review_notes.author_uid·
    reports.author_uid·processing_runs.actor_uid·quality_checks.actor_uid 중 하나라도 이 uid면 ValidationError
    ("기록이 있는 계정은 삭제할 수 없습니다. 비활성화를 쓰세요"). 자기 자신 → ValidationError, 없는 uid → NotFoundError.
    따라서 삭제된 UID가 업무 기록에 남지 않고, B·C·D 화면에 따로 표시 처리가 필요 없다.
    퇴사자는 삭제하지 않고 set_user_access(active=False)로 비활성화한다 (기록·이름 유지)."""

def change_password(uid: str, current_password: str, new_password: str) -> None:
    """본인만(화면이 로그인한 uid를 넘긴다). 현재 비밀번호를 Firebase로 다시 확인한 뒤 새 비밀번호로 바꾸고
    must_change_password=False로 저장한다. 현재 비밀번호 틀림 → PermissionDeniedError,
    새 비밀번호 8자 미만·현재와 같음 → ValidationError."""

def list_users(*, actor_uid: str) -> list[dict]:
    """admin만. [{'uid','email','display_name','role','active','must_change_password','created_at'}] — 이름순.
    admin이 아니면 PermissionDeniedError."""

def set_user_access(uid: str, role: str, active: bool, *, actor_uid: str) -> None:
    """admin만 역할 변경·비활성화·다시 사용. role은 'registrar'/'reviewer'/'admin'.
    모르는 역할, 관리자가 자기 자신을 비활성화하거나 admin 역할을 빼는 것 → ValidationError.
    없는 uid → NotFoundError."""

# src/services/storage.py  (인터페이스는 §10.4)
def upload_image(path: str, image_bytes: bytes, content_type: str = "image/png") -> str: ...
def download_image(path: str) -> bytes: ...
def delete_image(path: str) -> None: ...
```

**A와 C의 조율:** C는 `check_quality()`에서 **순수 계산만 수행**(Firestore 직접 접근 금지), A가 `save_quality_check()`로 영구 저장한다. 화질 측정으로 원본 저장 전체가 실패하게 만들지 않는다.

**고아 파일 정리 정책:**
- Storage 업로드 성공 후 Firestore 기록 실패 → Storage 파일 즉시 삭제 시도
- 삭제도 실패 → 고아 경로를 `orphan_files` 로컬 로그에 기록 (민감정보 제외)
- 재시작 시 `orphan_files` 로그 확인 후 수동 삭제

### B: CLAHE + ROI

```python
def apply_clahe(gray: np.ndarray, clip_limit: float = 2.0,
                tile_grid_size: tuple[int, int] = (8, 8)) -> np.ndarray:
    """uint8 grayscale 반환. clip_limit > 0, tile_grid_size 각 정수 >= 1."""

def get_roi_stats(gray: np.ndarray, roi: dict) -> dict:
    """roi={'x':int,'y':int,'width':int,'height':int};
    반환 {'roi': roi, 'mean':float, 'variance':float,
          'std':float, 'min':int, 'max':int,
          'histogram':list[int], 'pixel_count':int}.
    유효하지 않거나 영역 밖이면 ValidationError.
    """
```

- ROI 경계는 반열림 구간 `gray[y:y+height, x:x+width]`; `width > 0`, `height > 0`, 영상 범위 이내.
- ROI 통계는 **모집단 분산(`ddof=0`)**으로 통일; 평균/분산은 픽셀값 그대로 계산.
- CLAHE는 OpenCV `cv2.createCLAHE(clipLimit=..., tileGridSize=...)` 이용.

### C: Gaussian + 품질 자동 점검

```python
def apply_gaussian(gray: np.ndarray, kernel_size: int = 5,
                   sigma: float = 0.0) -> np.ndarray:
    """kernel_size는 양의 홀수, sigma >= 0, uint8 grayscale 반환."""

def check_quality(gray: np.ndarray, thresholds: dict) -> dict:
    """밝기/대비/흐림 기초 지표 측정 후 팀 규칙에 따라 판정.
    결과는 아래 표준 결과 dict 형식을 정확히 따름.
    외부 DB/API 쓰기 없음. 재현 가능해야 함.
    """
```

#### DICOM 읽기·변환 (`src/dicom_io.py`)

이 파일만 DICOM 형식을 안다. 다른 모듈은 여기서 나온 `uint8` 배열만 쓴다 (§3.1·§3.5).

```python
def is_dicom(data: bytes) -> bool:
    """data가 DICOM이면 True. 어떤 입력에도 예외를 내지 않는다.
    판별 기준: 128바이트 preamble 뒤의 'DICM' 매직 바이트.
    """

def read_tags(data: bytes) -> dict:
    """§3.3의 metadata dict를 반환하고, 'dicom' 키에 modality/body_part/
    manufacturer/rows/cols/bits_stored를 담는다.
    없는 태그와 빈 값을 모두 처리한다 (문자열은 "", 숫자는 0). 읽기 실패로
    예외를 내지 않는다. DICOM이 아니면 ValidationError.
    """

def to_gray(data: bytes) -> np.ndarray:
    """표시용 (H,W) uint8 grayscale 반환.
    RescaleSlope/Intercept 적용 → 1~99 백분위를 0~255로 펼침 →
    MONOCHROME1이면 반전. 파일의 WindowCenter/Width는 쓰지 않는다 (§3.1).
    픽셀 데이터가 없거나 2차원이 아니면 ValidationError.
    """
```

#### `thresholds` 표준

**수치는 `src/quality/thresholds.py`의 `DEFAULT_THRESHOLDS`가 단일 출처다** (C 소유. `src/config.py`는 import해서 노출만 한다). 아래 **키 이름과 자료형은 고정**이고, **값과 `version` 문자열은 C가 샘플로 보정하며 계약 변경 없이 바꾼다.**

| 키 | 자료형 | 의미 |
|---|---|---|
| `brightness_min` / `brightness_max` | `float` | 평균 밝기 하한 / 상한 → `too_dark` / `too_bright` |
| `contrast_std_min` | `float` | 표준편차 하한 → `low_contrast` |
| `laplacian_var_min` | `float` | Laplacian 분산 하한 → `possibly_blurry` |
| `version` | `str` | 임계값 세트 식별자. 보정할 때마다 올린다 (예: `demo-v1` → `demo-v2`) |

보정 근거와 한계는 `docs/experiments/`에 기록한다 (§8.5).

**구현 식:** `mean = np.mean(gray)`, `std = np.std(gray)`, `laplacian_var = cv2.Laplacian(small, cv2.CV_64F).var()`. 단위는 **8-bit grayscale 기준**.

- `small`: 영상의 긴 변이 **512px보다 크면 긴 변을 512px로 축소**(`cv2.INTER_AREA`, 가로세로 비율 유지)한 영상, **512px 이하면 `gray` 그대로** (확대하지 않음). 밝기 평균·표준편차는 축소하지 않은 `gray`에서 잰다.
- 이유: 원본 해상도(약 2000px)의 Laplacian 분산은 필름의 미세한 잡음에 반응해, 흐린 영상에 약한 잡음만 섞여도 선명하게 나오고 크기가 다른 영상끼리 같은 기준을 쓸 수 없다. 화면에 보이는 크기에서 재면 사람이 느끼는 흐림과 맞는다. 작은 영상을 확대하면 확대 과정에서 값이 크게 떨어지므로 확대하지 않는다. 비교 실험은 이슈 #28, 기록은 `docs/experiments/`.

#### `check_quality` 반환값 표준

```python
{
    "status": "needs_check",     # 'pass' / 'needs_check'
    "metrics": {
        "brightness_mean": 42.8,
        "contrast_std": 29.4,
        "laplacian_variance": 50.2,
    },
    "reasons": ["too_dark", "low_contrast", "possibly_blurry"],
    "thresholds": {
        "brightness_min": 50.0, "brightness_max": 205.0,
        "contrast_std_min": 35.0, "laplacian_var_min": 65.0,
        "version": "demo-v2"
    },
    "checker_version": "1.1.0",
}
```

- `reasons` 순서: **`too_dark`/`too_bright` → `low_contrast` → `possibly_blurry`**. 경고 없으면 빈 리스트 + `pass`.
- 표시 메시지는 UI에서 코드→한글 매핑: `too_dark`=어두움, `too_bright`=너무 밝음, `low_contrast`=낮은 대비, `possibly_blurry`=흐림 의심.
- `status`가 `pass`여도 **진단 가능/재촬영 불필요를 보장하지 않음**.
- **DICOM 입력의 한계:** `to_gray`가 1~99 백분위를 0~255로 펼치므로(§3.1) 노출이 잘못된 DICOM도 밝기·대비가 정상 범위로 맞춰진다. 그래서 DICOM에서는 `too_dark`·`too_bright`·`low_contrast`가 거의 나오지 않고, 이 세 사유는 주로 PNG/JPEG 업로드에서 의미가 있다. 자동 점검 탭과 보고서에 이 한계를 표시한다.

#### AI 분할·촬영 점검 (`src/ai/segment.py`, v2.9)

공개 사전학습 분할 모델(TorchXRayVision `chestx_det.PSPNet`)로 흉부 X-ray의 구조 14개를 찾고, 폐 마스크가 영상 경계에 닿는지로 **폐 잘림**을 점검한다. 설정(입력 크기·확률 기준·신뢰도 기준·잘림 기준)은 이 파일의 `CONFIG`가 단일 출처이고, 값과 `SEGMENT_VERSION`은 C가 실험으로 보정하며 계약 변경 없이 바꾼다 (근거는 `docs/experiments/ai_capture_check.md`).

```python
def is_available() -> bool:
    """torch·torchxrayvision이 설치되어 있으면 True. 화면은 False일 때 안내 문구만 보여 준다."""

def segment_chest(gray: np.ndarray) -> dict:
    """§3.1 규격 영상 → 구조 14개의 마스크. 입력은 수정하지 않는다. 같은 영상에는 항상 같은 결과.
    잘못된 영상은 ValidationError, 모델을 쓸 수 없으면(라이브러리·모델 파일 없음) NotFoundError.
    """

def check_capture(result: dict) -> dict:
    """segment_chest 결과 → 촬영 점검 결과. 외부 DB/API 쓰기 없음."""

def draw_overlay(gray: np.ndarray, masks: dict, structures=None, thickness=None) -> np.ndarray:
    """원본 위에 구조 윤곽선을 그린 (H,W,3) uint8 RGB 영상 (§3.1의 출력 형식 예외). 기본은 양쪽 폐와 심장."""
```

```python
# segment_chest 반환값
{
    "masks": {"Left Lung": <(H,W) bool>, "Right Lung": ..., "Heart": ..., ...},  # 구조 14개, 원본 크기
    "area_fraction": {"Left Lung": 0.137, ...},     # 마스크 면적 / 영상 면적
    "confidence": "ok",                            # 'ok' / 'low' (폐나 심장을 거의 찾지 못함)
    "confidence_reasons": [],
    "model": {"model_name": "chestx-det-pspnet", "segment_version": "1.0.0", ...},
}

# check_capture 반환값
{
    "status": "review",                            # 'pass' / 'review' / 'unavailable'
    "reasons": ["폐가 영상 아래쪽에서 잘렸을 수 있습니다."],
    "clipped_sides": ["bottom"],                    # top → bottom → left → right 순서
    "border_touch": {"top": 0.0, "bottom": 0.41, "left": 0.0, "right": 0.0},
}
```

- `unavailable`: 모델이 폐나 심장을 찾지 못했다 (`confidence`가 `low`). 폐 잘림을 판단하지 않는다. 화면 표시는 "AI 점검 불가".
- `review`: 폐가 영상 경계에 닿아 있다. 화면 표시는 "확인 필요". 화질 점검의 `needs_check`, 업무 상태 `needs_review`와 다른 값이다.
- `pass`: 위 둘에 걸리지 않았다. **영상이 좋다거나 진단할 수 있다는 판정이 아니다.**
- **대상과 한계:** 정면 흉부 X-ray로 학습된 모델이다. 측면 영상, 뼈 강조 영상, 흉부가 아닌 영상은 `unavailable`로 넘기고 모델의 한계로 보고서에 적는다.
- **저장:** `masks`는 `np.ndarray`라 Firestore에 넣지 않는다 (§3.1). v2.10부터 `check_capture` 결과와 모델 정보만 A의 `save_ai_check`로 `ai_checks`에 저장한다 (`quality_checks`와 섞지 않는다).
- **무거운 import:** `torch`·`torchxrayvision`은 추론할 때만 불러온다. 모델은 프로세스에서 한 번만 불러오고, 추론은 한 번에 하나씩 실행한다 (서버 메모리).

### D: Median + 업무 상태 전환

```python
def apply_median(gray: np.ndarray, kernel_size: int = 5) -> np.ndarray:
    """kernel_size는 3 이상의 홀수. uint8 grayscale 반환."""

def transition_case(case_id: str, action: str,
                    actor_uid: str, note: str = "") -> dict:
    """로그인 사용자 역할·담당자·현재 상태/허용 전이 검사 후
    Firestore 트랜잭션으로 상태 및 event 이력 저장.
    반환: 변경 후 케이스 dict; 실패 시 PermissionDeniedError 또는 StateConflictError.
    """

def assign_case(case_id: str, reviewer_uid: str, actor_uid: str) -> dict:
    """admin만 배정 가능; registered → assigned 처리 및 이벤트 저장."""

def add_review_note(case_id: str, image_id: str,
                    actor_uid: str, content: str,
                    run_id: str | None = None) -> str:
    """메모 저장; 반환 note_id. 빈 메모 금지, 대상 케이스와 이미지 관계 확인."""

def get_case_history(case_id: str, *, actor_uid: str) -> list[dict]:
    """요청자의 활성 상태·역할·케이스 조회 범위를 검사한 뒤
    업무 이벤트/메모/처리 기록을 조회 가능한 형태로 반환."""
```

**호출 예:** `transition_case(case_id, "start_review", uid)`, `transition_case(case_id, "request_recheck", uid, "낮은 대비 확인 요청")`, `get_case_history(case_id, actor_uid=uid)`.

**상태 규칙은 DB 없는 순수 함수로 분리한다 (Firebase 키 없이 단위 테스트):**

```python
def check_transition(current_status: str, action: str, actor_role: str,
                     is_assigned_reviewer: bool, note: str = "",
                     has_note_or_report: bool = False) -> str:
    """§6.2 표를 그대로 구현한다. 허용이면 다음 status를 반환한다.
    역할·담당 위반 → PermissionDeniedError,
    표에 없는 전이 또는 complete_review 조건(메모·리포트 1개 이상) 미충족 → StateConflictError,
    request_recheck의 사유(note)가 비어 있음 → ValidationError.
    """
```

`transition_case`는 `get_db()`로 현재 상태·사용자 역할·배정 여부를 읽어 `check_transition`을 호출하고, 결과를 트랜잭션으로 저장한다. `test_workflow.py`는 `check_transition`의 허용·금지 조합을 전수 검사한다.

### 공통 예외 계약

```python
# src/errors.py
class AppError(Exception): ...
class ValidationError(AppError): ...
class NotFoundError(AppError): ...
class PermissionDeniedError(AppError): ...
class StateConflictError(AppError): ...
class StorageError(AppError): ...
```

- 처리 함수 잘못된 파라미터 → `ValidationError`
- 이미지/케이스 없음 → `NotFoundError`
- 권한 실패 → `PermissionDeniedError`
- Storage/DB 오류 → `StorageError`
- UI는 `try/except AppError`로 사용자에게 한국어 안내; 예상 못 한 오류는 **로그에 상세 기록, UI에는 민감정보 없는 일반 메시지**.
- Firebase 자격증명, 토큰, 환경변수 값은 로그에 출력 금지.

---

## 5. Cloud Firestore 공통 스키마 v1.0

Firestore는 **업무 데이터**, Storage는 **실제 영상 파일**.

| 컬렉션/문서 | 주요 필드 | 작성/변경 담당 |
|---|---|---|
| `users/{uid}` | `display_name`, `email`, `role` (`registrar`/`reviewer`/`admin`), `active`, `must_change_password` (관리자가 만든 임시 비밀번호면 true, 본인이 바꾸면 false — v2.8), `created_at` | A (관리자가 생성·변경·삭제, 본인은 비밀번호만) |
| `cases/{case_id}` | `schema_version`, `case_label`, `exam_type`, `description`, `status`, `assigned_reviewer_uid`, `registered_by`, `created_at`, `updated_at`, `latest_check_id`, `latest_quality_status`, `latest_ai_check_id`, `latest_ai_status` (`pass`/`review`/`unavailable`, 점검 전 `null` — v2.10) | A 작성, D 상태 변경 |
| `images/{image_id}` | `case_id`, `kind` (`original`/`processed`), `parent_image_id`, `storage_path`, `display_path`, `source_format` (`dicom`/`png`), `dicom` (modality·body_part·manufacturer·rows·cols·bits_stored), `mime_type`, `width`, `height`, `byte_size`, `file_hash` (원본 파일 SHA-256 16진수, 중복 등록 확인용 — v2.7, 이전 문서에는 없을 수 있음), `uploaded_by`, `created_at` | A |
| `processing_runs/{run_id}` | `case_id`, `source_image_id`, `result_image_id`, `algorithm`, `algorithm_version`, `params`, `roi`, `actor_uid`, `created_at` | A 저장, B/C/D 값 공급 |
| `quality_checks/{check_id}` | `case_id`, `image_id`, `status`, `metrics`, `reasons`, `thresholds`, `checker_version`, `actor_uid`, `created_at` | C 계산, A 저장 |
| `ai_checks/{ai_check_id}` | `case_id`, `image_id`, `status` (`pass`/`review`/`unavailable`), `reasons`, `clipped_sides`, `border_touch`, `model` (model_name·segment_version 등), `actor_uid`, `created_at` — v2.10, 마스크 없음 | C 계산, A 저장 |
| `review_notes/{note_id}` | `case_id`, `image_id`, `run_id`, `content`, `author_uid`, `created_at` | D |
| `case_events/{event_id}` | `case_id`, `action`, `from_status`, `to_status`, `actor_uid`, `note`, `created_at` | D |
| `reports/{report_id}` | `case_id`, `summary`, `author_uid`, `created_at`, `linked_run_ids`, `linked_check_ids` | D |

**예시 케이스 문서**

```json
{
  "schema_version": 1,
  "case_label": "DEMO-001",
  "exam_type": "X-ray",
  "description": "모의 흉부 영상",
  "status": "registered",
  "assigned_reviewer_uid": null,
  "registered_by": "uid_registrar_1",
  "latest_check_id": "qc_abc123",
  "latest_quality_status": "needs_check"
}
```

- **`latest_quality_status`와 `status`는 서로 다른 값.** `status`는 *업무 진행 상황*, `latest_quality_status`는 *자동 화질 점검 결과*. 절대 혼용하지 않는다. `latest_ai_status`(AI 촬영 점검, v2.10)도 별개의 값이다.
- 컬렉션 간 참조는 문자열 ID. 하드 삭제는 **접수(`registered`) 상태 케이스만** `delete_case`로 한다 (v2.7). 배정된 뒤에는 이력·메모·리포트(D)가 생기므로 삭제하지 않는다.
- Storage 경로는 `src/models.py`의 헬퍼로 만든다: 원본 `originals/{case_id}/{image_id}.dcm`, 표시용 `display/{case_id}/{image_id}.png`, 처리 결과 `processed/{case_id}/{run_id}.png`.
- **표시용 이미지는 원본에서 다시 만들 수 있는 파생물이다.** 목록 화면과 자동 품질 점검이 이 파일을 기준으로 삼는다 (점검 판정이 보기 설정에 따라 흔들리지 않게 하기 위함). 원본 `.dcm`은 덮어쓰지 않는다.
- **보안 주의:** Python Firebase Admin SDK는 Firestore Security Rules를 우회한다. Streamlit 서버 측 모든 읽기/쓰기 함수에서 확인된 로그인 사용자 UID와 DB 역할을 직접 검사해야 한다.

---

## 6. 역할·권한·상태전이 규칙

### 6.1 기본 권한 매트릭스

| 작업 | `registrar` | `reviewer` (본인 배정 건) | `admin` |
|---|:---:|:---:|:---:|
| 로그인 후 허용 목록 조회 | O | O | O |
| 케이스/원본 등록 | O | X | O |
| 케이스 삭제 (접수 상태만) | O (본인 등록 건) | X | O |
| 영상 일괄 점검 (저장하지 않는 점검 전용 화면) | O | X | O |
| 영상 열람/처리·ROI (영상 뷰어 탭) | O (본인 등록 건) | O | O |
| 자동 점검 탭·검토·이력 탭 열람 | X (등록 화면에서 점검 결과만 확인) | O | O |
| 검토자 배정 | X | X | O |
| 검토 시작·완료 | X | O | O |
| 재검토 요청 | X | O | O |
| 메모·리포트 | X | O | O |
| 내 비밀번호 변경 | O | O | O |
| 계정 만들기·비밀번호 초기화, 사용자 목록·역할 변경·비활성화 | X | X | O |
| 계정 삭제 (업무 기록이 없는 계정만) | X | X | O |

**권한 범위:** `registrar`는 자신이 등록한 케이스, `reviewer`는 자신에게 배정된 케이스만 조회. `admin`은 전부. 검색·파일 다운로드·메모·이력 조회에서도 동일한 필터를 적용한다.

**비로그인·비활성 계정:** 세션에 검증된 uid가 없거나 `users/{uid}.active`가 false이면 모든 서비스 함수가 `PermissionDeniedError`를 낸다. 화면에서 버튼을 숨기는 것만으로는 충분하지 않다.

**검사 위치:** 서비스 함수는 Streamlit을 호출하지 않으므로 화면이 `st.session_state["auth_user"]["uid"]`를 `actor_uid`(또는 `registered_by`)로 넘기고, **서비스 함수가 그 uid의 역할을 `get_user_role()`로 다시 읽어 검사한다.** 조회 범위는 `search_cases`·`load_case`에서 걸러지며, 화면은 이렇게 받은 케이스의 `image_id`만 `load_image`에 넘긴다.

### 6.2 상태 전이 표

| 현재 `status` | `action` | 다음 `status` | 실행자 / 조건 |
|---|---|---|---|
| `registered` | `assign_case` | `assigned` | admin; 담당 reviewer 지정 |
| `assigned` | `start_review` | `reviewing` | 배정 reviewer 또는 admin |
| `reviewing` | `request_recheck` | `needs_review` | 배정 reviewer/admin; **사유(note) 필수** |
| `needs_review` | `resume_review` | `reviewing` | 배정 reviewer/admin; 확인 후 재검토 |
| `reviewing` | `complete_review` | `completed` | 배정 reviewer/admin; 메모 또는 리포트 1개 이상 |

- 위에 없는 전이는 `StateConflictError`.
- **`needs_review`는 사람이 재검토를 요청한 업무 상태**이며 C의 `needs_check`(자동 경고)와 다름.
- 상태 변경은 **DB 트랜잭션**으로 현재 상태 확인 + 사건 기록을 하나의 논리 작업으로 묶는다.

---

## 7. 화면·값 전달 규칙

| 화면(탭) | UI 담당 | 함수 제공 | 호출 함수 | 반드시 보여줄 정보 |
|---|---|---|---|---|
| 로그인 | **A** (`ui/login.py`) | A | `login` | 로그인/로그아웃, 역할, 권한 오류 (가입 신청 없음 — 계정은 관리자가 만든다, v2.8) |
| 비밀번호 변경 | **A** (`ui/login.py`) | A | `change_password` | 현재·새·새 확인 비밀번호. 헤더 [비밀번호 변경]으로 열고, **임시 비밀번호로 처음 로그인하면 이 화면만 보인다** (`nav_screen="password"`) |
| 사용자 관리 | **A** (`ui/admin_users.py`) | A | `create_user`, `reset_password`, `delete_user`, `list_users`, `set_user_access` | [계정 만들기](이메일·이름·역할·임시 비밀번호), 사용자 목록, 역할 변경·비활성화·다시 사용, **[비밀번호 초기화]**(같은 UID, 임시 비밀번호), [삭제](기록 없는 계정만, 한 번 더 확인). **admin에게만 목록 화면의 [사용자 관리] 버튼이 보인다** (`nav_screen="users"`) |
| 케이스 목록 | **A** (`ui/case_list.py`) | A | `search_cases` | 케이스 ID, 검사 종류, 담당자, 업무 상태, 자동 점검 상태, **AI 촬영 점검 상태**(AI 점검 전 / 경고 없음 / 확인 필요 / AI 점검 불가, 고르는 필터 — v2.10) (처리할 업무/재검토 요청/완료된 업무 구분, 고르는 필터), 줄마다 [열기] |
| 케이스 화면 | **A** (`ui/case_view.py`) | A·D | `load_case`, `load_image`, `assign_case`, `transition_case`, `delete_case` | 진행 단계(접수→배정→검토 중→완료), 영상과 검사 정보, 역할별 작업(배정·검토 시작·재개·삭제), 작업 화면 열기 |
| 작업 화면 | **A** (`ui/case_work.py`) + B·C·D 탭 | — | `load_case` | 케이스 머리 부분, 케이스 화면·목록으로 돌아가기, 아래에 영상 뷰어·자동 점검·검토 탭. **등록 담당자에게는 영상 뷰어 탭만** 보인다 (§6.1). 검토자는 [검토 시작] 뒤에 연다 |
| 영상 등록 | **A** (`ui/register.py`) | A·C | `is_dicom` → `read_tags` → `save_case` → `load_image` → `check_quality` → `save_quality_check` → (`is_available`이면) `segment_chest` → `check_capture` → `save_ai_check` | `.dcm` 태그에서 자동 입력된 값(사용자 수정 가능), 업로드 결과, 자동 점검 사유, **AI 촬영 점검 결과**, 검사 실패 안내. 점검·AI가 실패하거나 AI가 설치되지 않아도 등록은 유지하고 안내만 한다 (v2.10) |
| 영상 뷰어 | **B** (`ui/viewer.py`) | B | `load_image`, `apply_clahe/gaussian/median`, `save_processing_run` | 원본/결과 나란히, 알고리즘 선택, 처리 설정, 확대·축소/이동/초기화 |
| ROI 분석 | **B** (`ui/viewer.py`) | B | `get_roi_stats` | ROI 좌표·크기, 평균·분산·히스토그램 |
| 자동 점검 결과 | **C** (`ui/quality_panel.py`) | C | `check_quality`, `save_quality_check`, `segment_chest`, `check_capture`, `save_ai_check` | 점수 3종, 적용 임계값, 경고 사유, 교육용 문구. 아래쪽 **AI 촬영 점검**: [AI 촬영 점검 실행]을 누르면 폐·심장 윤곽선, 결과(폐 잘림 없음 / 확인 필요 / AI 점검 불가), 한계 안내 (v2.9). 다시 실행하면 결과를 `save_ai_check`로 저장 (v2.10) |
| 영상 일괄 점검 | **C** (`ui/batch_check.py`) | C·A | `check_quality`, `segment_chest`, `check_capture`, (등록할 때) `save_case`, `save_quality_check`, `save_ai_check` | 영상 여러 장 올리기 → 장마다 화질 점검 + AI 촬영 점검 → 결과 표(통과 / 확인 필요 / AI 점검 불가 / 읽기 실패와 사유) → 고른 영상의 원본·윤곽선. **[등록하기]**(v2.10): 고른 **DICOM** 영상을 이미 실행한 점검 결과 그대로 케이스로 등록한다 (다시 실행하지 않음, 검사 정보는 `read_tags`로 자동 입력, 중복 파일은 `save_case`가 거절, 한 장이 실패해도 나머지는 계속). **PNG·JPG 줄은 등록하지 않고 "[케이스 등록]에서 한 장씩 등록하세요"라고 안내한다 (v2.11).** 등록 담당자·관리자에게 목록 화면의 [영상 일괄 점검] 버튼이 보인다 (`nav_screen="batch"`, v2.9) |
| 검토·재검토 | **D** (`ui/workflow_panel.py`) | D | `assign_case`, `transition_case`, `add_review_note` | 상태 변경 버튼, 사유, 담당자·이력 |
| 이력·리포트 | **D** (`ui/workflow_panel.py`) | D | `get_case_history`, `get_processing_runs` | 작성자, 설정, 실행/저장 시간, 결과 재열기 |

> **UI 틀·공통 테마는 A, 각 탭 내부는 해당 탭 담당자.** 모든 화면은 `ui/style.py`의 공통 테마·헬퍼를 사용해 같은 디자인을 유지하고, `app.py` 화면 이동 구조는 건드리지 않는다.  
> **화면 이동 (v2.7):** `app.py`가 `st.session_state["nav_screen"]`(`list`/`case`/`work`/`register`/`batch`/`users`/`password`)으로 화면을 바꾼다. 목록의 [열기]가 `selected_case_id`·`selected_image_id`를 정하므로, B·C·D 탭은 지금처럼 이 두 키만 읽으면 된다.  
> 뷰어 탭(B)은 Gaussian(C)·Median(D) 함수도 호출하지만 탭 화면은 B가 소유한다. 해당 함수의 시그니처·동작 변경이 필요하면 담당자(C/D)에게 요청한다.

- Streamlit `st.session_state` 키 접두사: `auth_*`, `nav_screen`, `selected_case_id`, `selected_image_id`, `case_list_*`, `case_view_*`, `case_work_*`, `register_*`, `viewer_*`, `roi_*`, `quality_*`, `batch_*`, `workflow_*`, `admin_users_*`. **자기 탭 접두사 키만 쓰고**, 탭 사이 공유는 `selected_case_id`, `selected_image_id`로만 한다.
- 처리 함수가 버튼 UI를 그리거나 Streamlit 상태를 직접 바꾸지 않도록 분리.
- 영상 선택이 달라지면 이전 ROI·처리 결과·경고 표시 캐시를 초기화.
- 뷰어의 확대·이동·ROI 선택 방식(예: `streamlit-drawable-canvas`, plotly, 좌표 입력 위젯)은 **B가 첫 이슈에서 Streamlit 1.32와의 호환을 확인해 정한다.** 새 라이브러리는 이슈에 결과를 기록하고 팀 합의 후 `requirements.txt`에 추가한다. 맞는 라이브러리가 없으면 좌표 입력 + 이미지 위 사각형 표시로 대체한다.

### 7.1 개발 모드 (Firebase 없이 화면 확인) — A가 시작 전에 구현

B/C/D는 Firebase 키 없이 자기 탭을 띄워 볼 수 있어야 한다.

- `APP_ENV=development`일 때만 동작한다: 로그인을 건너뛰고 가상 사용자(`admin` 역할)를 세션에 넣고, `sample_data/`의 샘플 이미지를 불러오는 개발용 케이스를 제공한다.
- 샘플 PNG는 커밋하지 않으므로(§9.2), 각자 로컬에서 `python sample_data/generate_samples.py`로 만든다.
- **`APP_ENV=production`(JCloud 배포)에서는 개발 모드가 반드시 꺼져 있어야 한다.** 로그인 우회가 배포 환경에서 켜지면 권한 검사가 무력화된다. 배포 전 체크 항목(§11.2)에 포함.
- 개발 모드는 화면 확인용이며, 권한·상태전이 검증은 실제 Firebase에서 한다.

---

## 8. 테스트 데이터와 완료 기준

### 8.1 샘플 이미지 — 생성 담당 C, Day 0까지

| 샘플명 | 생성 방법 | 기대 검증 |
|---|---|---|
| `normal.png` | 128x128 uint8 평균밝기 120, std 50 무작위 | 임계값 조정 시 `pass` |
| `dark.png` | normal에서 `np.clip(gray * 0.2, 0, 255)` | `too_dark` |
| `bright.png` | normal에서 `np.clip(gray * 1.8 + 30, 0, 255)` | `too_bright` |
| `low_contrast.png` | `cv2.normalize(gray, None, 100, 150, cv2.NORM_MINMAX)` | `low_contrast` |
| `blur.png` | `cv2.GaussianBlur(gray, (21,21), 10)` | `possibly_blurry` |
| `gaussian_noise.png` | normal에 `np.random.normal(0, 25, shape)` 추가 | Gaussian 처리 전후 비교 |
| `salt_pepper.png` | normal에 소금·후추 잡음 추가 | Median 처리 전후 비교 |
| `invalid.txt` | 텍스트 파일 | 업로드 거절 |
| `dicom_data/LIDC-IDRI-*` | `download_lidc.py` (§3.4) | DICOM 등록·태그 자동 입력·표시 변환 |

**샘플 생성 스크립트:** `sample_data/generate_samples.py` — C가 작성, `sample_data/`에 저장.  
저작권 없음(직접 생성), `sample_data/README.md`에 생성 방법·버전 기록.
**공개 데이터셋(LIDC-IDRI)은 DICOM 원본 그대로 사용하고 PNG로 변환해 커밋하지 않는다** (§3.5). 출처·이용 조건·모의 케이스 표시는 `sample_data/README.md`에 적는다. 실제 환자정보가 담긴 자료는 쓰지 않는다 (과제 안내문).

### 8.2 담당별 최소 단위 테스트

- **A:** 정상 `.dcm`/PNG/JPEG 업로드·재열기, 파일 깨짐/크기 초과/권한 실패, **비로그인 요청 거절**, 역할별 조회 범위(registrar/reviewer/admin), DB 저장 실패 시 고아 파일 정리, 새로고침/재시작 후 재조회.
- **B:** CLAHE 결과 shape/dtype 유지, 입력 배열 원본 불변, ROI 평균·분산·256-bin 합계 `== pixel_count`, 경계 바깥 ROI 오류.
- **C:** Gaussian 홀수 커널 제약, 인위적 밝기·대비·흐림 점검, 경고 사유·순서와 threshold 버전 고정, 원본 불변. **`dicom_io`:** 태그가 비거나 없는 파일에서 예외 없이 기본값 반환, 14비트 입력이 `uint8 (H,W)`로 변환, DICOM 아닌 bytes에 `is_dicom()`이 False. **AI 촬영 점검:** 잘못된 배열 거절, 라이브러리가 없을 때 `NotFoundError`, 폐가 경계에 닿은 변 판정과 순서, 폐·심장을 찾지 못하면 `unavailable`, 일괄 점검에서 읽지 못한 파일이 섞여도 나머지 점검 (모델 추론은 가짜 확률로 바꿔 끼워 설치 없이도 돈다).
- **D:** Median 커널 오류, `check_transition`의 허용/금지 상태 전이 전수(§4), 배정되지 않은 reviewer 거절, 재검토 사유 없는 요청 거절, 중복 상태변경과 이력 확인.
- **전원:** 등록→자동 점검→영상처리 저장→ROI→메모/재검토→완료→재조회 통합 시나리오, JCloud 배포 주소에서 재실행.

### 8.3 테스트 증빙 표준

| 필드 | 예시 |
|---|---|
| 테스트 ID | `TC-QC-03` |
| 준비 상태 | `blur.png`, threshold `demo-v1` |
| 수행 | 업로드 후 자동 품질 검사 |
| 예상 | `possibly_blurry` 경고 |
| 실제 | 점수, 사유, 화면 캡처 |
| 결과 | PASS / FAIL / 보류 |
| 수행자·일시·관련 커밋 | C / 날짜 / SHA |

### 8.4 Definition of Done

- [ ] 기능이 명시한 입력/반환·예외 계약을 지킴
- [ ] 최소 정상 1개 + 오류 1개 테스트 존재, 실행 명령과 결과를 PR에 기록
- [ ] Firestore 데이터 구조/Storage 원본 보존 규칙 유지
- [ ] 권한·상태변경이 있는 기능이면 부정 권한/잘못된 상태를 거절함
- [ ] 새로고침/앱 재시작 후 관련 데이터 재조회 확인
- [ ] 담당 코드/설정/실험 한계 설명을 README 또는 docs에 추가
- [ ] 담당 탭이 있으면 `ui/style.py` 공통 테마를 사용하고 개발 모드에서 화면이 뜸
- [ ] 본인 브랜치 커밋 + PR + 다른 팀원의 리뷰 후 병합

### 8.5 비교 실험·특화 기능 검증 기록 (보고서 필수 근거)

과제 안내문은 알고리즘별 비교 실험과 특화 기능의 효과 검증을 요구한다. 각자 `docs/experiments/` 아래에 기록하고 PR로 남긴다.

- **알고리즘별 (B/C/D 각자):** 입력·출력·처리 원리, 같은 원본에서 조건이 다른 영상(밝기·잡음 등) 3장 이상 × 파라미터 2개 이상 비교, ROI 좌표·크기와 평균·분산·히스토그램, 효과가 있었던 조건·정보가 손실되거나 효과가 부족했던 조건·한계.
- **특화 기능 (C 주관, 전원 참여):** 모의 업무 2~3개를 "점검 기능 없이 / 있을 때"로 비교해 확인 단계 수와 발견한 누락을 기록하고, 샘플별 오탐·미탐 표를 만든다.
- 기록 형식은 §8.3 테스트 증빙 표준(준비 상태·수행·예상·실제·결과)을 따른다. 보기 좋은 화면만으로 성능 향상을 단정하지 않는다.

---

## 9. Git/GitHub

> `[과제 필수]` **한 저장소**에서 전원 본인 계정으로 Issue·브랜치·커밋·PR·리뷰 기록을 남겨야 한다.
> 브랜치·커밋·이슈·PR·리뷰·충돌 해결·배포 규칙은 **[`docs/GIT_RULES.md`](GIT_RULES.md)**를 따른다.

### 9.1 처음 한 번 하는 개발 환경 설정

```bash
git clone https://github.com/rlawlqls/2026_2_PACS_TeamProject.git
cd 2026_2_PACS_TeamProject
git config user.name "각자_GitHub_표시이름"
git config user.email "각자_GitHub에_연결된_이메일"
git config pull.rebase false
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

**PowerShell에서 실행 정책 오류가 나면** `.venv\Scripts\python.exe -m pip install -r requirements.txt`처럼 가상환경 Python 경로를 직접 호출해도 된다.

### 9.2 `.gitignore` 필수 항목

```gitignore
.venv/
__pycache__/
.pytest_cache/
.env
.env.*
!.env.example
.streamlit/secrets.toml
*serviceAccount*.json
*firebase-adminsdk*.json
*.log
.DS_Store
data/
sample_data/*.png
sample_data/*.jpg
!sample_data/README.md
```

---

## 10. Firebase 초기 설정 가이드 (A 담당, Day 0)

> Firebase는 A 본인 작업(저장·로그인) 전용이다. B/C/D는 개발 모드(§7.1)로 작업하므로 Firebase 설정을 기다리지 않는다.

### 10.1 Firebase 프로젝트 생성

1. [Firebase Console](https://console.firebase.google.com) → **프로젝트 추가** → 이름: `pacs-quality-check`
2. **Authentication** → 시작하기 → **이메일/비밀번호** 로그인 방식 사용 설정
3. **Firestore Database** → 시작하기 → **테스트 모드** (초기 개발용). 서버(Admin SDK)는 보안 규칙을 우회하므로, 배포 전에 클라이언트 접근을 모두 막는 규칙(`allow read, write: if false;`)으로 바꾼다.
4. **Storage** — 지금은 만들지 않는다. Firebase Storage는 Blaze 요금제(결제 카드 등록)가 필요하다 (§0). 배포 때 JCloud 영구 저장 공간을 먼저 확인하고, 안 되면 Blaze로 올려 기본 버킷을 만든다 (새 버킷 이름 형식: `PROJECT_ID.firebasestorage.app`).
5. **프로젝트 설정** → 서비스 계정 → Python용 Admin SDK → **새 비공개 키 생성**
   - 다운로드된 JSON 파일명은 보통 `프로젝트ID-firebase-adminsdk-….json` 형태이며 `.gitignore`의 `*firebase-adminsdk*.json`에 걸린다
   - 절대 커밋하지 않음 (전달 규칙은 §10.6)
6. **프로젝트 설정 → 일반 → 웹 API 키**를 복사해 `.env`의 `FIREBASE_WEB_API_KEY`에 넣는다 (로그인 REST 호출에 필요, §10.5). 저장소에는 올리지 않고 `.env`에만 둔다.

### 10.2 역할별 테스트 계정 생성 (A가 Firebase Console에서 직접 생성)

> **첫 관리자 계정만** 아래 방법으로 Firebase Console에서 직접 만든다 (앱 안에는 아직 승인해 줄 관리자가 없으므로). v2.8부터 나머지 계정은 **관리자가 사용자 관리 화면에서 [계정 만들기]**로 만들고(임시 비밀번호), 직원은 첫 로그인 때 비밀번호를 바꾼다. 계정은 서버(Admin SDK)가 만들므로 Firebase Authentication의 공개 가입은 꺼 둔다. 비밀번호를 잊으면 관리자가 **[비밀번호 초기화]**로 같은 계정(UID 유지)에 임시 비밀번호를 준다 — 계정을 지우고 다시 만들면 UID가 바뀌어 기존 등록·배정 케이스와 연결이 끊긴다. 이메일로 비밀번호 찾기는 범위 밖.

| 계정 | 이메일 | 역할 | 용도 |
|---|---|---|---|
| 등록 담당자 | `registrar@pacs.test` | `registrar` | 케이스 등록 테스트 |
| 검토자 | `reviewer@pacs.test` | `reviewer` | 검토 업무 테스트 |
| 관리자 | `admin@pacs.test` | `admin` | 전체 기능 테스트 |

**역할 등록 방법:** Firebase Console → Firestore → `users` 컬렉션 → 각 UID로 문서 생성:
```json
{
  "display_name": "테스트 등록자",
  "email": "registrar@pacs.test",
  "role": "registrar",
  "active": true,
  "must_change_password": false,
  "created_at": "서버 타임스탬프"
}
```

### 10.3 환경변수 설정

`.env.example` (커밋 가능):
```
FIREBASE_PROJECT_ID=your-project-id
FIREBASE_WEB_API_KEY=your-web-api-key
FIREBASE_SERVICE_ACCOUNT_PATH=./path-to-your-service-account.json
STORAGE_BACKEND=local            # local | firebase
STORAGE_DIR=./data               # local 모드 저장 폴더 (JCloud에서는 영구 저장 경로)
FIREBASE_STORAGE_BUCKET=         # STORAGE_BACKEND=firebase일 때만 (형식: PROJECT_ID.firebasestorage.app)
APP_ENV=development
```

`.env` (커밋 금지, `.gitignore` 포함):
```
FIREBASE_PROJECT_ID=pacs-quality-check
FIREBASE_WEB_API_KEY=(콘솔에서 복사한 값)
FIREBASE_SERVICE_ACCOUNT_PATH=./pacs-quality-check-firebase-adminsdk-xxxxx.json
STORAGE_BACKEND=local
STORAGE_DIR=./data
APP_ENV=development
```

### 10.4 Storage 접근 경로 확정

```
저장 경로 구조 (로컬 폴더·Firebase 버킷 공통):
├── originals/
│   └── {case_id}/
│       └── {image_id}.png        # 원본 (절대 덮어쓰지 않음)
└── processed/
    └── {case_id}/
        └── {run_id}.png          # 처리 결과
```

**저장소 인터페이스 (A가 `services/storage.py`에 구현 — 인터페이스는 고정, 구현은 `STORAGE_BACKEND`로 선택):**
```python
def upload_image(path: str, image_bytes: bytes, content_type: str = "image/png") -> str:
    """저장 후 path를 반환한다 (Firestore에는 이 path만 저장). 이미 있는 path면 덮어쓰지 않고 StorageError."""

def download_image(path: str) -> bytes: ...

def delete_image(path: str) -> None:
    """고아 파일 정리용 (§4). 없는 파일이면 조용히 넘어간다."""
```

- `local`: `STORAGE_DIR/path`에 파일로 저장한다. `path`에 `..`나 절대 경로가 있으면 `ValidationError` (경로 이탈 방지). 폴더는 저장소 밖이거나 `.gitignore`의 `data/`로 둔다.
- `firebase`: `firebase_admin.storage.bucket().blob(path)`로 올리고 내려받는다 (Blaze 요금제 필요).
- B/C/D는 개발 모드에서 `local`을 쓰므로 Firebase 없이 작업한다.

### 10.5 로그인 구현 방식

1. 사용자가 이메일·비밀번호를 입력하면 Streamlit 서버가 Firebase Auth REST API를 호출한다 (`requests` 사용):
   `POST https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={FIREBASE_WEB_API_KEY}`
   본문: `{"email": ..., "password": ..., "returnSecureToken": true}`
2. 응답의 `idToken`을 Admin SDK `auth.verify_id_token()`으로 검증해 `uid`를 얻는다.
3. Firestore `users/{uid}`에서 `role`, `active`를 읽는다 (`get_user_role`). 없거나 비활성이면 `PermissionDeniedError`.
4. `uid`·`role`은 `st.session_state["auth_*"]`에만 둔다. 이후 화면은 이 검증된 `uid`를 서비스 함수의 `actor_uid` 인자로 넘기고, 서비스 함수가 그 uid로 권한을 검사한다 (§6.1 검사 위치).
5. 로그인 실패 메시지는 "이메일 또는 비밀번호가 올바르지 않습니다"처럼 원인을 구분하지 않는다. 비밀번호·토큰은 로그에 남기지 않는다.

### 10.6 서비스 계정 키·테스트 데이터 규칙

- 서비스 계정 키(JSON)는 A가 필요한 팀원에게 **개인 DM 같은 비공개 경로로만** 전달한다. 저장소·이슈·PR·공개 채팅에 올리지 않는다.
- B/C/D는 개발 모드(§7.1)에서는 키가 필요 없다. Firestore를 직접 확인해야 하는 작업(D의 `transition_case` 연결 등)에서만 받는다.
- 키가 유출되면 즉시 팀에 알리고 Firebase 콘솔에서 키를 폐기·재발급한다 (`docs/GIT_RULES.md` §9).
- 같은 Firebase 프로젝트를 함께 쓰므로, 개발 중 테스트 케이스의 `case_label`에는 `DEV-<이름>-` 접두사를 붙여 서로 섞이지 않게 한다.

---

## 11. JCloud 배포 가이드 (A 담당, 첫 시험 배포는 중간 점검 #1 직후)

### 11.1 배포 준비

```bash
# Streamlit 앱 로컬 실행 확인
streamlit run app.py

# 의존성 변경은 requirements.txt를 직접 수정하는 PR로만 한다 (pip freeze로 덮어쓰지 않는다 — §12)
```

### 11.2 JCloud 배포 절차

> JCloud 접속 주소와 계정 정보는 과제 지시서 또는 교수님 안내에 따름.
>
> **저장 위치 확정 (배포 담당 A):** 먼저 JCloud 영구 저장 공간이 재배포·재시작 후에도 파일을 유지하는지 시험 파일로 확인한다. 유지되면 `STORAGE_BACKEND=local` + `STORAGE_DIR`(영구 저장 경로)로 가고, 안 되면 Firebase를 Blaze로 올려 `STORAGE_BACKEND=firebase`로 간다 (인터페이스가 같아 코드는 바뀌지 않는다). **첫 시험 배포는 1차 통합 회의 직후**에 한 번 해 본다.

1. JCloud 대시보드 로그인
2. 새 앱 생성 → Python/Streamlit 선택
3. GitHub 저장소 연결 (main 브랜치)
4. 환경변수 설정 (`.env` 내용을 JCloud 비밀 환경변수로 등록)
   - `FIREBASE_PROJECT_ID`
   - `FIREBASE_WEB_API_KEY`
   - `STORAGE_BACKEND`, `STORAGE_DIR` (firebase 모드면 `FIREBASE_STORAGE_BUCKET`)
   - `FIREBASE_SERVICE_ACCOUNT_JSON` (JSON 내용을 문자열로)
   - **`APP_ENV=production`** (개발 모드 로그인 우회가 꺼지는지 반드시 확인 — §7.1)
5. 배포 실행 → 접속 URL 확인
   - **등록 때 AI 자동 실행 (v2.10):** 서버가 켜진 뒤 첫 등록은 모델을 불러오느라 약 20초, 그다음은 몇 초. 메모리가 2GB인 서버는 **스왑 2GB**를 두고, 앱을 서비스로 등록해 꺼지면 자동으로 다시 켜지게 한다.
   - **AI 모델 용량 (v2.9):** 라이브러리 설치 약 1GB, 모델 파일 273MB(처음 실행할 때 `~/.torchxrayvision/`에 한 번 내려받으므로 서버에서 인터넷 접속이 필요), 추론할 때 메모리 약 1.7GB. 서버가 이보다 작으면 배포 환경에서는 AI 라이브러리를 설치하지 않고(앱은 그대로 동작하고 AI 부분만 안내 문구가 나온다) AI 시연은 로컬에서 한다.
6. 역할별 테스트 계정으로 전체 시나리오 재실행 (개발 모드 우회로 로그인되지 않는지도 확인)

### 11.3 배포 환경에서 서비스 계정 처리

JCloud에서는 파일 경로 대신 **환경변수로 JSON 내용** 전달:
```python
# src/services/firebase_client.py
import json, os
import firebase_admin
from firebase_admin import credentials

def init_firebase():
    if not firebase_admin._apps:
        json_str = os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON")
        if json_str:
            cred = credentials.Certificate(json.loads(json_str))
        else:
            path = os.environ.get("FIREBASE_SERVICE_ACCOUNT_PATH")
            cred = credentials.Certificate(path)
        options = {}
        if os.environ.get("FIREBASE_STORAGE_BUCKET"):  # firebase 저장소 모드일 때만
            options["storageBucket"] = os.environ["FIREBASE_STORAGE_BUCKET"]
        firebase_admin.initialize_app(cred, options)
```

---

## 12. `requirements.txt` 버전 고정

```
# requirements.txt — 항목 추가는 이슈, 기존 항목의 버전 변경은 전원 합의
--extra-index-url https://download.pytorch.org/whl/cpu
streamlit==1.32.0
firebase-admin==6.4.0
opencv-python-headless==4.9.0.80
numpy==1.26.4
Pillow==10.2.0
python-dotenv==1.0.1
requests==2.31.0
pydicom==3.0.2
pyarrow==19.0.1
pytest==8.1.0
torch==2.15.0
torchvision==0.29.2
torchxrayvision==1.5.7
```

> `opencv-python-headless` 사용 이유: JCloud 등 서버 환경에서 GUI 없이 동작.  
> 로컬에서 `cv2` import 오류 시: `pip install opencv-python-headless==4.9.0.80`  
> `pydicom`: DICOM 읽기 (§3.1). Python 3.10 이상이 필요한데 팀은 3.11이라 문제없다.  
> `pyarrow`: `st.dataframe`과 차트가 쓰는 Streamlit 의존성. 버전을 고정하지 않으면 표·히스토그램에서 오류가 난다.  
> `torch`·`torchvision`·`torchxrayvision`: AI 분할 모델 (§4, v2.9). 맨 위 `--extra-index-url` 줄은 리눅스·윈도우에서 GPU용(수 GB) 대신 **CPU용**(리눅스 약 200MB)이 설치되게 한다. `numpy==1.26.4`·`Pillow==10.2.0` 등 기존 고정 버전은 바뀌지 않는다.

**변경 규칙:** **항목 추가**는 이슈를 만들고 진행한다 (개발 중 필요한 라이브러리까지 전원 합의를 기다리면 작업이 멈춘다). **기존 항목의 버전 변경**은 설치 환경이 전원 같아야 하므로 전원 합의 후 바꾼다.

---

## 13. 인터페이스 통합을 앞당기는 순서

| 시점 | A | B | C | D | 전체 통합 체크 |
|---|---|---|---|---|---|
| **Day 0** | 환경/더미 함수/공통 테마/`app.py` 탭 뼈대/개발 모드 → 이후 Firebase 초기 설정 | CLAHE/ROI 함수 계약 확인 | 점검 결과 dict 확정 + 샘플 생성 | 전이 표 확정 | `docs/TEAM_CONTRACT.md` 합의, 임포트 확인 |
| **Day 1~2** | `save_case/load_image/load_case` 구현 | CLAHE + ROI 테스트 | Gaussian + `check_quality` 테스트 | Median + 전이/메모 테스트 | **모든 함수 단독 테스트 통과** |
| **Day 3~4** | 로그인·목록·등록 화면 + Auth/Firestore | 뷰어·비교·ROI 탭 | 자동 점검 탭 | 검토·이력 탭 | **등록→자동 점검→검토 흐름 1회** |
| **Day 5~** | 저장소 영구성 확인(시험 배포)/JCloud 배포 | ROI 비교/UX 개선 | 임계값 실험·오탐/미탐 검증 | 재검토 후속 이력/리포트 | 특화 기능 시간·단계 비교 실험 + 배포 검증 |

### 초기 통합용 최소 코드 호출 예시

```python
# 앱 흐름을 설명하는 간략 예시. 실제 배포에서는 검증된 로그인 세션/권한 검사가 필수.
from src.config import DEFAULT_THRESHOLDS

case_id, image_id = save_case(metadata, uploaded_file.getvalue())
gray = load_image(image_id)
qc = check_quality(gray, DEFAULT_THRESHOLDS)
check_id = save_quality_check(image_id, qc, actor_uid=verified_uid)

clahe_result = apply_clahe(gray)
gauss_result = apply_gaussian(gray, kernel_size=5)
median_result = apply_median(gray, kernel_size=5)
roi_info = get_roi_stats(gray, {"x": 10, "y": 10, "width": 50, "height": 50})
run_id = save_processing_run(image_id, "clahe", {"clip_limit": 2.0,
    "tile_grid_size": [8, 8]}, clahe_result, verified_uid)
# 배정/검토 상태 조건을 갖춘 뒤 D 함수 실행:
# transition_case(case_id, "start_review", reviewer_uid)
```

---

## 14. 제출과 검증 자료

**마감:** 2026-12-18 23:59 KST  
**제출:** GitHub 저장소, JCloud 접속 정보·역할별 테스트 계정, PDF 보고서, 팀 전체 3~5분 시연 영상. 팀원 전원이 LMS에 각자 제출하고 동일 보고서를 첨부한다.

- **보고서 공통 자료:** 요구사항/상태전이도, 서비스·데이터 구조, 알고리즘 3종 원리·파라미터·전후 비교·실패 조건, ROI, 자동 점검 사용 전/후 시나리오, 테스트 결과, 데이터 출처, AI/외부 코드 출처, JCloud 실행 증빙.
- **개인 기여 표:** 이름·학번·GitHub 계정·담당 함수/파일·테스트·실험·관련 Issue/PR/커밋 SHA/리뷰 링크.
- **최종 검사:** `git rev-parse HEAD` SHA, JCloud 배포 코드 버전 일치, 서비스 재시작 후 데이터 유지, 권한 없는 요청 거절, 샘플과 시연 방법 README에 명시.
- **성능 표현 제한:** 밝기·대비·선명도 같은 간단 지표로 진단 품질이나 재촬영 필요 여부를 판단했다고 표현하지 않는다. **교육용 점검 참고**로만 표시.

---

## 15. 첫 회의에서 최종 체크 (확인 후 개발 시작)

- [x] 팀원 A/B/C/D 실제 이름과 GitHub 계정 정함 (`docs/GIT_RULES.md` §1)
- [x] Repo 이름 및 Collaborator 초대 완료
- [ ] `main` 보호/PR+리뷰 규칙 합의 (`docs/GIT_RULES.md`)
- [ ] `requirements.txt` 버전 고정 확인 (§12)
- [ ] Firebase 프로젝트 생성 완료 (§10.1)
- [ ] Firebase Authentication 로그인 방식(이메일/비밀번호) 설정 완료
- [ ] 역할별 테스트 계정 3개 생성 완료 (§10.2)
- [ ] 영상 저장 방식 확인: 로컬 폴더로 개발을 시작하고, 배포 저장소는 배포 전 확정 (§0, §11.2)
- [ ] `.env` 파일 각자 로컬 설정 완료 (`.gitignore` 확인)
- [ ] `case_id/image_id/roi/gray` 형식 확인 (§3)
- [ ] 함수 시그니처와 예외 규칙 확인 (§4)
- [ ] 업무 상태전이 표 및 권한 매트릭스 확인 (§6)
- [ ] 화질 지표/임계값 키 이름 확인, 수치 보정 담당 C로 확정 (§4)
- [ ] **DICOM 지원 범위 확인:** `.dcm` 등록·태그 자동 추출까지. 뷰어 Window/Level과 3D는 범위 밖 (§3.5)
- [ ] **`dicom_io.py` 담당 C 확정** (§2, §4)
- [ ] 샘플 이미지 생성 담당 C, Day 0까지 (§8.1)
- [ ] JCloud 배포 담당 A, 첫 통합 날짜 정함 (§11)

### 팀원 시작 전 A 선행 작업

B/C/D가 막힘 없이 시작하려면 아래가 `main`에 병합되어 있어야 한다. 이 작업도 이슈 → 브랜치 → PR → 1명 Approve 절차를 따른다 (`docs/GIT_RULES.md`).

- [ ] 폴더 구조 + 함수 stub(§4 시그니처), `errors.py`, `quality/thresholds.py`(`DEFAULT_THRESHOLDS`), `config.py`, 빈 `__init__.py`
- [ ] `requirements.txt`(§12), `.env.example`(§10.3), 루트 `conftest.py`, 최소 테스트 1개 (`python -m pytest`가 오류 없이 끝남), `README.md` 뼈대(설치·실행·테스트·개발 모드)
- [ ] 공통 테마(`.streamlit/config.toml`, `ui/style.py`)와 `app.py` 탭 뼈대 (각 탭이 `ui/*.py`의 `render()` 호출)
- [ ] 개발 모드(§7.1): Firebase 없이 `streamlit run app.py`로 각 탭이 뜸

Firebase 설정(§10)과 JCloud 배포(§11)는 A가 이후 진행하며 팀원 시작을 막지 않는다.

### 리뷰

코드 PR은 나를 뺀 팀원 전원을 리뷰어로 지정하고, 아무나 1명 이상 Approve + 코멘트 1줄이면 머지한다. 머지 직전에는 최신 main을 합치고 `python -m pytest -q` 통과를 PR 댓글로 남긴다. 열린 PR은 팀 전체 3개까지이고, 브랜치 작업은 PR 수와 상관없이 계속한다. 계약·규칙 변경 PR도 1명 이상 Approve면 머지하되, 영향받는 팀원 전원을 리뷰어로 지정하고 팀 채팅에 알린다. 오타·작은 문서 수정 PR은 리뷰 없이 본인이 머지한다 (`docs/GIT_RULES.md` §5).

### 최종 담당-제공물 표

| 담당 | 외부에 제공할 필수 API | 담당 UI | 코드/시험 증거 |
|---|---|---|---|
| **A** 이아림 | `save_case`, `load_case`, `load_image`, `search_cases`, `save_processing_run`, `get_processing_runs`, `save_quality_check`, `save_ai_check`, `delete_case`, `login`, `get_user_role`, `create_user`, `reset_password`, `delete_user`, `change_password`, `list_users`, `set_user_access`, `get_db` | `app.py`, `ui/style.py`, 로그인·비밀번호 변경·케이스 목록·케이스·작업·영상 등록·사용자 관리 화면 | `src/services/*`, `test_cases.py`, 배포·권한 점검 |
| **B** 김지빈 | `apply_clahe`, `get_roi_stats` | `ui/viewer.py` (뷰어·ROI 탭) | `clahe.py`, `roi.py`, 단위 테스트 결과 |
| **C** 박철우 | `apply_gaussian`, `check_quality`, `dicom_io.is_dicom` / `read_tags` / `to_gray`, `ai.segment.segment_chest` / `check_capture` / `draw_overlay` + 샘플 영상 확보 | `ui/quality_panel.py` (자동 점검 탭), `ui/batch_check.py` (영상 일괄 점검 화면) | `gaussian.py`, `checker.py`, `dicom_io.py`, `ai/segment.py`, `download_lidc.py`, 점검 실험표/한계, AI 모델 출처·좋은 사례·나쁜 사례·한계 |
| **D** 이지우 | `apply_median`, `check_transition`, `transition_case`, `assign_case`, `add_review_note`, `get_case_history` | `ui/workflow_panel.py` (검토·이력 탭) | `median.py`, `workflow.py`, 상태전이/이력 테스트 |

**계약 변경 규칙:** 새 함수/필드/상태/권한/임계값 버전/파일 소유권을 바꾸는 PR은 **문서 → 테스트 → 구현 → 리뷰** 순서로 진행한다.
