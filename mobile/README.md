# ScheduleHelper 휴대폰 앱 (Android)

PC 업무 비서의 데이터를 **보는** 앱입니다. Expo SDK 58 · React Native · TypeScript · expo-router. 서버(`server/`)를 거쳐 PC와 동기화합니다(PC 직접 연결 없음). 푸시 알림은 쓰지 않습니다.

## 제품 규칙(사용자 결정)

- 휴대폰은 PC 데이터의 **뷰어**다. 쓰는 것은 두 가지뿐이다.
  1. **업무 완료**: 기존 업무의 `tasks.completed_at`(그리고 기다리는 중이던 업무의 `task_board` 되돌림, 아래 참고)
  2. **알림 상태**: 기존 알림함 행(`alert`)의 `state`, `snooze_until_utc`
- 새 전역 ID를 만들지 않고 삭제하지 않는다. 서버(`server/policy.py`)도 그 밖의 변경은 `rejected`로 버린다.
- 두 판: **Standard**(`업무 비서`, `com.cuuura.schedulehelper`)와 **Chorong**(`업무 비서 초롱`, `com.cuuura.schedulehelper.chorong`). 빌드할 때 `EDITION=standard|chorong`(기본 standard). minSdk 29(Android 10+).

```
cd mobile && npm install
EDITION=chorong npx expo start      # 또는 npx expo run:android
npx tsc --noEmit && npx jest        # 시험
```

시험은 PC와 공유하는 자료 `../tests/fixtures/sync/*.json`을 읽는다. 서버 형식을 바꾸면(`REGENERATE=1`) 이 시험이 먼저 깨진다.

## PC에서 '완료'는 어떻게 표현되나

- 완료 업무 = `tasks.completed_at`이 null이 아닌 업무. `task_board.state`는 `할 일` / `하는 중` / `기다리는 중`만 가지며 `완료` 값은 없다(desktop_store.set_status의 `끝남`은 입력일 뿐 저장값이 아니다).
- 휴대폰의 `completeTask`는 `tasks.completed_at`(PC `_utc_now()`와 같은 `YYYY-MM-DDTHH:MM:SS.ffffff+00:00`)만 쓴다. 업무가 `기다리는 중`이면 PC의 `close_waiting`처럼 `task_board.state`를 `waiting_prior_state`(없으면 `할 일`)로 되돌리고 `recheck_date`·`waiting_prior_state`·`waiting_revision`을 null로 쓴다(서버 허용 필드). 자동 복귀·재확인 시각 표(`waiting_auto_returns`, `waiting_recheck_times`)는 허용 필드가 아니라 PC가 같은 업무를 다음에 정리한다.
- 알림은 PC `alert_inbox`와 같다: `state ∈ new | seen | snoozed | done`, `snooze_until_utc`는 `…:00.0000000Z`(소수 7자리 + Z).

## 폴더 구조

```
mobile/
  app.config.ts          판별 이름·패키지·minSdk 29 (EDITION)
  app/                   expo-router 화면 (오늘·달력·알림함·설정·업무 상세·처음 연결, pair=딥링크 진입)
    _layout.tsx          루트(스택) + useAutoSync
    (tabs)/              index=오늘, calendar=달력, alerts=알림함, settings=설정
    task/[gid].tsx       업무 상세
    connect.tsx          서버 연결(모달)
  src/
    theme.ts             색 토큰 + useTheme() (설정의 밝기 반영)
    settings.ts          화면 설정(밝기·완료한 업무 보이기). expo-sqlite/kv-store에 저장, data 계층 meta와 별개
    notifications/       알림 모듈(다른 담당; 지금은 STUB)
    ui/ format.ts        공통 부품(아이콘·카드·단추·미루기 시트)과 한국어 날짜 글자
    edition.ts           현재 판
    data/                데이터 계층(아래)
  __tests__/             jest(jest-expo). helpers.ts에 FakeServer
```

## 화면 담당이 쓰는 API — `import { … } from '@/data'`

모든 훅은 데이터가 바뀌면 다시 그려진다. Core가 열리기 전(앱 시작 직후 한두 프레임)에는 빈 값이다(`useReady()`).

