# 영상 품질 자동 점검 — 교육용 웹 PACS

> **교육용 시연 서비스입니다. 실제 진료·진단에 쓰지 않습니다.** 실제 환자정보가 담긴 영상은 올리지 마세요. 공개·비식별 데이터(LIDC-IDRI)와 코드로 만든 모의 영상만 사용합니다.

흉부 X-ray 영상을 **등록 → 자동 화질 점검 → 영상 처리·ROI 분석 → 검토자 배정·검토 → 완료**까지 처리하는 웹 PACS입니다.
초급프로젝트 팀 프로젝트 (Python + Streamlit + Firebase Authentication + Cloud Firestore + JCloud).

- **배포 주소 (JCloud): <http://s.jedutools.io:54083>** — `http://`와 `:54083`까지 그대로 입력합니다 (`https://`로 열면 접속되지 않습니다). 계정은 관리자에게 받습니다.

- 팀 규칙: [AGENTS.md](AGENTS.md), [docs/GIT_RULES.md](docs/GIT_RULES.md)
- 함수·데이터·권한 계약: [docs/TEAM_CONTRACT.md](docs/TEAM_CONTRACT.md)
- 비교 실험 기록: [docs/experiments/](docs/experiments/)

## 목차

1. [주요 기능과 역할](#1-주요-기능과-역할)
2. [설치](#2-설치)
3. [환경 설정 (.env)](#3-환경-설정-env)
4. [로컬 실행](#4-로컬-실행)
5. [개발 모드 (Firebase 없이 화면 보기)](#5-개발-모드-firebase-없이-화면-보기)
6. [테스트](#6-테스트)
7. [Firebase 설정](#7-firebase-설정)
8. [시연 데이터 준비](#8-시연-데이터-준비)
9. [JCloud 배포·실행·복구](#9-jcloud-배포실행복구)
10. [기능별 사용법 (담당자별)](#10-기능별-사용법-담당자별)
11. [알려진 한계](#11-알려진-한계)
12. [팀](#12-팀)
13. [데이터·AI 모델 출처와 이용 조건](#13-데이터ai-모델-출처와-이용-조건)

---

## 1. 주요 기능과 역할

### 화면 흐름

```text
로그인 ─→ 케이스 목록 ─[열기]→ 케이스 화면 ─[검토 시작 / 작업 화면 열기]→ 작업 화면
              │                (진행 단계·영상·배정·삭제)                  ├ 영상 뷰어·ROI
              ├[+ 케이스 등록]→ 영상 등록 (DICOM 태그 자동 입력·화질·AI 자동 점검) ├ 자동 점검 (화질 + AI 촬영 점검)
              ├[영상 일괄 점검]→ 여러 장 한 번에 점검, DICOM은 바로 등록     └ 검토·이력
              └[사용자 관리] (관리자만) → 계정 만들기·역할·비밀번호 초기화
```

### 역할

계정은 **관리자가 만들어 줍니다** (직접 가입 없음). 처음 받은 임시 비밀번호로 로그인하면 비밀번호부터 바꿉니다.

| 역할 | 할 수 있는 일 |
|---|---|
| 접수 담당 (`registrar`) | 영상 등록, 본인 등록 케이스 조회, 작업 화면의 **영상 뷰어 탭만**, 접수 상태 케이스 삭제, 영상 일괄 점검 |
| 검토 담당 (`reviewer`) | **본인에게 배정된 케이스만** 조회, 검토 시작·메모·리포트·재검토 요청·완료 |
| 관리자 (`admin`) | 모든 케이스, 검토자 배정, 사용자 관리(계정 만들기·역할·비활성화·비밀번호 초기화) |

### 업무 상태

`접수(registered)` → `배정(assigned)` → `검토 중(reviewing)` → `완료(completed)`, 예외로 `재검토 요청(needs_review)`.
자동 화질 점검 결과(`경고 없음`/`확인 필요`)와 AI 촬영 점검 결과(`경고 없음`/`확인 필요`/`AI 점검 불가`)는 업무 상태와 별개이며 **의학적 판정이 아닙니다.**

---

## 2. 설치

**Python 3.11**을 사용합니다 (팀 공통 버전. 3.13 이상에서는 `numpy==1.26.4` 설치가 실패할 수 있습니다).

```bash
git clone https://github.com/rlawlqls/2026_2_PACS_TeamProject.git
cd 2026_2_PACS_TeamProject

python3.11 -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1

pip install -r requirements.txt
```

- AI 모델용 `torch`·`torchvision`·`torchxrayvision` 때문에 설치 용량이 **약 1GB** 늘어납니다. `requirements.txt` 첫 줄의 주소 덕분에 리눅스·윈도우에서도 GPU용이 아닌 **CPU용**이 설치됩니다.
- AI 라이브러리를 설치하지 않아도 앱과 테스트는 동작하고, AI 부분만 "설치되어 있지 않습니다" 안내가 나옵니다.
- 라이브러리 추가·버전 변경은 팀 규칙(TEAM_CONTRACT §12)을 따릅니다. `pip freeze`로 덮어쓰지 않습니다.

---

## 3. 환경 설정 (.env)

`.env.example`을 복사해 저장소 맨 위에 `.env`를 만듭니다. **`.env`와 서비스 계정 키 파일은 절대 커밋하지 않습니다** (`.gitignore` 처리).

```bash
cp .env.example .env               # Windows: copy .env.example .env
```

| 이름 | 설명 |
|---|---|
| `APP_ENV` | `development`(개발 모드, 로그인 없음) 또는 `production`(실제 Firebase 로그인). **값이 없으면 `production`** |
| `FIREBASE_PROJECT_ID` | Firebase 프로젝트 ID |
| `FIREBASE_WEB_API_KEY` | Firebase 웹 API 키 (이메일·비밀번호 로그인에 사용) |
| `FIREBASE_SERVICE_ACCOUNT_PATH` | 서비스 계정 키 파일 경로 (로컬용, **저장소 밖**에 두기를 권장) |
| `FIREBASE_SERVICE_ACCOUNT_JSON` | 키 파일 **내용** 자체 (배포 서버에서 파일 대신 쓸 때) |
| `STORAGE_BACKEND` | `local`(폴더에 저장) 또는 `firebase`(Firebase Storage) |
| `STORAGE_DIR` | `local`일 때 영상 저장 폴더. 서버에서는 **재시작해도 남는 경로** |
| `FIREBASE_STORAGE_BUCKET` | `STORAGE_BACKEND=firebase`일 때만 |

Firebase 값을 얻는 방법은 [7. Firebase 설정](#7-firebase-설정)을 보세요. Firebase 없이 화면만 보려면 `APP_ENV=development`만 있으면 됩니다.

---

## 4. 로컬 실행

```bash
streamlit run app.py
```

브라우저에서 <http://localhost:8501> 이 열립니다. `APP_ENV=production`이면 로그인 화면이 먼저 나옵니다.

---

## 5. 개발 모드 (Firebase 없이 화면 보기)

TEAM_CONTRACT §7.1. 팀원이 Firebase 키 없이 자기 화면을 만들고 확인할 때 씁니다.

```bash
APP_ENV=development streamlit run app.py
# Windows PowerShell: $env:APP_ENV="development"; streamlit run app.py
# 또는 .env에 APP_ENV=development
```

- 로그인 없이 **가상 관리자**로 들어가고, 코드로 만든 샘플 영상이 개발용 케이스(`DEV-001` …)로 보입니다.
- 등록·처리 결과는 메모리에만 있어 **앱을 끄면 사라집니다.** 배정·검토 시작, 사용자 관리처럼 실제 계정이 필요한 기능은 동작하지 않습니다.
- `APP_ENV`가 없거나 `development`가 아니면 개발 모드는 꺼집니다. **배포 환경에서는 반드시 `production`.**

---

## 6. 테스트

```bash
python -m pytest -q
```

- 마지막 줄이 `NNN passed, N skipped`이면 정상입니다 (2026-12-05 기준 `1075 passed, 8 skipped`).
- 테스트는 실제 Firebase에 접속하지 않습니다 (가짜 Firestore·임시 폴더 사용).
- AI 라이브러리를 설치하지 않았거나 모델 파일을 받지 않았으면 AI 실제 추론 테스트는 건너뜁니다(skipped).
- 커밋 전에 실행하고, PR을 머지하기 직전에 최신 `main`을 합쳐 다시 실행합니다 (docs/GIT_RULES.md §5).

---

## 7. Firebase 설정

처음 한 번만 합니다 (배포 담당이 이미 만든 프로젝트를 쓰면 키만 받으면 됩니다).

1. [Firebase 콘솔](https://console.firebase.google.com/)에서 프로젝트를 만듭니다.
2. **Authentication → 로그인 방법 → 이메일/비밀번호** 사용. 계정은 서버가 만들므로 공개 가입은 쓰지 않습니다.
3. **Firestore Database** 만들기 → **프로덕션 모드**. 서버는 Admin SDK로 접근하므로 외부 접근은 막아 둡니다.
4. **프로젝트 설정 → 서비스 계정 → 새 비공개 키 생성** → JSON 파일을 **저장소 밖**에 두고 `.env`의 `FIREBASE_SERVICE_ACCOUNT_PATH`에 경로를 적습니다.
5. **프로젝트 설정 → 일반 → 웹 API 키**를 `.env`의 `FIREBASE_WEB_API_KEY`에 넣습니다.

### 첫 관리자 계정 만들기

앱 안에는 아직 관리자가 없으므로 **첫 관리자만 콘솔에서** 만듭니다. 나머지 계정은 관리자가 앱의 [사용자 관리]에서 만듭니다.

1. **Authentication → 사용자 추가**로 이메일·비밀번호를 만들고, 생성된 **사용자 UID**를 복사합니다.
2. **Firestore → `users` 컬렉션 → 문서 ID = 그 UID**로 문서를 만듭니다.

   | 필드 | 형식 | 값 |
   |---|---|---|
   | `display_name` | string | 예) 관리자 |
   | `email` | string | 1번의 이메일 |
   | `role` | string | `admin` |
   | `active` | boolean | `true` |
   | `must_change_password` | boolean | `false` |
   | `created_at` | timestamp | 지금 시각 |

3. 앱에서 그 계정으로 로그인 → [사용자 관리] → [＋ 계정 만들기]로 접수 담당·검토 담당 계정을 만듭니다.

비밀번호를 잊은 직원은 관리자가 **[비밀번호 초기화]**로 같은 계정에 임시 비밀번호를 줍니다 (계정을 지우고 다시 만들면 기존 케이스와 연결이 끊깁니다).

---

## 8. 시연 데이터 준비

영상 파일은 저장소에 커밋하지 않습니다. 각자 아래 명령으로 만들거나 받습니다.

```bash
# 코드로 만든 모의 영상 7종 (정상·어두움·밝음·저대비·흐림·가우시안 잡음·점 잡음) → sample_data/*.png
python sample_data/generate_samples.py

# 공개 흉부 X-ray DICOM (LIDC-IDRI, 10케이스) → dicom_data/LIDC-IDRI-XXXX/*.dcm
python sample_data/download_lidc.py
```

- LIDC-IDRI 출처·라이선스(CC BY 3.0)·이용 조건은 [sample_data/README.md](sample_data/README.md)에 있습니다.
- **같은 파일은 한 번만 등록할 수 있습니다** (중복 등록 방지). 같은 환자 ID(케이스 이름)라도 다른 영상이면 등록됩니다.

### 시연 순서 예시

1. 관리자: 접수 담당·검토 담당 계정 만들기
2. 접수 담당: `.dcm` 등록 → 검사 정보 자동 입력 → 자동 화질 점검 결과 확인
3. 관리자: 케이스 열기 → 검토자 배정
4. 검토 담당: [검토 시작] → 영상 뷰어(CLAHE·Gaussian·Median, ROI) → 처리 결과 저장 → 자동 점검·AI 촬영 점검 → 메모·리포트 → 완료
5. 케이스 목록에서 완료된 업무 다시 열어 이력 조회

---

## 9. JCloud 배포·실행·복구

배포 담당: A 이아림. **`main` 브랜치 코드만 배포합니다** (docs/GIT_RULES.md §7).

### 9.1 서버와 접속 주소

| 항목 | 값 |
|---|---|
| 서비스 주소 | <http://s.jedutools.io:54083> (HTTP) |
| 서버 | JCloud 인스턴스 `student.medium` — vCPU 4, 메모리 4GB, 디스크 10GB, Ubuntu 24.04 |
| 실행 | systemd 서비스 `pacs` (서버 재부팅 시 자동 시작, 앱이 꺼지면 5초 뒤 자동 재시작) |
| 코드·가상환경 | `/home/ubuntu/pacs`, `/home/ubuntu/pacs/.venv` (Python 3.11) |
| 영상 저장 (`STORAGE_DIR`) | `/home/ubuntu/pacs-data` (재시작·재배포해도 유지) |
| Firebase 키 | `/home/ubuntu/pacs-keys/` (권한 600, 저장소에 없음) |

**JCloud 포트 규칙**: 인스턴스마다 공인 주소를 따로 주지 않고, `s.jedutools.io`의 정해진 바깥 포트를 서버 안 포트로 연결합니다. 바깥 포트는 서버 내부 IP(`10.0.A.BBB`)로 정해집니다 — 서버 안 `7777`(SSH) → `1ABBB`, `3000` → `4ABBB`, `8080` → `5ABBB`. 이 서버는 내부 IP가 `10.0.4.83`이라 SSH는 `14083`, 앱(서버 안 `8080`)은 **`54083`**입니다. `8501` 같은 다른 포트는 바깥에서 열리지 않으므로 앱을 `8080`으로 실행합니다.

### 9.2 처음 설치 (한 번만)

서버에 SSH로 들어갑니다. 키 파일은 JCloud에서 받은 `.pem`이며 저장소에 넣지 않습니다.

```bash
ssh -i <키파일.pem> -p 14083 ubuntu@s.jedutools.io
```

1. **Python 3.11** (Ubuntu 24.04 기본은 3.12)

   ```bash
   sudo apt-get update
   sudo apt-get install -y software-properties-common
   sudo add-apt-repository -y ppa:deadsnakes/ppa
   sudo apt-get install -y python3.11 python3.11-venv python3.11-dev
   ```

2. **코드와 라이브러리** (CPU용 torch 포함 약 1.9GB)

   ```bash
   git clone https://github.com/rlawlqls/2026_2_PACS_TeamProject.git ~/pacs
   cd ~/pacs
   python3.11 -m venv .venv
   .venv/bin/pip install --no-cache-dir -r requirements.txt
   ```

3. **설정 파일과 키 복사** — 내 컴퓨터에서 실행합니다. `.env`와 키 파일은 채팅·GitHub에 올리지 않고 `scp`로만 옮깁니다.

   ```bash
   ssh -i <키파일.pem> -p 14083 ubuntu@s.jedutools.io 'mkdir -p ~/pacs-keys ~/pacs-data && chmod 700 ~/pacs-keys'
   scp -i <키파일.pem> -P 14083 <서비스계정키.json> ubuntu@s.jedutools.io:pacs-keys/firebase-key.json
   scp -i <키파일.pem> -P 14083 .env ubuntu@s.jedutools.io:pacs/.env
   ```

   서버에서 `.env`의 아래 네 줄만 서버 값으로 바꾸고 권한을 잠급니다.

   ```text
   APP_ENV=production
   STORAGE_BACKEND=local
   STORAGE_DIR=/home/ubuntu/pacs-data
   FIREBASE_SERVICE_ACCOUNT_PATH=/home/ubuntu/pacs-keys/firebase-key.json
   ```

   ```bash
   chmod 600 ~/pacs/.env ~/pacs-keys/firebase-key.json
   ```

4. **서비스 등록** — `/etc/systemd/system/pacs.service`

   ```ini
   [Unit]
   Description=PACS 영상 품질 자동 점검 (Streamlit)
   After=network-online.target
   Wants=network-online.target

   [Service]
   User=ubuntu
   WorkingDirectory=/home/ubuntu/pacs
   ExecStart=/home/ubuntu/pacs/.venv/bin/streamlit run app.py --server.port 8080 --server.address 0.0.0.0 --server.headless true --browser.gatherUsageStats false
   Restart=always
   RestartSec=5

   [Install]
   WantedBy=multi-user.target
   ```

   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now pacs
   ```

   `.env`는 앱이 직접 읽습니다(`src/config.py`의 `load_dotenv`). systemd의 `EnvironmentFile`은 줄 끝 주석을 값으로 읽기 때문에 쓰지 않습니다.

5. **AI 모델 파일**(273MB)은 처음 AI 촬영 점검을 실행할 때 `~/.torchxrayvision/`에 내려받습니다. 서버에서 처음 실행은 약 45초, 그다음부터는 몇 초 걸립니다. 서버(4GB)에서 잰 최대 메모리는 약 1.05GB였습니다.

### 9.3 업데이트 (`main`에 PR이 머지될 때마다)

```bash
ssh -i <키파일.pem> -p 14083 ubuntu@s.jedutools.io
cd ~/pacs
git pull --ff-only origin main
.venv/bin/pip install --no-cache-dir -r requirements.txt   # requirements.txt가 바뀌었을 때만
sudo systemctl restart pacs
git rev-parse --short HEAD                                   # 배포 버전 (제출할 커밋 SHA와 같아야 함)
```

### 9.4 상태 확인과 복구

| 상황 | 명령 |
|---|---|
| 서비스가 켜져 있나 | `systemctl status pacs` (정상: `active (running)`) |
| 앱이 응답하나 | `curl http://localhost:8080/_stcore/health` (정상: `ok`) |
| 최근 오류 보기 | `journalctl -u pacs -n 100 --no-pager` |
| 다시 켜기 | `sudo systemctl restart pacs` |
| 서버를 재부팅했을 때 | 할 일 없음 (서비스가 자동으로 켜짐). 1분 뒤 주소로 접속해 확인 |
| 디스크 확인 | `df -h /` (영상이 쌓이면 줄어듦. 2026-12-05 기준 3.6GB 남음) |
| 영상 백업 (내 컴퓨터에서) | `rsync -a -e "ssh -i <키파일.pem> -p 14083" ubuntu@s.jedutools.io:pacs-data/ ./backup-pacs-data/` |

**배포 확인 목록**: ① 주소로 접속하면 로그인 화면이 나오고 "개발 모드" 표시가 없음 ② 역할별 계정으로 로그인 → 등록 → 배정 → 검토 → 완료 ③ `sudo systemctl restart pacs` 뒤에도 케이스와 영상이 그대로 ④ 권한 없는 화면(검토자의 사용자 관리 등)이 열리지 않음 ⑤ 서버의 `git rev-parse --short HEAD`가 제출 커밋과 같음

**데이터 주의**: 배포 서버에는 LIDC-IDRI 영상과 코드로 만든 모의 영상만 올립니다. Montgomery 영상·마스크는 서버에 올리지 않습니다 (13절).

---

## 10. 기능별 사용법 (담당자별)

> 각 담당자가 자기 절을 채웁니다 (TEAM_CONTRACT §2). 사용법, 설정값의 의미, 한계를 짧게 적어 주세요.

### 10.1 로그인·계정·케이스 목록·등록·저장 (A 이아림)

- **로그인**: 관리자가 만든 계정으로 로그인. 첫 로그인은 비밀번호 변경 화면만 보입니다. 헤더 [비밀번호 변경]으로 언제든 바꿀 수 있습니다.
- **케이스 목록**: 업무 구분(처리할 업무·재검토 요청·완료된 업무·전체, 건수 표시)과 필터(케이스·검사 종류·담당 검토자·자동 점검·**AI 촬영 점검**). 역할별로 볼 수 있는 케이스만 보입니다 (접수 담당은 본인 등록 건, 검토 담당은 본인 배정 건).
- **영상 등록**: DICOM은 환자 ID·검사 종류·설명을 태그에서 자동 입력(수정 가능), PNG·JPEG는 직접 입력. 25MB 이하. 등록하면 원본을 그대로 보관하고 **자동 화질 점검과 AI 촬영 점검(검사 종류가 X-ray일 때만)**을 실행해 결과를 저장합니다. 점검이 실패하거나 AI 라이브러리가 없어도 등록은 유지됩니다. **같은 파일은 다시 등록할 수 없습니다** (파일 내용의 SHA-256으로 판단, 다른 사람 케이스 정보는 알려 주지 않음).
- **케이스 화면**: 진행 단계, 영상·검사 정보, 역할별 작업(배정·검토 시작·재개), [작업 화면 열기]. 접수 상태에서는 등록자·관리자가 [케이스 삭제](한 번 더 확인)로 케이스와 영상·점검·처리 기록을 함께 지울 수 있습니다. 배정된 뒤에는 지울 수 없습니다.
- **작업 화면**: 영상 뷰어·자동 점검·검토 탭. 검토 담당은 [검토 시작] 뒤에 열 수 있고, 접수 담당에게는 영상 뷰어 탭만 보입니다.
- **사용자 관리**(관리자): 계정 만들기, 역할 변경, 비활성화(퇴사자), 비밀번호 초기화, 삭제(업무 기록이 없는 계정만).

### 10.2 영상 뷰어·CLAHE·ROI (B 김지빈)

케이스를 열고 **작업 화면 → [영상 뷰어·ROI]** 탭에서 씁니다. 케이스를 볼 수 있는 역할이면 모두 쓸 수 있습니다 (접수 담당은 이 탭만 보입니다).

- **영상 처리**: 왼쪽에서 알고리즘(CLAHE·Gaussian·Median)과 설정을 고르고 [처리 적용]을 누르면 원본과 결과가 나란히 나옵니다. [처리 결과 저장]은 결과 영상·설정·ROI를 처리 이력으로 따로 남기며 원본은 덮어쓰지 않습니다.
- **CLAHE 설정**: `clip_limit`(대비 상한, 기본 2.0)은 클수록 대비가 강해지지만 잡음도 커집니다. 격자 수(기본 8×8)는 클수록 더 좁은 영역 기준으로 대비를 맞춥니다. 권장 범위는 **clip_limit 1~4, 격자 4×4~8×8**입니다 ([실험 기록](docs/experiments/clahe.md)).
- **확대·이동**: 확대 배율 1~8배, 확대하면 가로·세로 이동 슬라이더가 켜집니다. 원본과 결과에 같은 범위가 적용되고 [보기 초기화]로 되돌립니다. 영상 오른쪽 위 ⛶로 전체화면을 볼 수 있습니다.
- **ROI 통계**: x·y·가로·세로를 **원본 해상도 좌표**(왼쪽 위가 0, 0)로 입력하면 영상 위에 주황 사각형이 그려지고, 평균·분산·표준편차·최소·최대·픽셀 수와 히스토그램이 원본/처리 결과 열로 나뉘어 나옵니다. [ROI 초기화]는 영상 가운데 절반 크기로 되돌립니다.
- **참고**: 확대·이동은 보이는 범위만 바꾸고, 처리와 통계는 항상 원본 전체 해상도로 계산합니다. CLAHE는 대비가 낮은 영상에는 효과가 있지만, 이미 너무 어둡거나 밝아 잘린 부분은 되살리지 못합니다.

### 10.3 자동 점검·AI 촬영 점검·영상 일괄 점검 (C 박철우)

케이스를 열고 **작업 화면 → [자동 점검]** 탭에서 씁니다. 관리자와 검토 담당에게 보이고, 접수 담당은 등록 직후 화면에서 점검 결과만 봅니다.

- **자동 화질 점검**: 영상을 등록하면 자동으로 실행됩니다. 지표 3개를 재서 기준을 벗어나면 `확인 필요`와 사유를 붙입니다. 밝기 평균이 50 미만이면 **어두움**, 205 초과면 **너무 밝음**, 대비(밝기 표준편차)가 35 미만이면 **낮은 대비**, 선명도(긴 변을 512px로 줄여 잰 Laplacian 분산)가 65 미만이면 **흐림 의심**입니다. 기준값의 근거는 [실험 기록](docs/experiments/quality_thresholds.md)에 있습니다.
- **자동 점검 탭**: 지금 기준으로 다시 잰 결과, 사유 설명, 지표와 기준 표를 보여 주고 저장된 최근 점검과 다르면 알려 줍니다. [현재 결과로 점검 기록 저장]을 누르면 기록이 남고 케이스 목록의 자동 점검 상태가 바뀝니다.
- **AI 촬영 점검**: 탭 아래쪽 [AI 촬영 점검 실행]을 누르면 분할 모델(TorchXRayVision `chestx_det` PSPNet, 추가 학습 없음)이 폐와 심장을 찾아 윤곽선(파랑 오른쪽 폐, 초록 왼쪽 폐, 빨강 심장)을 그리고, 폐가 영상 경계에 닿았는지 봅니다. 결과는 `폐 잘림 없음` / `확인 필요`(잘린 쪽 표시) / `AI 점검 불가`(폐나 심장을 찾지 못함) 중 하나입니다. 영상을 등록할 때 자동으로 한 번 실행되어 결과가 저장되고(케이스 목록의 "AI 촬영 점검" 칸), 이 버튼으로 다시 실행하면 새 결과가 저장됩니다. 1–2초 걸립니다(처음에는 모델을 불러오느라 더 걸림). AI는 폐가 잘렸는지만 보므로, 흐린 영상은 화질 점검이 `확인 필요`여도 AI는 `폐 잘림 없음`일 수 있습니다.
- **영상 일괄 점검**: 케이스 목록의 [영상 일괄 점검]으로 들어갑니다 (접수 담당·관리자). 영상을 한 번에 20장까지 올리고 [점검 시작]을 누르면 장마다 화질 점검과 AI 촬영 점검을 실행해 `통과` / `확인 필요` / `AI 점검 불가` / `읽기 실패`를 표로 보여 줍니다. "확인 필요만 보기"로 걸러 보고, 고른 영상은 원본과 윤곽선을 왼쪽에 나란히 두고 그 오른쪽에서 화질 측정값·기준과 AI 촬영 점검 결과를 읽습니다. 점검만으로는 아무것도 저장하지 않습니다. **DICOM 영상은 골라서 [등록하기]를 누르면** 태그의 검사 정보로 케이스가 만들어지고, 이미 실행한 화질·AI 점검 결과가 그대로 저장됩니다 (여러 장을 한 번에, 다시 실행하지 않음). PNG·JPG는 검사 정보가 없어 [케이스 등록]에서 한 장씩 등록합니다.
- **Gaussian 필터**: 영상 뷰어 탭에서 씁니다 (10.2). `kernel_size`(홀수)는 주변을 얼마나 넓게 볼지, `sigma`는 먼 픽셀을 얼마나 섞을지 정하고 0이면 `kernel_size`에 맞춰 자동으로 정합니다. 권장 범위는 **kernel_size 3–9, 기본 5**입니다. 고르게 퍼진 잡음에는 효과가 있고, 점 잡음에는 Median이 낫습니다 ([실험 기록](docs/experiments/gaussian.md)).
- **DICOM 읽기**: 등록할 때 파일 내용으로 DICOM인지 판별하고, 태그에서 검사 정보를 읽어 입력칸을 채우고, 화면용 8-bit 흑백 영상으로 바꿉니다. 흑백 영상 1장짜리 DICOM만 지원합니다.
- **참고**: `경고 없음`과 `폐 잘림 없음`은 점검 항목에 걸리지 않았다는 뜻이며 의학적 판정이 아닙니다. AI 라이브러리가 설치되지 않은 환경에서는 AI 구역에 안내 문구만 나오고 나머지는 그대로 동작합니다. 기준값을 바꾸지 않고 처음 보는 영상으로 다시 확인한 결과는 [검증 기록](docs/experiments/heldout_validation.md)에 있습니다.

### 10.4 검토·이력·Median (D 이지우)

케이스를 열고 **작업 화면 → [검토·이력]** 탭에서 사용합니다. 관리자는 검토자를 배정할 수 있고, 배정된 검토자와 관리자가 상태 변경·메모 작성·이력 조회를 할 수 있습니다.

- **검토 진행**: 관리자가 접수 상태의 케이스에 활성 검토자 UID를 입력해 [검토자 배정]을 누르면 `접수 → 배정`으로 변경됩니다. 배정된 검토자는 [검토 시작]을 눌러 `검토 중`으로 전환합니다. 추가 확인이 필요하면 사유를 입력한 뒤 [재검토 요청]을 누르고, 이후 [재검토 시작]으로 검토를 다시 진행합니다.
- **검토 완료**: 검토 중인 케이스에서 [검토 완료]를 누르면 완료 상태가 됩니다. 완료 전에는 검토 메모 또는 리포트가 한 건 이상 필요하며, 현재 화면에서는 검토 메모를 저장한 뒤 완료할 수 있습니다.
- **검토 메모**: 배정된 검토자와 관리자가 영상 확인 내용을 입력해 [메모 저장]을 누릅니다. 빈 메모는 저장할 수 없으며, 메모는 선택한 케이스·영상과 연결되어 작성자와 작성 시각이 함께 기록됩니다.
- **통합 이력**: 상태 변경, 검토 메모, 저장한 영상 처리 기록을 최신순으로 표시합니다. 영상 처리 이력에는 사용한 알고리즘과 설정값이 나오며, 시각은 KST로 표시됩니다. 개발 모드에서는 Firestore를 사용하지 않으므로 실제 상태 변경·메모·이력 저장은 확인할 수 없습니다.
- **Median 필터**: **[영상 뷰어·ROI]** 탭에서 알고리즘을 `Median 필터 (점 잡음 제거)`로 선택하고 `kernel_size`를 고른 뒤 [처리 적용]을 누릅니다. 선택값은 3·5·7·9·11이고 화면 기본값은 5입니다. 결과는 원본과 나란히 표시되며 [처리 결과 저장]을 누르면 설정과 함께 처리 이력에 남습니다. 원본 영상은 덮어쓰지 않습니다.
- **Median 설정과 한계**: 주변 픽셀의 중앙값을 사용해 소금·후추 형태의 점 잡음을 줄입니다. 합성 영상 실험에서는 **3×3을 우선 사용하고, 잡음이 강할 때 원본과 비교하며 5×5까지 사용하는 것**이 적절했습니다. 커널이 커질수록 가는 구조와 정상 세부 정보가 사라질 수 있으며, 이미 흐려진 경계를 복구하지는 못합니다. 실제 DICOM에서는 같은 효과를 보장하지 않습니다 ([실험 기록](docs/experiments/median.md)).

## 11. 알려진 한계

- 교육용 시연이며 진단 성능을 주장하지 않습니다. 자동 점검의 `경고 없음`은 팀 기준상 경고가 없다는 뜻일 뿐입니다.
- 뷰어는 Window/Level, 3D·MPR, DICOM 네트워크 통신을 지원하지 않습니다 (TEAM_CONTRACT §3.5).
- 비밀번호 찾기(이메일)는 없습니다. 관리자가 비밀번호를 초기화합니다.
- 중복 등록 방지 기능 이전에 등록된 영상은 중복 확인 대상이 아닙니다.
- 업로드 파일은 서버 폴더(`STORAGE_DIR`)에 저장되며 자동 백업은 없습니다 (수동 백업 방법은 9.4절). 케이스 기록(Firestore)은 로컬 실행과 배포 서버가 함께 쓰므로, 로컬에서 등록한 영상 파일은 서버 폴더로 옮겨야 서버에서 보입니다.
- 배포 주소는 HTTP라 브라우저에 "안전하지 않음"이 표시됩니다. JCloud는 공유 주소(`s.jedutools.io`)의 포트를 나눠 쓰는 구조라 정식 HTTPS 인증서를 적용하지 못했습니다. 시연용 계정에는 실제로 쓰는 비밀번호를 쓰지 않습니다.
- 영상 뷰어는 알고리즘을 한 번에 하나씩 원본에 적용합니다 (여러 알고리즘을 이어서 적용하지 않음).
- 뷰어의 ROI는 영상 위 드래그가 아니라 좌표 입력으로 정하고, 사각형만 지원합니다 (TEAM_CONTRACT §7).
- CLAHE는 고른 영역의 잡음도 함께 키웁니다. 권장 설정은 합성 모의 영상으로 정했고 실제 DICOM으로는 아직 확인하지 않았습니다.
- 자동 화질 점검은 잡음을 보지 않습니다. DICOM은 화면용으로 바꿀 때 밝기 범위를 다시 펼치기 때문에 어두움·너무 밝음·낮은 대비 경고가 거의 나오지 않습니다 (흐림 의심은 DICOM에서도 동작). 처음 보는 영상 114장에서는 정상 영상 2장에 흐림 의심이 잘못 나왔습니다.
- AI 촬영 점검은 정면 흉부 X-ray 전용입니다. 측면 영상은 `AI 점검 불가`로 넘기지만, 뼈 강조 영상은 11장 중 3장을 걸러 내지 못했습니다. 폐가 5% 정도만 잘린 영상은 약 5%를 놓쳤습니다. 분할 정확도는 정답 마스크가 있는 공개 데이터(Montgomery 138장)에서 폐 Dice 0.870, 심장 0.914였습니다 ([검증 기록](docs/experiments/heldout_validation.md)).
- 영상 일괄 점검에서 바로 등록할 수 있는 것은 DICOM뿐입니다. PNG·JPG는 케이스 등록 화면에서 한 장씩 등록합니다.
- _(각 담당자가 자기 기능의 한계를 추가)_

---

## 12. 팀

| 역할 | 이름 | 담당 |
|---|---|---|
| A | 이아림 | 공통 기반(저장·조회·로그인·권한), 목록·케이스·등록·사용자 관리 화면, 배포 |
| B | 김지빈 | CLAHE, ROI, 영상 뷰어 |
| C | 박철우 | Gaussian, 자동 화질 점검, DICOM 읽기, AI 촬영 점검, 일괄 점검 |
| D | 이지우 | Median, 업무 상태·검토·이력·리포트 |

---

## 13. 데이터·AI 모델 출처와 이용 조건

영상 파일과 모델 가중치는 저장소에 넣지 않습니다 (8절의 명령으로 각자 받고, 가중치는 AI를 처음 실행할 때 내려받습니다). 이 서비스가 쓰는 외부 자료와 밝혀야 하는 내용은 아래와 같습니다. 확인일은 2026-12-05입니다.

| 자료 | 어디에 쓰나 | 이용 조건 | 지켜야 하는 것 |
|---|---|---|---|
| **LIDC-IDRI** 흉부 X-ray DICOM (The Cancer Imaging Archive) | 시연 케이스, 기준값 실험, 검증 실험 | CC BY 3.0 | 데이터 인용(DOI 포함)을 반드시 적습니다. 영상을 보여 주거나 나눠 줄 때는 출처와 라이선스를 함께 밝히고, 바꾼 영상(표시용 변환, 필터, 윤곽선)은 바꿨다고 적습니다. 환자를 식별하려는 시도를 하지 않습니다 |
| **Montgomery County CXR Set** (미국 National Library of Medicine) | AI 분할 정확도 측정 실험에만 씁니다. 서비스와 시연에는 쓰지 않습니다 | 데이터 ReadMe의 조건 | **연구 그룹 밖으로 데이터를 공유하지 않습니다.** 영상과 마스크를 저장소, 배포 서버, 보고서 첨부, 채팅 어디에도 올리지 않습니다. 논문 2편을 인용합니다 |
| Montgomery 심장 마스크 (PhysioNet) | 같은 실험 | Open Data Commons Attribution License v1.0 | 데이터 인용을 적습니다 |
| **분할 모델 가중치** `chestx_det` PSPNet (TorchXRayVision이 배포) | AI 촬영 점검 (추가 학습 없이 그대로 사용) | 라이브러리의 이 모델 폴더와 가중치를 공개한 저장소(Deepwise-AILab/ChestX-Det-Dataset)의 `LICENSE`가 모두 Apache-2.0입니다. 가중치에만 따로 붙은 조건은 적혀 있지 않습니다 | 라이브러리 논문과 모델 논문을 인용합니다. 가중치 파일을 저장소에 넣거나 다시 나눠 주지 않습니다 |
| 모의 흉부 X-ray 7종 | 자동 테스트, 개발 모드 | 팀이 코드로 만든 합성 영상 | 실제 영상이 아니라고 표시합니다 |

배포 화면에는 로그인한 뒤 모든 화면 맨 아래에 LIDC-IDRI와 AI 모델의 출처 한 줄이 표시됩니다 (#126, 문구는 `src/ui/style.py`의 `ATTRIBUTION_TEXT`).

**보고서·발표·배포 화면에 적는 인용**

- LIDC-IDRI 데이터 (필수): Armato III, S. G., McLennan, G., Bidaut, L., McNitt-Gray, M. F., Meyer, C. R., Reeves, A. P., … Clarke, L. P. (2015). *Data From LIDC-IDRI* [Data set]. The Cancer Imaging Archive. https://doi.org/10.7937/K9/TCIA.2015.LO9QL9SX
- LIDC-IDRI 논문 (권장): Armato III, S. G., McLennan, G., Bidaut, L., McNitt-Gray, M. F., Meyer, C. R., Reeves, A. P., et al. (2011). The Lung Image Database Consortium (LIDC) and Image Database Resource Initiative (IDRI): A completed reference database of lung nodules on CT scans. *Medical Physics*, 38, 915–931. https://doi.org/10.1118/1.3528204
- TCIA: Clark, K., Vendt, B., Smith, K., Freymann, J., Kirby, J., Koppel, P., … Prior, F. (2013). The Cancer Imaging Archive (TCIA): Maintaining and Operating a Public Information Repository. *Journal of Digital Imaging*, 26(6), 1045–1057. https://doi.org/10.1007/s10278-013-9622-7
- LIDC-IDRI 감사 문구 (보고서에 넣도록 TCIA가 요청): "The authors acknowledge the National Cancer Institute and the Foundation for the National Institutes of Health, and their critical role in the creation of the free publicly available LIDC/IDRI Database used in this study."
- AI 라이브러리: Cohen, J. P., Viviano, J. D., Bertin, P., et al. (2022). TorchXRayVision: A library of chest X-ray datasets and models. *Medical Imaging with Deep Learning (MIDL)*. https://arxiv.org/abs/2111.00595
- AI 모델과 학습 데이터(ChestX-Det): Lian, J., Liu, J., Zhang, S., et al. (2021). A Structure-Aware Relation Network for Thoracic Diseases Detection and Segmentation. *IEEE Transactions on Medical Imaging*. https://arxiv.org/abs/2104.10326
- Montgomery 논문 2편과 심장 마스크 인용은 [sample_data/README.md](sample_data/README.md) 3절에 있습니다.

데이터 인용의 저자 목록은 줄여 적었습니다. 보고서에는 [LIDC-IDRI 컬렉션 페이지](https://www.cancerimagingarchive.net/collection/lidc-idri/)의 전체 인용을 옮겨 적습니다. 모델의 학습 영상은 NIH ChestX-ray14에서 온 것이며, 이 서비스는 그 영상을 쓰지 않습니다.

**라이브러리**: Streamlit, PyTorch, TorchXRayVision, OpenCV, NumPy, pydicom, Pillow, firebase-admin 등은 `requirements.txt`로 설치하며 저장소에 복사해 넣지 않습니다. 패키지에 적힌 라이선스는 Apache-2.0, BSD, MIT, HPND 계열입니다.
