# AI 연결 화면과 안내 창(M3) 인수 시나리오

- 근거: [에이전트 연결(MCP) 설계](../design/AGENT-MCP.md) §4(전체)·§6(Codex 승인)·§7 M3, 목업 `mcp-ui.html` 1·2번과 6번 오른쪽. 등록 백엔드는 [MCP-REGISTRATION](MCP-REGISTRATION.md), 서버는 [MCP-SERVER](MCP-SERVER.md)(MCP-16 `agent.last_client`).
- 구현: `schedule_helper/qt_agent_connection.py` (`AgentConnectionPage`, `AgentSetupWizard`, `Backend`/`PreviewBackend`, `run_self_check`, `render_snapshots`). 이 단계에서는 앱 창에 연결하지 않는다(독립 위젯).
- 자동 시험: `tests/test_qt_agent_connection.py`(오프스크린 Qt, 가짜 백엔드와 가짜 서버 프로세스. 실제 하위 프로세스·설치·네트워크 없음. `subprocess.Popen`을 막고 실행한다).
- 화면 검수: `python -m schedule_helper.qt_agent_connection <폴더>`가 `widget.grab()` PNG를 저장한다(기본 폭과 760px). 전체 화면 캡처는 쓰지 않는다.

**공통 시작 상태:** LOCALAPPDATA·APPDATA·USERPROFILE·HOME·CODEX_HOME은 임시 폴더. 설정 저장소는 메모리 가짜 또는 임시 `DesktopStore`. 백엔드는 `PreviewBackend`(호출 기록, 결과 주입).

