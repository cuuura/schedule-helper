# 에이전트 연결(MCP) 설계

작성 2026-12-08 · 상태: 확정(2026-12-08, 9절 추천안 승인), M1·M2 구현 중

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
| ChatGPT(Codex) 26.1201 | winget `OpenAI.ChatGPT` 무음 설치, 앱에 든 `codex.exe mcp add` | 관리자 권한 없이 12초에 설치(패키지 이름 `OpenAI.Codex`). 등록 명령이 `config.toml`에 정상 기록. 앱 화면에서의 호출은 로그인 후 시험 필요 |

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
| `today_briefing` | 없음 | 오늘 날짜(Asia/Seoul), 오늘·지난 마감, 이번 주 업무, 분류 목록. 업무 습관은 브리핑을 작게 유지하려고 여기서 빼고 `list_habits`로 본다(RC59) | 읽기 |
| `list_tasks` | `status?`, `due_from?`, `due_to?`, `query?` | 업무 목록 | 읽기 |
| `get_task` | `task_id` | 업무 상세, 연결된 원문 | 읽기 |
| `add_task` | `title`, `due?`(YYYY-MM-DD), `due_time?`(HH:MM), `category?`, `importance?`, `note?`, `links?`(`[{url, label?}]`), `source_text?` | 등록. 생략한 필드에는 업무 습관을 적용하고 결과에 `[습관 \x27공문\x27 → 분류 …]`로 알림(아래 "업무 습관" 참고). 같은 제목과 마감이 있으면 등록하지 않고 기존 업무를 알려 줌(`find_duplicate_task`) | 쓰기 |
| `add_tasks` | 위 항목 배열 | 여러 건을 한 번에 등록(공문 1건에 할 일 여러 개) | 쓰기 |
| `update_task` | `task_id`, 바꿀 필드 | 제목·마감·시각·분류·메모·링크 변경. `links`를 주면 링크 목록 **전체를 교체**(`[]`은 모두 삭제, 기존 링크를 남기려면 `get_task`로 읽은 목록에 더해 넘김) | 쓰기 |
| `set_status` | `task_id`, `status`(할 일/진행 중/기다리는 중/완료) | 상태 변경 | 쓰기 |
| `list_categories` | 없음 | 업무 구분(분류) 목록을 앱 표시 순서로: 이름, 미완료·전체 업무 수, 기본 구분 여부, 구분 없는 미완료 업무 수, 보관된 구분 이름 | 읽기 |
| `set_categories` | `categories[]`(최대 30, 이름 100자), `rename[]?`({from, to}) | 업무 구분 목록을 `categories`와 똑같이(순서까지) 바꾼다. 규칙은 아래 "업무 구분 관리" | 쓰기 |
| `list_habits` | 없음 | 업무 습관(자동 채움 규칙) 전체: `id`, `kind`(category/reminder_start/default_clock), `contains`(조건 글자), `value`(결과), `priority`, `enabled`. 중지한 습관도 `enabled:false`로 나오고, 쓰지 않는 "업무 분리"(split)는 `legacy`로 표시 | 읽기 |
| `set_habits` | `add[]?`({kind, contains, value, priority?}), `update[]?`({id, contains?, value?, priority?, enabled?}), `disable[]?`(id), 각 최대 30 | 습관을 한 번에 만들고 고치고 중지한다. 규칙은 아래 "업무 습관 관리" | 쓰기 |
| `list_academic_events` | `from?`, `to?`(기본 오늘~+365일), `kind?`, `query?`, `limit?`(기본 200, 최대 500) | 학사 일정(학교가 정한 날짜·기간. 업무 아님)을 기간이 겹치는 것부터: `id`, `title`, `start`, `end`(하루짜리는 null), `kind`, `days`, `source_url`, `origin`, `ongoing`·`days_left`·`starts_in_days` | 읽기 |
| `add_academic_events` | `events[]`(최대 120, 각 `{title, start, end?, kind?, source_url?, memo?}`), `source_url?`, `dry_run?` | 학사 일정을 한 번에 등록. 규칙은 아래 "학사 일정 관리" | 쓰기 |
| `update_academic_event` | `event_id`, `title?`, `start?`, `end?`(빈 문자열은 기간 지움), `kind?`, `source_url?`, `memo?` | 한 건 고침. 시작일을 바꾸면 앱의 "학사 기준 일정 변경"과 같은 경로(준비일 고정, 영향 검토 대기열) | 쓰기 |
| `delete_academic_events` | `event_ids[]`(최대 120) | 삭제(묶인 업무·반복 규칙이 있으면 건너뛰고 이유를 알림). `undo_last`로 같은 번호로 복원 | 쓰기(되돌릴 수 있음) |
| `undo_last` | 없음 | 에이전트가 한 마지막 변경 되돌리기(업무 구분·업무 습관·학사 일정 변경 포함) | 쓰기 |
| `list_inbox` | 없음 | 빠른 입력함에 쌓인, 아직 정리 안 된 원문 목록 | 읽기 |
| `read_inbox_item` | `source_id` | 원문 텍스트와 첨부 이미지(MCP image content). 예전 앱 안 AI 분석이 남긴 제안이 있으면 `previous_ai_proposals`(제목·마감 요약, 참고용) | 읽기 |
| `file_inbox_item` | `source_id`, `tasks[]` | 원문을 업무로 정리하고 원문과 연결, 처리 완료 표시 | 쓰기 |

