# AI 앱 연결 등록(M2) 인수 시나리오

설계 [AGENT-MCP §4.3~4.7·§7 M2](../design/AGENT-MCP.md). 구현은 `schedule_helper/agent_registration.py`(표준 라이브러리만, Qt 없음), 시험은 `tests/test_agent_registration.py`. 화면(M3)은 이 단계에 없다. [실기 체크리스트](DEVICE-CHECKLIST.md)

모든 시험은 LOCALAPPDATA·APPDATA·USERPROFILE·HOME·CODEX_HOME을 임시 폴더로 돌려 실제 `%APPDATA%\Claude`, `~/.codex`, `~/.claude.json`을 건드리지 않는다. 설치·종료·실행은 하위 프로세스를 가짜로 바꿔 시험하고 실제로 실행하지 않는다.

| 순서 | 조작 또는 실패 주입 | 합격 기준 |
|---|---|---|
| 1. JSON 병합 | 없음/다른 서버·키가 있는 파일/BOM 파일에 등록 | `mcpServers.schedule-helper`만 추가, 다른 키·서버 동일, BOM 없이 UTF-8로 기록, 바뀌었을 때만 타임스탬프 `.bak` 생성(최근 5개 유지) |
| 2. JSON 실패 | 깨진 JSON, 객체가 아닌 최상위, 교체 중 권한 오류 | 파일 불변, `설정 파일을 읽을 수 없습니다` 반환(호출자가 다음 대안으로), 임시 파일 남지 않음 |
| 3. TOML 병합 | 기존 표·주석·`[mcp_servers.schedule-helper.env]`가 있는 파일 | 이전 항목과 하위 표만 교체, 다른 표·주석 유지, 다시 파싱해 우리 항목과 나머지 동일 확인 뒤 교체, CRLF 유지 |
| 4. TOML 실패 | 깨진 TOML, 인라인·점 표기로 쓴 기존 항목 | 파일 불변, 실패 반환 |
| 5. 경로 이스케이프 | 공백·한글·따옴표·UNC가 든 명령/인수 | 파싱 결과가 원문과 같다 |
| 6. 해제 | `unregister_all()` (깨진 파일 포함) | 우리 항목만 삭제, 한 대상 실패가 다른 대상을 막지 않음, `--mcp-unregister`는 항상 종료 코드 0 |
| 7. 경로 복구 | exe가 옮겨진 등록 | 명령만 현재 exe로 바뀌고 `--db`·Codex 승인 방식 유지, 이미 맞으면 아무것도 쓰지 않음 |
| 8. 감지 | 가짜 Appx·레지스트리·프로세스 | Claude Code의 `~/.local/bin/claude.exe`를 Claude Desktop으로 보지 않음, 정책 0이면 차단 표시(HKLM 우선), 하위 프로세스 시간 초과가 멈추지 않음 |
| 9. 설치 보조 | winget/직접 내려받기(가짜) | 명령줄이 설계와 같고 종료 코드와 출력 끝부분 반환, 서명자 "Anthropic" 불일치 시 실행하지 않음 |
| 10. 보고 | `setup_report()` | 감지 요약 + 기록 마지막 50줄, 파일 내용·사용자 폴더 경로 미포함 |

## 결정 기록

- **Codex 승인 키**: `default_tools_approval_mode`(값 `approve`/`prompt`). Codex 0.174 `mcp list/get --json`은 이 키를 출력하지 않고, 모르는 키도 경고하지 않아 CLI로는 인식 여부를 구별할 수 없다. 대신 같은 바이너리의 문자열에서 서버 설정 필드 목록(`tool_timeout_sec`, `default_tools_approval_mode`, `enabled_tools`, `disabled_tools`, `scopes`, `oauth_resource`)에 이 키가 있음을 확인했다. 파일은 경고 없이 파싱된다(`mcp list --json`·`mcp get`이 서버·command·args 정상 출력).
- **Codex 등록 ②**: `mcp add`는 승인 옵션이 없고 `-c`는 한 번의 실행에만 적용되므로, add 성공 뒤 ①과 같은 안전한 텍스트 편집으로 승인 키만 덧붙인다. 이 둘째 단계가 실패하면 등록은 성공으로 두되 `extra.approval_applied=False`와 안내 문구를 돌려준다.
- **Claude Desktop 차단 판정**: `isLocalDevMcpEnabled=0`(설정 파일 경로)과 `isDesktopExtensionEnabled=0`(.mcpb 경로)이 둘 다 0일 때만 카드 전체를 `blocked`로 보고, 하나만 0이면 `json_blocked`/`mcpb_blocked`로 알려 남은 경로를 쓰게 한다.
- **.mcpb**: MCPB 매니페스트 명세(MANIFEST.md 0.3)는 `${__dirname}` 치환과 번들 상대 경로 바이너리를 예로 들 뿐 `mcp_config.command`의 번들 밖 절대 경로를 금지하지도 허용한다고 쓰지도 않는다. 가장 가까운 유효한 형태로 `server.type="binary"`, `entry_point`는 번들 안의 자리표시 파일(`server/schedule-helper.txt`), `mcp_config.command`는 설치된 exe의 절대 경로로 만든다. Claude Desktop이 이를 실제로 받아들이는지는 미검증이다.
- **기록 위치**: 앱에 파일 기록 폴더가 없어 앱 폴더의 `logs\agent_setup.log`(`data`·`backups`와 같은 위치의 형제 폴더, 개발 실행은 `%LOCALAPPDATA%\ScheduleHelper\logs`)를 새로 쓴다. 512KB를 넘으면 `.log.1`로 넘긴다.
- Claude Desktop이 Appx 판이고 `%LOCALAPPDATA%\Packages\<패키지>\LocalCache\Roaming\Claude`가 있으며 `%APPDATA%\Claude`가 없으면 앞쪽을 설정 위치로 쓴다(미검증).

## 실행 기록

| 일시 | 환경 | 명령 | 결과 |
|---|---|---|---|
| 2026-12-08 | Windows 11, py312direct | `python -m unittest tests.test_agent_registration` | 55개 통과 |
| 2026-12-08 | 같음 | `python -m windows_python.test_suite` | 111개 모듈, 1277개 시험, 종료 코드 0(건너뜀 2) |
| 2026-12-08 | Codex 0.174.0 임시 `CODEX_HOME` | `mcp list --json`, `mcp get schedule-helper --json`, `mcp add` | 승인 키가 든 config.toml 정상 파싱, `mcp add`는 command/args만 기록 |
| 2026-12-08 | 이 PC(읽기 전용) | `detect()` | Claude Desktop 설치·실행 중·(이전 시험 항목이 있어) 등록됨/경로 다름, ChatGPT(Codex) 설치·로그인 흔적, Claude Code 설치·미등록, winget 있음, 정책 없음. 약 9초 |

미검증: 실제 설치(winget·직접 내려받기), 종료 후 재실행, `.mcpb` 설치, 로그인 후 AI 앱에서의 도구 호출, 회사 정책 PC.