| ID | 점검 | 조작 | 합격 기준 | 검증 |
|---|---|---|---|---|
| UI-01 상태 칩 | 카드 상태 5종 | 설치 없음 / Codex 로그인 파일 없음 / 설치됨·미등록 / 등록됨(경로 다름 포함) / 정책 차단 | 칩 `설치 안 됨` `로그인 필요` `연결 안 됨` `연결됨` `회사 정책으로 사용할 수 없음`. 경로가 다른 등록은 `연결 안 됨`+`다시 등록`. 차단은 버튼 없음 | 합성 |
| UI-02 다음 행동 하나 | 강조 버튼 | 위 상태별 | 강조 버튼은 카드마다 하나: `설치하고 연결` / `로그인하기` / `연결하기` / `다시 등록` / `Claude 열기`·`ChatGPT 열기`. `다시 등록`·`연결 해제`는 연결된 뒤에만 | 합성 |
| UI-03 마지막 사용 | `agent.last_client` | claude-ai, claude-code, codex-mcp-client, 모르는 이름, 자체 점검 이름 | 이름에 맞는 카드에만 `마지막 사용 오늘 HH:MM`(어제/날짜 형식 포함). 모르는 이름·자체 점검 이름은 어느 카드에도 없음. 기록 없으면 `아직 사용 기록 없음` | 합성 |
| UI-04 추천 | 추천 카드 | 둘 다 없음 / Codex만 / 둘 다 / Claude 차단 | 설치된 쪽 먼저, 없으면 Claude, Claude가 막히면 Codex. 추천 카드에 테두리 강조와 `추천` 표시 | 합성 |
| UI-05 연결 해제 | 확인 | `연결 해제` → 취소 / 해제 | 페이지 안에서 `해제할까요? [해제][취소]`로 바뀐다. 취소하면 아무것도 지우지 않는다. 해제하면 `unregister`가 한 번 불리고 `connection_changed` | 합성 |
| UI-06 승인 방식 | `agent.codex_approval` | 기본 / `매번 확인` 선택 / 같은 값 다시 | 기본 `approve`. 선택은 설정에 저장되고 다시 열어도 유지. Codex가 등록돼 있으면 `register(codex, toml, <값>)`로 다시 등록하고 `connection_changed`, 등록 안 됐으면 저장만 | 합성+임시 DB |
| UI-07 예시·복사 | 예시 3개 | 각 `복사` | 클립보드에 문장(공문 예시는 괄호 없이). 버튼이 잠깐 `복사됨` | 합성 |
| UI-08 점검·보고 | `연결 점검`, `문제 보고 복사` | 정상/실패 점검, 점검이 `agent.last_client`를 자체 점검 이름으로 덮어씀 | 결과 문구 표시, 덮어쓴 값은 원래 값으로 복원. 보고는 `setup_report()` 결과를 클립보드로 | 합성 |
| UI-09 막히지 않는 UI | 느린 감지 | 감지가 끝날 때까지 기다리는 백엔드 + 표시 | `show()`가 바로 돌아오고 `확인 중`, 새로 확인 버튼 비활성. 끝나면 카드 갱신. 감지 실패는 문구+재시도 | 합성(스레드) |
| UI-10 요약 | `status_summary()` | 없음 / Claude / 둘 다 / 둘 다 차단 | `연결 안 됨` / `Claude 연결됨` / `Claude·ChatGPT(Codex) 연결됨` / `사용할 수 없음`, 처음에는 `확인 중`. 바뀔 때 `summary_changed` | 합성 |
| UI-11 시작 단계 | 이미 끝난 단계 건너뛰기 | 설치 안 됨 / 설치만 / Codex 로그인됨 / 등록됨 / 경로 다름 | 설치 → 로그인 → 등록 → 확인 중 첫 미완료 단계에서 시작. 앞 단계는 ✓. Claude는 로그인 감지가 없으므로 설치만 된 경우 로그인 단계에서 시작 | 합성 |
| UI-12 설치 대안 Claude | ①~④ | 자동 설치(winget) 실패(종료 0x8A150011) → ② 시간 초과 → ③ Store → ④ 안내 | ①이 `실패`+짧은 사유, 다음 줄이 강조 `진행`. ② 후 ③ 강조. ③은 Store URI를 연다, ④는 `https://claude.com/download`를 열고 번호 안내 3줄 | 합성 |
| UI-13 설치 대안 Codex | ①~④ | ① 실패 → ② `msstore` 단계 실패 → ③ → ④ | ② 단계는 install step 2(`9PLM9XGG6VKS`), ④는 `https://chatgpt.com/download` | 합성 |
| UI-14 설치 판정 | 설치 뒤 확인 | 종료 코드 0이지만 앱을 못 찾음 / winget 없음 | 앞은 `실패`(실행 파일 못 찾음)로 다음 대안, 뒤는 winget 줄을 처음부터 실패로 두고 자동 실행 안 함(Claude ②는 winget 없이 가능) | 합성 |
| UI-15 밖에서 설치 | 감지 폴링·`설치했어요` | 설치 전 폴링 / 설치 후 폴링 / 버튼 | 폴링이 설치를 알아차리면 로그인 단계로. 버튼은 아직이면 안내 문구. 설치 중에는 폴링하지 않음 | 합성 |
| UI-16 취소 | 진행 중 취소 | `설치 취소` / 창 닫기 | 취소 이벤트로 하위 프로세스를 끝내고(`agent_registration._run`이 프로세스 트리 종료) 줄이 `실패(취소했습니다)`, 다음 대안 강조. 창 닫기도 같은 신호 | 합성(스레드)+`_run` 단위 |
| UI-17 로그인 | 안내·감지 | Claude / Codex | 창을 연다(한 번). 문구: 로그인, Codex는 `앱에서 Codex를 선택하세요`. `로그인 했어요`로 진행. Codex는 `auth.json`이 생기면 자동 진행, Claude는 자동 진행 없음 | 합성 |
| UI-18 Claude 등록 | 재시작 → 등록 → 재실행 | 실행 중: `다시 시작하고 연결` / 종료가 안 됨 / 강제 종료 확인 / 실행 중 아님 | 순서 quit(정상) → register(json) → launch → 확인 단계. 정상 종료가 안 되면 창 안에서 `강제 종료하고 연결` 확인을 한 번 더 묻고, 확인 없이는 `force` 호출 0회. 취소하면 아무 일도 없음. 실행 중이 아니면 종료 없이 등록 | 합성 |
| UI-19 Claude 대안 | ②③ 확장·직접 | JSON 실패(파일 깨짐) → ② → ③ | ①이 `실패`+사유, ②가 강조. ② `.mcpb`를 만들고 폴더를 열고 `설정 > 데스크톱 앱 > 확장 프로그램 관리 > 고급 설정 > 확장 설치…` 안내와 경로 복사. ③ 병합된 JSON 전체 복사·폴더 열기. `등록했어요`로 확인 단계. **Claude Code CLI는 Desktop 대안으로 나오지 않는다**(`claude_code` 대상일 때만) | 합성 |
| UI-20 Codex 등록 | ①~④ | toml 실패 → command 실패 → 값 보기 → TOML | 이름·명령·인수 복사 버튼(3개), TOML 블록 전체 복사·폴더 열기. 승인 방식 선택이 등록 호출에 전달(`prompt`). 확인 단계 문구에 `완전히 종료` | 합성 |
| UI-21 정책 차단 | 회사 PC | 둘 다 0 / JSON만 0 | 둘 다 0이면 정책 문구만(단계 표시줄·버튼 없음, 닫기만), 설치·등록 호출 0회. JSON만 0이면 ①을 `실패(회사 정책)`로 두고 ②부터 | 합성 |
| UI-22 자체 점검 | `run_self_check` | 정상 / 도구 10개 / 오류 응답 / 무응답 / 즉시 종료 / exe 없음 / DB 없음 | 정상은 `initialize`→`initialized`→`tools/list`를 보내고 11개면 `정상`. 그 밖에는 사유 코드(`tools` `protocol` `timeout` `exited` `exe_missing` `db_missing`)와 한국어 안내. 10초 제한, 프로세스는 항상 정리 | 가짜 프로세스 |
| UI-23 확인 대기 | `agent.last_client` | 마법사 시작 전 기록 / 다른 AI / 자체 점검 이름 / 일치 | 시작 이후의 같은 AI 기록만 성공(→ 사용법, `verified` 신호). 자체 점검이 덮어쓴 값은 복원. 자체 점검 실패 시 대기하지 않고 `다시 점검` | 합성 |
| UI-24 3분 | 시간 초과 | 클록을 3분 넘김 | 점검표 4개(완전 재시작·로그인·Codex 화면·허용 창)와 `다른 등록 방법 보기`(다음 대안 강조) / `계속 기다리기` | 합성 |
| UI-25 시험 대화 | Claude / Codex | 버튼 | Claude는 `claude://claude.ai/new?q=<퍼센트 인코딩 "업무 비서 연결 확인해줘. 오늘 할 일 보여줘">`을 연다. Codex는 문장을 복사하고 앱을 연다 | 합성 |
| UI-26 사용법·공통 | 마지막 단계와 모든 단계 | `완료`, 모든 단계에서 `문제 보고 복사`, `나중에`, 닫은 뒤 늦은 결과 | 예시 3개 복사, `완료`는 accept. 보고는 모든 단계에서 복사. `나중에`는 등록·설치 호출 없이 닫고 타이머 정지. 닫은 뒤 도착한 결과는 무시. 모든 행동이 `agent_setup.log`로 가는 `Backend.log`에 남음 | 합성 |
| UI-27 화면 | 레이아웃 | `render_snapshots`, 기본 폭과 760px | 글자 잘림·겹침 없음(목업 1·2번과 같은 구성). 760px에서는 카드가 세로로 쌓임 | 눈으로 확인 |

