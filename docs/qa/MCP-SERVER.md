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
| MCP-05 도구 목록 | tools/list | 19개(구분 도구 2개, 습관 도구 2개, 학사 일정 도구 4개 추가), 업무·구분 삭제 도구 없음, 모든 inputSchema `additionalProperties:false`, 설명은 한국어 | 합성 |
| MCP-06 브리핑 | today_briefing | 오늘 날짜·요일, 기한 지남/오늘/이번 주(내일~일요일), 분류 목록(습관은 `list_habits`로 옮김, 브리핑에 `habits` 없음) | 합성 |
| MCP-07 조회 | list_tasks(status, due_from, due_to, query), get_task | 기본은 미완료만. 연결 원문 포함 | 합성 |
| MCP-08 등록 | add_task / add_tasks | 마감·시각·분류·중요도·메모·원문 저장. 날짜는 YYYY-MM-DD 실제 날짜, 시각은 HH:MM, 시각은 날짜와 함께만. 없는 분류, 빈 제목, 200자 초과, null 값 처리 | 합성 |
| MCP-09 중복 | 같은 제목(공백 무시)·같은 마감 | 등록하지 않고 기존 task_id를 알려 준다. 다른 날짜는 새 업무 | 합성 |
| MCP-28 링크 | add_task/add_tasks/update_task의 `links`, get_task·list_tasks의 `links` | `[{url,label?}]` 저장·조회, update는 목록 전체 교체(`[]`은 삭제), http(s) 외·10개 초과·긴 주소는 `links:` 오류로 거절하고 등록하지 않음, `undo_last`가 링크 변경을 되돌림, 서버 지침에 "출처 URL은 links" 문구 (tests.test_detail_links `McpLinkTests`) | 합성 |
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
| MCP-19 구분 조회 | list_categories | 앱 순서의 구분, 미완료·전체 업무 수, 기본 구분 여부, 구분 없는 미완료 업무 수, 보관된 구분 이름 | 합성 |
| MCP-20 구분 목록 바꾸기 | set_categories(categories) | 사용 중이 아닌 기존 구분은 삭제, 새 구분 생성(순서 0부터), 같은 이름(대소문자·공백 무시)은 같은 구분, 결과에 만든 것·삭제한 것·현재 목록. 같은 목록이면 바뀐 것 없음, 화면 갱신 알림 없음 | 합성 |
| MCP-21 이름 변경·합치기 | set_categories(rename) | 새 이름이면 같은 행(id·색·알림 강도·습관)이 이름만 바뀌고 업무가 따라감. 이미 있는 구분이면 업무가 옮겨짐. 연쇄·중복·보관된 구분으로 합치기·목록에 없는 to·목록에 있는 from은 오류 | 합성 |
| MCP-22 사용 중인 구분 제거 | 미완료 업무가 쓰는 구분을 목록에서 뺌 | 앱 삭제 규칙대로 거절: 아무것도 바꾸지 않고 구분별 미완료 건수·업무를 알림, rename 안내. 끝난 업무만 있으면 보관(업무 이름 유지, 목록에서 숨김, 같은 이름을 넣으면 다시 사용) | 합성 |
| MCP-23 구분 검증 | 빈 이름, 중복, 100자 초과(UTF-16), 제어 문자, 0건·31건, 문자열 아님 | 한국어 오류, DB·화면 갱신 알림 없음 | 합성 |
| MCP-24 구분 되돌리기 | set_categories 뒤 undo_last / 앱의 undo_batch | 같은 id·이름·색·순서·표시·보관·알림 강도로 복원(삭제·보관·이름 변경·새로 만든 구분), 이동한 업무 복원, 화면 갱신 알림. 그 뒤 앱에서 구분을 고쳤으면 거절. 구분 묶음은 업무 알림 토스트에 나오지 않음 | 합성 |
| MCP-25 설정 화면 갱신 | 서버가 구분을 바꾼 뒤 `Workspace.refresh` | 열려 있는 설정 › 업무 구분 목록과 구분 선택 목록이 바뀐 경우에만 다시 그려진다(선택 유지) | Qt 합성 |

