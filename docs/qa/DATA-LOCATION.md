# 데이터·백업·기록 위치 (DATA-LOCATION)

요청: "로그 및 앱 데이터를 실행파일 경로에 함께 저장하도록 변경 — 데이터나 로그 등 폴더로 구분해서 저장". 구현은 `schedule_helper/app_paths.py`(경로 결정), `schedule_helper/profile_move.py`(이전), `schedule_helper/working_database.py`(시작 때 호출).

## 폴더 구성 (패키지된 앱)

```
<앱 폴더>\                 설치형: %LOCALAPPDATA%\Programs\ScheduleHelperPython\   포터블: 압축을 푼 폴더
  ScheduleHelper.exe, _internal\ ...
  data\      schedule.db, working-database.json, attachments\(원본 보관), 복원 대기·이전 전 사본
  backups\   기본 업무 DB의 자동 백업(automatic-*.sqlite3, 초기화 직전 복원 사본)
  logs\      errors.log, qt.log, crash-native.log, session.json, abnormal.json, agent_setup.log, mcp-*.log
```

백업을 `data\backups`가 아니라 `backups\`로 둔 이유: 사용자가 "데이터/백업/로그를 폴더로 구분"하길 원했고, 백업은 데이터와 같은 폴더에 두면 폴더째 지우거나 옮길 때 원본과 함께 사라지기 쉽다. 사용자가 직접 고른 다른 업무 DB의 백업은 이전처럼 그 파일 옆 `<이름>-automatic-backups`에 둔다.

## 경로 결정 순서

1. 환경 변수 `SCHEDULEHELPER_HOME`이 있으면 그 폴더가 루트(`data\`, `backups\`, `logs\`). CI·시험·고급 사용자용. 이 경우 이전(이관)은 하지 않는다.
2. 패키지된 앱(frozen)이고 앱 폴더에 쓸 수 있으면 앱 폴더.
3. 그 밖에는 `%LOCALAPPDATA%\ScheduleHelper`. 개발 실행(비 frozen)은 항상 이 배치(`data\schedule-automatic-backups` 포함)여서 기존 시험·개발 동작이 같다. 앱 폴더에 쓸 수 없는 경우(관리자 권한으로 Program Files 설치 등)도 같은 위치로 대체하며 **설정 › 문제 해결 › 버전·저장소 진단**에 저장소·백업·기록 경로와 이유를 보여 준다. 진단 창과 백업·오류 기록 카드에 [폴더 열기]가 있다.

`--mcp`(같은 exe)와 GUI는 같은 함수(`app_paths.default_database_path()`)로 루트를 정하므로 항상 같은 DB를 본다. 단일 실행 이름(파이프)도 이 경로에서 나온다. AI 앱 등록은 exe 경로가 같아 그대로 동작한다.

## 첫 실행 이전 (%LOCALAPPDATA%\ScheduleHelper → 앱 폴더)

조건: 앱 폴더 배치, 새 `data\`에 DB가 없음(선택 기록 `working-database.json`만 있어도 같음), 옛 `%LOCALAPPDATA%\ScheduleHelper\data`가 있고 `moved-to-new-location.txt` 표식이 없음. 표식이 있는데 새 DB가 없는 "잘못 옮겨진 상태"는 아래 복구 절을 본다.

1. 옛 DB를 잠근다(옛 버전이 실행 중이면 시작을 멈추고 "옛 앱을 닫고 다시 실행" 안내. 빈 DB를 새로 만들지 않는다).
2. DB는 SQLite 백업 API로 임시 파일에 복사 → `quick_check` 와 모든 표의 행 수 비교 → 원자적 교체. 원본 보관(attachments)·자동 백업·복원/이전 전 사본·로그는 복사하며 파일 크기를 확인한다.
3. 복사와 검증이 **끝난 뒤에만** 옛 폴더에 `moved-to-new-location.txt`(이동 위치)를 쓰고 **옛 복사본은 지우지 않는다.** 다음 실행부터 새 위치만 쓴다(표식이 있으면 다시 옮기지 않으므로 반복 실행해도 같다).
4. `working-database.json`이 사용자가 고른 다른 위치의 DB(옛 기본 DB와 같은 파일이 아닌 것)를 가리키면 그 DB는 옮기지 않고 선택 기록만 새 `data\`로 옮긴다. 옛 기본 DB 쪽은 그대로 둔다.
5. 0.8.5(`ScheduleHelperSample`) 이관은 새 위치를 대상으로 그대로 동작한다.
6. 이전 과정은 `logs\data-move.log`에 남긴다(아래 형식 절).

### 같은 폴더 판정 (정션·8.3·리디렉션)

옛 앱의 `working-database.json`이 옛 기본 DB를 **다른 철자**로 적어 둘 수 있다: 디렉터리 정션/심볼릭 링크, 8.3 짧은 이름(`C:\Users\HONGGI~1\...`), 리디렉션된 프로필. 문자열 비교(`normcase`는 대소문자만 무시)로는 같은 파일을 다르다고 판단해 "사용자가 고른 다른 DB"로 오해했고, RC67·68은 그 결과 새 `data\`에 포인터만 쓰고 옛 폴더에 표식을 남겼다. 지금은 두 경로가 같은 파일인지 `os.path.samefile`(파일이 있을 때)과 `Path.resolve()`(없을 때)로 판정한다. 같은 파일이면 포인터는 선택 기록으로 옮기지 않고 기본 DB 이전으로 처리한다.

### 잘못 옮겨진 상태 복구

조건: 새 `data\`에 `schedule.db`가 없고(포인터만 있음), 새 포인터가 복원 대기(`pending_restore`) 없이 옛 기본 DB와 같은 파일을 가리키며, 옛 DB가 있음. 옛 폴더의 `moved-to-new-location.txt` 표식은 있어도 진행한다. 시작할 때 이 조건이면 옛 DB를 위 2단계와 같은 방식(백업 API·`quick_check`·행 수 비교·원자적 교체)으로 새 `data\`에 복사하고, 포인터를 새 DB로 다시 쓰고, 표식을 새로 쓴다. 옛 DB가 사용 중이라 복구가 실패하면 이전 오류 창을 띄우지 않고 `data-move.log`에만 남긴 뒤 포인터가 가리키는 옛 DB를 연다(옛 앱이 그 DB를 쥐고 있으면 그 열기에서 "같은 DB의 실행 창" 안내가 난다). 다음 실행에서 다시 시도한다.

### 빈 새 DB일 때 이전 업무 가져오기 질문

조건: 새 기본 DB가 있고 선택 기록이 없거나 그 DB를 가리키며, 새 DB의 사용자 표(`tasks`, `recurrence_rules`, `habit_proposals`, `ai_registration_requests`, `history_import_drafts`, `task_history`, `workspace_chat`)가 모두 비어 있고(처음 만들 때 넣는 설정 행은 세지 않음), 옛 DB에 업무가 1건 이상이며, 사용자가 아직 이 질문에 답한 적이 없음(표식 없음). 판정은 두 DB를 읽기 전용으로 열어 잠금 밖에서 하고, 가져오기는 잠금 안에서 조건을 다시 확인한 뒤 한다. GUI 시작 때만 "이전 업무를 가져올까요?"를 묻는다. **MCP(`--mcp`)는 묻지 않고** 아무것도 옮기지 않는다.

- 예: 이전이 실패한 뒤 어떤 경로로든 새 위치에 빈 DB가 먼저 생겨, 표식이 없어도 "새 DB 있음" 때문에 이전이 다시 시도되지 않는 경우.
- 가져오기를 고르면 지금 새 DB를 `backups\before-previous-import-<시각>.sqlite3`로 백업한 뒤 옛 DB를 복사한다.
- 가져오기는 새 DB의 `-wal`·`-shm`·`-journal`을 정리하고 원자적으로 교체한 뒤 첨부·자동 백업·기록을 덮어쓰지 않고 복사한다. DB가 사용 중이면 "지금 업무 DB는 바뀌지 않았습니다" 오류로 시작을 멈춘다.
- 답은 `data\previous-data-import.json`(`{"decision": "imported"|"declined", "at": 시각}`)에 남기며, 이 표식이 있으면 다시 묻지 않는다.

### 설치 시 실행 중인 앱 닫기

`setup.iss [Setup]`에 `CloseApplications=force`, `RestartApplications=no`. Restart Manager가 `{app}` 안의 파일을 쓰는 프로세스를 찾아 닫으므로 트레이/창 앱과 AI 앱이 띄운 `--mcp` 프로세스가 모두 대상이다(무음 설치 포함). 닫은 앱은 다시 시작하지 않고 마지막 `[Run]`의 "ScheduleHelper 실행"만 쓴다. 이 설정은 **옛 버전이 실행 중일 때도** 적용된다(새 설치 프로그램이 닫는다). 실행 중인 옛 앱이 파일을 잡은 채 설치되면 새 앱이 옛 DB를 잠그지 못해 복사에 실패하던 문제를 막는다.

`AppMutex`는 쓰지 않는다: Claude Desktop 등이 띄운 `--mcp` 프로세스가 같은 exe라서 뮤텍스를 잡으면 AI 앱을 쓰는 사용자는 설치가 계속 막힌다. `windows_installer\ScheduleHelper.iss`는 0.7 샘플용 미사용 정의(이미 `CloseApplications=yes`)라 건드리지 않는다. `Korean.isl`에는 `ApplicationsFound`·`ApplicationsFound2`·`CloseApplications`·`DontCloseApplications`·`ErrorCloseApplications`·`StatusClosingApplications`·`StatusRestartingApplications`가 모두 번역돼 있다.

### logs\data-move.log 형식

한 줄에 한 사건, UTF-8, 이어 쓰기, 탭 구분: `시각(ISO, 시간대 포함)\t단계\tok|fail|skip\t세부`. 단계는 `move-check`(포인터 판정·건너뛴 이유: marker/pointer/no-old-data, 새 DB가 없을 때만), `move`(시작·파일 수·표 행 수·실패), `repair`, `import-offer`(질문·답), `import`(결과·백업 경로). 기록 실패는 앱 동작에 영향을 주지 않는다. 기록 대상: 이전 시작(옛·새 경로, 같은 파일 판정 결과), 복사 검증 결과, 표식 쓰기, 복구 시도·실패 사유, 가져오기 질문과 답. 업무 제목 등 내용은 기록하지 않고 경로·개수만 적는다. 이전이 안 됐다는 문의는 이 파일부터 본다.

### 알려진 이력 (RC67·RC68)

RC67·68은 위 철자 불일치(정션·8.3·리디렉션)가 있으면 옛 DB를 복사하지 못한 채 새 `data\`에 옛 DB를 가리키는 포인터만 쓰고 옛 폴더에 표식을 남겼다. 이 경우 앱은 계속 `%LOCALAPPDATA%`의 옛 DB를 써서 "옮겨지지 않은" 것으로 보였다(데이터는 그대로). 또 설치 프로그램이 실행 중인 옛 앱을 닫지 않아, 옛 앱(또는 Claude Desktop이 띄운 옛 `--mcp`)이 옛 위치에 계속 쓰거나 새 앱의 이전이 잠금으로 실패할 수 있었다. RC69에서 판정 수정, 시작 때 복구, 빈 DB 가져오기 질문, 설치 시 앱 닫기, `data-move.log`를 함께 넣었다.

## 설치·삭제·업데이트

- `setup.iss`의 `[Dirs]`에서 `data`, `backups`, `logs`를 `uninsneveruninstall`로 만들고 `[UninstallDelete]`는 두지 않는다. Inno는 설치한 파일만 지우므로 제거 후에도 세 폴더가 남고(앱 폴더도 남음), 제거 완료 창이 위치를 알려 준다. 같은 폴더에 다시 설치(업데이트 포함)하면 이어서 쓴다. 정적 시험: `tests/test_installer_korean_isl.py`.
- 다른 폴더에 새로 설치하면 그 폴더에서 새로 시작하며, 옛 폴더의 `data\`를 복사해 오면 이어 쓸 수 있다.
- 포터블: 폴더째 옮기면 데이터도 같이 옮겨진다. 새 ZIP을 다른 폴더에 풀면 새로 시작한다(이전 폴더의 `data\`·`backups\`를 복사).

## CI·시험 스크립트

- `windows_python/packaged_ui_smoke.ps1`: 격리 프로필마다 `SCHEDULEHELPER_HOME=<profile>\Local\ScheduleHelper` 지정(dist 폴더에 데이터가 쌓이지 않게). 초기화 경로 확인은 `...\backups`.
- `windows_python/verify_workspace_reset.py`: 같은 환경 변수를 설정. `capture.py`: 스냅샷마다 임시 `app-home` 지정.
- `windows_python/package_smoke.py`: 설치·포터블 시험은 `<exe 폴더>\data\schedule.db`를 확인하고, `verify_old_layout_move`로 옛 배치 → 앱 폴더 이동, 표식, `logs\session.json`, `--mcp`가 같은 DB를 읽는지 확인한다.
- `windows_python/package_smoke.py`의 `verify_old_layout_move`는 실제 업그레이드를 재현한다: 옛 DB와 옛 앱의 포인터(`working-database.json`)를 **정션(`profile_alias`)을 통한 다른 철자**로 적어 두고 실행 → 새 `data\schedule.db`에 업무가 복사됐는지, 새 포인터가 새 DB를 가리키는지, 표식과 `logs\data-move.log`가 있는지 확인한다. 이어 `verify_pointer_only_repair`가 포인터만 남은 RC67·68 상태(새 DB 삭제 + 옛 폴더 표식 유지)를 만들어 시작 때 복구되는지 확인한다. 정션은 `finally`에서 제거한다.
- `tests/test_profile_move_repair.py`: 같은 폴더 판정(정션·8.3 이름·대소문자), 포인터만 남은 상태 복구와 실패해도 시작 허용, 빈 DB 가져오기 질문(백업·표식·MCP 무질문), `data-move.log`.
- `tests/test_installer_korean_isl.py`: `CloseApplications=force`·`RestartApplications=no`·`AppMutex` 없음과 관련 한국어 메시지.
- `tests/test_app_paths.py`: 경로 결정(개발/패키지/환경 변수/쓰기 불가 대체), 이전(검증·표식·반복·선택 DB·사용 중·0.8.5), 로그 위치, MCP 일치.

## 알려진 제약

- 앱 폴더가 OneDrive·동기화 폴더이거나 읽기 전용이면 쓰기 시험이 실패해 대체 위치를 쓴다.
- 대체 위치로 시작한 뒤 앱 폴더를 쓸 수 있게 되면 그때는 새 위치로 이전을 시도한다(옛 폴더에 표식이 없을 때).