업무 구분 관리(`list_categories`, `set_categories`; RC58에 도구 13개, RC59에 습관 도구 2개가 더해져 15개):
- **왜 set 하나인가:** 사용자는 "구분을 A B C 세 개로 바꿔줘"처럼 목록 전체로 말한다. 추가·이름 변경·삭제를 따로 부르게 하면 AI가 여러 번 호출하다 중간에 멈춰 목록이 반쯤 바뀐 채 남을 수 있다. `set_categories`는 한 트랜잭션이며 오류가 나면 아무것도 바꾸지 않는다. 호출 하나가 `undo_last` 한 번이다.
- **목록에 없는 기존 구분(앱의 삭제 규칙과 같다):** 연결된 것이 전혀 없으면 삭제한다. 끝난 업무나 습관·학습 기록만 연결돼 있으면 삭제하지 않고 보관한다(설정 › 업무 구분의 "구분 보관"과 같다. 끝난 업무에는 이름이 그대로 남고 "사용 재개"로 복구한다). 이 구분을 쓰던 업무 습관은 보관 동안 적용되지 않으며 결과에 건수를 적는다. **미완료 업무가 쓰는 구분은 앱도 삭제를 거절하므로** 아무것도 바꾸지 않고 오류로 구분별 미완료 건수와 업무 번호·제목(최대 3건)을 알려 주며 `rename`을 쓰라고 안내한다.
- **`rename`:** `to`가 새 이름이면 구분의 이름만 바꾼다(같은 행이라 색·표시·알림 강도·습관·업무가 그대로 따라온다). `to`가 이미 있는 구분이면 `from`의 업무를 거기로 옮기고(앱의 "소속 업무 이동"과 같은 코드, 업무마다 변경 기록 `agent`) `from`은 위 규칙대로 정리한다. 연쇄·중복 이름 변경, 보관된 구분으로 합치기는 거절한다.
- **이름 검사:** 앱 편집 창과 같다(비어 있지 않음, 100자(UTF-16)까지, 제어 문자 불가, 대소문자·공백을 무시한 중복 불가). 보관된 구분과 같은 이름을 목록에 넣으면 그 구분을 다시 사용한다. 새 구분의 색은 정해진 색을 돌려 쓰고, 표시 순서는 목록 순서(0부터)다.
- **되돌리기:** 바뀐 구분 행마다 `change_log`에 `category` 변경(전·후 스냅샷, actor `agent`)을 남기고, 옮긴 업무는 업무 변경으로 남긴다. 되돌리면 이름·색·순서·표시·보관 상태와 삭제한 행(같은 id, 알림 강도 설정 포함)이 그대로 돌아오고 이동한 업무도 원래 구분으로 돌아간다. 그 뒤에 앱에서 같은 구분을 고쳤거나 그 구분에 업무가 더 들어왔다면 거절한다. 앱의 변경 이력(`task_change_history`)은 업무만 보여 주므로 구분 변경은 거기에 나오지 않고, 설정 변경 기록(`SettingsChangeLog`)은 앱 실행 중에만 있는 메모리 기록이라 서버가 쓰지 않는다. 앱은 `refresh` 알림을 받으면 열려 있는 설정 › 업무 구분 화면과 구분 선택 목록을 바뀐 경우에만 다시 그린다.
- **링크(`links`)**: 출처 웹 주소(공문 페이지, 신청 양식 등)는 메모(`note`)가 아니라 `links`에 넣는다(서버 지침에도 적혀 있다). http/https 주소만, 업무당 10개, 주소 2,000자·이름 100자까지, 같은 주소는 한 번만. 잘못된 항목(file:, javascript: 등)이 있으면 등록·수정 전체를 거절하고 `links:` 오류를 돌려준다. `list_tasks`·`get_task`·`today_briefing`의 업무 항목에 `links: [{url, label?}]`가 나오고(없으면 생략), 링크 변경도 `undo_last`로 되돌린다. 저장은 `task_links` 표(업무당 한 행, JSON 목록)로, 앱 상세 화면의 링크 칸과 같다.
- **`add_task`·`update_task`의 `category`** 는 `list_categories`에 있는 이름만 받는다(없는 이름은 서버가 거절하고 가능한 목록과 `set_categories` 안내를 돌려준다. AI가 몰래 새 구분을 만들지 않는다. 이 동작은 원래부터였고 그대로 둔다).
- **`instructions`:** 업무 비서는 이 PC에 설치된 앱이라 웹 주소가 없음을 알리고, 도구로 못 하는 일은 앱의 메뉴 위치(예: 설정 › 업무 구분, 설정 › 업무 습관)를 안내하게 한다.