| 훅 | 돌려주는 것 |
| --- | --- |
| `useTodayView()` | `{date, overdue, today, upcoming:[{date,tasks}], undated}` — `TaskItem[]`. 지연=마감이 지난 미완료(날짜만 있으면 어제까지, 시각이 있으면 그 시각 이후), 다가오는 7일=내일부터 7일 |
| `useMonthView(year, month)` | `{year, month(1~12), firstWeekday(0=일), days:[{date,tasks,open,done}]}` (완료 포함) |
| `useTaskDetail(gid)` | `TaskDetail`(`TaskItem` + memo, importance, links, completionCheck, condition, leadDays, createdAt, alertGids, fields) 또는 null |
| `useAlertsInbox()` | `{received, snoozed, done, unread}` — `AlertLine[]`(같은 업무의 행을 접음, `gids`·`count`·`state`·`at`·`snoozeUntil`) |
| `useAlertPlan({after?, skipClosedTasks?})` | `PlanItem[]` — PC들의 `alert_plan`을 합치고 `taskGid+atUtc+kind` 중복 제거, 시각순. 완료·보관·삭제 업무는 기본 제외 |
| `useSyncStatus()` | `{connection:'unpaired'|'connected'|'disconnected', serverUrl, syncing, lastSyncUtc, error, pendingChanges, rejected[]}` |
| `usePcLastSeen()` | PC 마지막 접속 `Date | null`(undefined=아직 모름) |
| `useActions()` | `completeTask(gid)`, `snoozeAlert(gid, minutes)`, `confirmAlert(gid)`, `markAlertSeen(gid)`, `syncNow()`, `pair({server,code}, name?)`, `disconnect()`, `pcLastSeen()` (Core 열리기 전 null) |
| `useCore()` / `useAutoSync()` | Core 인스턴스 / 시작·앞으로 올 때 동기화(루트 레이아웃에서 이미 부름) |

`TaskItem`: `gid, title, dueDate('YYYY-MM-DD'), dueTime('HH:MM'), completedAt, completed, status('할 일'|'하는 중'|'기다리는 중'|'완료'), priority(0~2), categoryGid, categoryName, categoryColor, archived, recheckDate`. 분류는 `work_category_tasks.category_id`(분류 gid) → `category` 기록의 `name`·`color`, 없으면 `task_board.category` 글자.

행동 함수(모두 낙관적으로 로컬에 먼저 반영 → outbox → 연결돼 있으면 자동 동기화):

- `completeTask(gid): Promise<boolean>` — 이미 완료면 false.
- `snoozeAlert(gid, minutes): Promise<number>` — 알림 행 gid. **같은 업무의 열린(new·seen·snoozed) 행 전부**가 `snoozed`가 된다(PC가 한 줄로 접기 때문). 바뀐 행 수.
- `confirmAlert(gid): Promise<number>` — 같은 업무의 열린 행을 `done`으로(알림함 '지난 알림'으로 이동).
- `markAlertSeen(gid)` — `new` → `seen`만(알림함에는 남음).
- 알 수 없는 gid·연결 전에는 예외. 서버에 닿지 못해도 예외를 던지지 않고 `useSyncStatus().error`에 남는다.

### 알림 담당(비푸시 알림)이 쓰는 것

- `core.alertPlan({after: new Date()})` — 앞으로 울릴 항목(PC가 계산한 14일치). 휴대폰이 방금 완료한 업무는 자동 제외.
- `core.pcLastSeen()` — 서버 `GET /v1/devices`에서 `kind==='pc'`인 기기의 최근 `last_seen_utc`(Date). PC가 꺼져 있을 때만 알릴 때 쓴다(서버에 닿지 못하면 null).
- 같은 일을 훅 없이 하려면 `await getCore()`로 Core를 얻는다(백그라운드 작업용). 알림 확인 후 `core.confirmAlert(gid)`.

## 데이터 계층 모듈 (`src/data/`)

