# 학사 일정(Academic Events) P1~P3 인수 시나리오

- 근거: [학사 일정 설계](../design/ACADEMIC-EVENTS.md) §2(데이터·이관·되돌리기), §3.2~3.5(표시), §4(MCP), §5.3(공휴일), §7 단계 P1~P3, §8 사용자 결정(2·3·4·5번 승인, 1번 보류 → P7 제외). [에이전트 연결 설계](../design/AGENT-MCP.md) §3. 관련: [MCP 서버 시험](MCP-SERVER.md).
- 구현: `schedule_helper/academic_events.py`(저장·규칙, Qt 없음), `academic_calendar.py`(표시 규칙, Qt 없음), `_desktop_schema.py`·`desktop_store.py`(열·이관), `command_store.py`(변경 기록 종류 `academic_event`), `agent_notice.py`, `mcp_server.py`, `operations.py`, `qt_board.py`, `qt_day_popup.py`, `briefing.py`, `desktop.py`, `planning.py`, `working_database.py`.
- 자동 시험: `tests/test_academic_events.py`(P1), `tests/test_mcp_academic.py`(P2), `tests/test_academic_views.py`(P3), 고친 기존 시험(`test_mcp_server`, `test_planning`, `test_views_boards`).
- 승인된 결정: ② 법정 공휴일은 저장하지 않고 학교 지정 휴업만 저장 ③ 패널 줄은 "오늘 진행 중"(종류 학기·방학/수강·등록/성적·시험/행사, 구현은 P4, 설정 읽기 규칙만 이번에 포함) ④ 준비 업무 기본은 시작일 3달력일 전, 근무일·종료일 기준 선택 ⑤ 새 "학사 일정" 탭 Ctrl+8(P5). ① 기존 업무 77건 정리(P7)는 보류라 구현하지 않았다.

**공통 시작 상태:** LOCALAPPDATA·APPDATA는 임시 폴더, Python은 `py312direct`(venv 없음). DB는 `DesktopStore(path, product_profile=True)`로 만든 합성 DB. 달력 시험의 기준 날짜는 2026-12-07(월), MCP 시험은 2026-12-08(화). 모달 창은 시험에서 가짜로 바꾸고, 캡처는 `widget.grab()`만 쓴다.

## P1 데이터·이관·되돌리기