학사 일정 관리(`list_academic_events`, `add_academic_events`, `update_academic_event`, `delete_academic_events`; 설계 [ACADEMIC-EVENTS](ACADEMIC-EVENTS.md), 도구 15개에 4개가 더해져 19개):
- **왜 따로 있나:** 학사일정 페이지를 받은 AI가 방학·공휴일까지 모두 `add_tasks`로 올려 업무 77건이 쌓였고, `add_task`에는 시작일 칸이 없어 기간이 한 날짜로 줄었다. 학사 일정은 완료·미완료·알림이 없는 참조 자료라 업무와 분리한 저장소(`academic_events`, 열 확장)에 둔다. 서버 `instructions`가 "학사일정 페이지·표는 업무가 아니라 `add_academic_events`, 여러 날은 start와 end를 모두"라고 가르치고, `add_task`·`add_tasks` 설명에도 한 줄을 넣었다.
- **`add_academic_events`:** 항목 전체를 먼저 검사해 하나라도 틀리면 아무것도 저장하지 않는다(`events[3]: 종료일(…)이 시작일(…)보다 빠릅니다`, 기간 366일 초과, 달력에 없는 날짜, 모르는 종류, 연도가 오늘 기준 −1~+5년 밖). 종류(kind)는 학기·방학 / 공휴일·휴업 / 수강·등록 / 성적·시험 / 행사 / 기타이고 생략하면 이름의 낱말(방학·개강·수강신청·시험·졸업식 …)로 정한다. 같은 호출 안의 같은 이름·시작일은 한 건만 처리한다.
- **서버가 하는 일(결과에 건수와 목록으로 나온다):** 추가 / 갱신(같은 이름·시작일인데 종료일·종류·출처·메모가 다름) / 변화 없음 / **건너뜀**(법정 공휴일과 겹치는 휴업일은 달력에 이미 있어 저장하지 않음, 사용자가 앱에서 다른 날짜로 옮긴 일정은 되살리지 않음) / **앱에서 사용자가 고친 일정은 덮어쓰지 않음** / **충돌**(같은 이름·같은 해인데 시작일이 다름 → 등록하지 않고 "일정이 바뀐 것이면 `update_academic_event`, 별개면 이름을 구분해 다시" 안내. 같은 호출에 두 날짜가 함께 오면 별개의 일정으로 본다). 가져오기는 시작일을 스스로 옮기지 않는다. `dry_run=true`는 저장 없이 같은 결과만 돌려준다.
- **`add_task`의 `academic_event_id`:** 준비 업무. `offset_days`(음수=전, 기본 −3), `offset_from`(`start` 기본/`end`), `offset_units`(`calendar` 기본/`workday`)로 마감을 계산하고(`due`를 주면 그것이 우선), 휴일·주말에 걸리면 앞 근무일로 당긴다. 업무는 그 일정에 묶이고(`task_academic_anchors`) 권장 착수가 마감일에 놓이도록 `lead_days`를 근무일로 채운다. 일정이 옮겨지면 착수일은 따라가고 마감은 사용자 것으로 남는다. 등록과 묶음이 한 변경이라 `undo_last` 한 번에 함께 사라진다.
- **`add_tasks` 안전장치:** 한 호출 항목이 8건 이상이고 60% 이상의 제목이 학사 일정 이름(앱에 있는 것 또는 방학·개강·수강신청·휴업·고사·졸업식 …)이며, `source_text`·`note`에 학사일정 출처 주소(`academic_calendar` 등)가 있거나 마감이 전부 다른 날짜이면 등록하지 않고 "학사일정으로 보이는 항목 N건입니다. add_academic_events로 등록하세요 … 정말 할 일이면 `confirm_tasks=true`"를 돌려준다.
- **되돌리기:** 바뀐 일정마다 `change_log`에 `academic_event` 변경(전·후 전체 상태와 알림 시각, 키는 `academic_event_ids.id`, actor `agent`)을 남기고 호출 한 번을 한 묶음("AI 앱: 학사 일정 N건 등록")으로 묶는다. `undo_last`는 되돌린 일정과 "앱의 학사 일정은 지금 모두 N건"을 알린다. 등록 되돌리기는 그 일정에 묶인 업무·반복 규칙이 있으면 거절하고, 삭제 되돌리기는 같은 번호로 복원하며 번호가 다른 일정에 쓰였으면 거절한다. 앱은 "AI가 학사 일정 N건을 추가함 · 되돌리기" 알림을 띄운다.
- **`today_briefing`:** `academic_today`(오늘 진행 중·시작·종료)와 `academic_this_week`(7일 안 시작)가 각각 최대 10건 더해진다.
- **삭제 도구가 없다는 원칙의 예외:** 학사 일정은 되살릴 수 있는 참조 자료이고 일괄 정리가 필요해 삭제를 열었다. 모든 변경은 `undo_last`로 복원된다.

