# Windows EXE의 Codex 기간 등록 실측

설계 §4.1·9·11·12, Q50·57·65, 목업 3쪽, AT-01·02의 실행 시험이다. 고정 합성 원문을 빠른 입력에 직접 입력하고 **Codex로 등록**을 한 번 눌러 위험도 기반 기본 모드의 자동 저장을 확인한다. [선행 시나리오](AI-REGISTRATION-DELIVERY.md) · [시험 원문](../../examples/registration/codex-period-ui.txt)

## 시작 조건

- 해당 커밋의 설치형 또는 포터블 Windows x64 EXE와 저장소가 필요하다. 대화형 데스크톱의 같은 Windows 사용자에서 지원되는 공식 Codex CLI와 ScheduleHelper 전용 ChatGPT 구독 로그인을 미리 준비한다. 기본 Codex 프로필로만 로그인돼 있으면 앱의 **Codex 전용 구독 로그인**에서 로그인한다.
- 시험은 사용자 계정의 공식 로그인 상태를 사용한다. `--db`로 새 폐기용 SQLite에 연결하고, 시험 EXE가 그 파일을 잠갔는지 확인한 뒤 설정과 등록을 조작한다. 로그인 파일·토큰을 가져오거나 덮어쓰는 단계는 없다.
- 실제 합성 자료 전송에 동의할 때만 `-AllowSyntheticTransmission`을 지정한다. CI와 기본 패키지 화면 시험은 이 시나리오를 실행하지 않는다.

## 실행

저장소 루트의 Windows PowerShell에서 실제 빌드 경로와 빌드에 사용한 커밋을 넣는다. 별도 설치한 Windows Python 3.12가 `python`으로 실행되는 환경을 사용한다.

```powershell
$exe = 'C:\test\ScheduleHelper\ScheduleHelper.exe'
$commit = '빌드를 만든 커밋 해시'
$testRoot = Join-Path ([IO.Path]::GetTempPath()) ('ScheduleHelper-codex-period-' + [Guid]::NewGuid().ToString('N'))
powershell.exe -NoProfile -STA -File windows_python\packaged_ui_smoke.ps1 `
  -Executable $exe -BuildCommit $commit -Scenario CodexPeriod -AllowSyntheticTransmission `
  -IsolatedProfile $testRoot -EvidenceDirectory "$testRoot-evidence"
```

앱에서 Codex를 선택하고 원본 없는 연결·권한 사전 확인이 끝날 때까지 기다린다. 저장소에서 지원되는 버전과 점검 결과를 확인하고, 빠른 입력의 등록 버튼을 한 번 클릭한다. 오류나 추가 확인이 생기면 중단하며 다시 보내거나 다른 에이전트로 전환하지 않는다. 성공 시 같은 EXE 파일과 DB를 다시 열어 월간 달력에서 1월 28일·29일을 각각 누른다.

## 관찰과 합격 기준

| 단계 | 합격 기준 |
|---|---|
| 전송 전 | 최초 업무·원본 각 0건, Codex 선택과 지원 버전, 전용 로그인 및 자료 없는 세션 점검 확인 |
| 등록 | 한 번의 등록 클릭으로 자동 저장 1건, 원본 1건·업무 1건·자동 등록 기록 1건, 원본 연결 유지 |
| 재실행 | 같은 업무와 원본 ID, 실제 마감 없음, 달력과 해당 날짜의 업무 화면에서 `2027-01-28 기간 시작`, `2027-01-29 기간 끝` 확인 |

성공한 실행은 지정 증거 폴더에 EXE SHA-256과 빌드 커밋, 감지한 CLI 버전, 날짜와 결과를 담은 `ScheduleHelper-ui-codex-period.json`과 앱 화면 PNG를 남긴다. 업무 DB는 폐기용 폴더에 그대로 두어 실패 원인을 검토할 수 있다. 인증 자료·모델 원문 응답은 증거 폴더에 포함되지 않는다.

DB 검증기의 합성 회귀는 아래 명령으로 실행한다. 실제 Windows EXE와 로그인된 구독은 수동 실행 결과를 받기 전까지 미검증이다.

```powershell
python -m unittest discover -s tests -p test_codex_period_ui_verifier.py -v
```