| MCP-26 습관 조회 | list_habits | id·kind·contains·value(분류는 이름)·priority·enabled, 중지한 습관 포함, split은 `legacy` | 합성 |
| MCP-27 습관 만들기·적용·되돌리기 | set_habits(add) → add_task("[공문] …", 분류 생략) → undo_last 두 번 | 습관이 만들어지고 갱신 알림 1회, 등록 결과에 "습관 '공문' → 분류 … 적용", 첫 undo는 업무 등록, 둘째 undo는 습관을 중지(`enabled:false`), 이후 등록에는 적용 안 됨 | 합성 |
| MCP-28 한 호출 = 한 묶음 | set_habits(add 3건) / set_habits(update 2건 + disable 1건) → undo_last 두 번 | 묶음 2개, 각 undo가 호출 하나를 통째로 되돌림(값·우선순위·사용 여부 복원, 새로 만든 습관은 중지) | 합성 |
| MCP-29 습관 검증 | 없는 구분 이름, 일 수 0~366 밖, HH:MM 아님, 빈 contains, 같은 습관 중복, 겹치는 글자에 다른 값, 없는 id, 이미 중지한 습관 중지, 빈 호출, split 새로 만들기, 한 항목 실패 | 한국어 오류, 아무것도 바꾸지 않음(앞 항목도 롤백), 갱신 알림 없음 | 합성 |
| MCP-30 충돌·우선순위 | 같은 우선순위에서 다른 분류 두 습관이 한 제목에 맞음 / 한쪽 우선순위를 올림 | 앞의 경우 분류 적용 안 함, 뒤의 경우 높은 쪽 적용 | 합성 |
| MCP-31 쓰지 않는 split | 기존 split 행 | `list_habits`에 legacy, 값 변경은 거절, disable만 가능 | 합성 |
| HAB-01 직접 등록 자동 채움 | 직접 등록 창에 "[공문] …" 제목(또는 원문에 공문), 습관: 공문 → 분류·3일 전·09:00 | 업무 구분·알림 시작일·기본 알림 시각이 채워지고 칸 옆에 "습관 '공문' 적용". 제목을 바꾸면 손대지 않은 칸만 따라감. 저장하면 `work_habit_task_defaults` 행이 생김(MCP와 같음, 마감 없으면 만들지 않음) | Qt 합성 |
| HAB-02 직접 등록 수정 | 채워진 칸을 사용자가 고침 | 고친 값이 저장되고 이후 제목을 바꿔도 유지됨. 잘못된 HH:MM은 칸 아래에 오류 | Qt 합성 |
| HAB-03 충돌·무일치 | 같은 우선순위로 다른 분류가 겹침 / 일치 없음 | 채우지 않음 | Qt 합성 |
| HAB-04 업무 분리 은퇴 | 습관 편집 창 종류 목록, 설정 습관 목록, 자동 제안 | 새로 만들 때 "업무 분리"가 없음, 기존 행은 "업무 분리 (현재 사용 안 함)"으로 보이고 중지 가능, 반복 수정 제안에 split 없음, 업무 상세 › 습관 교정에서 분리 기준 칸 없음 | Qt 합성 |
| HAB-05 설정 구성 | 설정 › 업무 습관 | "자동 채움 규칙"(습관 목록 + "반복 수정 제안")과 "정기 준비 알림"(완료 기록 제안) 두 묶음, 습관이 없으면 예시가 있는 안내문, 승인·제외·승인 취소 단추는 선택한 제안이 있을 때만 켜짐(UA-11) | Qt 합성 |
| MCP-32 학사 일정 도구 | list/add/update/delete_academic_events, add_task의 academic_event_id, add_tasks 안전장치, undo_last | [학사 일정 시나리오](ACADEMIC-EVENTS.md) AE-20~AE-39 | 합성·하위 프로세스·실제 AI |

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

### 2026-12-09 · 브랜치 `claude/mcp-categories` (RC57 기준) · 업무 구분 관리 도구

환경: Windows 11, `py312direct`(venv 없음), LOCALAPPDATA·APPDATA 임시 폴더.

**계기:** ChatGPT(Codex)에서 "구분목록 공통개발/유지보수 사내인프라 배재대학교프로젝트 세개로 변경해줘"라고 했더니 AI가 구분 도구가 없다며 "업무 비서 웹앱 주소"를 물었다. `list_categories`·`set_categories`를 추가해 도구는 13개가 됐다(설계 §3 "업무 구분 관리", 시나리오 MCP-19~25).