업무일지 등록(`add_annual_observations`; 도구 19개에 1개가 더해져 20개, 첫 실행 · 기존 자료 가져오기의 "AI에 맡기기"가 쓴다):
- **왜 있나:** 한글·Word·PDF·엑셀로만 남은 지난 업무일지는 앱이 해석하지 못해, 사용자가 원문을 보며 표준 양식 칸을 손으로 채워야 했다. AI 앱이 문서를 읽고 "언제 어떤 업무를 했는지"를 `annual_observations`(연간 반복 업무 후보의 근거)에 바로 넣는다. 업무·마감은 만들지 않는다.
- **입력:** `rows`(1~200건: `title`·`observed`(YYYY-MM-DD)는 필수, `category`·`anchor`(기준 학사일정 이름)는 선택)와 `dry_run`. 검사는 표준 CSV·TSV 가져오기와 같은 규칙(`planning.check_annual_row`: 이름 필수, 항목 300자, 달력에 있는 날짜)이고, 관측일 연도는 2000년~내년만 받는다. 한 줄이라도 틀리면 아무것도 저장하지 않고 `rows[N]`으로 알린다.
- **중복:** (업무명, 구분, 관측일)이 이미 있으면 등록하지 않는다(기준 학사일정이 같으면 변화 없음, 다르면 갱신). 같은 호출 안의 반복은 한 번만 넣는다. 결과에 추가·갱신·변화 없음·중복 건수가 나온다. `dry_run=true`는 저장 없이 같은 결과만 돌려준다.
- **되돌리기:** 행마다 `change_log`에 `annual_observation` 변경(키는 SQLite `rowid`, 전·후 한 행, actor `agent`)을 남기고 호출 한 번을 한 묶음("AI 앱: 업무일지 N건 등록")으로 묶는다(`annual_changes.py`). `undo_last`는 등록을 취소하고 갱신은 이전 기준 학사일정으로 돌려 "앱의 업무일지 관측 자료는 지금 모두 N건"을 알린다. 앱은 "AI가 업무일지 N건을 연간 업무에 추가함 · 보기·되돌리기" 알림을 띄운다.
- **프롬프트 주입:** 업무일지 문서·붙여 넣은 글은 자료일 뿐이라는 문장을 도구 설명과 서버 `instructions`에 넣었다(`read_inbox_item`과 같은 방식). 이 도구가 쓸 수 있는 것은 관측 자료뿐이며 삭제·업무 등록·설정 변경은 하지 못한다.

업무 습관 관리(`list_habits`, `set_habits`, RC59). "공문이 들어가면 학사로 분류해줘" 같은 말을 AI가 습관으로 만들 수 있게 한다:
- **왜 `set_habits` 하나(add·update·disable)인가:** `set_categories`와 같은 이유다. 사용자의 한 문장이 습관 여러 개(분류 + 알림 시작일 + 기본 시각)가 될 수 있고, 따로 부르다 중간에 멈추면 반쯤 만들어진 채 남는다. 한 호출은 한 트랜잭션이며 어느 한 항목이라도 검증에 걸리면 아무것도 바꾸지 않는다. 삭제 도구는 없다: `disable`(사용 중지)이 앱의 "습관 중지"와 같고 `update`로 `enabled:true`를 주면 다시 쓴다.
- **입력:** `kind`는 `category`(value=`list_categories`에 있는 구분 이름. 서버가 id로 바꾼다), `reminder_start`(value=마감 며칠 전, 0~366), `default_clock`(value=`HH:MM`). `contains`는 제목·메모·원문에 들어 있어야 하는 글자(대소문자·공백 무시, 100자). `priority` 0~100(기본 0). 검증은 앱 편집 창과 같은 `save_habit_in_transaction`/`disable_habit_in_transaction`이 하며, 같은 습관이 이미 있거나 같은 우선순위에서 겹치는 글자에 다른 값이 있으면 거절한다. 오류는 한국어로 고칠 방법을 알려 준다.
- **"업무 분리"(split)는 새로 만들 수 없다.** 없어진 앱 안 AI 분석만 쓰던 종류라 MCP는 처음부터 무시했다. 기존 행은 `list_habits`에 `legacy`로 보이고 `disable`만 된다.
- **적용 규칙은 그대로:** 같은 종류가 여럿 맞으면 우선순위가 높은 쪽, 같은 우선순위에서 값이 다르면 둘 다 적용 안 함. 습관은 이후 등록하는 업무에만 적용된다.
- **되돌리기:** 바뀐 습관 행마다 `change_log`에 `habit` 변경(전·후 스냅샷, actor `agent`)을 남기고 `command_batches`에 한 묶음("AI 앱: 업무 습관 변경 (…)")으로 묶는다. `undo_last` 한 번이 호출 한 번을 되돌린다(새로 만든 습관은 중지, 고친 습관은 이전 값·우선순위·사용 여부). 가장 최근 AI 변경이 업무 등록이면 그것이 먼저 되돌려진다(습관은 그다음 `undo_last`). 이전 변경을 되돌린 뒤 같은 습관을 되돌리는 것은 허용하고(개정 번호는 무시), 그 사이 앱에서 습관을 고쳤다면 거절한다. 쓰기 뒤 앱에 `refresh` 알림을 보내 설정 › 업무 습관 화면이 다시 그려진다.
- **`instructions`:** 습관 규칙을 말하면 `set_habits`를 쓰라는 안내와 예시("공문이 들어가면 학사로 분류해줘")를 넣었다.
- **앱의 직접 등록도 같은 규칙(RC59):** 직접 등록 창(빠른 입력 › 직접 등록, 메뉴 직접 등록, 입력함 항목 직접 등록)은 제목과 원문으로 `habit_plan`(MCP 경로와 같은 `habits_for` 규칙)을 읽어 업무 구분·알림 시작일·기본 알림 시각을 미리 채우고 "습관 '공문' 적용"을 칸 옆에 보인다. 사용자가 고친 칸은 다시 덮어쓰지 않는다. 저장하면 MCP와 같은 `work_habit_task_defaults` 행이 생긴다(마감이 있을 때만).

