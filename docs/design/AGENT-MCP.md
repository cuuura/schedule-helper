# 에이전트 연결(MCP) 설계

작성 2026-12-08 · 상태: 사용자 확인 대기

## 0. 결정 배경

- 목표: 비개발자가 구독형 AI(Claude, ChatGPT)로 일정을 관리한다. API 키는 쓰지 않는다.
- 지금 구조의 문제: 앱이 AI CLI를 몰래 띄우고 응답 형식을 해석한다. CLI 이벤트, 버전, 로그인 위치가 바뀔 때마다 등록이 막혔다(RC20·RC43·RC44).
- 바꾸는 방향:
  - 사용자는 AI 앱(Claude Desktop 등)과 대화한다.
  - 앱은 로컬 MCP 서버로 "업무 도구"를 제공한다.
  - 날짜 해석과 정리는 AI가 맡고, 앱은 정해진 형식의 값만 받아 저장한다.
- 앱에 남는 역할: 트레이, 상시 패널, 알림, 목록·보드 화면, 직접 입력, 되돌리기, 백업.

## 1. 실행 가능성 시험 결과 (2026-12-08)

시험용 서버(도구 3개, 약 70줄)를 만들어 실제 구독 로그인으로 확인했다. 코드는 저장소 밖에 있다.

| 클라이언트 | 요청 | 결과 |
|---|---|---|
| Claude Code 2.1.311 | 공문 원문 1건과 "이번주 금요일까지" 1건 등록, 목록 보기 | 2건 등록, 마감 12-18·12-11 정확, 목록 정상 |
| Codex 0.174.0 | 2건 등록, 기존 업무 완료, 목록 보기 | list → add → add → complete → list 순서로 호출, DB 반영 |
| Claude Desktop 18.19841.1 | winget 무음 설치, 설정 파일 작성 | 관리자 권한 없이 사용자 폴더에 설치됨. 로그인 전에는 MCP 서버를 띄우지 않음(로그인 후 재시험 필요) |

시험으로 알게 된 점:
- Codex는 서버 설정에 `default_tools_approval_mode="approve"`가 없으면 `exec`에서 도구 호출이 취소된다. 데스크톱 앱에서는 승인 창이 뜰 것으로 예상한다.
- 마감 시각 칸이 없으면 AI가 "17:00"을 제목에 넣는다. 정식 도구에는 시각 입력을 둔다.

## 2. 전체 구조

```
[Claude Desktop / ChatGPT(Codex) 앱 / Claude Code]
        │ stdio (MCP, JSON-RPC)
        ▼
ScheduleHelper.exe --mcp          ← 같은 설치 파일, 창 없이 실행되는 서버 모드
        │ DesktopStore (SQLite, timeout 5s)
        ▼
업무 DB (실행 중인 앱과 같은 작업공간 파일)
        │ 쓰기 후 "refresh" 알림 (single_instance 로컬 소켓)
        ▼
실행 중인 ScheduleHelper 창·패널이 바로 갱신
```

- **서버 모드**: `ScheduleHelper.exe --mcp`로 실행한다. Qt 창을 띄우지 않고 단일 실행 검사에서도 빠진다. DB 경로는 앱과 같은 규칙(`working_database`)으로 정한다.
- **동시 실행**: 앱은 평소 DB를 독점으로 잠그지 않는다(`database_lock`은 이관 때만 쓴다). SQLite 대기 시간(5초) 안에서 같이 쓸 수 있다.
- **화면 갱신**: 서버가 쓴 뒤 앱의 로컬 소켓에 `refresh`를 보내 즉시 갱신한다. 앱이 꺼져 있으면 무시하고, 다음 실행 때 반영된다. 이미 있는 30초 주기 갱신이 안전망이다.
- **되돌리기**: 모든 변경은 기존 `record_task_change`로 기록하고 actor는 `agent`로 둔다. 앱의 "되돌리기", 변경 기록과 그대로 연결된다.
- **외부 의존 없음**: 서버는 앱 exe에 들어 있다. Python, Node.js, CLI 설치가 필요 없다.

## 3. MCP 도구 명세 (1차)

