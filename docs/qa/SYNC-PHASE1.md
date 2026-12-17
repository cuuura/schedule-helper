# 동기화 1단계: PC 준비 (전역 ID · 변경 기록 · 서버 없이 내보내기)

설계 근거: [서버 연동·모바일 앱 확장 구상](https://claude.ai/artifact/SVMhx1xALQHNiZXjeiJ26Z) (2026-12-15 사용자 승인, 결정 D1~D5 권장안). 명세 v2.0 §1의 "서버·동기화 제외"를 바꾸는 확장이며 명세·검토서의 새 결정 번호(Q66 이후)는 2단계 착수 전에 기록한다. 이번 단계는 화면 변화가 없고 서버도 없다. 기준 커밋 main b4be882.

## 범위

1단계는 **업무 한 건**을 동기화 단위(entity `task`)로 다룬다. 업무 한 건 = `tasks` 행 + 업무별 1:1 하위 표 + 업무별 알림 설정 키. 반복·습관·학사·분류 표와 알림 예정 목록은 1단계 후반(1b)에서 같은 틀로 넓힌다.

| 포함 표 (키 열) | 비고 |
| --- | --- |
| `tasks` (id) | 업무 본체 |
| `task_board`, `task_deadlines`, `task_plan`, `task_archive`, `workspace_cancelled` (task_id) | 항상 있는 표 |
| `waiting_recheck_times`, `waiting_auto_returns`, `annual_cancellation_checks`, `task_deadline_data`, `task_importance`, `task_academic_anchors`, `task_memo`, `task_links`, `work_habit_task_defaults` (task_id) | 처음 쓸 때 생기는 표 포함. 목록은 `command_store._TASK_TABLES`와 같다 |
| 설정 표의 `notification_task:<id>` 키 | 업무별 알림 방식 |

PC에만 남는 것: AI 등록·대화·명령 기록, 원본 BLOB, `task_instances`(AI 명령의 업무 확인용, 동기화 ID로 쓰지 않음), 기기별 알림 표시 기록.

## 저장 구조 (`schedule_helper/sync_journal.py`)

- `sync_meta(key, value)`: `device_id`(이 DB를 만든 기기, 무작위 32자 hex), `generation`(DB 세대, 복원 때 새로 발급), `hlc`(마지막 논리 시각).
- `sync_ids(entity, local_key, gid)`: 로컬 정수 키 ↔ 전역 ID(UUID hex). 업무가 지워져도 행을 남겨 삭제 기록에 쓴다.
- `sync_dirty(entity, local_key)`: 트리거가 "바뀌었을 수 있음"만 표시. 대량 변경도 행 수만큼만 쌓인다.
- `sync_shadow(gid, field, value, hlc)`: 마지막으로 내보냈거나 받은 필드 값. 내보낼 때 현재 값과 비교해 **실제로 바뀐 필드만** 기록한다. `INSERT OR REPLACE`로 행 전체를 다시 써도 값이 같으면 기록 0건.
- `sync_outbox(seq, generation, gid, entity, op, fields, hlc, created_utc)`: 보낼 변경. 서버 확인 후 지운다.

필드 이름은 `표.열`(예: `task_plan.priority`). 하위 표 행의 유무는 `표.@row`(true/false)로 나타낸다. 빈 메모처럼 행을 지워 기본값을 뜻하는 표는 `@row=false`와 열 값 null로 기록되어 삭제가 아닌 값 변경이 된다. 다른 업무를 가리키는 열(`task_plan.anchor_task`)은 전역 ID로 바꿔 내보내고 받을 때 로컬 ID로 되돌린다. 업무별 알림 설정은 `settings.notification_task` 필드다.

논리 시각(HLC)은 `밀리초13자리-카운터4자리-기기ID` 문자열이라 문자열 비교가 곧 순서다.

## 공개 함수

| 함수 | 동작 |
| --- | --- |
| `install(db)` | 표·메타·트리거를 멱등으로 만든다. 새로 트리거를 단 표의 기존 행은 모두 dirty 표시(처음 설치하면 모든 업무가 한 번 내보내진다) |
| `flush(db) -> int` | dirty 업무를 현재 값과 shadow로 비교해 outbox에 넣고 만든 건수를 돌려준다 |
| `export_bundle(db, after_seq=0) -> dict` | flush 후 `{"format":1,"device","generation","changes":[{"seq","gid","entity","op","fields","hlc"}]}` |
| `acknowledge(db, through_seq)` | 그 번호까지 outbox에서 지운다 |
| `apply_bundle(db, bundle) -> dict` | 다른 기기의 묶음을 한 트랜잭션으로 적용. 필드마다 shadow의 hlc보다 새것만 반영(LWW). 자기 기기 묶음은 무시. `{"applied","skipped","conflicts"}` |
| `mark_replaced(db, reason) -> str` | 새 generation 발급(복원 등 파일 교체 후) |
| CLI | `python -m schedule_helper.sync_journal export DB OUT [--after N]`, `apply DB IN` |

받은 변경을 적용하면 트리거가 dirty를 표시하지만 shadow가 같은 값으로 갱신되어 있어 다음 flush에서 되돌려 보내는 기록(메아리)은 0건이다.

## 기존 코드 연결

- `DesktopStore` 열기(쓰기, product_profile) → `install`.
- `workspace_reset`의 표 목록 `_KEEP`에 sync 표 등록(없으면 초기화가 "범위를 확인할 수 없음"으로 막힘). 초기화로 지워진 업무는 삭제 기록으로 나간다(구상 문서의 권장: 전파).
- `working_database._apply_pending_restore`가 복원 파일로 교체한 뒤 `mark_replaced(db, "restore")`.
- 스키마 검증(`validate_workspace_snapshot`, `workspace_schema_plan`)이 새 표 때문에 실패하지 않아야 한다.

## 시나리오 (자동 시험 `tests/test_sync_journal.py`, Linux·Windows 공통, 실제 계정 불필요)

각 시나리오는 임시 폴더의 새 DB를 `DesktopStore(path, product_profile=True)`로 열고 앱 API(`add_task` 등)나 SQL로 조작한다.

| ID | 시작 상태와 조작 | 합격 기준 |
| --- | --- | --- |
| S1 | 업무 1건 추가 → `flush` → 다시 `flush` | 첫 flush 1건(`op=upsert`, `tasks.title` 포함), 두 번째 0건 |
| S2 | 상세 저장처럼 `task_plan`을 같은 값으로 `INSERT OR REPLACE` → flush. 이어서 priority만 바꿈 → flush | 첫 번째 0건. 두 번째 1건, fields는 `task_plan.priority` 하나 |
| S3 | 메모 저장 후 flush, 메모를 비워 `task_memo` 행 삭제 → flush | 마지막 기록이 `task_memo.@row=false`, `task_memo.memo=null`, op는 upsert |
| S4 | 처음 쓰는 표: `task_links`가 없는 DB에서 업무 추가·flush 후 링크 저장(표가 이때 생성) → flush | 링크 변경이 기록됨 |
| S5 | 업무 삭제 → flush | `op=delete` 1건, 같은 gid. `sync_ids` 행 유지 |
| S6 | A DB에 업무 3건(마감·계획·보관·대기 재확인 각 1건 이상, `anchor_task` 연결 1건) → `export_bundle` → 빈 B DB에 `apply_bundle` | B의 업무 상태가 A와 같다(로컬 ID 제외, anchor는 B의 ID로 연결). B에서 `validate_workspace_snapshot` 통과. B를 flush하면 0건(메아리 없음) |
| S7 | S6 뒤 A에서 제목, B에서 메모를 고침 → 서로 묶음 교환 | 두 DB 모두 새 제목 + 새 메모 |
| S8 | 같은 필드를 A, B에서 고침(B가 나중 hlc) → 교환 | 두 DB 모두 B 값. A에 먼저 B 묶음, 다음에 오래된 A 기록을 다시 적용해도 B 값 유지 |
| S9 | A에서 삭제, B에서 같은 업무 수정 → 교환 | 두 DB 모두 삭제. 삭제 이후 들어온 수정은 `conflicts`에 집계 |
| S10 | 자기 묶음을 자기 DB에 적용 | applied 0, 상태 변화 없음 |
| S11 | 업무 몇 건 → 업무 데이터 초기화(`workspace_reset` 경로) | 초기화가 막히지 않음. 다음 flush에 모든 업무의 delete |
| S12 | 복원 예약 후 `_apply_pending_restore` | 복원된 DB의 generation이 바뀌고 이전 값과 다름 |
| S13 | 0.8.x 형식 DB(기존 `legacy_ai_fixtures`/샘플 경로)와 RC88 형식 DB를 열기 | 이관 성공, 기존 업무 전부가 첫 flush에 upsert |
| S14 | 업무 200건의 `reminder_at`를 한 문장으로 바꿈 | dirty 200행, flush 200건, 1초 이내(Linux 기준 참고값) |

## 완료 판정

- `tests/test_sync_journal.py` 전부 통과.
- 기존 시험: 이번 변경 전 Linux 기준 실패 135건(Windows 전용 시험)과 비교해 **새 실패 0건**. Windows 회귀는 CI(`windows_python.test_suite`)에서 확인.
- 화면 변화가 없으므로 실기 확인은 이관 시나리오(S13)를 tpl-win11 설치판에서 열어 보는 것만 2단계 착수 전에 묶어서 한다. 1단계 완료 시점에는 미검증으로 기록한다.

## 결과 (2026-12-15, 기준 main b4be882)

| 항목 | 결과 |
| --- | --- |
| `tests/test_sync_journal.py` | 19건 전부 통과 (Linux Python 3.13, `PYTHONPATH=..`, `QT_QPA_PLATFORM=offscreen`). 시험은 구현을 보지 않은 별도 에이전트가 이 문서만으로 작성 |
| 전체 시험 | 변경 전 904건 / 후 923건. 실패·오류 목록은 변경 전과 같음(Windows 전용 시험 125건), 새 실패 0건 |
| S14 성능 | 업무 200건 `reminder_at` 일괄 변경의 flush 약 0.03초 |
| Windows 회귀·실기 | 미실행. CI와 tpl-win11에서 2단계 착수 전에 확인 |

구현 중 정한 점:

- 트리거는 `INSERT ... ON CONFLICT DO NOTHING`. 바깥 문장이 `ON CONFLICT DO UPDATE`(예: `save_links`)이면 트리거 안의 `OR IGNORE`가 무시되어 UNIQUE 오류가 났다.
- 기본값만 담은 `task_board` 행('할 일', 분류 없음)은 행이 없는 것과 같게 본다. 상세 저장이 기본 행을 만들어도 변경으로 기록하지 않는다.
- PC 전용 표를 가리키는 열(`ai_registration_requests`, `academic_event_ids` 참조)은 동기화하지 않는다. 그 열이 NOT NULL인 `task_academic_anchors` 새 행은 받는 쪽에서 만들 수 없어 skipped로 센다(1b에서 학사 표와 함께 해결).
- `validate_workspace_snapshot`이 `sqlite3.Row` 연결에서 `quick_check` 결과를 항상 실패로 보던 비교를 고쳤다(`tuple(row)`).

2단계 전에 정할 것:

- 다른 PC에서 만든 백업을 복원하면 그 파일의 `device_id`를 그대로 쓴다. 복원 시 기기 ID를 새로 발급할지 정한다.
- 논리 시각은 flush(내보내기) 시점에 찍힌다. 오프라인으로 오래 있던 기기의 먼저 한 편집이 나중 편집을 이길 수 있으므로, 트리거가 변경 시각을 함께 남기도록 바꿀지 정한다.
- `tasks.scheduled_utc`가 기기별 알림 예약 표식이면 동기화에서 뺀다.
- 삭제를 받을 때 그 업무를 가리키는 PC 전용 행(이력 등)을 풀거나 지운다. 예상 밖 외래 키 표가 생기면 함께 지워질 수 있다.

## 1b: 반복·습관·학사·분류·알림함·설정·알림 예정 목록 (2026-12-16 착수)

1단계 후반. 휴대폰에 '같은 정보'를 띄우는 데 필요한 나머지를 같은 저장 구조(`sync_ids`, `sync_dirty`, `sync_shadow`, `sync_outbox`)에 entity를 늘려 담는다. 구상 문서 D5에 따라 이 entity들은 휴대폰에서 고치지 않는다(PC → 다른 기기 한 방향). 그래도 `apply_bundle`은 PC DB에도 적용할 수 있어야 한다(왕복 시험과 PC 두 대).

### entity와 필드

| entity | 로컬 키 | 필드 | 참조(전역 ID로 변환) |
| --- | --- | --- | --- |
| `task`(확장) | tasks.id | 1단계 필드 + `work_category_tasks.*`, `task_work_groups.*`, `annual_preparations.*`, `task_recommendations.*`(source_id 제외), `notification_snoozes.*`, `task_academic_anchors.*` | category_id→category, group_id→group, event_id→academic |
| `category` | work_categories.id | name, color, sort_order, show_calendar, show_board, archived | |
| `group` | work_groups.id | title | |
| `academic` | academic_event_ids.id (이름·날짜가 바뀌어도 유지) | academic_events의 열 전부(name, day 포함) | |
| `repeat` | recurrence_rules.id | 규칙 열 + `recurrence_schedules.*` + 묶음 필드 `slots`, `overrides`, `occurrences`(행 목록 JSON, 키 순 정렬) | 묶음 안의 task_id→task |
| `habit` | habit_proposals.id | 제안 열 + 묶음 필드 `reminder_occurrences`, `evidence` | 묶음 안의 task_id→task |
| `alert` | alert_inbox.id | 알림함 행 전부 | task_id→task |
| `setting` | 설정 키 | `value` | |
| `alert_plan` | 기기당 1개(`device_id`) | `items`: PC가 계산한 앞으로 14일 알림 목록 | 각 항목 task_id→task |

- 묶음 필드는 행 단위가 아니라 목록 전체를 한 값으로 비교·LWW 한다(이 entity들은 PC만 고치므로 충분).
- `setting` 허용 목록: `work_end`, `workday_override:*`, `notification_mode`, `notification_quiet_hours`, `notification_grouping`, `notification_group_minutes`, `notification_date_only_time`, `notification_aggressive_minutes`, `reminder_channel`, `annual_preparation_snooze:*`, `academic_edge:*`. 업무별 `notification_task:*`는 계속 task 필드. 그 밖의 키(대화 세션·큐·창 위치 등)는 PC에만.
- PC에만: `recurrence_schedule_history`, `academic_impact_reviews`, `annual_decisions`, `annual_observations`, `ai_registration_schedules`, `reference_reminders`, `work_group_sources`, 기기별 알림 표시 기록.
- 받는 쪽 적용 순서: category·group·academic → repeat·habit → task → alert·alert_plan. 같은 묶음 안에서 아직 모르는 전역 ID를 가리키면 끝에서 다시 풀고, 그래도 없으면 skipped.
- 삭제: category·group·academic·repeat·habit·alert도 로컬 행이 없어지면 delete. 받는 쪽에서 다른 행이 아직 가리키면(FK) conflicts로 남기고 건너뛴다.

### 알림 예정 목록 (`schedule_helper/sync_alert_plan.py`)

`compute_alert_plan(db, now_utc, days=14) -> list[dict]` 각 항목 `{"task_id": 로컬 id, "at_utc": ISO(Z), "kind", "title", "detail", "urgent": bool}`을 at_utc 순으로 돌려준다. `desktop_timing`의 `_signals`, `NotificationPreferences`(조용한 시간·모드), `WorkdayCalendar`(공휴일·근무일), 스누즈를 그대로 써서 PC가 실제로 울릴 시각과 같게 만든다. 묶음 알림(grouping)은 휴대폰이 각각 보여 주므로 풀어서 낸다. 완료·보관·알림 꺼짐 업무는 빼고, now 이전은 빼고, 업무당 최대 20건. `flush`가 이 목록을 계산해 바뀌었을 때만 `alert_plan` 기록을 만든다. 시각을 바꿔 다시 계산할 때 지난 항목만 빠지는 변화는 기록하지 않는다(휴대폰이 지난 항목을 스스로 버림). 

### 1b 시나리오

| ID | 조작 | 합격 기준 |
| --- | --- | --- |
| B1 | 분류 2개 만들고 업무 하나를 분류에 넣음 → A export → 빈 B apply | B에 분류 2개(이름·색·순서 같음), 업무의 분류가 B의 해당 분류 id. B flush 0건 |
| B2 | 학사 일정 추가, 업무를 그 일정에 연결(task_academic_anchors) → A→B | B에 일정과 연결 존재. A에서 일정 이름을 바꿔도 같은 gid로 update 1건, B에서 이름만 바뀜 |
| B3 | 반복 규칙 생성 → 회차 업무 생성(앱 경로) → A→B | B에 규칙·일정·회차, 회차 업무가 B 업무와 연결 |
| B4 | 습관 제안 활성화, 습관 알림 회차 업무 → A→B | B에 습관과 회차 연결 |
| B5 | 허용 목록 설정(work_end, notification_quiet_hours)과 허용 밖 키(예: chat_session) 변경 → flush | 허용 키만 `setting` 기록 |
| B6 | 알림함 행 생성 → flush → A→B | B에 알림함 행, task 연결 |
| B7 | 마감 내일 17:00 업무, 조용한 시간 설정 → `compute_alert_plan` | PC의 `next_signal`과 첫 항목 시각이 같다. 조용한 시간 안 항목은 끝난 뒤로 밀림 |
| B8 | 완료한 업무, 알림 꺼진 업무 | 목록에 없음 |
| B9 | flush 두 번(사이에 변화 없음) / 마감 변경 후 flush | 첫 번째 뒤 0건, 마감 변경 뒤 `alert_plan` 1건 |
| B10 | 분류 삭제(업무 연결 없는 것) → A→B | B에서도 삭제 |
| B11 | B1~B6 상태에서 업무 데이터 초기화 | 초기화 막히지 않음, 초기화가 지운 entity는 delete로 나감 |
| B12 | 1단계 시험 19건 | 그대로 통과 |

### 1b 결과 (2026-12-16)

| 항목 | 결과 |
| --- | --- |
| `tests/test_sync_journal_1b.py` (명세만 보고 별도 에이전트 작성) | 19건 통과 |
| `tests/test_sync_alert_plan.py` (B7·B8 등) | 8건 통과. 첫 항목 시각과 종류가 PC `next_signal`과 일치, 조용한 시간 밀림 일치 |
| `tests/test_sync_journal.py` | 19건 통과 |
| 전체 시험 | 950건, 실패·오류 목록은 1단계 전과 같음(Windows 전용 125건), 새 실패 0건 |
| Windows 회귀·실기 | 미실행. 다음 RC 태그의 CI와 tpl-win11에서 확인 |

검증 중 고친 시험 두 건: S13은 1b부터 이관된 파일의 분류·묶음도 함께 나가므로 업무 기록만 세도록 좁혔다. B6은 업무 기록을 확인 처리(acknowledge)한 뒤 묶음을 보내 받는 쪽에 업무가 없던 시험 쪽 실수를 고쳤다.

구현에서 명세와 다르게 정한 점:

- 단일 표 entity의 필드는 `열` 이름만 쓴다(`name`, `title`). repeat은 규칙 열 + `recurrence_schedules.*` + 묶음 필드, habit은 제안 열 + 묶음 필드.
- `setting`의 전역 ID는 키에서 정해지는 uuid5이고 필드 이름은 `<키>.value`다. 받는 쪽이 전역 ID만으로 키를 알 수 없기 때문이다.
- 설치 때 만들어지는 기본 분류 3개만 있는 동안에는 분류를 내보내지 않는다(업무가 가리키면 그 분류는 나간다). 분류를 하나라도 바꾸면 목록 전체가 나가고, 받는 쪽은 이름으로 같은 분류를 찾아 전역 ID를 맞춘다. 학사 일정(이름+날짜), 습관(제목+분류+간격), 알림함(업무+시각+종류)도 같은 방식으로 자연 키로 맞춘다.
- 다른 기기에서 받은 알림 예정 목록과 자기 목록이 같으면 내보내지 않는다(받은 직후 메아리 0건).
- `annual_preparation.ensure_annual_preparations`, `task_recommendations.ensure_task_recommendations`를 표 생성 부분만 떼어 낸 함수로 추가(동작 동일).

알림 예정 목록이 PC 실제 알림과 다를 수 있는 점: 묶음 알림을 풀어 각 신호 시각으로 내므로 묶음 창만큼(기본 몇 분) 이를 수 있다. 이미 띄운 알림 기록(`notification_dispatch`)은 보지 않는다. 시각은 초 단위.

남은 위험: 두 기기가 이미 서로 다른 전역 ID로 같은 기본 분류를 서버에 보낸 뒤라면 이름 맞추기로도 고칠 수 없다(2단계 서버에서 첫 연결 때 한 기기를 기준으로 맞추는 절차 필요). flush마다 알림 목록을 계산하므로 비용은 2단계에서 측정한다.

### Windows 확인 (2026-12-16, tpl-win11, main ff7bae8, Python 3.12 직접 설치본)

- `test_sync_*` 46건 통과.
- 전체 Windows 회귀 144개 모듈 중 142개 통과. 실패 2개(`test_theme`의 `qt_key_hints.py` 직접 색 1건, `test_views_calendar`의 단축키 도움말 시험 시간 초과)는 동기화 전 커밋 5eea6cc에서도 같게 실패하는 단축키 표시 작업의 문제로, 동기화와 무관.
- S13 실기: 실제 업무 DB를 복사한 사본(업무 2건)을 열어 첫 flush 2건(task), 다시 flush 0건. 같은 사본으로 소스 앱(`schedule_helper_app.py --db`)을 띄워 달력과 진행판에 업무 2건이 정상 표시됨. 원본 DB는 수정 시각 그대로.

## 2단계 전 결정 반영 (2026-12-17)

위 "2단계 전에 정할 것" 4건을 사용자가 권장안으로 확정했고 `schedule_helper/sync_journal.py`에 반영했다. 시험은 먼저 `tests/test_sync_decisions.py`(11건)로 추가했다.

| 결정 | 반영 |
| --- | --- |
| 1. 복원 시 기기 ID 재발급 | `mark_replaced`가 새 `generation`과 함께 새 `device_id`도 발급하고 hlc의 기기 부분을 바꾼다. 미전송 outbox는 그대로 두어 새 기기 ID의 묶음으로 나가며, shadow 비교로 차이만 나간다. 옛 ID로 보낸 자기 묶음은 '다른 기기' 묶음으로 LWW 처리된다 |
| 2. 논리 시각은 실제 수정 시각 | `sync_dirty.changed_ms`(트리거가 `julianday('now')`에서 구한 ms, 다시 바뀌면 최신 시각으로 갱신). flush의 hlc는 `max(changed_ms, 마지막 hlc+1)`이고 수정 시각 순으로 처리한다. 열이 없는 옛 DB는 `install`이 `ALTER`로 열을 더하고 트리거를 다시 단다(그때는 전체 dirty 재표시 없음) |
| 3. `tasks.scheduled_utc` 제외 | `_LOCAL_COLUMNS`로 내보내기·적용 양쪽에서 뺀다. 그 열만 바뀌면 flush 0건 |
| 4. 삭제 받을 때 PC 전용 기록 보존 | 행을 지우지 않는다. NULL 가능한 외래 키 열은 NULL로 풀고, NOT NULL이라 풀 수 없는 표(예: `ai_task_sources`, `work_habit_edits`)에 행이 있으면 그 업무 삭제를 `conflicts`로 두고 건너뛴다. 외래 키가 없는 `task_history`·`task_change_versions`는 지우지 않는다(업무 번호는 재사용되지 않음). `task_instances`는 앱 자체 트리거(`chat_task_delete`)가 지우므로 이번에 바꾸지 않았다 |

결과(Linux, Python 3.13): `test_sync_decisions` 11건, 기존 `test_sync_journal` 19건·`test_sync_journal_1b` 19건·`test_sync_alert_plan` 8건 모두 통과(기존 시험 수정 0건). 전체 회귀는 변경 전 목록과 비교해 이번 변경에 의한 새 실패 0건(pull로 들어온 `qt_key_hints` import 시험 1건은 변경 없이도 실패하는 기존 문제). Windows 회귀는 미실행.
