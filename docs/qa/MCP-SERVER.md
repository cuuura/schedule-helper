# 에이전트 연결(MCP 서버) 1단계 인수 시나리오

- 근거: [에이전트 연결(MCP) 설계](../design/AGENT-MCP.md) §2·§3·§6·§7(M1), 결정 §9(삭제 도구 없음). 구현: `schedule_helper/mcp_server.py`, `schedule_helper/instance_pipe.py`, `schedule_helper/single_instance.py`(`refresh` 메시지), `schedule_helper_app.py`(`--mcp`).
- 자동 시험: `tests/test_mcp_server.py`(합성 DB, 가짜 갱신 알림, 실제 하위 프로세스, Windows 이름 있는 파이프).
- 실제 AI 시험: Claude Code 2.1.311, Codex 0.174.0. 패키지 시험: PyInstaller 6.14.2 `--windowed` onedir.

**공통 시작 상태:** LOCALAPPDATA·APPDATA는 임시 폴더. DB는 `DesktopStore(path, product_profile=True)`로 만든 합성 DB(업무 3건 시드). 기준 날짜는 2026-12-08(화, Asia/Seoul).

| ID | 점검 | 조작 | 합격 기준 | 검증 |
|---|---|---|---|---|
| MCP-01 핸드셰이크 | initialize | 지원하는 protocolVersion / 모르는 값 | 지원값은 그대로, 아니면 `2025-06-18`. serverInfo `schedule-helper`, capabilities `{"tools":{}}`, 한국어 `instructions`(today_briefing, YYYY-MM-DD, 공문 제출기한, due_time, 날짜 지어내기 금지) | 합성 |
| MCP-02 알림·알 수 없는 메서드 | notifications/*, server/discover, resources/list, ping | 알림은 응답 없음. id 있는 알 수 없는 메서드는 -32601. 서버는 계속 실행 | 합성·하위 프로세스 |
| MCP-03 잘못된 입력 줄 | 깨진 JSON, 잘못된 UTF-8, 빈 줄, 배열이 아닌 요청 | -32700/-32600 응답 뒤에도 다음 요청 처리 | 하위 프로세스 |
| MCP-04 stdout 청결 | 도구 호출 중 print, `--mcp` 진입 | stdout에는 JSON-RPC 줄만 나온다. 진입 경로에서 PySide6를 가져오지 않는다 | 하위 프로세스 |
| MCP-05 도구 목록 | tools/list | 11개, 삭제 도구 없음, 모든 inputSchema `additionalProperties:false`, 설명은 한국어 | 합성 |
| MCP-06 브리핑 | today_briefing | 오늘 날짜·요일, 기한 지남/오늘/이번 주(내일~일요일), 분류 목록 | 합성 |
| MCP-07 조회 | list_tasks(status, due_from, due_to, query), get_task | 기본은 미완료만. 연결 원문 포함 | 합성 |
| MCP-08 등록 | add_task / add_tasks | 마감·시각·분류·중요도·메모·원문 저장. 날짜는 YYYY-MM-DD 실제 날짜, 시각은 HH:MM, 시각은 날짜와 함께만. 없는 분류, 빈 제목, 200자 초과, null 값 처리 | 합성 |
| MCP-09 중복 | 같은 제목(공백 무시)·같은 마감 | 등록하지 않고 기존 task_id를 알려 준다. 다른 날짜는 새 업무 | 합성 |
| MCP-10 수정·상태 | update_task, set_status | 상세 화면과 같은 경로(`save_details`, `DesktopStore.set_status`)로 저장. 바뀐 것이 없으면 그렇게 알림. due를 빈 문자열로 주면 마감과 시각을 함께 지움 | 합성 |
| MCP-11 변경 기록 | 쓰기 호출 | change_transactions actor `agent`, 호출 한 번이 command_batches 한 줄("AI 앱: …")이다. 앱 변경 기록과 `last_applied`에 보인다 | 합성 |
| MCP-12 되돌리기 | undo_last | 마지막 에이전트 호출만 되돌린다(등록은 삭제, 수정·상태는 이전 값). 사용자가 앱에서 한 변경은 건드리지 않는다. 그 뒤에 같은 업무가 바뀌었으면 되돌리지 않고 이유를 알린다 | 합성 |
| MCP-13 입력함 | list_inbox, read_inbox_item, file_inbox_item | 처리 전 원문 목록, 원문 텍스트와 이미지(MCP image content, 합계 약 4MB 제한), 업무 여러 건을 원문에 연결하고 처리 완료로 표시. undo_last는 원문을 입력함으로 되돌린다 | 합성 |
| MCP-14 DB 위치 | `--db` 지정 / 미지정 / 파일 없음 | 미지정은 앱과 같은 규칙(LOCALAPPDATA 기본 경로, 선택 기록). 파일이 없으면 "업무 비서를 한 번 실행해 주세요" 오류만 내고 폴더·파일을 만들지 않는다. initialize는 파일이 없어도 성공 | 하위 프로세스 |
| MCP-15 화면 갱신 | 쓰기 뒤 알림 | 앱의 로컬 소켓(`\\.\pipe\ScheduleHelper-…`)에 `refresh`를 보내 `Workspace.refresh`(상시 패널 포함)를 부르고 `ok`를 받는다. `show` 동작은 그대로. 알림 실패는 무시 | Qt 합성 |
| MCP-16 마지막 연결 | initialize | DB가 있으면 설정 `agent.last_client`에 이름·버전·시각(JSON). 자체 점검 이름(`schedule-helper-…`)은 기록 안 함. 이것은 "앱이 서버를 불러옴"일 뿐 사용 증거가 아니다(Codex 앱은 시작할 때 모든 서버에 initialize를 보냄) | 합성 |
| MCP-16b 마지막 도구 호출 | 성공한 `tools/call` | DB가 있으면 설정 `agent.last_tool_call`에 {name(initialize의 clientInfo), version, tool, at(UTC)}. initialize·tools/list·실패한 호출·알 수 없는 도구·자체 점검 이름은 기록 안 함. DB가 없으면 아무것도 만들지 않음. 마법사 확인 단계와 제목줄 칩이 쓴다 | 합성 |
| MCP-17 창 없는 exe | `ScheduleHelper.exe --mcp --db <DB>` | `--windowed` 빌드에서 sys.stdin/stdout이 없어도 상속된 표준 핸들로 initialize·tools/list·add_task·list_tasks 성공 | 패키지 |
| MCP-18 실제 AI | Claude Code, Codex에서 공문 1건·"이번주 금요일까지"·완료 처리·브리핑·되돌리기 | 마감 2026-12-18 17:00(시각은 due_time), 2026-12-11. DB 반영 | 실제 구독 |

**실행 순서:** MCP-17은 빌드 뒤, MCP-18은 MCP-01~16이 통과한 뒤.

**미검증으로 남길 것:** Claude Desktop·ChatGPT(Codex) 데스크톱 앱에서의 호출과 승인 창(설계 §8). 실행 중인 실제 앱 창의 화면 갱신(Qt 합성 시험은 소켓과 `refresh` 호출까지만 확인). 한 번 호출로 20건을 넘는 등록.

## 실행 기록

### 2026-12-08 · 브랜치 `claude/mcp-m1` (RC48 기준)

환경: Windows 11, 표준 Python 3.12.10(`py312direct`, venv 없음), LOCALAPPDATA·APPDATA 임시 폴더.

**자동 시험** `python -m unittest tests.test_mcp_server`: 35개 통과. 전체 회귀는 아래 "전체 회귀" 참고.

**설계 시험에서 찾아 고친 것**
- 원문을 연결해 등록한 업무(`register_source_manually`)를 되돌리거나, 그 업무를 수정한 뒤 되돌리면 `FOREIGN KEY constraint failed` / "이 변경의 연결 원본을 읽을 수 없습니다"로 실패했다. 원인: 되돌리기가 `ai_task_sources` 행을 지우지 않았고, 제안 행이 없는 수동 등록의 마감 근거(`source_position` 없음)를 원문에서 읽으려 했다. `command_store._restore_entity`/`_restore`를 고쳤다.
- 단독 Qt 이름 있는 파이프: QLocalServer가 Windows에서 `\\.\pipe\<이름>`으로 듣는 것을 `RefreshSocketTests`로 확인했다(`refresh`·`show` 응답 `ok`, 알 수 없는 메시지는 응답 없음).

**MCP-17 패키지(창 없는 exe)** `PyInstaller --onedir --windowed`(CI 명령에서 아이콘·데이터만 줄임) → `ScheduleHelper.exe --mcp --db <임시 DB>`를 파이프로 구동:
- initialize 1.2초 안에 응답(`schedule-helper 1.0.0rc48`), tools/list 11개, add_task `#1 창 없는 exe 시험 (마감 2026-12-18 17:00)`, list_tasks에 반영, `server/discover` -32601 뒤에도 계속 동작, stdin 닫으면 종료 코드 0, stderr 비어 있음. 통과.

**MCP-18 실제 AI(임시 DB, 업무 3건 시드, 오늘 2026-12-08)**
- Claude Code 2.1.311(`claude -p`, 구독 로그인): 호출 순서 ToolSearch, today_briefing, list_tasks(query 안전교육), add_task(공문: due 2026-12-18, due_time 17:00, 분류 학사/학생/교무, 메모, source_text), add_task(연구비 영수증 제출, due 2026-12-11, 분류 사업/예산), set_status(#3 완료), today_briefing. DB: #4 마감 2026-12-18 17:00, 원문 연결, 메모 저장, #5 2026-12-11, #3 끝남. 이어서 `undo_last` 두 번(완료 취소, #5 등록 취소) 뒤 DB: #3 할 일, #5 없음, #4 유지. 변경 기록 actor `agent` 3건과 `undo` 2건, 배치 3건(둘은 undone). `agent.last_client` = claude-code 2.1.311.
- Codex 0.174.0(`codex exec`, `default_tools_approval_mode="approve"`, 읽기 전용 샌드박스): 같은 요청에 add_tasks 한 번(공문 + 연구비 영수증, 한 배치)과 set_status 한 번으로 처리. DB: #4 2026-12-18 17:00, #5 2026-12-11, #3 끝남, 배치 2건. `agent.last_client` = codex-mcp-client 0.174.0.

**전체 회귀:** `python -m windows_python.test_suite`(모듈 123개) 총 1257개 실패 0(MCP 시험 35개 포함, 추가 전 1222개).

### 2026-12-08 · 브랜치 `claude/mcp-habits` (RC49 기준) · 업무 습관 적용과 예전 제안 이관

환경: Windows 11, `py312direct`(venv 없음), LOCALAPPDATA·APPDATA 임시 폴더.

**설계 요약:** (1) `add_task`·`add_tasks`·`file_inbox_item`은 AI가 생략한 필드에 사용자의 업무 습관(분류, 알림 시작일, 기본 알림 시각)을 적용하고 결과에 `[습관 '공문' → …]`를 적는다. `today_briefing`의 `habits`로 습관을 읽기 전용으로 보여 준다(도구는 11개 그대로). (2) 저장소를 열 때(`DesktopStore(product_profile=True)`) 예전 AI 분석 흐름 전용 상태(검토 대기 `ready`, 응답만 저장된 자료, 실패·재시도 표시)를 "처리 대기"로 옮기고, 제안은 지우지 않으며 요약을 `read_inbox_item`의 `previous_ai_proposals`로 보여 준다.

**자동 시험** `python -m unittest tests.test_mcp_server`: 46개 통과(새 11개).
- `HabitTests`: 브리핑의 `habits`, 분류를 생략하면 습관 분류와 알림 시작일·기본 알림 시각 적용과 결과 문구, AI가 분류를 주면 분류 습관 미적용, `source_text`도 글자 일치 대상, 일치 없음·마감 없음이면 미적용, add_tasks·file_inbox_item 업무별 적용, `undo_last`가 업무와 알림 기본값 행을 함께 되돌림.
- `LegacyMigrationTests`: 검토 대기, 일부 등록된 검토 대기, 실패 표시, 응답만 저장(재생 전), 읽을 수 없는 응답이 모두 처리 대기로 바뀌어 `list_inbox`에 나옴(`has_previous_ai_proposals`), `read_inbox_item`의 `previous_ai_proposals`에 제목·마감 요약, 이관된 항목을 `file_inbox_item`으로 정리, 다시 열어도 결과 동일(0건), 이관 전 스냅샷(`migration_backup`).
- 옛 흐름 시험 2개(`test_single_day_registration`의 응답 재생, `test_qt_codex_registration`의 검토 창 재열기)는 일반 열기가 이제 자료를 입력함으로 옮기므로 `legacy_migration=False`로 열도록 바꿨다(옛 분석 화면 제거 때 함께 정리).

**실제 AI(Claude Code 2.1.311, 임시 DB: 습관 3개(공문 → 분류·알림 3일 전·09:00) + 예전 검토 대기 자료 1건 + 일반 자료 1건)**
- "업무 비서 입력함 정리해줘": today_briefing(habits 3개), list_inbox(2건, 이관된 항목에 `has_previous_ai_proposals`), read_inbox_item ×2(이전 제안 요약 표시), file_inbox_item ×2. 공문 항목은 category를 생략했고 결과에 `[습관 '공문' → 분류 학사/학생/교무 적용; … 알림 시작 마감 3일 전; … 기본 알림 시각 09:00]`. 입력함은 비었다. 두 번째 항목은 AI가 category를 직접 줘서 습관 문구가 없었다.
- "공문 하나 등록해줘: …": today_briefing, add_task(분류 생략) → 같은 습관 문구.

**전체 회귀:** `python -m windows_python.test_suite`(모듈 124개) 총 1323개 실패 0(종료 코드 0).

## 수정: 새 대화에서의 undo_last (M5 뒤 `claude/mcp-m5-fixes`)

**관찰:** 실제 Claude Code에서 `claude -p` 호출 하나로 업무를 등록·완료하고, 별도 `claude -p`(새 MCP 서버 프로세스)에서 "방금 한 변경 되돌려줘"가 되돌리지 못했다.

**원인:** 서버·DB 쪽 제한이 아니다. `tool_undo_last`는 DB 전체에서 가장 최근 적용된 `_mcp` 묶음을 고르고, `CommandService.undo`·`change_log`·`agent_notice.undo_batch`에는 실행·세션·토큰 제한이 없다. 서버 두 개와 서로 다른 stdio 하위 프로세스 여러 개에서 같은 DB로 시험하면 모두 되돌린다. 실제 원인은 모델이 `undo_last`를 호출하지 않은 것이다: 새 대화에서는 "이 대화에서 내가 바꾼 것이 없다"고 보고 되묻거나, 작업 폴더가 git 저장소이면 git 되돌리기로 해석했다. 도구가 지연 로드(ToolSearch) 상태라 설명문이 호출을 좌우한다.

**수정:** `undo_last` 도구 설명과 서버 `instructions`에 "대화나 AI 앱이 바뀌어도 서버에 기록된 마지막 AI 변경을 되돌린다. 새 대화에서 '방금 거 취소해줘'라고 하면 이 대화의 변경이 없어도 되묻지 말고 바로 호출"을 넣었다. 안전장치(이후 다른 곳에서 바뀌었으면 거절, 사용자가 앱에서 한 변경은 건드리지 않음)는 그대로다. 앱 쪽 되돌리기에 "이번 실행 중 마지막 변경" 같은 제한은 AI 변경 묶음에 없다.

**자동 시험** `python -m unittest tests.test_mcp_server`: 54개 통과(새 4개, `CrossProcessUndoTests`): 하위 프로세스 둘 사이의 되돌리기(등록·완료 → 새 프로세스 undo 두 번), 서버 인스턴스 둘 사이 양방향, 이후 사용자 변경이 있으면 프로세스가 달라도 거절, 다른 프로세스가 쓴 묶음을 패널의 `undo_batch`가 되돌림.

**실제 Claude Code(2.1.x, 임시 DB, `claude -p` 두 번)**
1. "보고서 제출·회의 준비를 등록하고 회의 준비를 완료" → add_tasks, set_status(#2 완료).
2. 새 프로세스에서 "방금 한 변경 되돌려줘": 수정 전에는 도구를 부르지 않고 되물음(작업 폴더가 저장소이면 git 상태를 조회). 수정 뒤(작업 폴더가 저장소가 아닌 경우) ToolSearch → `undo_last` 호출 → `되돌림: 업무 #2 완료`, DB에서 #2의 완료가 풀리고 배치 2는 `undone`, `undo` 거래 기록됨.
3. 남은 한계: 작업 폴더가 코드 저장소인 Claude Code 대화에서는 모델이 여전히 git 되돌리기로 해석할 수 있다(설명문으로는 완전히 막을 수 없음). Claude Desktop·ChatGPT 일반 대화에서는 해당 없음.