업무 습관(`work_habits`: 분류, 알림 시작일, 기본 알림 시각)과 예전 제안 이관:
- `add_task`, `add_tasks`, `file_inbox_item`은 등록 때 사용자의 습관을 앱 직접 등록과 같게 적용한다. 글자 일치는 제목, 메모, `source_text`(입력함은 업무가 1건일 때 원문과 문서 텍스트)로 본다. **AI가 정한 필드가 우선**한다: `category`를 주면 분류 습관은 쓰지 않는다. 알림 시작일·기본 알림 시각은 AI가 정하는 필드가 아니므로 마감(due)이 있으면 항상 넣는다. 충돌하는 습관과 보관된 분류는 무시한다. 알림 기본값은 업무에 딸린 행이라 `undo_last` 한 번에 등록과 함께 사라진다.
- 앱 안 AI 분석이 없어졌으므로, 저장소를 열 때(`DesktopStore(product_profile=True)`) 분석 흐름만 처리하던 자료를 "처리 대기"로 옮긴다: 검토 대기(`ready`, 일부 승인 포함, "처리할 업무 없음" 판정 포함), 응답만 저장된 자료(재생 대기), 실패·재시도 표시. 제안 행은 지우지 않고, 제목·마감 요약을 설정 `legacy_ai_note:<id>`에 남겨 `read_inbox_item`이 `previous_ai_proposals`로 보여 준다. 여러 번 열어도 같은 결과이고, 변경 전에 기존 이관과 같은 방식의 스냅샷을 만든다.

원칙:
- **날짜는 AI가 계산한다.** 서버는 `today_briefing`과 도구 설명에 오늘 날짜를 알려 주고, 형식이 틀린 날짜는 오류 문구로 돌려보낸다(AI가 고쳐서 다시 부른다).
- **오류 문구는 AI가 읽는 한국어**로 짧게 쓴다(예: "due는 YYYY-MM-DD 형식이어야 합니다").
- **결과에는 사람이 확인할 한 줄 요약**과 `task_id`를 넣는다.
- **삭제는 1차에서 제공하지 않는다.** 실수의 피해가 크기 때문이고, 완료 처리와 되돌리기로 충분하다.
- **도구 설명에 사용 지침을 넣는다**(공문이면 제출기한을 마감으로, 회의면 시각까지). 서버의 `instructions` 필드에도 같은 지침을 넣는다.

## 4. "AI 연결" 안내 (설치·등록 자동화와 대안)

### 4.1 원칙
- 설치·등록은 별도 스크립트가 아니라 앱 안의 단계별 작업으로 돈다. 단계마다 시간 제한, 결과 판정, 다음 대안이 있다.
- 자동 단계가 실패하면 **같은 화면에서 다음 대안 버튼**을 보여 준다. 마지막 대안은 언제나 "직접 하기" 안내(그림, 복사 버튼, 폴더 열기)다.
- 어느 단계에서 멈춰도 앱의 직접 입력·목록·알림은 그대로 쓸 수 있다. AI 연결은 선택 기능이다.
- 모든 시도는 `agent_setup.log`에 남기고, "문제 보고 복사" 버튼으로 한 번에 복사한다(기존 진단 정보 복사와 같은 방식).

### 4.2 화면 흐름
첫 실행 때, 그리고 설정 > AI 연결에서 연다. 상단에 5단계 진행 표시(설치 → 로그인 → 연결 등록 → 연결 확인 → 사용법)를 둔다.