| 파일 | 역할 | 순수? |
| --- | --- | --- |
| `types.ts` | `DataRecord{gid,entity,fields,clocks,deleted}`, `Change`, `Bundle`, `OutboxEntry`, 서버 응답 형식 | ✓ |
| `hlc.ts` | `formatHlc/parseHlc/tickHlc/observeHlc`. PC와 같은 `%013d-%04d-<기기ID>`, 문자열 비교=순서, 항상 증가 | ✓ |
| `merge.ts` | `mergeChange(record, change)`, `applyBundle(records, bundle, ownDevice)`. 필드별 LWW(HLC 문자열 비교), 삭제는 항상 이김(지워진 기록에 오는 수정은 conflicts), 자기 기기 묶음 무시, 입력 불변 | ✓ |
| `qr.ts` | `parsePairingUri('schedulehelper://pair?server=..&code=..')`, `pairingFromInput`, `normalizeServerUrl` | ✓ |
| `outbox.ts` | `buildBundle(device, generation, entries)`(= `phone_write_bundle.json` 모양), `acknowledgedThrough`, `appendRejected` | ✓ |
| `models/dates.ts`·`tasks.ts`·`alerts.ts` | 읽기 모델 `todayView/monthView/taskDetail/alertsInbox/alertPlan`(기록 맵을 받는 순수 함수) | ✓ |
| `client.ts` | `ServerClient`(fetch): `claim`(정적)·`snapshot`·`changes`·`push`·`devices`. 오류: `AuthError`(401)·`NetworkError`·`HttpError`. 15초 시간 제한 | fetch 주입 |
| `storage.ts` | `Storage` 인터페이스(`commit`은 기록·meta·outbox를 원자적으로), `META` 키, `MemoryStorage`(시험) | |
| `sqliteStorage.ts` | expo-sqlite 구현: `records(gid,entity,fields,clocks,deleted)`, `meta(key,value)`, `outbox(seq AUTOINCREMENT,gid,entity,fields,hlc)` | |
| `tokens.ts` | `TokenStore`; `createSecureTokenStore()`는 expo-secure-store. **토큰은 sqlite에 넣지 않는다** | |
| `core.ts` | `Core`: 저장소 + 동기화 + 행동. 읽기 모델 바인딩, `subscribe/getVersion`(useSyncExternalStore) | 저장소·토큰·fetch·시계 주입 |
| `runtime.ts` | 앱에서 하나뿐인 Core(`getCore()`) | |
| `hooks.ts` | React 훅(위 표) | |
| `index.ts` | 공개 API 재노출 | |

### 동기화 순서(`Core.syncNow()`)

1. 연결(`pair`): `POST /v1/pairings/claim {code, name, kind:'phone'}` → 토큰은 secure-store, `device_id`·`account_id`·서버 주소는 meta. 이전 자료는 비운다.
2. 처음이면 `GET /v1/snapshot`을 적용하고 그 `server_seq`부터, 아니면 저장된 `last_server_seq`부터 `GET /v1/changes?after=`를 `more`가 false일 때까지 반복. 받은 묶음은 `applyBundle`로 병합한 뒤 기록과 `last_server_seq`를 한 트랜잭션에 저장한다. 받은 HLC로 로컬 HLC를 끌어올린다.
3. outbox가 있으면 `POST /v1/changes`(묶음: `format 1`, 기기 `device_id`, 설치 때 정한 `generation`, 변경 `seq`는 outbox 번호, `op:'upsert'`). 응답의 `accepted_through`까지 outbox에서 지우고, `rejected.items`는 설정에서 볼 수 있게 최근 30건만 `rejected` 기록(meta)에 남긴다. 버린 변경은 다시 보내지 않는다(서버가 허용하지 않는 것이므로).
4. 401이면 토큰을 지우고 `connection:'disconnected'`(자료는 남음, 다시 연결하면 비우고 새로 받음). 서버가 꺼져 있는 등 다른 오류는 `error`에 적고 outbox를 유지한다. `syncNow()`는 예외를 던지지 않고 `{ok, pulled, pushed, error?}`를 돌려준다. 겹쳐 부르면 한 번에 하나만 돌고 끝난 뒤 한 번 더 돈다.

자동 동기화 시점: 앱 시작, 앱이 앞으로 올 때, 행동 직후, 그리고 백그라운드 작업(알림 모듈, 약 15분 이상 간격).

## 한계·알려 둘 점