| ID | 시나리오 | 조작 | 합격 기준 | 시험 |
|---|---|---|---|---|
| AE-01 | 옛 DB 이관 | 열이 `name, day`뿐인 DB(RC65까지)를 `product_profile=True`로 열기 | `end_day, kind, source_url, memo, origin, edited, created_utc` 열이 생기고 기존 행은 `kind='기타'`, `origin='manual'`, `edited=0`, 번호(`academic_event_ids.id`) 유지. 열기 직전 스냅샷 파일이 만들어지고 그 사본에는 새 열이 없다. 두 번째 열기는 변화·스냅샷 없음(멱등) | ac01 |
| AE-02 | 예전 앱이 쓴 행 | 이관 뒤 예전 앱처럼 `INSERT OR IGNORE INTO academic_events(name,day)` | 성공하고(기본값), 다시 열면 번호가 붙고 `기타`로 보인다 | ac02 |
| AE-03 | C# 원본 파일 | 비제품 열기(`DesktopStore(path)`) | 파일을 바꾸지 않는다(기존 `test_desktop_store`·`test_working_database`의 "이관 없이 읽기"). 학사 일정 기능이 처음 닿을 때 스냅샷 뒤 열을 더한다 | ac04, 기존 2건 |
| AE-04 | 기간 검증 | 종료일<시작일, 367일, 366일, 없는 날짜, 형식, 모르는 종류, 빈 이름, 121건 | 한국어 오류(`events[1]: …`). 한 건이라도 틀리면 아무것도 저장하지 않는다. 366일은 허용, 종료일=시작일은 하루짜리 | ac10, ac11 |
| AE-05 | 같은 일정 판별 6가지 | 같은 키·같은 내용 / 종료일 다름 / 사용자가 고친 행 / 같은 이름·같은 해·다른 시작일 / 한 호출에 두 날짜 / 다른 해 | 변화 없음 / 갱신 / 덮어쓰지 않음 / 충돌(저장 안 함) / 둘 다 추가 / 추가 | ac12, ac13 |
| AE-06 | 공휴일 건너뜀 | 기독탄신일, 신정, 설날 연휴(범위), 개교기념일, 평일 임시 휴업 | 법정 공휴일로만 이뤄진 휴업은 건너뜀(`known_holiday`), 학교 지정 휴업은 저장. 옵션으로 끌 수 있다. 사용자가 옮긴 날짜는 되살리지 않음 | ac14, ac15 |
| AE-07 | 종류 사전 | "계절학기 수강신청", "성적 이의신청", "개교기념일" 등 | 4.5절 사전 순서(휴업 → 시험 → 수강 → 행사 → 학기), 종류를 안 주면 사전으로 정함. 모르는 저장값은 기타로 읽음 | ac16 |
| AE-08 | 수정·이동·이름 | 종료일 지우기, 시작일 이동, 이름 바꾸기, 업무가 이름으로 착수 기준을 잡은 경우 | 수정은 `edited=1`. 시작일 이동은 앱의 학사 기준 일정 변경과 같은 경로(영향 검토 대기열, 휴업 종류는 제외). 이름 기준 업무가 있으면 이름 변경 거절 | ac17~ac19 |
| AE-09 | 삭제 | 묶인 업무·반복 규칙이 있는 일정을 포함해 삭제 | 묶이지 않은 것만 삭제, 나머지는 이유와 함께 보고, 없는 번호는 따로 | ac20 |
| AE-10 | 되돌리기 왕복 | 등록·수정·삭제 묶음을 `CommandService.undo` | 같은 번호·같은 값(알림 시각 포함)으로 복원. 묶인 업무가 있으면 등록 되돌리기 거절, 이후 변경이 있으면 거절, 삭제 뒤 번호가 다른 일정에 쓰였으면 거절 | ac30~ac34 |
| AE-11 | 앱 알림 | 학사 일정만 바꾼 AI 묶음 | "Claude가 학사 일정 N건을 추가함 · 보기 · 되돌리기", 되돌리기는 `undo_batch` | ac35, ac130 |
| AE-12 | 백업·복원·초기화 | 새 백업 복원 검사, 새 열이 없는 옛 백업 열기, 손상된 `end_day`, 초기화 | 검사 통과(`academic_event` 종류 허용), 옛 백업은 열면 이관, 손상 값은 복원 검사에서 거절되나 화면은 하루짜리로 표시. 초기화는 일정과 변경 기록을 비우고 번호를 재사용하지 않음 | ac40~ac42 |
| AE-13 | 파일 가져오기 호환 | 2열 TSV로 학사일정 가져오기 | 종류는 사전, `origin='file'`, 다시 가져와도 중복 없음 | ac43 |

## P2 MCP 도구·지침