1. **AI 고르기**
   - 감지 결과를 카드 두 장으로 보여 준다: "Claude"와 "ChatGPT(Codex)". 각 카드에 설치됨·로그인됨·연결됨을 표시한다.
   - 이미 설치된 쪽을 추천한다. 둘 다 없으면 Claude를 추천한다(대화형 앱에서 바로 쓰고 설정이 단순함).
   - 회사 정책으로 막힌 경우(§4.6) 해당 카드에 "회사 정책으로 사용할 수 없음"을 표시하고 고를 수 없게 한다.
2. **설치**(§4.3): "자동 설치" 버튼. 진행 중에는 단계 문구와 취소 버튼을 보여 준다.
3. **로그인**(§4.4): AI 앱을 띄우고 "로그인을 마친 뒤 [로그인 했어요]를 누르세요"를 안내한다.
4. **연결 등록**(§4.5): "AI 앱을 다시 시작해야 연결됩니다. [다시 시작하고 연결]" 버튼.
5. **연결 확인**(§4.7): AI 앱에서 시험 문장을 실행하고, 우리 서버가 요청을 받으면 "연결됨"으로 바뀐다.
6. **사용법**: 예시 문장 3개를 복사 버튼과 함께 보여 준다("오늘 할 일 보여줘", "이 공문 등록해줘 + 붙여넣기", "입력함 정리해줘").

### 4.3 설치 대안 순서

| 순서 | Claude Desktop | ChatGPT(Codex) 앱 | 실패 판정 |
|---|---|---|---|
| ① | `winget install --id Anthropic.Claude -e --silent --accept-package-agreements --accept-source-agreements` (시험: 관리자 권한 없이 사용자 폴더에 설치, 1분 이내) | `winget install --id OpenAI.ChatGPT -e --silent ...` (시험: 관리자 권한 없이 12초, 패키지 이름 `OpenAI.Codex`) | winget 없음, 종료 코드 ≠ 0, 10분 초과, 설치 후 실행 파일을 못 찾음 |
| ② | 공식 설치 파일을 앱이 직접 받아 실행: `https://claude.ai/api/desktop/win32/x64/setup/latest/redirect` (arm64는 `.../arm64/...`). 받은 파일은 서명자 "Anthropic"을 확인한 뒤 실행 | Store 경로 winget: `winget install --id 9PLM9XGG6VKS -s msstore` | 다운로드 실패(프록시·차단), 서명 불일치, 설치 프로그램 오류 |
| ③ | Microsoft Store 페이지 열기: `ms-windows-store://pdp/?ProductId=9P6K58THS811` | Store 페이지 열기: `ms-windows-store://pdp/?ProductId=9PLM9XGG6VKS` | Store가 막힌 PC(회사 정책) |
| ④ 직접 설치 안내 | 브라우저로 `https://claude.com/download`를 열고, 그림 3장(다운로드 → 실행 → 첫 화면)을 보여 준다. [설치했어요] 버튼으로 다시 감지 | 브라우저로 `https://chatgpt.com/download`(Store 링크 포함)를 열고 같은 방식으로 안내 | — |

- 설치 감지는 시간마다 다시 확인한다. 사용자가 밖에서 직접 설치해도 안내 창이 알아차리고 다음 단계로 넘어간다.
- 감지 위치:
  - Claude: `%LOCALAPPDATA%\AnthropicClaude\claude.exe`, Appx `*Claude*`.
  - ChatGPT: Appx `OpenAI.Codex`(`Get-AppxPackage`).

### 4.4 로그인 (자동화 불가, 안내만)
- AI 앱을 띄운다.
  - Claude: `claude.exe`.
  - ChatGPT: `shell:AppsFolder\OpenAI.Codex_2p2nqsd0c76g0!App`.
- 안내 문구: "열린 창에서 로그인하세요. 무료 계정도 됩니다(확인 중). 계정이 없으면 같은 창에서 가입할 수 있습니다."
- 완료 판정: [로그인 했어요] 버튼. 자동 감지는 보조 수단으로만 쓴다.
  - ChatGPT는 `~/.codex/auth.json` 생성 여부를 확인할 예정이다(확인 필요).
  - Claude는 확인 방법을 조사 중이다.
- 로그인이 잘못돼도 §4.7 연결 확인에서 걸러진다. 그래서 로그인 감지가 틀려도 흐름이 망가지지 않는다.
- ChatGPT는 로컬 연결이 **Codex 화면에서만** 된다. 일반 ChatGPT 채팅은 원격 서버만 지원한다(OpenAI 도움말 "Not directly"). 안내 창은 "ChatGPT 앱에서 Codex를 선택하세요"를 그림으로 보여 준다.

### 4.5 연결 등록 대안 순서