- 서버가 `rejected`로 버린 변경은 휴대폰 화면에 남은 낙관적 값을 되돌리지 않는다(PC가 다른 값을 보내면 HLC로 덮어쓴다). 정상 사용에서는 허용 필드만 쓰므로 생기지 않는다.
- 휴대폰에는 완료를 취소하는 행동이 없다. PC에서 완료를 취소하면 필드별 LWW로 더 늦은 값이 이긴다.
- 날짜는 휴대폰의 현지 시간대로 계산한다(PC와 같은 한국 시간대를 가정).

## 알림 (`src/notifications/`, 푸시 아님)

PC가 계산한 `alertPlan()`(앞으로 14일)을 휴대폰이 **로컬 예약 알림**으로 등록한다. 화면은 `@/notifications`만 쓴다: `useNotifyMode()`(`'all'|'pc_off'|'off'`, 저장됨·기본 all), `requestNotificationPermission()`, 루트 레이아웃의 `useNotificationsSetup()`.

- **재예약**: 동기화·행동으로 데이터가 바뀔 때(1.5초 묶음), 앱이 앞으로 올 때, 모드가 바뀔 때, 백그라운드 작업(≥15분). 예약 id = `sh1-` + (업무 gid, `at_utc`, 종류)의 해시라 같은 항목은 항상 같은 id. 계산은 순수 함수(`plan.ts` `computeSchedule`): 지난 시각·14일 밖 제외, 가까운 것부터 60건까지(Android 알람 한도 ≈50~), 사라진 것 취소, 새것·내용이 바뀐 것만 예약. 완료·보관 업무는 `alertPlan`이 뺀다. 알림함에서 이미 확인(done)한 시각의 항목, 미룸 끝 전의 항목도 뺀다. 미룬 알림은 미룸 끝 시각에 한 번 더 울린다(`미룬 알림`).
- **채널**: `deadline`('마감 알림', 높음; PC `urgent`) / `general`('일반 알림').
- **버튼**(앱을 열지 않음): 확인(`confirmAlert`) · 1시간 미루기(`snoozeAlert(…, 60)`) · 완료(`completeTask`). 업무의 열린 알림 행 gid를 찾아 쓰고, 행이 없으면 완료만 업무 gid로 처리한다. 본문을 누르면 `task/[gid]`.
- **권한**: Android 13+ `POST_NOTIFICATIONS`(런타임 요청). 정확한 알람은 Android 12에서 `SCHEDULE_EXACT_ALARM`(기본 허용), 13+는 `USE_EXACT_ALARM`(선언으로 자동 허용), 10~11은 불필요. 정확한 알람이 없으면 OS가 몇 분 안에서 늦춰 울린다(알림은 동작).
- **pc_off**: 예약된 알림은 앱 코드 없이 울리므로 '발생 시 억제'가 불가능하다. 대신 백그라운드 작업(≥15분)과 앱 실행 때 PC 마지막 접속이 30분 안이면 **앞으로 30분 안에 울릴 알림을 취소**하고, PC가 꺼져 있으면 다시 예약한다. 앱이 앞에 있을 때 도착한 알림은 마지막으로 확인한 PC 접속으로 숨긴다.

### 알림의 한계

- Android는 백그라운드 작업 간격을 보장하지 않는다(절전·제조사 배터리 제한으로 15분보다 훨씬 늦거나 건너뛸 수 있다). pc_off는 그만큼 부정확하다: PC가 방금 켜졌는데 작업이 아직 안 돌았으면 알림이 울리고, 꺼진 직후라면 최대 한 주기 동안 취소된 채로 있을 수 있다. 서버에 닿지 못하면 '꺼짐'으로 보고 알린다.
- 알림 버튼을 앱이 완전히 종료된 상태에서 누르면, expo-notifications는 JS가 살아 있을 때만 응답을 전달한다. 종료 상태의 응답은 마지막 응답으로 저장되었다가 **다음에 앱을 열 때**(cold start) 처리된다(저장되는 것은 마지막 하나).
- 기기 재부팅 뒤 예약 알림은 expo-notifications가 복원한다. 강제 종료·배터리 최적화에 따라 예약이 지워지는 기기가 있어 앱을 열 때 다시 맞춘다.
- Expo Go에서는 알림 예약·백그라운드 작업이 제한된다. 개발 빌드(`expo run:android`)에서 확인한다.