| 도구 | 입력 | 동작 | 승인 성격 |
|---|---|---|---|
| `today_briefing` | 없음 | 오늘 날짜(Asia/Seoul), 오늘·지난 마감, 이번 주 업무 | 읽기 |
| `list_tasks` | `status?`, `due_from?`, `due_to?`, `query?` | 업무 목록 | 읽기 |
| `get_task` | `task_id` | 업무 상세, 연결된 원문 | 읽기 |
| `add_task` | `title`, `due?`(YYYY-MM-DD), `due_time?`(HH:MM), `category?`, `importance?`, `note?`, `source_text?` | 등록. 같은 제목과 마감이 있으면 등록하지 않고 기존 업무를 알려 줌(`find_duplicate_task`) | 쓰기 |
| `add_tasks` | 위 항목 배열 | 여러 건을 한 번에 등록(공문 1건에 할 일 여러 개) | 쓰기 |
| `update_task` | `task_id`, 바꿀 필드 | 제목·마감·시각·분류·메모 변경 | 쓰기 |
| `set_status` | `task_id`, `status`(할 일/진행 중/기다리는 중/완료) | 상태 변경 | 쓰기 |
| `undo_last` | 없음 | 에이전트가 한 마지막 변경 되돌리기 | 쓰기 |
| `list_inbox` | 없음 | 빠른 입력함에 쌓인, 아직 정리 안 된 원문 목록 | 읽기 |
| `read_inbox_item` | `source_id` | 원문 텍스트와 첨부 이미지(MCP image content) | 읽기 |
| `file_inbox_item` | `source_id`, `tasks[]` | 원문을 업무로 정리하고 원문과 연결, 처리 완료 표시 | 쓰기 |

원칙:
- **날짜는 AI가 계산한다.** 서버는 `today_briefing`과 도구 설명에 오늘 날짜를 알려 주고, 형식이 틀린 날짜는 오류 문구로 돌려보낸다(AI가 고쳐서 다시 부른다).
- **오류 문구는 AI가 읽는 한국어**로 짧게 쓴다(예: "due는 YYYY-MM-DD 형식이어야 합니다").
- **결과에는 사람이 확인할 한 줄 요약**과 `task_id`를 넣는다.
- **삭제는 1차에서 제공하지 않는다.** 실수의 피해가 크기 때문이고, 완료 처리와 되돌리기로 충분하다.
- **도구 설명에 사용 지침을 넣는다**(공문이면 제출기한을 마감으로, 회의면 시각까지). 서버의 `instructions` 필드에도 같은 지침을 넣는다.

## 4. "AI 연결" 안내 창 (설치·등록 자동화)

첫 실행 때, 그리고 설정 > AI 연결에서 연다.

| 단계 | 앱이 하는 일 | 사용자가 하는 일 |
|---|---|---|
| 1. 감지 | Claude Desktop(`%LOCALAPPDATA%\AnthropicClaude`), ChatGPT·Codex 앱(Appx 패키지, `~/.codex`), Claude Code CLI를 찾는다. 회사 정책 레지스트리(`HKLM\SOFTWARE\Policies\Claude`의 `isLocalDevMcpEnabled`)를 확인한다 | 없음 |
| 2. 선택 | 설치된 AI가 있으면 그것을 추천하고, 없으면 "Claude(추천)"과 "ChatGPT"를 보여 준다 | 하나 고르기 |
| 3. 설치 | `winget install --id Anthropic.Claude -e --silent`(시험에서 관리자 권한 없이 성공). winget이 없으면 공식 설치 파일(`claude.ai/api/desktop/win32/x64/setup/latest/redirect`)을 받아 실행한다 | 기다리기 |
| 4. 로그인 | AI 앱을 띄우고 "로그인하세요"를 안내한다. 로그인 완료를 감지할 때까지 기다린다(방법은 §8 미확인) | 로그인(유일한 수동 단계) |
| 5. 등록 | Claude Desktop: AI 앱을 종료한 뒤 `%APPDATA%\Claude\claude_desktop_config.json`을 백업하고, `mcpServers`에 우리 항목만 병합해 쓰고, 다시 실행한다. Codex·ChatGPT: `~/.codex/config.toml`에 `[mcp_servers.schedule-helper]`와 승인 설정을 병합한다. Claude Code: `claude mcp add -s user`를 실행한다 | 없음 |
| 6. 확인 | 서버가 첫 `tools/list` 요청을 받으면 기록하고, 안내 창이 "연결됨"으로 바뀐다. 예시 문장 복사 버튼을 준다("업무 비서에 오늘 할 일 보여줘") | 예시 문장 붙여넣기 |

설정 파일을 쓰는 규칙:
- 다른 항목은 절대 지우거나 바꾸지 않는다. JSON·TOML을 파싱한 뒤 병합하고, 쓰기 전에 `.bak`을 남긴다.
- 파일이 깨져 있으면 쓰지 않고 안내한다.
- 등록 경로는 설치 위치의 exe다. 앱을 업데이트하거나 옮기면 "다시 등록"으로 고친다(시작할 때 경로가 다르면 자동으로 고침).
- 앱을 제거할 때는 우리 항목만 지운다(설치 프로그램 `[UninstallRun]`에서 `ScheduleHelper.exe --mcp-unregister` 실행).

대체 경로: 설정 파일 등록이 막히면 `.mcpb` 확장 파일을 만들어 연다. 사용자는 "설치"만 누르면 된다.

## 5. 기존 AI 경로 정리 범위