**자동 시험** `tests.test_mcp_server`: 77개 통과(새 `CategoryToolTests`). 구분 조회, 정확한 목록 바꾸기와 순서, 같은 목록이면 변경·갱신 알림 없음, 이름 변경이 업무·색·알림 강도·습관을 유지, 미완료 업무가 쓰는 구분 제거는 거절(건수·업무 안내, 변경 없음), 끝난 업무만 있으면 보관·같은 이름으로 재사용, 습관 건수 보고, 합치기와 되돌리기, 검증 오류, 대소문자·공백 같은 이름, undo_last의 목록·업무·삭제 행·알림 강도 복원, 업무·구분 묶음이 섞인 되돌리기 순서, 앱에서 고친 뒤 되돌리기 거절, 앱 `undo_batch`, 업무 알림 토스트에 안 나옴, add_task 없는 분류 거절(목록 안내), instructions 문구. `tests.test_qt_workspace_metadata`: 새 1개(외부 변경 때만 설정 화면 다시 그림). 도구 수 기대값 11 → 13(`test_qt_agent_connection`, `MCP_TOOLS`).

**고친 기존 결함:** `save_category(..., notification=n)`이 `INSERT OR REPLACE`로 설정을 써서 구분 동기화 트리거가 구분 행 자체를 대체했다(새 id, 색 #64748B, 순서 100). 삭제 후 일반 삽입으로 바꾸고 회귀 시험을 추가했다.

**실제 Claude Code(`claude -p`, 임시 DB, 작업 폴더는 저장소 아님)**
1. 시드 구분 3개, 업무 없음. 프롬프트 "구분목록 공통개발/유지보수 사내인프라 배재대학교프로젝트 세개로 변경해줘": ToolSearch, `list_categories`, `set_categories`(세 이름). 결과 "새로 만듦 …, 삭제(연결된 업무 없음) …". DB 구분 3개로 변경.
2. 별도 호출 "방금 거 되돌려줘": ToolSearch, `undo_last` → "되돌림: 업무 구분 변경 …". DB: 원래 3개(id 1~3, 같은 색·순서), 배치 1 `undone`.
3. 시드 구분에 미완료 업무 2건이 있는 DB: `list_categories`, `list_tasks` 뒤 `set_categories`를 부르지 않고 업무를 어느 구분으로 옮길지 되물음(이름 변경 안 제안). DB 변화 없음.

**전체 회귀:** `python -m windows_python.test_suite` 종료 코드 0, 실패 0. `windows_python.smoke` PASS. `verify_workspace_reset <빈 폴더> seed` 종료 코드 0. `tests/test_packaged_smoke_strings.py` 12개 통과. placement_smoke는 설치된 오버레이가 보이는 PC의 알려진 실패라 건너뜀.

**남은 한계:** 업무 알림 토스트(`agent_notice`)는 업무 변경만 읽어 구분 변경은 알리지 않는다. 설정 변경 기록(`SettingsChangeLog`)은 앱 메모리 기록이라 서버가 쓰지 않는다. 끝난 업무가 가진 구분은 삭제 대신 보관되므로 설정 화면에 "보관"으로 남는다.

## 수정: 새 대화에서의 undo_last (M5 뒤 `claude/mcp-m5-fixes`)

**관찰:** 실제 Claude Code에서 `claude -p` 호출 하나로 업무를 등록·완료하고, 별도 `claude -p`(새 MCP 서버 프로세스)에서 "방금 한 변경 되돌려줘"가 되돌리지 못했다.

**원인:** 서버·DB 쪽 제한이 아니다. `tool_undo_last`는 DB 전체에서 가장 최근 적용된 `_mcp` 묶음을 고르고, `CommandService.undo`·`change_log`·`agent_notice.undo_batch`에는 실행·세션·토큰 제한이 없다. 서버 두 개와 서로 다른 stdio 하위 프로세스 여러 개에서 같은 DB로 시험하면 모두 되돌린다. 실제 원인은 모델이 `undo_last`를 호출하지 않은 것이다: 새 대화에서는 "이 대화에서 내가 바꾼 것이 없다"고 보고 되묻거나, 작업 폴더가 git 저장소이면 git 되돌리기로 해석했다. 도구가 지연 로드(ToolSearch) 상태라 설명문이 호출을 좌우한다.

**수정:** `undo_last` 도구 설명과 서버 `instructions`에 "대화나 AI 앱이 바뀌어도 서버에 기록된 마지막 AI 변경을 되돌린다. 새 대화에서 '방금 거 취소해줘'라고 하면 이 대화의 변경이 없어도 되묻지 말고 바로 호출"을 넣었다. 안전장치(이후 다른 곳에서 바뀌었으면 거절, 사용자가 앱에서 한 변경은 건드리지 않음)는 그대로다. 앱 쪽 되돌리기에 "이번 실행 중 마지막 변경" 같은 제한은 AI 변경 묶음에 없다.

**자동 시험** `python -m unittest tests.test_mcp_server`: 54개 통과(새 4개, `CrossProcessUndoTests`): 하위 프로세스 둘 사이의 되돌리기(등록·완료 → 새 프로세스 undo 두 번), 서버 인스턴스 둘 사이 양방향, 이후 사용자 변경이 있으면 프로세스가 달라도 거절, 다른 프로세스가 쓴 묶음을 패널의 `undo_batch`가 되돌림.

**실제 Claude Code(2.1.x, 임시 DB, `claude -p` 두 번)**
1. "보고서 제출·회의 준비를 등록하고 회의 준비를 완료" → add_tasks, set_status(#2 완료).
2. 새 프로세스에서 "방금 한 변경 되돌려줘": 수정 전에는 도구를 부르지 않고 되물음(작업 폴더가 저장소이면 git 상태를 조회). 수정 뒤(작업 폴더가 저장소가 아닌 경우) ToolSearch → `undo_last` 호출 → `되돌림: 업무 #2 완료`, DB에서 #2의 완료가 풀리고 배치 2는 `undone`, `undo` 거래 기록됨.
3. 남은 한계: 작업 폴더가 코드 저장소인 Claude Code 대화에서는 모델이 여전히 git 되돌리기로 해석할 수 있다(설명문으로는 완전히 막을 수 없음). Claude Desktop·ChatGPT 일반 대화에서는 해당 없음.

### 2026-12-09 · 브랜치 `claude/rc59-habits` (RC58 기준) · 업무 습관 개선 + UA-11

환경: Windows 11, `py312direct`(venv 없음), LOCALAPPDATA·APPDATA 임시 폴더.

**바뀐 것:** (1) 직접 등록 창(빠른 입력·메뉴·입력함 항목)이 습관(`habit_plan`)으로 업무 구분·알림 시작일·기본 알림 시각을 미리 채우고 "습관 '…' 적용"을 보인다(수정 가능, 저장하면 `work_habit_task_defaults` 행). (2) "업무 분리"(split)는 새로 만들거나 제안하지 않고 기존 행은 "업무 분리 (현재 사용 안 함)"으로 보이며 중지할 수 있다. (3) MCP `list_habits`·`set_habits`(add·update·disable, 한 호출 = 한 묶음 = `undo_last` 한 번), 도구 15개, `today_briefing`에서 `habits` 제거. (4) 설정 › 업무 습관을 "자동 채움 규칙"(습관 목록 + 반복 수정 제안)과 "정기 준비 알림"(완료 기록 제안) 두 묶음으로 나눔(탐색 이름 "업무 습관"은 그대로라 `packaged_ui_smoke.ps1`·`test_packaged_smoke_strings.py` 변경 없음). (5) UA-11: 습관이 없을 때 예시가 있는 안내문, "반복 수정 제안" 제목, 선택한 제안이 없으면 승인·제외·승인 취소 단추 비활성.

**되돌리기 보완:** `change_log`의 `habit` 변경 기록(`record_habit_change`)을 새로 썼고, 이전 변경을 되돌린 뒤 같은 습관의 앞선 변경을 되돌릴 때 개정 번호(`revision`)가 올라가 있어도 허용하도록 `_matches_current`·`_restore_entity`를 고쳤다(업무의 `version` 규칙과 같음).

**자동 시험:** 새 `tests/test_manual_habits.py` 15개(계획·우선순위·충돌, 저장소 기본값 행, 직접 등록 창 미리 채움·수정·충돌·잘못된 시각, 설정 두 묶음·안내문·단추 상태, split 은퇴), `tests.test_mcp_server` 새 `HabitToolTests` 5개와 갱신 4개(총 91개), `test_qt_agent_connection` 도구 수 15. `windows_python.test_suite` 1114개(88개 모듈) 통과, `windows_python.smoke` PASS, `verify_workspace_reset <빈 폴더> seed` 종료 코드 0, `tests/test_packaged_smoke_strings.py` 통과. placement_smoke는 건너뜀.

**실제 Claude Code(`claude -p`, 임시 DB, 작업 폴더는 저장소 아님)**
1. 구분에 '사내인프라'가 없을 때 "공문이라는 글자가 들어간 업무는 사내인프라로 분류하는 습관 만들어줘": 도구를 부르지 않고 없는 구분임을 알리며 새로 만들기·이름 변경·기존 구분 선택지를 물음(추측하지 않음). 구분을 만든 뒤 같은 요청: `set_habits(add=[{kind:category, contains:공문, value:사내인프라}])` 한 번으로 습관 #1 생성.
2. "[공문] 서버 점검 안내 업무를 마감 2026-12-18로 등록해줘"(분류 미지정): 분류 `사내인프라`가 습관으로 자동 적용됨(DB `task_board.category`).
3. 별도 호출 "방금 한 변경 되돌려줘" → 업무 등록 취소. 별도 호출 "방금 습관 되돌려줘" → 습관 #1이 `enabled=0`(개정 2), 배치 둘 다 `undone`. 한계: 가장 최근 AI 변경이 업무 등록이면 `undo_last`는 그것을 먼저 되돌리므로 습관을 되돌리려면 `undo_last`가 한 번 더 필요하다.

**화면 캡처(Windows 실제 렌더, widget.grab):** `...\scratchpad\rc59_habits\` 의 `habits-empty.png`(안내문, 비활성 단추), `habits-filled-with-legacy-split.png`(습관 4건, "업무 분리 (현재 사용 안 함)"), `manual-dialog-habit-prefilled.png`(직접 등록 창 미리 채움).

**남은 것:** 설정 화면의 "업무 분리" 중지는 기존 "습관 중지" 단추를 쓴다(별도 삭제 없음, DB 구조 불변). 알림 시작일·기본 알림 시각은 마감이 있는 업무에만 저장된다(AI 경로와 같음).

### 2026-12-09 · 브랜치 `claude/rc62-settings` (RC61 기준) · 탐색 시험(설정·AI 연결·자료함·MCP) 결함 수정

환경: Windows 11, `py312direct`(venv 없음), LOCALAPPDATA·APPDATA·USERPROFILE·CODEX_HOME 임시 폴더. 결함 목록과 처리 상태는 `docs/qa/EXPLORE-SETTINGS-AI-2026-12-09.md`(상태 열).

**MCP 쪽 바뀐 것:** (1) `undo_last`는 되돌린 업무의 번호·제목·되돌린 내용(등록 취소, 완료 취소, 마감 원래대로 …)과 그 변경을 한 때(오래되면 "예전 변경" 경고)를 결과에 담고, 막힌 변경이 있으면 막힌 변경과 업무를 알린다. 더 오래된 변경은 `skip_blocked=true`로 다시 부를 때만 되돌린다. (2) 새 업무 번호는 다시 쓰지 않는다: `task_id_floor`(고수위 표시) 표와 `tasks` 삽입 트리거를 추가하고 `_insert_task`가 그보다 큰 번호를 지정한다. 기존 DB는 열 때 한 번 이관(이관 전 스냅샷, 표시는 현존 업무·이력·알림 기록의 최댓값으로 채움, 다시 열어도 변화 없음). 업무 데이터 초기화 경로의 "삭제한 최대 번호 재사용 금지" 계산에도 이 표시를 합친다. C# 샘플 DB는 제품 프로필이 아닐 때 이관하지 않는다. (3) `add_task(s)`·`update_task`의 마감은 앱과 같은 범위(작년~5년 뒤)로 검사, `list_tasks`의 `due_from > due_to`는 오류 문구.

**자동 시험:** `tests/test_rc62_settings.py`(번호 재사용 없음·옛 DB 이관·초기화 뒤 번호, undo 문구·완료 취소·마감 원래대로·오래된 변경·막힌 변경과 skip, 날짜 범위·거꾸로 범위), `tests/test_rc62_connection.py`(안내 창 하나, 승인 방식 실패 시 유지, 설치 작업 공유와 취소, 실제 프로세스 취소), `tests/test_rc62_ui.py`(문구·상한·백업 폴더·조사·설정 화면·빠른 입력 창 따라가기·첫 설정·자료함 단추).

**실제 Claude Code(`claude -p`, 임시 DB, 작업 폴더는 저장소 아님):** "내일(2026-12-10)까지 보고서 제출 업무 등록해줘" → #1 등록. 별도 호출 "방금 거 취소해" → 답변이 "12월 9일 15:19에 등록한 #1 보고서 제출 업무를 등록 취소"로 업무 이름을 말함(이전 RC61에서는 "무엇인지 확인하지 못했다"). 별도 호출로 "예산 서류 제출" 등록 → #2(이전에는 #1 재사용). DB 확인: `tasks=[(2,'예산 서류 제출')]`, `task_id_floor=2`.