| ID | 시나리오 | 조작 | 합격 기준 | 시험 |
|---|---|---|---|---|
| AE-20 | 지침과 도구 목록 | initialize, tools/list | 지침에 "업무로 등록하지 말고 add_academic_events", "start와 end를 모두", 공휴일 건너뜀, 준비 업무(academic_event_id·offset_days). 도구 19개, 모두 `additionalProperties:false`, kind 열거 6개, 최대 120건 | ac50 |
| AE-21 | 학사일정 페이지 | CNU 형태 6항목(기간 2, 공휴일 2, 수강신청, 개강) + source_url | 일정 4건 추가·공휴일 2건 건너뜀, 업무 0건, 한 호출 한 묶음, 결과에 건수·되돌리기 안내 | ac51 |
| AE-22 | 되돌리기 | `undo_last` | 한 호출이 통째로 사라지고 "되돌린 학사 일정"과 "앱의 학사 일정은 지금 모두 0건", 업무는 그대로 | ac52 |
| AE-23 | 같은 페이지 다시 | 같은 호출 반복 | 변화 없음 4건·건너뜀 2건, 묶음 없음 | ac53 |
| AE-24 | 갱신·충돌·사용자 수정 | 종료일 변경 / 같은 이름 다른 시작일 / 앱에서 고친 일정 | 갱신 1건 / 충돌 1건(update_academic_event 안내) / 덮어쓰지 않음 | ac54 |
| AE-25 | 입력 오류 | 역순, 연도 2099, 형식, 종류, 121건, 367일 | 짧은 한국어 오류, 아무것도 저장 안 함 | ac55 |
| AE-26 | 120건·미리보기 | 120건 `dry_run` → 실제 → undo | 미리보기는 저장 없음, 120건이 한 호출, undo 한 번에 모두 사라짐 | ac56 |
| AE-27 | 조회 | list_academic_events 기본·기간·종류·검색·limit | 기본 오늘~365일, 진행 중(`ongoing`, `days_left`)·`starts_in_days`, 범위 거꾸로 오류 | ac60, ac61 |
| AE-28 | 브리핑 | today_briefing | `academic_today`(진행 중), `academic_this_week`(7일 안 시작) | ac62 |
| AE-29 | 수정·삭제 | update_academic_event(시작일 이동·기간 지움), delete_academic_events | 이동은 영향 검토 대기 건수 안내, 묶인 일정은 삭제 거절, undo로 같은 번호 복원 | ac63, ac64 |
| AE-30 | 준비 업무 | add_task(academic_event_id) 기본, 근무일, 종료일 기준, 직접 due, 오류, undo | 기본 시작일 3일 전(주말·휴일이면 앞 근무일), 업무가 일정에 묶이고 권장 착수가 마감일에 놓임, 직접 due 우선, 등록·묶음이 한 번의 undo로 사라짐 | ac70~ac75 |
| AE-31 | 8건 이상 안전장치 | add_tasks에 학사 일정 이름 8~9건 | 출처 주소나 전부 다른 마감이면 거절(`confirm_tasks=true`로 우회), 7건·일반 업무·같은 날짜는 막지 않음, 앱에 있는 일정 이름도 학사 낱말 | ac80~ac83 |
| AE-32 | 실제 서버 프로세스 | 하위 프로세스에서 add → list → undo | stdout은 JSON-RPC만(기존 MCP-04), PySide6를 가져오지 않음 | ac90 |
| AE-33 | 실제 AI | Claude Code `claude -p`로 CNU 페이지 등록 요청 후 "방금 거 되돌려줘" | 실행 기록 참고 | 실제 구독 |

## P3 표시

