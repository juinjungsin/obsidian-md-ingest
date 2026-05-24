# MD Maker

MD Maker는 로컬 PC에서 문서를 `md`, `csv`, `pdf`로 변환하는 Windows 데스크톱 앱입니다.  
Obsidian에서 바로 읽기 어려운 문서를 `ingest/` 폴더에 넣고, 앱에서 수동으로 변환을 실행하는 구조입니다.

Repository:
- `https://github.com/juinjungsin/obsidian-md-ingest`

## 개요

이 프로젝트는 아래 목적에 맞춰 설계되었습니다.

- 원본 파일은 유지
- 로컬 PC에서만 변환
- `ingest/` 폴더 기반 수동 실행
- `md/`, `csv/`, `pdf/` 출력
- 한글 문서와 한글 OCR 대응
- Obsidian 사용 전 전처리 도구로 활용

## 지원 환경

- OS: Windows 10/11
- Python: 3.11 이상 권장
- UI: Tkinter 기반

## 지원 입력 형식

- `.txt`
- `.html`, `.htm`
- `.docx`
- `.pptx`
- `.xlsx`
- `.pdf`
- `.doc`, `.ppt`, `.xls`
- `.hwp`, `.hwpx`

## 출력 형식

- `md`
- `csv`
- `pdf`

## 핵심 기능

- 파일당 최대 `50MB`
- 작은 파일부터 순차 처리
- 진행률 표시
- 실행 로그 표시
- 일자별 변환 로그 파일 저장
- 한글 친화 기본값
  - 텍스트: `UTF-8`
  - CSV: `UTF-8 with BOM`
  - UI/PDF 폰트: `Malgun Gothic`

## 폴더 구조

앱은 실행 위치를 기준으로 아래 폴더를 사용합니다.

- `ingest/`: 입력 파일
- `md/`: Markdown 결과
- `csv/`: CSV 결과
- `pdf/`: PDF 결과
- `failed/`: 실패한 원본 파일 복사본
- `log/`: 일자별 실행 로그
- `state/`: manifest, eval, 임시 상태 파일
- `tools/`: `unhwp.exe`, `tessdata` 등 외부 도구

중요:

- 이 앱은 특정 사용자 PC 경로에 고정되지 않습니다.
- zip으로 받아도 되고, Git clone으로 받아도 됩니다.
- 압축 해제 또는 clone 받은 폴더 위치를 기준으로 동작합니다.

## 빠른 시작

1. 이 저장소를 clone 또는 다운로드
2. Python 설치
3. `pip install -r requirements.txt`
4. LibreOffice 설치
5. Tesseract OCR 설치
6. `unhwp.exe` 준비
7. `python app.py` 실행
8. `ingest/`에 파일 복사
9. `Ingest Ready Files` 클릭

## 1. 저장소 받기

### Git clone

```powershell
git clone https://github.com/juinjungsin/obsidian-md-ingest.git
cd obsidian-md-ingest
```

### ZIP 다운로드

1. GitHub 저장소 페이지 접속
2. `Code`
3. `Download ZIP`
4. 압축 해제
5. 압축 해제한 폴더에서 PowerShell 실행

## 2. Python 설치

공식 다운로드:
- Python Windows 다운로드: https://www.python.org/downloads/windows/

설치 권장:
- `Add python.exe to PATH` 체크
- 64-bit 버전 사용

설치 확인:

```powershell
python --version
```

또는

```powershell
py --version
```

공식 참고:
- Python Releases for Windows: https://www.python.org/downloads/windows/

## 3. Python 패키지 설치

프로젝트 루트에서 실행:

```powershell
python -m pip install -r requirements.txt
```

`python` 명령이 없으면:

```powershell
py -m pip install -r requirements.txt
```

현재 주요 패키지:

- `markdownify`
- `mammoth`
- `markitdown`
- `openpyxl`
- `python-pptx`
- `pypdf`
- `pypdfium2`
- `pillow`
- `opencv-python`

선택 사항:

```powershell
python -m venv .venv
.\.venv\Scripts\activate
python -m pip install -r requirements.txt
```

## 4. 외부 프로그램 설치

이 앱은 일부 형식 변환을 위해 별도 프로그램이 필요합니다.

### 4-1. LibreOffice

필요한 이유:

- `.doc`
- `.ppt`
- `.xls`

공식 다운로드:
- https://www.libreoffice.org/download/Windows

설치 후 확인:

```powershell
where soffice
```

또는 일반적인 설치 위치 확인:

- `C:\Program Files\LibreOffice\program\soffice.exe`

공식 참고:
- LibreOffice Windows download: https://www.libreoffice.org/download/Windows

### 4-2. Tesseract OCR

필요한 이유:

- 이미지형 PPT OCR
- 텍스트 레이어가 없는 PDF OCR

공식 문서 참고:
- Tesseract installation docs: https://github.com/tesseract-ocr/tessdoc/blob/main/Installation.md

Windows 설치 참고:
- Tesseract wiki downloads: https://github.com/tesseract-ocr/tesseract/wiki/Downloads

실무 권장:

- Windows에서는 UB Mannheim 빌드 사용 사례가 많음
- 한국어 OCR을 위해 `kor.traineddata` 필요

설치 후 확인:

```powershell
tesseract --version
```

또는

```powershell
tesseract --list-langs
```

확인 포인트:

- `kor`
- `eng`
- 또는 `script/Hangul`

