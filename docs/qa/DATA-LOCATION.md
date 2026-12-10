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

조건: 앱 폴더 배치, 새 `data\`에 DB·선택 기록 없음, 옛 `%LOCALAPPDATA%\ScheduleHelper\data`가 있고 `moved-to-new-location.txt` 표식이 없음.

1. 옛 DB를 잠근다(옛 버전이 실행 중이면 시작을 멈추고 "옛 앱을 닫고 다시 실행" 안내. 빈 DB를 새로 만들지 않는다).
2. DB는 SQLite 백업 API로 임시 파일에 복사 → `quick_check` 와 모든 표의 행 수 비교 → 원자적 교체. 원본 보관(attachments)·자동 백업·복원/이전 전 사본·로그는 복사하며 파일 크기를 확인한다.
3. 옛 폴더에 `moved-to-new-location.txt`(이동 위치)를 쓰고 **옛 복사본은 지우지 않는다.** 다음 실행부터 새 위치만 쓴다(표식이 있으면 다시 옮기지 않으므로 반복 실행해도 같다).
4. `working-database.json`이 사용자가 고른 다른 위치의 DB를 가리키면 그 DB는 옮기지 않고 선택 기록만 새 `data\`로 옮긴다. 옛 기본 DB 쪽은 그대로 둔다.
5. 0.8.5(`ScheduleHelperSample`) 이관은 새 위치를 대상으로 그대로 동작한다.

## 설치·삭제·업데이트

- `setup.iss`의 `[Dirs]`에서 `data`, `backups`, `logs`를 `uninsneveruninstall`로 만들고 `[UninstallDelete]`는 두지 않는다. Inno는 설치한 파일만 지우므로 제거 후에도 세 폴더가 남고(앱 폴더도 남음), 제거 완료 창이 위치를 알려 준다. 같은 폴더에 다시 설치(업데이트 포함)하면 이어서 쓴다. 정적 시험: `tests/test_installer_korean_isl.py`.
- 다른 폴더에 새로 설치하면 그 폴더에서 새로 시작하며, 옛 폴더의 `data\`를 복사해 오면 이어 쓸 수 있다.
- 포터블: 폴더째 옮기면 데이터도 같이 옮겨진다. 새 ZIP을 다른 폴더에 풀면 새로 시작한다(이전 폴더의 `data\`·`backups\`를 복사).

## CI·시험 스크립트

- `windows_python/packaged_ui_smoke.ps1`: 격리 프로필마다 `SCHEDULEHELPER_HOME=<profile>\Local\ScheduleHelper` 지정(dist 폴더에 데이터가 쌓이지 않게). 초기화 경로 확인은 `...\backups`.
- `windows_python/verify_workspace_reset.py`: 같은 환경 변수를 설정. `capture.py`: 스냅샷마다 임시 `app-home` 지정.
- `windows_python/package_smoke.py`: 설치·포터블 시험은 `<exe 폴더>\data\schedule.db`를 확인하고, `verify_old_layout_move`로 옛 배치 → 앱 폴더 이동, 표식, `logs\session.json`, `--mcp`가 같은 DB를 읽는지 확인한다.
- `tests/test_app_paths.py`: 경로 결정(개발/패키지/환경 변수/쓰기 불가 대체), 이전(검증·표식·반복·선택 DB·사용 중·0.8.5), 로그 위치, MCP 일치.

## 알려진 제약

- 앱 폴더가 OneDrive·동기화 폴더이거나 읽기 전용이면 쓰기 시험이 실패해 대체 위치를 쓴다.
- 대체 위치로 시작한 뒤 앱 폴더를 쓸 수 있게 되면 그때는 새 위치로 이전을 시도한다(옛 폴더에 표식이 없을 때).