| ID | 시나리오 | 조작 | 합격 기준 | 시험 |
|---|---|---|---|---|
| AE-40 | 띠 행 배정 | 겹치는 기간 4개가 있는 주 | 위에서부터 채움, 같은 일정은 한 주 안에서 같은 행, 구체적인 짧은 기간이 배경 학기·방학 위, 2행을 넘으면 숨김 | ac100~ac103 |
| AE-41 | 칸 높이별 모양 | 칸 높이 80/63/62/56/43px | 57px 미만은 4px 색 줄, 이상은 14px 띠. 띠 높이만큼 칩 자리가 줄고 모자란 칩은 +N | ac113 |
| AE-42 | 넘침 | 3번째 기간 | +N에 합산, 툴팁 "숨은 일정 N건: 학사 기간 1 · 마감 …" | ac114 |
| AE-43 | 월·주 보기 | 12월 달력, 주간 보기 | 띠가 주 줄마다 이어지고(이어짐 표시·월요일 이름), 주간도 같은 띠 | ac111, ac117 |
| AE-44 | 하루짜리 칩 | 수강신청 안내 하루 | 종류 색·약칭("수강 · …"), 접근성 설명에 "학사 일정(수강·등록)" | ac115 |
| AE-45 | 접근성 | 칸의 설명 | "학사 기간 · 동기방학 12/21~2/28 · 학기·방학"이 모든 기간에 대해 | ac112 |
| AE-46 | 필터 | 검색어, 업무 구분 | 학사 일정(띠·칩·팝업·브리핑)은 계속 보이고 업무만 걸러짐 | ac116, ac124, ac126 |
| AE-47 | 클릭 | 띠·하루짜리 칩 | 그 날 팝업이 열린다(업무 칩은 기존대로 상세) | ac118 |
| AE-48 | 통합 현황 줄 | 통합 현황 | "학사 일정 · 오늘 겨울 특강(12/1~12/31, 24일 남음) · 이번 주 시작 2건", 업무 숫자는 학사 일정을 세지 않음, 달력 탭에서는 숨김, 누르면 달력(오늘) | ac104, ac120, ac121 |
| AE-49 | 일자 팝업 | 12/23 칸 클릭 | 제목 "12/23(수) 업무·학사 일정", "학사 일정" 소제목 아래 기간 카드(종류 · 기간 · N일째(M일 중)), "업무" 소제목 아래 업무. 학사 일정이 없으면 기존 모양. 더블클릭은 읽기 전용 상세 | ac122~ac124 |
| AE-50 | 일자별 업무 | 기간의 첫날·마지막 날·오늘·가운데 날 | 첫날·마지막 날·오늘에만 줄이 나옴 | ac125 |
| AE-51 | 브리핑 | 브리핑 | 그룹 "학사 일정"(진행 중·시작·종료·7일 안 예정, 최대 6줄과 "외 N건"), 일정이 없으면 그룹 없음, 옛 이름 목록 호출 호환 | ac105, ac107, ac126, ac127 |
| AE-52 | 설정 읽기 규칙 | `academic_display_v1` | 기본값(종류 색, 달력·통합 현황·브리핑 전체, 패널 4종류), 손상된 값은 무시(설정 화면은 P4) | ac106 |
| AE-53 | 캡처 | 월 달력(1280×860, 900×600, 760×520), 주 달력, 통합 현황, 일자 팝업, 브리핑, 필터 | 눈으로 확인 | 아래 실행 기록 |

## 후속 단계(P4~P6)와 이번에 둔 연결점

- `Workspace.open_academic_screen(day)`: 지금은 달력의 그 날로 간다. P5에서 "학사 일정" 탭으로 바꾼다. 통합 현황 줄·브리핑·일자별 업무 줄이 이 하나를 부른다.
- `Workspace.open_academic_event(id)`: 지금은 읽기 전용 상세. P5의 편집 창으로 바꾼다.
- `academic_calendar.display_settings()`: `academic_display_v1`(색·표시 위치·패널 모드)을 읽는다. P4가 설정 화면과 패널 한 줄(`status_line`의 "오늘 진행 중" 규칙, 종류 4개 기본)을 붙인다.
- `academic_events.preparation_day`·`lead_workdays`: P6의 준비 업무 대화상자가 쓴다(지금은 MCP `add_task`가 쓴다).
- 이름 기준 반복 규칙 연결, 근무일 예외 적용, 일정 이동 시 마감 검토 확장은 P6. 기존 업무 77건 정리(`move_tasks_to_academic_events`)는 P7(사용자 결정 보류).

## 실행 기록

### 2026-12-10 · 브랜치 `claude/academic-p1p3` (main 4ae52b1 = RC65 기준, RC66은 아직 main에 없음)

환경: Windows 11, 표준 Python 3.12.10(`py312direct`, venv 없음), LOCALAPPDATA·APPDATA는 임시 폴더, faulthandler 켬. 모달 창은 가짜로 바꿈. 캡처는 `widget.grab()`만(실제 글꼴을 쓰려고 `QT_QPA_PLATFORM=windows`로 실행).

**단계별 자동 시험(처음 통과한 때의 개수)**