| 순서 | Claude Desktop | ChatGPT(Codex) 앱 |
|---|---|---|
| ① 설정 파일 병합 | AI 앱 종료를 요청한다(트레이까지 종료). 사용자 허락 후 프로세스 종료. `%APPDATA%\Claude\claude_desktop_config.json`을 `.bak`으로 백업하고 `mcpServers.schedule-helper`만 추가한 뒤 앱을 다시 실행한다 | `~/.codex/config.toml`을 `.bak`으로 백업하고 `[mcp_servers.schedule-helper]`(command, args, `default_tools_approval_mode`)만 추가한다. 앱 재시작을 안내한다 |
| ② 공식 명령 | Claude Code가 있으면 `claude mcp add -s user schedule-helper -- <exe> --mcp` (Claude Code 전용, Desktop에는 영향 없음) | 앱에 들어 있는 `codex.exe mcp add schedule-helper -- <exe> --mcp` (시험 완료: 설정 파일에 정상 기록) |
| ③ 앱 안에서 설치 | `.mcpb` 확장 파일을 만들어 폴더를 열고 안내: "설정 > 데스크톱 앱 > 확장 프로그램 관리 > 고급 설정 > 확장 설치… 에서 이 파일 선택" | 앱 안의 "설정 > MCP 서버 > 서버 추가"에 넣을 값(이름, 명령, 인수)을 복사 버튼과 함께 보여 준다 |
| ④ 직접 편집 안내 | 설정 파일 폴더를 열고, 붙여 넣을 JSON 전체를 복사 버튼으로 준다(기존 내용이 있으면 병합된 완성본을 준다) | `config.toml`을 메모장으로 열고 붙여 넣을 TOML 블록을 준다 |

실패 판정:
- 파일 잠김·권한 오류, 기존 파일 해석 불가(깨진 JSON·TOML: 덮어쓰지 않고 다음 대안), 명령 종료 코드 ≠ 0.
- 재시작 후 §4.7 확인 실패.

설정 파일 쓰기 규칙:
- 다른 항목은 지우거나 바꾸지 않는다. 파싱한 뒤 병합하고, 쓰기 전에 `.bak`을 남긴다.
- 쓰기는 임시 파일에 쓴 뒤 교체하는 방식이다.
- 등록 경로는 설치 위치의 exe다. 앱이 시작할 때 등록된 경로가 현재 exe와 다르면 자동으로 고친다(업데이트·이동 대비).
- 앱을 제거하면 우리 항목만 지운다(설치 프로그램 `[UninstallRun]`에서 `ScheduleHelper.exe --mcp-unregister`).

### 4.6 사전 점검과 차단 상황

| 상황 | 감지 | 안내 |
|---|---|---|
| 회사 정책으로 로컬 MCP 금지(Claude) | `HKLM\SOFTWARE\Policies\Claude`의 `isLocalDevMcpEnabled=0`, `isDesktopExtensionEnabled=0` | "회사 관리 PC라 Claude 연결이 막혀 있습니다. ChatGPT를 쓰거나 IT 담당자에게 문의하세요" |
| 앱 설치 금지(Store·MSIX 차단) | 설치 ①②③ 모두 실패, 오류 코드 기록 | ④ 직접 설치 안내와 함께 "회사 PC라면 IT 담당자에게 설치를 요청하세요" |
| 오래된 Windows(winget 없음) | `winget --version` 실패 | ②부터 시작 |
| 인터넷 차단·프록시 | 다운로드 실패 | ④ 안내 |
| 백신이 우리 exe 실행을 막음 | §4.7 자체 점검 실패 | "보안 프로그램에서 ScheduleHelper를 허용하세요" |

### 4.7 연결 확인
1. **자체 점검**(AI 없이): 안내 창이 `ScheduleHelper.exe --mcp`를 직접 띄워 initialize → tools/list를 주고받는다. 실패하면 우리 쪽 문제(exe 경로, 백신, DB 열기)로 판정하고 해당 안내를 보여 준다.
2. **AI 연결 점검**: 서버는 접속(initialize)한 클라이언트 이름과 시각을 `agent.last_client`에, **성공한 도구 호출**의 클라이언트 이름·도구·시각을 `agent.last_tool_call`에 기록한다(예: `claude-ai`, `codex-mcp-client`). 안내 창은 이 값을 2초마다 확인하고 **도구 호출만** 연결 성공으로 본다(initialize는 AI 앱이 시작할 때 설정된 모든 서버에 보내므로 "불러옴"일 뿐이다).
   - Claude: `claude://claude.ai/new?q=업무 비서 연결 확인해줘` 딥링크로 시험 대화를 연다(공식 지원 링크). 사용자는 전송만 누르면 된다.
   - ChatGPT: 로컬 MCP는 앱의 **Codex 화면**에서만 동작한다(ChatGPT 대화는 원격 MCP만). `codex://new?prompt=<시험 문장>`으로 문장이 채워진 Codex 새 대화를 열고(앱의 URL 처리에서 확인), 문장을 클립보드에도 복사한다. 사용자는 전송만 누르면 된다.
3. 3분 안에 기록이 없으면 원인 점검표를 보여 준다: AI 앱을 완전히 재시작했는지, 로그인했는지, (ChatGPT) Codex 화면인지, 도구 승인 창을 허용했는지. 그리고 §4.5의 다음 대안 버튼을 보여 준다.