**실행 순서:** UI-11 → UI-12~16(설치) → UI-17(로그인) → UI-18~21(등록) → UI-22~25(확인) → UI-26. UI-27은 마지막.

**미검증으로 남길 것(실기):** 실제 winget·공식 설치 파일·Store 설치, Claude Desktop 종료와 재실행(`quit_claude_desktop`, `launch_claude_desktop`), Appx `shell:AppsFolder` 실행, `.mcpb` 설치, 실제 AI 앱에서의 도구 호출과 `claude://` 딥링크, 회사 정책 PC, 실제 `ScheduleHelper.exe --mcp`로 한 자체 점검(시험은 가짜 프로세스).

## 결정 기록

- **자체 점검이 `agent.last_client`를 덮어쓴다.** 서버(`mcp_server._remember_client`)는 접속한 모든 클라이언트를 기록하므로 점검이 `schedule-helper-selfcheck`로 실제 마지막 사용 기록을 덮는다. 서버 파일은 이 단계에서 고치지 않으므로 화면 쪽에서 점검 전 값을 저장했다가 점검 뒤 되돌린다(스레드가 아닌 Qt 스레드에서). 서버가 `schedule-helper-` 이름은 기록하지 않게 하면 이 복원은 필요 없다.
- **Claude는 로그인 감지가 없다.** 설치만 된 Claude는 항상 로그인 단계에서 `로그인 했어요`를 기다린다(설계 §4.4). 등록돼 있으면 로그인 단계를 건너뛴다.
- **취소**: `agent_registration._run`·`run_install`에 `cancel`(threading.Event) 매개변수를 더했다(기본값 None, 기존 동작 불변). 취소하면 프로세스 트리를 끝내고 `InstallResult.cancelled`를 돌려준다.
- **자동 실행은 ①만.** 실패 뒤 다음 대안은 강조 버튼으로만 보여 주고 자동으로 돌리지 않는다. 다른 줄은 언제든 눌러 다시 시도할 수 있다.
- **`다시 등록`(Claude)** 은 Claude가 실행 중이면 재시작 확인이 필요하므로 페이지에서 바로 쓰지 않고 안내 창을 연다. Codex는 바로 등록한다.

## 실행 기록

| 일시 | 환경 | 명령 | 결과 |
|---|---|---|---|
| 2026-12-08 | Windows 11, py312direct, 임시 LOCALAPPDATA/APPDATA/USERPROFILE/HOME/CODEX_HOME, 오프스크린 | `python -m unittest tests.test_qt_agent_connection tests.test_agent_registration` | 121개 통과(M3 66 + M2 55) |
| 2026-12-08 | 같음, `QT_QPA_FONTDIR=C:\Windows\Fonts` | `python -m schedule_helper.qt_agent_connection <폴더>` | PNG 14장 저장. 기본 폭·760px에서 잘림·겹침 없음 확인 |
| 2026-12-08 | 같음 | `python -m windows_python.test_suite` | 125개 모듈, 1378개 시험, 실패·오류 0, 건너뜀 2 |