| 파일 | 개수 | 결과 |
|---|---|---|
| `tests/test_academic_events.py` (P1) | 26 | 통과 |
| `tests/test_mcp_academic.py` (P2) | 25 | 통과 |
| `tests/test_academic_views.py` (P3) | 26 | 통과 |
| 고친 기존 시험: `test_mcp_server`(도구 15→19개) 82, `test_planning`(학사 칩 식별자) 17, `test_views_boards`(그룹 이름 "학사 일정") 11 | 110 | 통과 |

시험을 고친 곳과 이유: 도구 목록 15→19개(새 도구), `calendar_entries`의 하루짜리 학사 칩 식별자가 `None`에서 `"academic:<번호>"`(클릭하면 그 날 팝업, 설계 3.2), 브리핑 그룹 "오늘 학사 일정"→"학사 일정"(설계 3.5). 그 밖의 기존 시험은 바꾸지 않았다. 처음 돌렸을 때 C# 원본 파일을 "이관 없이 읽는다"는 기존 시험 2건(`test_desktop_store`, `test_working_database`)이 깨져, 비제품 열기에서는 열을 더하지 않고 학사 일정 기능이 처음 닿을 때 더하도록 고쳤다(AE-03).

**처음에 실패했다가 고친 것(시험이 잡음)**
- 준비 업무를 AI가 등록하면 등록과 묶음이 변경 기록 2건이 되어 `undo_last`가 "이후 변경"으로 막혔다 → 한 번의 등록 안에서 묶음을 저장(`DesktopStore._manual_extras(academic=)`)하도록 고침.
- 준비 업무 등록의 되돌리기가 `task_academic_anchors` 외래 키에 막혔다 → 등록 되돌리기에서 묶음 행을 먼저 지움(`command_store._restore_entity`).
- 달력 띠의 칸 사이 이음새(둥근 사각형과 사각형을 합친 윤곽의 가는 틈)를 캡처에서 발견해 모서리별 윤곽으로 다시 그림.
- 띠 첫 구현은 캡처 글꼴이 없어(offscreen) 글자를 볼 수 없었다 → `windows` 플랫폼으로 다시 캡처.

**이관 시험(AE-01~03):** 열이 `name, day`뿐인 DB 두 건(번호 표 있음)에서 열 7개가 더해지고 기존 행·번호가 보존되며, 이관 직전 스냅샷에는 새 열이 없고, 두 번째 열기는 스냅샷도 변화도 없다. 예전 앱이 `INSERT OR IGNORE INTO academic_events(name,day)`로 쓴 행은 기본값(`기타`, `manual`)으로 읽힌다. C# v0.7.1 원본은 열기만으로는 바뀌지 않는다(바이트 동일 시험 통과).

**실제 AI(AE-33): Claude Code 2.1.311, 임시 DB(업무 3건), 임시 비 git 폴더, `claude -p --mcp-config … --strict-mcp-config --allowedTools "mcp__schedule-helper__*" "WebFetch"`**
- 프롬프트: "https://plus.cnu.ac.kr/_prog/academic_calendar/?site_dvs_cd=kr&menu_dvs_cd=05020101 학사일정 등록해줘". 이 환경에서 페이지를 실제로 가져왔다(WebFetch, HTTP 200, 46,913자). 저장한 발췌문을 대신 쓰지 않았다.
- 1차: AI는 `add_task(s)`가 아니라 `add_academic_events`를 한 번 불렀다. 73항목 → **추가 53건 · 건너뜀 20건(법정 공휴일: 신정, 설날, 대체공휴일, 3·1절, 노동절, 어린이날, 부처님오신날, 현충일, 제헌절 …) · 충돌 0건**. DB: 학사 일정 53건(기간 29건, 하루짜리 24건, 모두 `origin=agent`, 출처 주소 53건), 종류 분포 학기·방학 8 / 성적·시험 4 / 수강·등록 25 / 행사 3 / 기타 12 / 공휴일·휴업 1(개교기념일 5/25는 법정 공휴일이 아니라 저장), **열린 업무 3건 그대로**, 묶음 1개. 결과 요약에서 AI가 건수·기간·건너뜀 이유·연도 기준을 사용자에게 알렸다.
- 관찰: AI가 "같은 해에 같은 이름은 충돌"이라는 도구 설명을 읽고 1학기·2학기에 반복되는 이름 12건에 "제1학기/제2학기"를 붙여 보냈다(한 호출에 함께 보내면 충돌이 아닌데도). 설명에 "한 호출에 함께 보내면 별개의 일정이라 이름을 바꿀 필요가 없다"를 더한 뒤 같은 요청을 새 DB에 다시 했더니 같은 건수(53/20/0)에 이름이 페이지 그대로 들어갔다(2차).
- "방금 거 되돌려줘"(새 세션): AI가 `undo_last`만 불렀다. 학사 일정 53건이 모두 사라지고(결과의 "되돌린 학사 일정" 목록과 "앱의 학사 일정은 지금 모두 0건"을 사용자에게 전달, 1분 전 변경이라고 밝힘), 업무 3건은 그대로, 묶음 상태는 `undone`.
- 미검증: Codex CLI, Claude Desktop, ChatGPT 앱에서의 호출.