앱에서 사용하는 위치:

- 기본 설치 경로
- 또는 `tools/tessdata/`

### 4-3. unhwp

필요한 이유:

- `.hwp`
- `.hwpx`

공식 저장소:
- https://github.com/iyulab/unhwp

권장 다운로드:
- GitHub Releases에서 Windows CLI zip 다운로드

권장 배치:

- `tools/unhwp.exe`

확인:

```powershell
.\tools\unhwp.exe --version
```

### 4-4. Microsoft Edge

필요한 이유:

- `pdf` 출력 렌더링

대부분 Windows 10/11에는 기본 포함되어 있습니다.

확인:

```powershell
where msedge
```

## 5. 앱 실행

### UI 실행

프로젝트 루트에서:

```powershell
python app.py
```

또는:

```powershell
py app.py
```

배치 파일 사용:

```powershell
.\run_app.bat
```

`run_app.bat` 동작 방식:

- `.venv\Scripts\python.exe` 우선
- `venv\Scripts\python.exe`
- `py`
- `python`

### Headless 실행

Markdown만:

```powershell
python app.py --headless --formats md
```

복수 포맷:

```powershell
python app.py --headless --formats md,csv,pdf
```

드라이런:

```powershell
python app.py --headless --dry-run --formats md
```

Synthetic dry test:

```powershell
python app.py --dry-test
```

## 6. 실행 후 사용 방법

1. 앱 실행
2. `ingest/` 폴더에 변환할 파일 복사
3. 출력 형식 선택
4. `Refresh` 클릭
5. `Ready To Ingest` 목록 확인
6. `Ingest Ready Files` 클릭
7. 진행률과 `Run Log` 확인
8. 결과를 `md/`, `csv/`, `pdf/` 폴더에서 확인

참고:

- `Dry Run + Eval`은 실제 출력 저장 없이 변환/평가만 수행합니다.
- 성공한 파일은 현재 실행 세션에서 `Ready To Ingest` 목록에서 숨겨집니다.

## 7. 결과물과 로그 확인 위치

- Markdown 결과: `md/`
- CSV 결과: `csv/`
- PDF 결과: `pdf/`
- 실패 파일: `failed/`
- 실행 로그: `log/YYYYMMDD변환log.txt`
- 평가 리포트: `state/eval/`

## 8. 평가

- 기본 기준: `97%`
- 기본 개념:
  - `token recall 90%`
  - `sequence ratio 10%`

주의:

- synthetic dry test는 파이프라인 자체 점검용입니다.
- 실제 문서 품질 평가는 사용자 샘플 문서 기준으로 별도 검토가 필요합니다.

## 9. 로컬 처리 정책

현재 앱은 로컬 파일 기준으로 동작합니다.

- 입력 파일은 로컬 경로에서만 읽음
- `LibreOffice`, `unhwp`, `Tesseract`는 로컬 subprocess 실행
- 앱 코드 자체에는 문서 내용을 외부로 업로드하는 경로가 없음

주의:

- `pdf` 출력은 로컬 `Microsoft Edge` headless 렌더링 사용
- 문서 내용은 로컬 `file:///...` 경로로 전달되지만, 브라우저 프로세스의 배경 통신까지 0이라고 보장하는 것은 아닙니다

## 10. 자주 겪는 문제

### 앱이 실행되지 않음

확인:

```powershell
python --version
```

또는:

```powershell
py --version
```

그 다음:

```powershell
python app.py
```

### `run_app.bat`가 실행되지 않음

PowerShell에서는 아래처럼 실행해야 합니다.

```powershell
.\run_app.bat
```

### `Ready To Ingest`가 비어 있음

확인 항목:

- 파일이 `ingest/` 안에 있는지
- 지원 확장자인지
- 파일 크기가 `50MB` 이하인지
- 현재 실행 세션에서 이미 성공 처리되어 숨겨진 것은 아닌지
- `Refresh`를 눌렀는지

### `.doc`, `.ppt`, `.xls`가 변환되지 않음

대개 LibreOffice 문제입니다.

확인:

```powershell
where soffice
```

### `.hwp`, `.hwpx`가 변환되지 않음

`unhwp.exe`가 필요합니다.

확인:

```powershell
.\tools\unhwp.exe --version
```

### 한글 OCR 품질이 낮음

확인 항목:

- Tesseract 설치 여부
- `kor.traineddata` 존재 여부
- `tesseract --list-langs`에 `kor` 또는 `script/Hangul` 표시 여부
- 원본 문서가 이미지형인지 여부

### PDF 출력이 안 됨

Edge가 필요합니다.

확인:

```powershell
where msedge
```

## 11. GitHub 업로드 기준

이 저장소는 GitHub 업로드를 고려해 아래 원칙으로 관리합니다.

- 소스 코드만 commit
- 생성 결과물은 commit 제외
- 개인 PC 절대 경로는 문서와 스크립트에서 제거
- `ingest/`, `md/`, `csv/`, `pdf/`, `failed/`, `log/`, `state/`, `tools/`는 로컬 작업 폴더로 사용

## Quick Start

1. Install Python 3.11+
2. Clone this repository
3. Run `python -m pip install -r requirements.txt`
4. Install LibreOffice, Tesseract OCR, and Edge
5. Put `unhwp.exe` in `tools/`
6. Run `python app.py`
7. Copy files into `ingest/`
8. Click `Ingest Ready Files`
