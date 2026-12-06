# ScheduleHelper · 업무 비서

[개발 전 필수 지침](AGENTS.md) · [RC9 실행 화면과 목업 비교 · 다음 개발 인수 조건](docs/ux/RC9-MOCKUP.md)

## Windows 실행

Windows x64에서 설치 EXE를 실행하거나 포터블 ZIP을 풀고 `ScheduleHelper.exe`를 엽니다. Python과 Qt는 패키지에 포함되어 있습니다. 실행 후 패널 오른쪽의 **≡**를 누르면 대시보드가 열립니다. [1.0 출시 후보 설치 EXE](https://github.com/cuuura/schedule-helper/releases/download/python-v1.0.0-rc10/ScheduleHelper-Python-Setup.exe) · [RC10 배포 파일](https://github.com/cuuura/schedule-helper/releases/tag/python-v1.0.0-rc10) · [RC10 Windows 실행 캡처가 포함된 CI 산출물](https://github.com/cuuura/schedule-helper/actions/runs/47594434998/artifacts/15964756454) · [기존 정식 배포본](https://github.com/cuuura/schedule-helper/releases/latest)

첫 실행 마법사에서 평소 근무 종료 시각을 직접 입력합니다. 음성 확인과 기존 자료 가져오기는 건너뛸 수 있습니다. 업무 기록은 상단 **업무 기록** 탭에서 열고, 달력은 월간과 주간 보기를 전환할 수 있습니다.

**설정 → AI 연결·등록**에서 **Claude 구독 로그인…**을 누르면 공식 Windows CLI의 로그인 창이 열립니다. CLI가 없다면 **Claude 설치 안내…**를 엽니다. 로그인 창을 마치면 앱이 연결을 확인하며, **Claude 연결 확인**으로 다시 검사할 수 있습니다. 시험 분석은 **고급 연결 진단 → Claude 구독 검증…**에서 실행합니다. 합성 공문 1건 등록 검사는 로그인한 Claude CLI의 구독 사용량을 사용하며, 별도 임시 데이터베이스에 결과를 저장하고 다시 열어 확인합니다.

앱은 기본 설치 폴더와 Windows `PATH`에서 공식 네이티브 `claude.exe`를 찾습니다. 명령 스크립트만 설치되어 있으면 공식 네이티브 설치 안내가 표시됩니다.

**설정 → 일반 → 세부 설정**에서 포인터가 패널 본문 위에 있을 때의 투명도를 조절할 수 있습니다. 날짜가 적힌 자료를 AI가 기한 없음으로 제안하면 원문을 확인하고 날짜를 입력하거나 기한 없음을 직접 선택합니다.

### 공문에서 업무 등록

1. **Ctrl+Space**로 빠른 입력을 엽니다. 공문을 직접 입력하거나, **Win+Shift+S**로 캡처한 이미지를 붙여넣거나, **파일 추가**로 문서를 선택합니다. 원본이 미처리 자료함에 저장됩니다.
2. **Claude로 분석**을 누르면 공식 Claude Code CLI의 개인 구독 로그인과 도구 차단을 검사합니다. 선택한 본문·캡처와 메모가 구독 서비스에 전송됩니다. 이미 사용 중인 업무 분류가 있으면 그 이름도 분류 후보로 함께 전송합니다. API 키 입력은 필요하지 않습니다. **설정 → AI 연결·등록 → Claude 연결 확인**에서 로그인 상태를 볼 수 있습니다. [Claude Code 설치](https://code.claude.com/docs/en/setup) · [구독 로그인](https://code.claude.com/docs/en/authentication)
3. 제안의 업무명, 날짜와 근거를 확인합니다. 추정되었거나 읽을 수 없는 날짜는 직접 정한 뒤 **선택 업무 등록**을 누릅니다. 등록된 업무를 두 번 클릭하면 마감 조건과 연결 원본을 볼 수 있습니다.
4. 분석 도중 **분석 취소**를 누르면 뒤늦게 도착한 응답도 등록하지 않습니다. 원본과 메모는 미처리 자료함에서 다시 열 수 있습니다.
5. 구독을 사용할 수 없을 때는 **직접 등록**으로 원본에 업무를 연결합니다. **설정 → AI 연결·등록 → 고급 연결 진단 → Codex 연결 확인**에서 공식 CLI 설치와 ChatGPT 로그인 상태를 확인할 수 있습니다. Codex 문서 분석은 도구와 설정 격리의 검증이 남아 보류합니다. 기존 설정에서 Codex를 선택했다면 빠른 입력의 **Claude Code로 전환**을 누르고 **Claude로 분석**으로 저장된 원본을 다시 분석할 수 있습니다.

업무를 추출하지 못한 자료는 **미처리 자료함 → 재시도 대기**에 남습니다. 참고용으로 판정한 자료는 사유를 확인함에 표시합니다.

설치형 음성 입력에서 받아쓴 문장은 도착과 함께 미처리 자료로 저장됩니다. 분석 전 **받아쓰기 교정…**을 눌러 수정하세요. 다시 연 자료에서도 교정할 수 있으며, 여러 번 받아썼다면 고른 부분만 바뀝니다.

**설정 → AI 연결·등록 → AI 전송 정책**에서 감지된 민감정보 가림, 전송 전 확인, 두 정책의 조합 또는 외부 전송 금지를 선택할 수 있습니다. 가림을 켜면 로컬 OCR로 읽은 캡처 글자에서 감지한 민감정보를 가리고 새 이미지로 그립니다. 그림과 표의 구조가 달라질 수 있습니다. 확인 창에는 감지 건수와 실제로 전송할 텍스트 및 캡처를 표시합니다. 가림이나 확인에 필요한 OCR을 사용할 수 없거나 판독이 불충분하면 전송을 중단합니다. 이 경우 캡처를 텍스트로 대체하거나 직접 등록할 수 있습니다. 감지되지 않는 민감정보도 있으므로 기관의 반출 기준을 적용하세요.

Windows에서 가림이나 확인을 사용할 때는 **Program Files → Tesseract-OCR**에 Tesseract를 설치하고 필요한 언어 데이터를 선택하세요. 설정의 **캡처 OCR**에서 설치된 한국어·영어 데이터를 확인할 수 있습니다. [Tesseract 설치 안내](https://tesseract-ocr.github.io/tessdoc/Installation.html)

여러 파일을 추가하면 저장한 파일 수를 표시합니다. 한도나 읽기 오류가 발생한 파일 뒤의 선택 항목은 추가를 멈추고, 그 전에 저장한 파일은 미처리 자료함에 남깁니다.

CSV·Markdown은 로컬에서 읽습니다. 구형 XLS, DOC의 Word 97 이후 본문, HWP v5의 지원 본문은 별도 로컬 작업자에서 일부 추출합니다. 암호 파일이나 읽을 수 없는 본문은 원본을 보관하고 다시 입력할 수 있게 표시합니다.

**업무 기록 → 검색·기록·보고**에서 키워드와 구분·기간·상태·중요도로 오프라인 검색합니다. **AI 자연어 검색…**은 질문과 일부 구분 이름으로 검색 조건을 제안하고, 실제 업무와 원본 조회는 PC에서 실행합니다.

분류 제안에는 원본 근거가 표시됩니다. 등록할 때 분류 사용을 선택하면 해당 업무의 분류와 알림 설정에 반영됩니다.

마감 시각과 제출 조건을 제안하면 인용 근거를 함께 표시합니다. 본문 근거를 찾지 못하면 해당 값을 보류하고, 캡처에서 읽은 내용은 원본 화면에서 직접 확인할 수 있습니다. 확인한 시각과 조건만 업무 세부에 저장합니다.

업무를 새로 등록하면 업무명으로 완료 확인 문구를 만들어 저장합니다. 알림은 저장된 문구를 다시 사용합니다. 문구는 업무 상세에서 수정할 수 있습니다.

텍스트나 첨부 문서에서 제안된 기한과 해당 업무를 함께 확인할 수 있어야 **원문 명시**로 등록합니다. 확인이 필요한 날짜는 원본을 열고 **날짜 확인**에서 직접 정합니다. 시각을 따로 변경할 때도 변경 전후가 이력에 남습니다.

**미처리 자료함**에서 분석 중, 재시도 대기, 처리 제외 자료를 나눠 볼 수 있습니다. **설정 → 일반 → 세부 설정**의 적극적 알림에는 마감 전 알릴 분을 쉼표로 입력합니다. 예를 들어 `90, 15`는 마감 90분 전과 15분 전에 각각 알려줍니다.

### 대화로 업무 관리

대시보드 오른쪽 **AI 대화**와 빠른 입력은 같은 대화 기록을 사용합니다. 업무를 미리 선택하지 않아도 “시설 안전 점검 업무 목록 보여줘”로 저장된 업무를 조회할 수 있습니다. “시설 안전 점검 마감을 12월 18일로 변경해 줘”처럼 변경을 요청하면 대상을 찾아 기존 날짜와 새 날짜를 보여 줍니다. 같은 이름의 업무가 여러 개면 후보를 선택해야 합니다. 승인 대기 항목은 **확인함**에서도 열 수 있습니다.

잘못 적용한 변경은 **변경 취소** 또는 **업무 기록 → 변경 이력**에서 되돌릴 수 있습니다. 이후에 같은 업무를 편집한 경우에는 기존 값을 덮어쓰기 전에 충돌을 표시합니다.

### 데이터와 업데이트

기본 업무 파일은 `%LOCALAPPDATA%\ScheduleHelper\data\schedule.db`입니다. **업무 기록 → 보관·백업**에서 복원 사본을 검증한 뒤 다음 실행에 사용할 DB로 선택할 수 있습니다. 설치형 업데이트는 새 설치 EXE를 실행합니다. 음성은 설치형에서 별도의 서명된 Windows 헬퍼를 선택 설치한 뒤 사용할 수 있습니다. [음성 설정](windows_voice/README.md)

**연간 업무 → 문서에서 일지 검토…**에서 읽은 문서는 **저장한 초안…**에서 다시 열 수 있습니다. 가져오기를 마치기 전에는 **원본 사본 저장…**으로 선택한 파일의 사본을 저장할 수 있습니다. 검토한 행을 가져오면 작업 DB는 초안용 파일 사본을 정리합니다. 이미 생성된 사본은 기존 백업의 보관 기간을 따릅니다.

#### 업데이트 또는 업무 DB 열기에 실패한 경우

1. 실행 중인 ScheduleHelper를 모두 종료하세요. **업무 저장소 열기 실패 → 세부 정보**에서 열려고 한 업무 DB, 업데이트 전에 사용한 원본 DB, 백업 후보를 확인하세요. 이전 형식의 기본 원본은 `%LOCALAPPDATA%\ScheduleHelperSample\tasks.sqlite3`입니다. 이전 버전에서 다른 복원 파일을 선택했다면 실제 원본 경로가 다를 수 있습니다. 앱은 선택한 DB가 사라졌거나 비어 있거나 읽을 수 없으면 새 DB를 만들어 시작하는 대신 실패를 표시합니다.
2. 표시된 원본과 백업을 그대로 보존하고, 업데이트 전에 정상적으로 사용하던 **같은 Python 버전의 포터블 ZIP**을 별도 폴더에 풀어 주세요. 0.8.5에서 업데이트했다면 0.8.5를, 1.0 RC5에서 업데이트했다면 RC5를 사용하세요. [Python 배포 목록](https://github.com/cuuura/schedule-helper/releases) · [Python 0.8.5](https://github.com/cuuura/schedule-helper/releases/tag/python-v0.8.5) · [Python 1.0 RC5](https://github.com/cuuura/schedule-helper/releases/tag/python-v1.0.0-rc5)
3. 그 버전에서 사용하던 원본의 복구 사본이나 그 버전으로 만든 검증된 백업 사본에 `--db`로 연결하세요. 프로그램이 만든 백업은 첨부를 포함한 단일 SQLite 파일입니다. 작동 중이던 데이터 폴더를 복사하는 경우에는 앱을 모두 종료한 뒤 DB 파일 이름을 유지하고 `attachments` 폴더와 `-wal`, `-shm`, `-journal` 파일이 있으면 그 배치를 함께 보존하세요. 복구 사본에서 업무와 원본이 열리는지 확인한 뒤 다시 업데이트하세요.

```powershell
& '.\ScheduleHelper-이전버전\ScheduleHelper.exe' --db 'C:\복구\tasks.sqlite3' --dashboard
```

`--db`로 연 복구 사본은 일반 실행의 DB 선택을 바꾸지 않습니다. 업데이트 후 생긴 업무가 필요하다면 현재 버전이 만든 백업을 현재 버전에서 여세요. 일반 실행을 복구하려면 선택 기록이 가리키는 위치에 검증한 사본을 배치하고 기존 손상 파일은 별도 위치에 보존하세요.

### 소스에서 실행

```powershell
py -3.12 -m pip install -r windows_python/requirements.txt
py -3.12 schedule_helper_app.py --dashboard
```

Python 구현별 검증과 실제 구독·기관 장비에서 확인할 항목을 인수 대조표에 기록했습니다. [설계 인수 대조표](PLAN_ACCEPTANCE.md)

## 이전 C# 샘플

공개한 0.7.1은 WinForms 기반 기술 샘플입니다. 아래는 해당 계열의 사용 설명입니다. [0.7.1 릴리스](https://github.com/cuuura/schedule-helper/releases/tag/v0.7.1-sample)

실행하면 상시 패널과 알림 영역 아이콘이 표시됩니다. 패널 오른쪽 메뉴 또는 알림 영역의 **대시보드 열기**로 전체 화면을 열 수 있습니다. 헤더를 클릭하면 패널 조작 모드로 들어가고 `Esc`로 이전 작업 창에 돌아갑니다. 기본 `Ctrl+Alt+H`로 패널을 숨기거나 다시 표시하며, **설정 → 패널 숨김 단축키…**에서 바꿀 수 있습니다. 기본 SQLite 파일은 `%LOCALAPPDATA%\ScheduleHelper\data\schedule.db`에 있습니다.

### 빠른 입력과 AI 분석

1. `Ctrl+Space` 또는 **빠른 입력**으로 시작합니다. `Win+Shift+S`로 캡처한 뒤 `Ctrl+V`로 붙여넣거나, 텍스트를 붙여넣습니다. PNG·JPEG는 자료당 5장, 장당 5 MiB까지 추가할 수 있으며 분석 1회에 전송할 이미지 합계는 20 MiB입니다. **+ 파일**은 HWPX·DOCX·XLSX·PDF·HWP·TXT·TSV 문서를 자료당 4개, 파일당 20 MiB까지 받습니다.
2. 붙여넣은 자료는 즉시 로컬에 저장됩니다. HWPX·DOCX·XLSX와 텍스트 PDF는 읽을 수 있는 내용을 로컬에서 추출합니다. 구형 HWP, 이미지·암호화 PDF, 추출되지 않은 표·그림·영역은 원본을 보관하므로 필요한 부분을 캡처로 추가할 수 있습니다. **분석**을 누르면 호출 가능한 엔진으로 본문·추출 텍스트·메모와 캡처 이미지가 전송됩니다.
3. 제안에 표시된 업무명과 날짜 근거를 확인합니다. 원문 명시·추정·판독 불가를 구분하며, 추정·판독 불가 날짜는 날짜를 정하거나 기한이 없음을 확인한 뒤 등록합니다. 실패·보류 자료는 **미처리 자료함**에서 다시 열어 재분석하거나 직접 업무를 등록할 수 있습니다. 저장된 제안은 재시작 후에도 검토할 수 있습니다.
4. 업무 지시가 없는 안내문은 사유와 함께 확인함에 표시됩니다. 캡처에서 읽은 공문번호·발신처·시행일은 **공문 연결…**에서 원문 근거를 확인하고 고칠 수 있습니다.
5. 기본 승인 설정은 **항상 확인**입니다. **AI 승인 설정**에서 위험도별 설정을 바꿀 수 있으며, 자동 등록된 업무에는 **실행 취소**가 제공됩니다. 기존 업무를 변경하는 AI 대화는 선택한 업무와 제안을 확인한 뒤 적용합니다.

**설정 → AI 엔진 선택…**에서 Claude Code 구독 또는 Codex CLI 구독을 선택합니다. 분석은 개인 Pro·Max·Ultra 구독으로 로그인한 공식 Claude Code Windows 네이티브 실행 파일(`%USERPROFILE%\.local\bin\claude.exe`)을 사용합니다. 2.1.332는 Windows CI에서 확인한 버전입니다. 앱은 실행 파일의 게시자 서명 또는 검증 해시와 실행 시 도구·설정 격리를 확인합니다. 사전 검사에 합성 입력을 사용하며, 실제 분석까지 두 번의 모델 응답이 구독 사용량에 포함될 수 있습니다. Codex는 설치와 ChatGPT 로그인 상태를 확인할 수 있으며, 자료 분석은 도구 차단·설정 격리 조건이 확인될 때까지 보류합니다. [Claude Code 설치](https://code.claude.com/docs/en/setup) · [Claude Code 인증](https://code.claude.com/docs/en/authentication)

### 업무 일정과 알림

- **업무 관리**에서 제목과 선택 알림 시각을 등록합니다. 미완료 업무는 **편집…**에서 수정하거나 알림을 끌 수 있고, **완료…**에서 대상 확인 후 완료합니다. 상세 화면에서는 내부 마감, 명시 마감 시각, 우선순위, 권장 착수 기준, 완료 확인 문구를 설정할 수 있습니다. **반복 업무…**로 일간·주간 규칙을 등록하면 각 회차가 독립 업무로 생성되고, 반복을 중지해도 이미 생성된 회차가 남습니다.
- **달력**, **업무 진행판**, **일자별 업무**, **브리핑**, **연간 업무**, **확인함**으로 업무를 살펴봅니다. **연간 업무**에서는 업무일지와 학사일정 자료를 가져와 예상 업무를 확인할 수 있습니다. **검색·습관·보고**에서는 자료 검색, 습관 제안, 기간 보고와 CSV·XLSX 내보내기를 제공합니다.
- 일정 계산은 한국 표준시를 사용합니다. **근무일 달력…**에는 2025–2030년 한국 공휴일·대체공휴일이 포함되며, 기관별 휴일·근무일·단축 근무는 날짜별로 수정할 수 있습니다. **근무 종료 시각**의 초기값은 비어 있습니다. 날짜만 지정한 근무일 마감은 해당일 근무 종료부터 초과로 표시하고, 근무 종료가 17시보다 늦을 때만 17시 사전 경고를 표시합니다. 입력한 명시 마감 시각과 날짜는 그대로 사용합니다. [공휴일 출처와 라이선스](THIRD_PARTY_NOTICES.md)
- **패널 표시**에서 오버레이·가장자리 접힘·자리 확보(AppBar)를, **패널에 보일 업무**에서 마감만·전체·우선순위·혼합을 선택합니다. **알림 강도**와 **알림 세부 설정…**에서 기본 강도, 분류·업무별 설정, 조용한 시간을 정합니다. 알림의 확인과 연기는 업무 완료와 별개입니다.
- **복구 요약…**은 놓친 알림, 표시 여부 미상, 대기 재확인 도래, 새 반복 회차를 구분합니다. Windows 로그인 시 자동 실행을 등록하려면 기본 DB로 실행한 뒤 **Windows 로그인 시 실행**을 직접 선택합니다. 앱을 종료하면 알림도 멈춥니다.

진행판에서 업무를 두 번 눌러 **업무 상세 · 내부 마감 → 연결 원본과 근거…**를 열면 해당 업무에 연결된 캡처, 첨부 본문과 AI 추출 근거를 볼 수 있습니다. **추출 결과만** 보관한 자료는 보존된 근거와 원본 보관 상태를 표시합니다.

### 백업과 자료 보관

자동 백업은 DB 옆 `<DB 이름>-automatic-backups` 폴더에 남으며, 앱이 백업을 관리할 때 오늘을 포함한 최근 30일의 자동 백업을 보관합니다. **백업 저장**은 검증된 SQLite 사본을 새 파일에 씁니다. **새 파일로 복원**한 사본은 다음 일반 실행에서 사용할 업무 DB로 선택할 수 있습니다. 수동 백업은 사용자가 관리합니다.

**처리 후 자료 보관**에서 처리 또는 제외가 끝난 자료의 원본과 추출 결과를 함께 보관하거나 추출 결과만 남길 수 있습니다. **업무 기록 → 업무 보관함**에서 원본을 삭제할 때 다른 업무가 공유하는 원본은 보존됩니다. 삭제한 원본도 자동 백업 정리 전까지 남을 수 있으며, 수동으로 만든 사본에는 해당 파일을 지울 때까지 남을 수 있습니다.

### 설치형 음성 입력

설치형 앱과 서명이 신뢰된 별도 Windows 음성 MSIX가 필요합니다. ZIP에 포함된 공개 인증서의 신뢰 등록과 MSIX 설치는 PC의 정책을 따르며, 포터블 EXE는 텍스트로 입력합니다. 빠른 입력의 **음성 입력** 버튼, `Ctrl+Shift+F9` 시작·종료, `Ctrl+Shift+F10`을 누르고 말하기를 지원합니다. 한국어 받아쓰기는 마이크, `ko-KR` 인식기, Windows 온라인 음성 인식을 사용하며 음성이 Microsoft 서비스로 전송됩니다. 기관 PC에서의 설치 권한, 한국어 인식률, PTT 실제 수음 종료 500ms, 온라인 인식 꺼짐은 현장 확인 항목입니다. [음성 설치 절차](windows_voice/README.md) · [현장 기록표](Windows_PoC4.md)

## 검증과 다시 빌드

Windows 자가검사는 임시 DB를 사용합니다. 구독 계정으로 실제 AI 등록을 검증하려면 대상 Windows PC에서 공식 Claude Code CLI에 로그인한 뒤 두 번째 명령을 실행합니다. 합성 공문 이미지 한 장을 전송하고, 결과를 다시 열어 승인과 중복 방지를 확인합니다. 이 검사의 종료 코드 0은 성공, 3은 구독 로그인 필요, 1은 그 밖의 실패입니다.

```powershell
(Start-Process .\ScheduleHelperSample-v7.1.exe -ArgumentList '--self-test' -Wait -PassThru).ExitCode
$probe = Start-Process .\ScheduleHelperSample-v7.1.exe -ArgumentList '--verify-ai-registration' -Wait -PassThru -RedirectStandardError .\schedule-helper-probe-error.txt
$probe.ExitCode
```

소스 빌드에는 .NET 8 SDK와 Windows의 .NET Framework 컴파일러가 필요합니다. PDF 텍스트 도우미를 먼저 빌드해 EXE에 포함합니다. 빌드, 시험, 설치 패키지 구성은 Windows 워크플로에서 확인할 수 있습니다. [Windows 빌드 절차](.github/workflows/windows-sample-release.yml) · [소스](windows_sample/)

## Python CLI와 PoC 자료

Python 3.10 이상에서 실행하는 로컬 검증용 CLI입니다. `--db`를 생략하면 `~/.schedule-helper/tasks.sqlite3`을 사용합니다.

```sh
python -m schedule_helper --db demo.sqlite3 add "보고서 제출" --reminder-at 2026-12-07T17:00:00+09:00
python -m schedule_helper --db demo.sqlite3 list
python -m schedule_helper --db demo.sqlite3 reminders --now 2026-12-07T17:00:00+09:00
python -m schedule_helper --db demo.sqlite3 complete 1
python -m schedule_helper --db demo.sqlite3 list --all
```

알림 시각에는 UTC 오프셋을 포함하며 출력은 UTC입니다. 완료 전까지 같은 알림을 다시 조회할 수 있습니다. 합성 SQLite 복구, 시계 역행, AI 권한, 날짜 경계, CLI 응답 계약의 실행 경로는 저장소의 `*_probe.py`를 참고하세요. [개발 착수 및 검증 상태](ScheduleHelper_Kickoff.md)

### 외부 엔진 PoC 준비 자료

- [PoC-0 대상 PC 기록표](Windows_PoC0.md) · [PoC-4 음성 현장 기록표](Windows_PoC4.md) · [PoC-5 패널과 AppBar 기록표](Windows_PoC5.md)
- [PoC-1 합성 공문 20건](poc1_korean_notices.json) · [PoC-2 합성 이미지 정답표](poc2_fixtures/answers.json)

`python score_image_poc.py results.json`은 이미지별 `id`, `document_number`, `deadline`을 대조하고 항목별 분모와 허위 날짜 수를 집계합니다. `deadline`은 `YYYY-MM-DD` 또는 `null`을 사용합니다. 읽을 수 없는 이미지에 날짜를 만든 경우 종료 코드 1, 입력 형식이 잘못된 경우 2를 반환합니다. 합성 자료는 채점 경로를 확인하는 데 사용합니다.

### 비식별 공문 배치의 실제 응답 기록

자료 목록과 정답 파일을 나눠 작성합니다. 자료 목록은 `schema_version` 1, `provenance`가 `real_redacted`인 UTF-8 JSON입니다. `notices`에 공문 ID와 `text` 또는 `images`를 넣습니다. 두 항목을 함께 넣을 수 있고, 이미지 순서는 목록의 순서를 따릅니다. 목록 파일의 폴더를 기준으로 PNG·JPEG 상대 경로를 작성합니다. 공문 1~500건을 기록할 수 있으며 공문 한 건의 이미지는 최대 5장, 장당 5 MiB, 합계 20 MiB입니다. [공개 비식별 자료 예시](examples/field-quality/materials.json) · [별도 정답 예시](examples/field-quality/labels.json)

본문과 이미지를 검토해 개인 식별정보를 제거하고 외부 전송이 허용된 자료로 목록을 만듭니다. `--confirm-deidentified`를 지정하면 공식 Claude Code CLI가 각 공문의 본문과 이미지를 구독 서비스에 전송합니다. 케이스별 격리 확인과 실제 분석에 구독 사용량이 들 수 있습니다. 정답 파일은 응답을 기록한 뒤 오프라인 품질 비교에서 선택합니다.

```powershell
py -3.12 schedule_helper_app.py --quality-capture --manifest "C:\field\materials.json" --output "C:\field\receipts.json" --confirm-deidentified
```

설치형과 포터블에서 같은 옵션으로 실행할 수 있습니다.

```powershell
$argsForCapture = '--quality-capture --manifest "C:\field\materials.json" --output "C:\field\receipts.json" --confirm-deidentified --cancel-file "C:\field\cancel.flag"'
$capture = Start-Process -FilePath ".\ScheduleHelper.exe" -ArgumentList $argsForCapture -Wait -PassThru
$capture.ExitCode
```

콘솔에서는 `Ctrl+C`로, 패키지에서는 다른 창에서 지정한 `cancel.flag` 파일을 만들어 취소합니다. 완료된 공문의 응답은 지정한 JSON 파일에 차례로 저장합니다. 이어서 기록하려면 취소 파일을 지우고 같은 자료 목록과 출력 경로를 지정합니다. 자료 또는 CLI 버전이 바뀌면 새 응답 파일을 사용합니다. 종료 코드 0은 전체 응답 기록, 130은 취소, 1은 CLI·응답 오류, 2는 경로·형식 오류입니다.