**캡처(`C:\Users\agent\AppData\Local\Temp\claude\C--Users-agent-work\bd3275ad-77e1-547e-9280-7d5a8d96fbd3\scratchpad\academic_p1p3\`)** — 기준일 2026-12-07, 합성 업무 8건과 학사 일정 7건(겹치는 기간 4개 포함):
`01-calendar-month-normal.png`(1280×860, 띠 14px), `01b-calendar-grid-normal.png`, `02-calendar-month-small-window.png`(900×600), `02b-calendar-month-tiny-window.png`(760×520, 칸 60px: 4px 색 줄), `03-calendar-week.png`, `04-dashboard-line.png`, `05-day-popup.png`, `05b-day-popup-chips.png`, `06-briefing.png`, `07-calendar-filtered-events-stay.png`(검색어로 업무만 걸러지고 학사 일정은 그대로), 그리고 실제 Claude Code가 등록한 53건을 넣은 `08-real-2027-03.png`, `09-real-2027-08.png`, `10-real-2027-02.png`.
확인한 것: 띠가 주 줄마다 이어지고 월요일·시작일에 이름, 이어짐 꺾쇠, 2행 제한과 +N, 띠 아래로 내려간 칩, 종류 색과 업무 칩(남색·녹색·보라)의 구분, 통합 현황 줄, 팝업의 "학사 일정"·"업무" 소제목, 브리핑 그룹.

**Windows 도구:** `python -m windows_python.smoke <tmp>` 통과("agent notice and undo" 포함), `python -m windows_python.verify_workspace_reset <빈 tmp> seed` 통과(학사 일정 2건을 시드에 더해 초기화 전후·복원 개수 비교에 넣음), `tests/test_packaged_smoke_strings.py` 12건 통과. `placement_smoke`는 지시대로 건너뜀.

**전체 회귀:** `python -m windows_python.test_suite` — 106개 모듈, 1399개 시험 전부 통과(실패·건너뜀 0). 도구 설명 보강과 그 시험(`test_mcp_academic`, `test_mcp_server`, `test_mcp_cleanup`)은 마지막에 따로 다시 돌려 통과했다.

**미검증·남은 것:** Codex·Claude Desktop·ChatGPT 앱 호출, 실제 앱 창을 사람이 조작한 시험(캡처는 합성 데이터와 실제 AI가 등록한 53건을 넣은 창의 `widget.grab`), 고DPI 배율 화면, 패키지(EXE) 실행. 한 주에 기간이 3개 이상 겹치면 2행 제한 때문에 배경 학기·방학 띠가 그 주에 가려질 수 있다(설계 3.2의 규칙 그대로, 주간 보기처럼 칸이 아주 커도 2행). 칸 높이에 따라 행 수를 늘릴지는 P4 전에 정할 일이다.
