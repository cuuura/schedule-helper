# 강제 종료 진단 기록 (CRASH-LOG)

앱이 갑자기 닫힐 때 원인을 찾기 위해 항상 켜져 있는 가벼운 기록이다. 모두 이 PC의 앱 폴더 `logs\`(개발 실행은 `%LOCALAPPDATA%\ScheduleHelper\logs\`)에만 남고 외부로 보내지 않는다. 구현은 `schedule_helper/crash_log.py`, 진입은 `schedule_helper_app.py`, 안내 띠와 설정 카드는 `schedule_helper/desktop.py`.

## 기록 파일

| 파일 | 프로세스 | 내용 |
| --- | --- | --- |
| `crash-native.log` | 화면 앱 | `faulthandler`(모든 스레드). 접근 위반·abort 같은 네이티브 오류의 파이썬 스택 |
| `errors.log` | 화면 앱 | `sys.excepthook`, `threading.excepthook`, `sys.unraisablehook`: 시각·버전·스레드·트레이스백. Qt 슬롯 예외도 여기에 남고 앱은 계속 실행 |
| `qt.log` | 화면 앱 | Qt 경고·치명 메시지(같은 메시지는 1, 2, 4, 8번째만, 분당 100줄 상한) |
| `session.json` | 화면 앱 | `{pid, version, started, state: running/clean}`. 정상 종료(aboutToQuit, atexit) 때 `clean` |
| `abnormal.json` | 화면 앱 | 마지막 비정상 종료 감지 시각, 이전 마커, Windows 이벤트 |
| `mcp-crash-native.log`, `mcp-errors.log` | `--mcp` 서버 | 같은 방식, 별도 파일. 표준 출력에는 아무것도 쓰지 않음 |

각 파일은 1 MB를 넘으면 `.1` 백업 하나로 회전한다. 따옴표로 묶인 40자 초과 문자열은 `'<N자 생략>'`으로 바꾸고, 사용자 폴더는 `%USERPROFILE%`로 바꾸며, 한 줄은 400자로 자른다(업무 내용 보호).

## 비정상 종료 안내

시작할 때 이전 `session.json`이 `running`이고 그 pid의 프로세스가 없으면(또는 pid가 더 늦게 만든 다른 프로세스면) 비정상 종료로 본다. `errors.log`와 `abnormal.json`에 기록하고, 2초 안에서 `wevtutil qe Application ... Application Error`의 ScheduleHelper 항목을 덧붙인다(실패하면 무시). 메인 창 탐색 줄 아래에 띠 하나가 한 번만 나타난다: "지난번 업무 비서가 비정상 종료됐습니다. [진단 정보 복사] [닫기]". 대화상자가 아니며 포커스를 가져가지 않는다. 같은 비정상 종료는 다시 알리지 않는다.

진단 정보는 버전, Windows 버전, 화면·DPI, 설치 형태(installed/portable), session.json, abnormal.json, errors.log·qt.log·crash-native.log 마지막 200줄, agent_setup.log 마지막 40줄이다. 설정 › 문제 해결 › "오류 기록"의 [오류 기록 복사]로 같은 내용을 복사하고 [폴더 열기]로 폴더를 연다.

## 숨김 시험 스위치

`SCHEDULEHELPER_DEBUG_RAISE=slot`: 시작 2.5초 뒤 Qt 타이머 슬롯에서 예외를 낸다(기록되고 앱은 유지). `=fault`: 같은 시점에 접근 위반을 일으킨다(`crash-native.log`). 일반 사용에서는 설정하지 않는다.

## 시험

`tests/test_crash_log.py`: 훅 기록과 무예외, Qt 슬롯 예외 후 계속 실행, Qt 메시지 중복·상한, 회전, 비식별, 마커 → 비정상 종료 → 한 번만 알림, 띠가 포커스를 가져가지 않음, MCP 별도 파일과 표준 출력 청결. 패키지 확인 절차: 임시 `LOCALAPPDATA`로 실행 → `session.json` running → `taskkill /F` → 재시작 → 띠와 abnormal 기록; `slot`/`fault` 스위치.

한계: Windows 로그오프·종료로 강제 종료된 경우에도 `clean`이 못 남으면 비정상 종료로 보일 수 있다. 작업 관리자 종료도 같은 신호다.
