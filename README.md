# 스케쥴 헬퍼

## Windows 데스크톱 샘플

`ScheduleHelperSample.exe`를 더블클릭하면 항상 위에 표시되는 업무 패널이 열린다. 업무 제목을 입력하고 필요하면 알림 시각을 설정한다. 해당 시각에 도달한 미완료 업무는 패널에서 강조 표시되며, 업무를 선택해 `완료…`에서 확인하면 처리된다. 기본 SQLite 파일은 `%LOCALAPPDATA%\ScheduleHelperSample\tasks.sqlite3`에 있다.

### 문서 및 캡처로 업무 등록

1. 업무 패널의 `빠른 입력…` 또는 `Ctrl+Space`로 빠른 입력을 연다. `Win+Shift+S`로 캡처한 뒤 `Ctrl+V`로 붙여넣는다. 텍스트도 붙여넣을 수 있다. PNG·JPEG 캡처는 한 자료에 최대 5장, 각 5 MiB까지 추가할 수 있다. `+ 파일`에서 HWPX·DOCX·XLSX·PDF·HWP·TXT·TSV 원본을 자료마다 4개, 파일당 20 MiB까지 추가할 수 있다.
2. 원본은 붙여넣는 즉시 로컬 자료함에 저장된다. 메모를 추가하고 전송 대상을 확인한 뒤 `분석`을 누르면 앱이 개인 Windows PC에 설치된 공식 Claude Code CLI를 실행한다. 구독 인증은 공식 CLI에서 직접 진행한다. v6이 검증하는 설치본은 Claude Code 2.1.332의 Windows x64 네이티브 파일(`%USERPROFILE%\.local\bin\claude.exe`)이다. 다른 버전에서는 원본이 자료함에 남는다.
   HWPX·DOCX·XLSX·텍스트 파일과 텍스트가 포함된 PDF는 이 PC에서 읽는다. 이미지로 스캔한 PDF, 구형 HWP 또는 읽지 못한 영역은 원본을 보관한 뒤 캡처로 추가할 수 있다. 분석에는 읽은 본문과 선택한 캡처가 쓰인다. PDF 텍스트를 읽는 프로그램은 [PdfPig 0.1.16](https://github.com/UglyToad/PdfPig/releases/tag/v0.1.16)을 포함한다. [라이선스](windows_pdf/LICENSE-PdfPig.txt) · [고지](windows_pdf/NOTICES-PdfPig.txt)
3. 제안에서 업무명, 날짜 근거, 원문 명시·추정·판독 불가 표시를 확인한다. 추정되거나 판독할 수 없는 날짜는 직접 확인한 후 등록한다. 마감일을 비워 두는 것도 가능하다.
4. 분석이 실패하면 같은 자료를 다시 열어 재시도하거나 직접 업무를 등록한다. 저장된 제안은 재시작 후에도 자료함에서 확인할 수 있다.

개인 PC의 공식 CLI에서 `claude --version`으로 버전을, `claude auth status --text`로 로그인 상태를 확인할 수 있다. 이 샘플은 개인 Pro·Max·Ultra 구독을 대상으로 한다. 분석 버튼을 누르면 CLI가 먼저 고정된 합성 입력으로 해당 세션의 도구와 응답 형식을 확인한 뒤 캡처와 메모를 처리한다. 두 차례의 모델 응답이 구독 사용량에 포함될 수 있다. [공식 설치 안내](https://code.claude.com/docs/en/setup) · [인증 안내](https://code.claude.com/docs/en/authentication)

### 업무 패널과 알림

목록에서 `전체`, `미완료`, `알림 도달`, `완료`를 선택할 수 있다. 재시작하거나 절전에서 복귀하면 마지막 패널 확인 이후에 도달한 미완료 알림을 `복구 요약…`에서 확인할 수 있다. `목록 모두 확인`을 누를 때까지 보고가 저장된다. 표시되는 시간은 마지막 패널 확인 시각부터의 경과다.

미완료 업무를 선택해 `편집…`에서 제목과 알림 시각을 변경하거나 `알림 사용`을 해제할 수 있다. `마감일…`은 업무의 날짜 마감을 알림 시각과 별도로 설정한다. `근무 종료…`에 시각을 설정하면 마감일의 해당 시각부터 마감 초과로 표시된다. 근무 종료가 17시보다 늦으면 17시부터 사전 경고를 표시한다.

`반복 업무…`에서 제목, 시작 날짜, 매일 또는 매주를 선택하면 도래한 회차가 각자의 마감일을 가진 업무로 생성된다. 완료와 편집은 회차별로 적용한다. 반복을 중지하면 중지 당일까지 도래한 회차를 보존한다.

`백업 저장…`은 현재 업무와 복구 기록을 검증된 SQLite 사본으로 저장한다. `복원…`은 백업을 검증해 새 DB 파일로 복원하고, 원하면 새 창에서 연다. 복원은 원본 백업과 현재 업무 DB를 보존하며 새 파일 이름을 사용한다.

창을 직접 닫으면 앱이 꺼져 있는 동안 알림을 받을 수 없다는 확인 창이 나온다. Windows 로그인 시 자동으로 열려면 기본 데이터베이스로 실행한 뒤 `Windows 로그인 시 실행`을 선택한다. 해제하면 이 샘플의 현재 사용자 시작 등록이 제거된다.

샘플에는 Windows 10 또는 11 x64와 .NET Framework 4.8 이상이 필요하다. 수동·AI 업무 등록과 패널 알림을 제공한다. Q61 오버레이의 본문 투과와 포커스, 설치형 음성 헬퍼, 대상 PC 구독 인증과 OS 알림은 각 PoC의 현장 검증 범위다. 샘플의 소스는 [windows_sample](windows_sample/)에 있다.

다시 빌드하려면 .NET 8 SDK가 설치된 PC에서 Windows PowerShell을 열고 저장소 루트에서 다음 명령을 실행한다.

```powershell
.\windows_pdf\Build-PdfReader.ps1 -OutputDirectory (Join-Path $env:TEMP 'ScheduleHelperPdfReader')
$pdfReader = Join-Path $env:TEMP 'ScheduleHelperPdfReader\ScheduleHelperPdfReader.exe'
$framework = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$sources = @(Get-ChildItem .\windows_sample\*.cs | ForEach-Object FullName)
& "$framework\csc.exe" /nologo /warnaserror /target:winexe /platform:x64 /codepage:65001 `
    /win32manifest:windows_sample\ScheduleHelperSample.manifest /out:ScheduleHelperSample.exe `
    /reference:System.dll /reference:System.Core.dll /reference:System.Drawing.dll `
    /reference:System.Windows.Forms.dll /reference:System.Web.Extensions.dll `
    /reference:System.Xml.dll /reference:System.Xml.Linq.dll /reference:System.IO.Compression.dll `
    "/resource:$pdfReader,ScheduleHelperSample.PdfReader.exe" $sources
```

Windows에서 임시 DB를 사용하는 저장·복원 자가검사는 아래 명령으로 실행한다. 종료 코드 0은 통과다.

```powershell
$probe = Start-Process .\ScheduleHelperSample.exe -ArgumentList '--self-test' -Wait -PassThru
$probe.ExitCode
```

### 구독 계정으로 실제 AI 등록 검증

공식 CLI에 구독 로그인한 Windows PC에서 아래 명령을 실행하면 합성 공문 이미지 한 장과 짧은 추출 요청을 전송한다. 원문을 임시 DB에 저장한 뒤 CLI 결과의 업무명과 마감일을 검사하고, DB를 다시 열어 승인과 중복 방지를 확인한다. 종료 코드 0은 성공, 3은 구독 로그인 필요, 1은 그 밖의 검증 실패다. 실패한 단계는 표준 오류 파일에 기록된다. 실제 업무 DB는 이 검사에 사용하지 않는다.

```powershell
$probe = Start-Process .\ScheduleHelperSample-v6.exe -ArgumentList '--verify-ai-registration' `
    -Wait -PassThru -RedirectStandardError .\schedule-helper-probe-error.txt
$probe.ExitCode
```

## Python CLI

합성 업무 데이터로 수동 등록·조회·완료 흐름을 확인하는 내부 검증용 오프라인 CLI 프로토타입입니다. 업무는 로컬 SQLite에 저장됩니다. Python 3.10 이상에서 별도 패키지 설치나 로그인 없이 사용할 수 있습니다.

## 사용법

저장소 루트에서 아래 명령을 실행합니다. 예시의 `--db demo.sqlite3`을 빼면 `~/.schedule-helper/tasks.sqlite3`을 사용합니다.

```sh
python -m schedule_helper --db demo.sqlite3 add "보고서 제출" --reminder-at 2026-12-07T17:00:00+09:00
python -m schedule_helper --db demo.sqlite3 list
python -m schedule_helper --db demo.sqlite3 reminders --now 2026-12-07T17:00:00+09:00
python -m schedule_helper --db demo.sqlite3 complete 1
python -m schedule_helper --db demo.sqlite3 list --all
```

- `add`에서 알림 시각은 생략할 수 있습니다. 시각을 지정할 때는 `+09:00`처럼 시간대 오프셋을 포함합니다. 출력 시각은 UTC입니다.
- `list`는 미완료 업무를 표시합니다. `list --all`은 완료 업무도 표시합니다. `complete`에는 목록에 표시된 업무 번호를 사용합니다. 예시의 `1`은 새 데이터베이스에서 처음 등록한 업무 번호입니다.
- `reminders`는 명령을 실행할 때 기준 시각에 도달한 미완료 업무의 알림을 보여 줍니다. `--now`를 생략하면 현재 시각을 사용합니다. 같은 업무의 알림은 완료 처리하기 전까지 다시 조회할 수 있습니다.

## 착수 검증

- `python recovery_probe.py`는 합성 입력으로 복수 업무의 일괄 적용과 롤백, 반복 회차 500건의 복구와 재처리, 백업 및 복원을 확인합니다.
- `python reminder_recovery_probe.py`는 합성 시계와 별도 표시용 SQLite 데이터베이스를 사용해 놓친 알림과 표시 여부 미상 알림을 구분하고, 시계가 되돌아가도 복구 결과가 중복되지 않는지 확인합니다.
- `python policy_probe.py`는 합성 모델 응답으로 기존 업무 변경 권한, 앱 확인과 변경 대상의 일치 여부, 격리된 모의 호출의 응답 오류로 인한 수동 모드 전환을 확인합니다.
- `python deadline_probe.py`는 합성 근무 종료 시각으로 날짜 마감의 초과 시점과 17시 사전 경고의 예약 조건을 확인합니다.
- `python cli_contract_probe.py`는 Linux 합성 프로세스에서 20건 응답 스키마, 오류 분류, 타임아웃·취소 뒤 프로세스 정리를 확인합니다. 실제 CLI 인증과 Windows 프로세스 트리 종료는 현장 검증 범위입니다.

대상 Windows PC 반입과 실행은 검증 대기 중입니다. 오버레이, 음성, 외부 AI 연결, OS 알림도 후속 검증 범위입니다. [착수 문서](ScheduleHelper_Kickoff.md)

### 외부 엔진 PoC 준비 자료

- [Windows PoC-0](Windows_PoC0.md)에는 대상 PC 반입 절차, 실행용 합성 공문, 결과 기록표가 있습니다.
- [Windows PoC-5](Windows_PoC5.md)에는 오버레이와 AppBar의 현장 검증 절차와 판정표가 있습니다.
- [Windows PoC-4](Windows_PoC4.md)에는 일반 사용자 설치와 음성 입력 A/B/C의 현장 판정표가 있습니다.
- [PoC-1 한국어 합성 공문](poc1_korean_notices.json)은 양쪽 엔진에 공통으로 사용할 입력 20건과 대조용 기대값을 담고 있습니다. 엔진 입력에는 각 사례의 `document`만 넣습니다.
- [PoC-2 이미지 정답표](poc2_fixtures/answers.json)는 표, 다중 페이지, 잘린 화면, 저해상도, 판독 불가 화면의 합성 사례 5건을 정의합니다. 엔진에는 각 사례의 이미지와 추출 요청만 전달하고, 다중 페이지의 이미지는 같은 요청에 묶습니다. 엔진 버전과 호출 방식을 결과와 함께 기록합니다.

각 이미지 사례의 관측값을 `id`, `document_number`, `deadline` 필드를 가진 JSON 배열로 정리합니다. 마감일은 `YYYY-MM-DD` 형식을 사용하고, 이미지에 값이 없거나 판독할 수 없다는 엔진 응답은 `null`로 기록합니다. 예를 들어 잘린 화면에서 번호만 추출했다면 `{"id":"cropped","document_number":"가상-103","deadline":null}`로 기록합니다. `python score_image_poc.py results.json`은 전 사례가 들어 있는 결과에서 항목별 정답 수와 분모, 값 부재 시 허위 추출 건수, 판독 불가 이미지의 허위 날짜 건수를 집계합니다. 판독 불가 이미지에 허위 날짜가 있으면 종료 코드 1을 반환하고 결과 형식이 잘못되면 2를 반환합니다. 이 합성 자료로 채점 경로를 검증하며 실제 엔진 정확도는 현장 실측으로 기록합니다.