## 5. 기존 AI 경로 정리 범위

1차에서는 새 경로를 추가하고, 기존 경로는 설정에서 끌 수 있게 남긴다. 2차에서 실사용을 확인한 뒤 제거한다.

**2차(M5)는 2026-12-08에 끝났다.** 아래 표의 "2차" 열이 실제로 한 일이다. 자세한 삭제 목록·남긴 것·시험은 [MCP-CLEANUP](../qa/MCP-CLEANUP.md)에 있다.

| 대상 | 1차 | 2차 |
|---|---|---|
| 빠른 입력 창 | AI 분석 대신 "입력함에 보관"이 기본. 안내 문구: "AI 앱에서 '입력함 정리해줘'라고 말하세요" | 직접 입력과 보관 전용으로 정리 |
| `claude.py`, `codex.py`, `ai_cli.py`, `codex_registration.py`, `codex_login.py`, `background_analysis.py`, `ai_trace.py` | 유지(설정에서 "앱이 직접 분석"을 켠 경우만 사용) | **삭제 완료**(약 1,800줄) |
| `subscription_probe.py`, `qt_subscription_probe.py`, `registration_probe.py`, `ai_diagnostics.py`, `qt_ai_settings.py` | "AI 연결" 화면으로 교체 | **삭제 완료**(Qt 화면 두 개는 M4에서 이미 없어짐. 전송 정책·엔진 선택·`capture_ocr.py`·품질 수집 도구까지 함께 삭제, 합계 약 4,700줄) |
| 채팅 창(`qt_chat.py`, `task_chat.py`) | 유지 | 창은 M4에서 삭제. `task_chat.py`는 날짜 언급 추출만 남기고 `command_store.py`의 대화 명령 접수·재생·승인 실행을 삭제. 되돌리기·초기화 확인은 유지 |
| `operations.apply_auto`, `relative_dates` | 유지 | `apply_auto`·`undo_auto`·`resume_analyses`와 날짜 근거 판정(`explicit_grounded` 등)은 삭제. `relative_dates`의 날짜 해석은 수동 등록이 써서 유지 |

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
| M3 | "AI 연결" 안내 창(§4 전체: 감지, 설치 대안 ①~④, 로그인 안내, 등록 대안 ①~④, 사전 점검, 연결 확인) | widget.grab 화면 검수, 깨끗한 사용자 프로필에서 실제 설치 |
| M4 | 빠른 입력을 "입력함 보관" 중심으로 바꾸고 기존 AI 설정을 숨김, 설치 프로그램의 제거 처리 | 기존 회귀 테스트, 스모크, 초기화 검증 |
| M5 | 2차 정리(기존 CLI 경로 제거) — 완료(2026-12-08, `claude/mcp-m5`) | 시험 1246 → 961건 통과, `smoke`·`placement_smoke`·`verify_workspace_reset`, 패키지 exe `--mcp`·PDF 작업자, 실제 Claude Code 등록·완료·되돌리기. [MCP-CLEANUP](../qa/MCP-CLEANUP.md) |

## 8. 미확인 사항과 확인 방법

| 항목 | 확인 방법 |
|---|---|
| Claude Desktop이 로그인 후 설정 파일의 서버를 띄우는지, 도구 승인 창의 모양 | 이 PC에서 로그인 후 시험(사용자 로그인 필요) |
| ChatGPT 앱 Codex 화면이 `config.toml`의 로컬 서버를 실제로 쓰는지, 앱 안 "서버 추가" 화면의 입력 항목 | 이 PC에 설치 완료(`OpenAI.Codex` 26.1201), 로그인 후 시험 |
| `.mcpb` 더블클릭 설치 가능 여부 | 시험 |
| Claude 무료 계정에서 로컬 MCP가 동작하는지 | 무료 계정 로그인 시험 |
| 로그인 완료 감지 방법(Claude Desktop) | 로그인 전후 `%APPDATA%\Claude` 파일 변화 관찰 |
| ChatGPT 무료 계정에서 Codex 로컬 서버 사용 가능 여부(요금 문서상 Free 포함, 범위 미확인) | 무료 계정 시험 |
| winget이 없는 PC(오래된 Windows 10) | 공식 설치 파일 경로로 대체, 시험 |
| 회사 정책으로 막힌 PC | 레지스트리 감지 후 안내 문구만 시험 |

## 9. 확정한 결정 (2026-12-08)

1. Claude Desktop과 ChatGPT(Codex) 둘 다 1차에 지원하되, 추천 순서는 Claude가 먼저인 것.
2. 빠른 입력의 AI 분석을 1차부터 기본 끔으로 바꾸고 "입력함 보관"을 기본으로 하는 것.
3. 1차 도구에서 삭제를 제외하는 것.
4. Codex 등록 때 쓰기 도구를 "묻지 않음"으로 기본 설정하는 것.