1차에서는 새 경로를 추가하고, 기존 경로는 설정에서 끌 수 있게 남긴다. 2차에서 실사용을 확인한 뒤 제거한다.

| 대상 | 1차 | 2차 |
|---|---|---|
| 빠른 입력 창 | AI 분석 대신 "입력함에 보관"이 기본. 안내 문구: "AI 앱에서 '입력함 정리해줘'라고 말하세요" | 직접 입력과 보관 전용으로 정리 |
| `claude.py`, `codex.py`, `ai_cli.py`, `codex_registration.py`, `codex_login.py`, `background_analysis.py`, `ai_trace.py` | 유지(설정에서 "앱이 직접 분석"을 켠 경우만 사용) | 제거 검토(약 1,800줄) |
| `subscription_probe.py`, `qt_subscription_probe.py`, `registration_probe.py`, `ai_diagnostics.py`, `qt_ai_settings.py` | "AI 연결" 화면으로 교체 | 제거 검토(약 2,400줄) |
| 채팅 창(`qt_chat.py`, `task_chat.py`) | 유지 | AI 앱 대화로 대체 여부 결정 |
| `operations.apply_auto`, `relative_dates` | 유지 | 2차에서 함께 판단(자동 등록 규칙이 서버 쪽에 필요 없음) |

## 6. 안전·데이터

- 서버는 stdio로만 통신하고 네트워크 포트를 열지 않는다.
- 쓰기 도구는 AI 앱의 승인 정책을 따른다.
  - Claude Desktop은 도구별 허용을 사용자가 정한다.
  - Codex는 등록 때 `approve`(묻지 않음)와 `prompt`(매번 확인) 중 하나를 안내 창에서 고르게 한다. 기본값은 `approve`이고, 되돌리기가 있기 때문이다.
- 에이전트 변경은 변경 기록에 "AI 앱"으로 표시하고, 상시 패널 알림에 "AI가 2건 등록함 · 되돌리기"를 띄운다.
- 작업공간 초기화·백업·복원 도구는 만들지 않는다.

## 7. 구현 단계 (Sonnet 하위 에이전트, 단계별 main 반영과 RC)

| 단계 | 내용 | 검증 |
|---|---|---|
| M1 | `schedule_helper/mcp_server.py`(표준 라이브러리만 사용하는 stdio JSON-RPC), §3 도구, `--mcp` 진입점, 갱신 알림 | 단위 테스트(프로토콜, 도구별 성공·실패), 실제 `claude -p`·`codex exec` 시험, 패키징한 exe에서 `--mcp` 실행 확인 |
| M2 | 등록기 `agent_registration.py`(Claude Desktop JSON, Codex TOML, Claude Code CLI 병합·해제·경로 갱신) | 임시 APPDATA·HOME에서 병합, 백업, 깨진 파일, 해제 시험 |
| M3 | "AI 연결" 안내 창(감지, winget 설치, 로그인 대기, 등록, 연결 확인) | widget.grab 화면 검수, 깨끗한 사용자 프로필에서 실제 설치 |
| M4 | 빠른 입력을 "입력함 보관" 중심으로 바꾸고 기존 AI 설정을 숨김, 설치 프로그램의 제거 처리 | 기존 회귀 테스트, 스모크, 초기화 검증 |
| M5 | 2차 정리(기존 CLI 경로 제거) | 사용자 실사용 확인 뒤 별도 결정 |

## 8. 미확인 사항과 확인 방법

| 항목 | 확인 방법 |
|---|---|
| Claude Desktop이 로그인 후 설정 파일의 서버를 띄우는지, 도구 승인 창의 모양 | 이 PC에서 로그인 후 시험(사용자 로그인 필요) |
| Claude 무료 계정에서 로컬 MCP가 동작하는지 | 무료 계정 로그인 시험 |
| 로그인 완료 감지 방법(Claude Desktop) | 로그인 전후 `%APPDATA%\Claude` 파일 변화 관찰 |
| ChatGPT 데스크톱 앱(`OpenAI.ChatGPT`)이 `~/.codex/config.toml`의 로컬 서버를 쓰는지, 무료 계정 가능 여부 | 설치 후 시험 |
| winget이 없는 PC(오래된 Windows 10) | 공식 설치 파일 경로로 대체, 시험 |
| 회사 정책으로 막힌 PC | 레지스트리 감지 후 안내 문구만 시험 |

## 9. 사용자에게 확인받을 결정

1. 1차 대상을 Claude Desktop으로 정하고, ChatGPT를 2차로 미루는 것.
2. 빠른 입력의 AI 분석을 1차부터 기본 끔으로 바꾸고 "입력함 보관"을 기본으로 하는 것.
3. 1차 도구에서 삭제를 제외하는 것.
4. Codex 등록 때 쓰기 도구를 "묻지 않음"으로 기본 설정하는 것.
