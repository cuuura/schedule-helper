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
