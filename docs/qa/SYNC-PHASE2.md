# 동기화 2단계: 본인 서버의 중계·MCP와 PC 연결

근거: [서버 연동·모바일 앱 확장 구상](https://claude.ai/artifact/SVMhx1xALQHNiZXjeiJ26Z), 1단계 [SYNC-PHASE1.md](SYNC-PHASE1.md). 사용자 결정(2026-12-17): 서버는 사용자 본인의 Linux + Docker에서 운영, **서버 MCP가 업무 내용을 읽는다**(D1 종단간 암호화 대신 HTTPS와 서버 디스크 보호). 따라서 서버는 "기기 하나"처럼 업무 DB 사본을 갖는다.

## 구조

- 새 최상위 폴더 `server/`: `schedule_helper` 패키지를 그대로 import하는 FastAPI 앱(`server/app.py`), `Dockerfile`, `docker-compose.yml`, `requirements.txt`(fastapi, uvicorn), `README.md`(설치 3단계). 컨테이너는 저장소 루트를 빌드 문맥으로 `schedule_helper/`와 `server/`만 복사한다. PySide6는 넣지 않는다(서버 경로에서 Qt를 import하지 않아야 함).
- 데이터: 볼륨 `/data` 아래 `server.sqlite3`(계정·기기·변경 로그)와 계정별 업무 DB 사본 `workspaces/<account>.sqlite3`(`DesktopStore(product_profile=True)`로 생성).
- 서버도 `sync_journal` 기준 한 기기다. 계정 사본 DB에는 자기 `device_id`가 있고, 받은 묶음을 `apply_bundle`로 사본에 적용한다. MCP가 사본을 고치면 `flush`로 나온 변경을 서버 기기의 묶음으로 로그에 넣어 다른 기기에 보낸다.
- 1인 사용 기준(D3): 계정은 여러 개 만들 수 있지만 기본 사용은 1개.

## 인증과 기기 연결

| 단계 | 동작 |
| --- | --- |
| 서버 설치 | 환경변수 `SH_SETUP_TOKEN`(관리자가 정한 긴 문자열) 필수. 없으면 서버가 시작하지 않음 |
| PC 첫 연결 | PC 설정에서 서버 주소 + 설치 토큰 입력 → `POST /v1/accounts` → 계정 ID + PC 기기 토큰. 토큰은 Windows DPAPI로 설정에 저장 |
| 다른 기기 연결 | PC가 `POST /v1/pairings`로 1회용 연결 코드(10분, 1회) 발급 → QR(`schedulehelper://pair?server=<URL>&code=<코드>`)과 코드 글자 표시 → 휴대폰이 `POST /v1/pairings/claim`으로 기기 토큰 받음 |
| 기기 관리 | `GET /v1/devices`, `DELETE /v1/devices/{id}`(PC에서 연결 해제) → 그 토큰 즉시 무효 |
| MCP 토큰 | PC 설정에서 'AI 연결용 토큰 만들기' → 종류가 `mcp`인 기기 토큰. 원격 AI 클라이언트에 이 토큰과 `<URL>/mcp`를 넣는다 |

토큰은 32바이트 무작위, 서버에는 SHA-256만 저장. 모든 요청은 `Authorization: Bearer`. 서버는 HTTP로 듣고 HTTPS는 사용자의 리버스 프록시(예: Caddy) 담당이라고 README에 적는다. PC 클라이언트는 `http://`이면서 사설망·localhost가 아닌 주소에는 경고를 띄운다.

## 동기화 API

| 요청 | 동작 |
| --- | --- |
| `POST /v1/changes` 본문 = `export_bundle` 결과 | 기기·계정 확인 → 서버 로그에 변경마다 `server_seq` 부여해 저장 → 계정 사본에 `apply_bundle` → `{"accepted_through": <묶음의 마지막 seq>, "server_seq": N}`. 같은 기기의 같은 seq를 다시 보내면 중복 저장하지 않음(멱등) |
| `GET /v1/changes?after=N` | 계정 로그에서 `server_seq > N`이고 요청 기기가 보낸 것이 아닌 변경을 기기별 묶음 형식(`format,device,generation,changes`)의 목록으로, 최대 500건, `{"bundles":[...], "server_seq": 마지막}` |
| `GET /v1/snapshot` | 새 기기 첫 연결용. 계정 사본 DB의 전체 상태를 서버 기기 묶음 하나로(`flush` 전 shadow를 비운 임시 사본에서 export). 휴대폰은 이것을 적용한 뒤 `after=server_seq`로 이어 받는다 |
| `GET /v1/health` | 버전과 상태 |

PC 클라이언트(`schedule_helper/sync_client.py`, 표준 라이브러리 `urllib`만): `sync_once(db, settings)` = flush → 미확인 outbox export → POST → acknowledge → GET after(마지막으로 받은 server_seq) → apply_bundle → 받은 위치 저장. 앱은 연결돼 있으면 시작 때, 업무 변경 후 10초 뒤(묶어서), 그리고 5분마다 백그라운드 스레드로 실행. 실패는 조용히 재시도하고 설정 화면에 마지막 성공 시각과 오류를 보인다. 서버가 없거나 끊겨도 앱 동작에 영향 없음.

## 서버 MCP

`POST /mcp`(Streamable HTTP, JSON 응답만, SSE 없음)에 `mcp` 토큰으로 접근. 요청마다 기존 `schedule_helper.mcp_server.McpServer(계정 사본 경로, notify=lambda: None).handle(message)`를 호출. 쓰기 도구가 사본을 바꾸면 처리 끝에 `flush`해서 서버 기기 묶음으로 로그에 넣는다. PC 전용 자료(공문 원본, AI 등록 요청)가 필요한 도구는 사본에 그 자료가 없으므로 기존 오류 문구 그대로 돌아가도 된다.

## PC 화면 (설정 › 일반 아래 새 쪽 '서버·휴대폰 연결')

- 연결 전: 서버 주소, 설치 토큰, [연결] 버튼, 설명 한 줄.
- 연결 후: 서버 주소·마지막 동기화 시각·상태, [지금 동기화], [휴대폰 연결](QR + 코드 + 남은 시간), [AI 연결용 토큰 만들기](한 번만 보여 주고 복사), 연결된 기기 목록과 [연결 해제], [이 PC 연결 끊기].
- 색은 `theme.py` 토큰만(시험이 직접 색을 막음). QR은 `segno`(순수 파이썬)로 만들어 QPixmap으로 그림. `windows_python/requirements.txt`와 PyInstaller 설정에 segno 추가.

## 시나리오

서버 시험은 `fastapi.testclient.TestClient`와 임시 폴더(`tests/test_sync_server.py`), PC 클라이언트 시험은 시험용 서버를 같은 프로세스에서 띄우거나 `TestClient`를 감싼 전송 함수 주입(`tests/test_sync_client.py`). fastapi가 없는 환경(Windows 앱 회귀)에서는 서버 시험을 건너뛴다.

| ID | 조작 | 합격 기준 |
| --- | --- | --- |
| T1 | `SH_SETUP_TOKEN` 없이 앱 생성 | 시작 거부 |
| T2 | 잘못된 설치 토큰으로 계정 생성 / 토큰 없이 `/v1/changes` | 401 |
| T3 | PC A 계정 생성 → 업무 2건 → `sync_once` | 서버 사본에 업무 2건, 두 번째 `sync_once`는 보낸 것 0건 |
| T4 | 연결 코드 발급 → claim → 같은 코드 재사용, 10분 지난 코드 | 첫 claim 성공, 재사용·만료 401/410 |
| T5 | 새 기기 B(빈 DB)가 snapshot 적용 후 이어 받기 | B 업무 상태가 A와 같고 B flush 0건 |
| T6 | A에서 제목, B에서 메모 수정 → 각자 sync | 서버 사본·A·B 모두 같은 최종 상태 |
| T7 | 같은 묶음 두 번 POST | 로그 중복 없음 |
| T8 | 기기 B 연결 해제 → B 토큰으로 요청 | 401 |
| T9 | MCP: `initialize`·`tools/list`·업무 조회 도구 | 사본 업무가 응답에 보임 |
| T10 | MCP 쓰기 도구로 업무 추가 → A가 sync | A에 새 업무 |
| T11 | 서버 끊김(연결 거부) 중 A `sync_once` | 예외가 앱 밖으로 새지 않고 상태에 오류 기록, outbox 유지 |
| T12 | `docker build`(가능한 환경에서) | 이미지 빌드 성공, `/v1/health` 200 |
| T13 | PC 설정 화면: 연결 → QR 표시 → 기기 목록 → 연결 해제 (offscreen Qt) | 각 단계 위젯 상태와 저장된 설정 확인 |

## 구현에서 정한 API 세부 (2026-12-17)

- `POST /v1/accounts`: 설치 토큰은 `Authorization: Bearer`. 응답 `{account_id, device_id, token}`.
- `POST /v1/pairings` → `{code(8자), expires_in, expires_utc, expires_ts}`. QR 주소는 PC가 조립. claim 실패: 없는 코드 401, 사용·만료 410, 분당 20회 넘으면 429.
- MCP 토큰은 `POST /v1/devices {"name","kind":"mcp"}`(PC 토큰만). mcp 토큰은 `/mcp`에만, PC·휴대폰 토큰은 `/mcp`에서 403. 휴대폰 토큰은 연결 코드 발급·기기 해제 불가.
- `GET /v1/changes` → `{bundles, server_seq, more}`; `more`면 이어서 받는다.
- PC 클라이언트에 `pair(store, url, code)` 추가(두 번째 PC나 시험용 기기 합류, 첫 sync에서 snapshot).

## 결과 (2026-12-17)

| 항목 | 결과 |
| --- | --- |
| 클라우드(Linux) | `test_sync_server` 10건, `test_sync_client` 4건, 동기화 시험 57건 통과. 서버만 담은 폴더에서 `uvicorn server.app:app` 기동, `/v1/health` 200, PySide6 없이 import |
| tpl-win11 Windows 회귀 | 148개 모듈. 처음 실패 2개(새 설정 쪽 시험의 키 이름·QR 검사 위치, 설정 분류 순서)는 시험 수정, 기기 목록 두 번째 갱신 때 줄이 사라지던 결함은 제품 코드 수정(d04bcfe). 재실행 `test_qt_sync_settings` 7건 등 모두 통과 |
| tpl-win11 실제 화면 | 로컬 서버(127.0.0.1:8080) 연결, 휴대폰 연결 QR·코드·10분, 지금 동기화, AI 토큰 생성 정상 |
| Docker 이미지 빌드 | 미검증(클라우드에 docker 데몬 없음). 사용자 Linux 서버에서 첫 설치 때 확인 |

남은 작은 점: 휴대폰 연결 카드에서 QR을 만들기 전 빈 공간이 크다.

## 3단계 서버 보완 (2026-12-19)

휴대폰 앱과 서버 AI 연결을 앞두고 서버와 PC 클라이언트를 보완했다. 시험은 `tests/test_sync_phase3.py`, `tests/test_sync_fixtures.py`.

| 항목 | 동작 |
| --- | --- |
| 중복 의심 알림(PC) | PC가 서버에서 받은 묶음이 **새로 만든** 미완료 업무의 제목·마감일·마감 시각이 이미 있는 다른 미완료 업무와 같으면 업무를 지우거나 합치지 않고 알림함에 한 줄을 남긴다(kind `duplicate`, 화면 글자 '중복 의심', 안내 '같은 제목·마감 업무가 이미 있습니다. 하나를 정리해 주세요.'). 같은 묶음이 만든 두 업무가 서로 같으면 번호가 큰 쪽만 알린다. `apply_bundle` 결과에 `created`(새 업무의 로컬 번호) 키를 추가했고 알림은 `sync_client.sync_once`(`flag_duplicates`)에서만 만든다. 서버는 만들지 않는다. 알림함 `source` 열의 CHECK 때문에 `delivered`로 기록한다 |
| `last_seen_utc` | 인증된 요청마다 기기의 마지막 접속 시각을 갱신하되 기기당 60초에 한 번만 쓴다. `GET /v1/devices`에 포함. `last_seen_utc` 열이 없는 옛 서버 DB는 시작할 때 `ALTER TABLE`로 보강 |
| `alert_plan` | `pc` 기기만 쓸 수 있다. 다른 종류가 보낸 것은 버리고 `rejected`로 센다(요청은 성공) |
| 기기 종류 | `POST /v1/pairings/claim` 본문에 선택 항목 `kind`: `pc`(기본, 옛 클라이언트·두 번째 PC) 또는 `phone`(저장값 `mobile`). 그 밖의 값은 422(코드는 소모되지 않음). PC 클라이언트 `pair()`는 `pc`를 보낸다 |
| 휴대폰 쓰기 제한 | `mobile` 기기는 기존 업무(`task`)의 `tasks.completed_at`, `task_board.@row/state/recheck_date/waiting_prior_state/waiting_revision`, `notification_snoozes.@row/due_utc`와 기존 알림함 행(`alert`)의 `state`, `snooze_until_utc`만 바꿀 수 있다. 새 전역 ID, 삭제(tombstone), 다른 entity, 위 밖의 필드는 버린다. 허용된 필드는 평소처럼 적용·중계 |
| `POST /v1/changes` 응답 | 기존 키에 `rejected: {count, items:[{gid, entity, field, reason}]}` 추가(items 최대 20, 기록 전체를 버리면 `field`는 null). 버린 변경은 서버 로그에 남지 않으며 `accepted_through`는 그대로라 휴대폰은 보낸 묶음을 확인 처리할 수 있다 |
| 공유 시험 자료 | `tests/fixtures/sync/`: `bundle.json`(PC `export_bundle`), `changes_reply.json`(`GET /v1/changes`), `alert_plan_record.json`, `phone_write_bundle.json`, `phone_write_reply.json`. 시각·기기 ID·전역 ID를 고정해 코드로 만들며 `test_sync_fixtures.py`가 다시 만들어 비교한다. 의도한 형식 변경 뒤에는 `REGENERATE=1`로 다시 쓴다 |

미검증: Windows 실기와 Qt 화면(알림함 줄의 '중복 의심' 표시는 `alert_inbox.entries`가 글자를 바꿔 주므로 Qt 코드는 수정하지 않음).

## 로그인 (2026-12-25)

설치 토큰으로 연결할 때마다 새 계정이 생기던 방식을 아이디·비밀번호 계정으로 바꿨다. 새 계정은 1회용 초대 코드가 필요하다. 사용법과 관리 명령은 `server/README.md`의 '계정과 로그인'. 시험은 `tests/test_sync_accounts.py`(서버·CLI·PC 클라이언트), `tests/test_qt_sync_settings.py`(화면).

| ID | 조작 | 합격 기준 |
| --- | --- | --- |
| L1 | 초대 코드 → 새 계정 → 같은 코드 재사용, 만료 코드, 틀린 코드 | 첫 번째만 성공, 410/410/403. 아이디 중복 409, 약한 입력 422(코드 유지) |
| L2 | 다른 PC에서 로그인 → 첫 동기화 | 같은 계정의 새 `pc` 기기, snapshot을 먼저 받음. 틀린 아이디·비밀번호는 같은 401 문구 |
| L3 | 실패 10번 뒤 다시 로그인 | 429, 10분 뒤 다시 가능 |
| L4 | 설치 토큰으로 만든 계정 → 로그인 정보 만들기 → 다른 PC 로그인 | 같은 계정. 이후 변경은 지금 비밀번호 필요 |
| L5 | 사용자 표가 없는 옛 서버 DB로 시작 | 표만 추가되고 기존 기기 토큰 유지 |
| L6 | 설정 화면: 새 계정/로그인 모드, 예전 방식 링크, 계정 표시와 로그인 정보 만들기 (offscreen Qt) | 모드별 입력칸, 비밀번호 가림, 저장 설정에 비밀번호 없음 |

API: `POST /v1/invites`(설치 토큰), `POST /v1/signup`, `POST /v1/login`, `GET /v1/account`·`POST /v1/account/credentials`(PC 토큰). `ServerStore.verify_password`·`account_username`은 이후 인가 화면에서도 쓴다. `POST /v1/accounts`는 호환용으로 남긴다(사용 중단 예정).

L6의 Qt 시험은 클라우드(Linux, offscreen)에서 통과. 미검증: Windows 실제 화면, Docker 컨테이너에서의 관리 명령.

## 이관: 기존 로컬 데이터를 서버로

로컬에서만 쓰던 사용자가 서버에 연결(계정 생성·가입·로그인·연결 코드)하면 `sync_client._on_new_connection`이 `sync_journal.resend_all`을 불러 이 PC의 **현재 상태 전체**를 다시 올린다. 서버를 바꿔 다시 연결해도 같다. 시험은 `tests/test_sync_migration.py`.

| 올리는 것 | PC에만 남는 것 |
| --- | --- |
| 업무(마감·계획·보관·메모·링크·업무별 알림 설정), 분류, 업무 묶음, 학사 일정, 반복 규칙, 습관, 알림함, 허용 목록의 설정, 알림 예정 목록 | 공문 원본과 입력함 캡처, AI 등록·대화·명령 기록, 허용 목록 밖의 설정, 기기별 알림 표시 기록 |

- **삭제 기록:** 이미 지운 항목은 다시 만들지 않는다(새 서버에는 현재 상태만 필요). 서버가 아직 확인하지 않은 삭제만 남겨 보낸다(같은 계정에 다시 붙을 때 필요). 로컬의 삭제 표시는 남겨, 지운 업무가 서버에서 되살아나지 않게 한다.
- **ID:** 전역 ID, 기기 ID, generation은 그대로다. 같은 항목이 같은 ID여야 다시 연결해도 겹치지 않는다.
- **나눠 보내기:** 본문 1,000,000바이트·500건 이내로 나눠 `seq` 순서로 보내고 받아들여진 묶음마다 확인 처리한다. 실패하면 남은 것부터 다시 보낸다. 두 묶음 이상이면 참조 대상이 먼저 가도록 outbox를 다시 정렬한다(업무끼리의 참조는 별도 기록으로 뒤에 보냄). 한 건이 8MB를 넘으면 그 항목 이름을 알리고 멈춘다.
- **진행 표시:** 설정의 연결 상태 카드에 '서버로 올리는 중 · N건 남음', 실패 뒤에는 '서버로 올릴 변경 N건 남음', 첫 전체 올리기를 마치면 '기존 데이터를 모두 서버에 올렸습니다 (M건)'(다음 성공한 동기화까지).

### 데이터가 있는 PC가 기존 계정에 붙을 때

서버 전체 상태를 먼저 받고 이 PC의 것을 올린다.

- 분류(이름), 학사 일정(이름+날짜), 습관(제목+분류+간격), 알림함(업무+시각+종류)은 자연 키로 같은 항목으로 합친다. 설정과, 같은 ID를 가진 항목(다시 연결)은 **서버 값이 이긴다**. 연결이 끊긴 동안 이 PC에서 고친 같은 항목의 값은 덮인다.
- **한계:** 업무·반복 규칙·업무 묶음은 자연 키가 없어, 두 PC에 따로 입력한 같은 것은 둘 다 남는다(같은 제목·마감 업무는 알림함에 '중복 의심').
- **한계:** 연결이 끊긴 동안 값을 비운 것(예: 메모 삭제)은 다시 연결할 때 전달되지 않는다. 시각 비교는 PC와 서버 시계에 기댄다.
- **한계:** 알림 예정 목록은 한 건이라 업무가 매우 많으면 커진다(8MB를 넘으면 동기화가 멈춘다).

Windows 실기와 Qt 화면 시험은 미실행.

## AI 연결 OAuth (2026-12-25)

claude.ai(웹·데스크톱·모바일)와 ChatGPT에 `https://<서버>/mcp` 주소만 붙여 넣고, 열리는 화면에서 업무 비서 아이디·비밀번호로 승인해 연결한다. 근거: [Claude 커넥터 인증 요건](https://claude.com/docs/connectors/building/authentication.md), [ChatGPT 인증 안내](https://developers.openai.com/apps-sdk/build/auth), MCP 인가 명세 2025-11-25. 시험은 `tests/test_sync_oauth.py`.

| ID | 시작 상태와 조작 | 합격 기준 |
| --- | --- | --- |
| O1 | 토큰 없이 / 틀린·만료 토큰으로 `POST /mcp` | 401, `WWW-Authenticate`에 `resource_metadata`와 `scope="mcp"`(토큰을 냈으면 `error="invalid_token"`). PC 토큰은 403 그대로 |
| O2 | 두 `.well-known` 문서 읽기 | resource `<공개 주소>/mcp`, issuer `<공개 주소>`, S256, DCR 주소 |
| O3 | DCR: claude.ai·ChatGPT·loopback 주소 / `http://` 외부 주소·fragment·사용자 정의 scheme | 앞의 것만 201. 등록 횟수·총수 제한 |
| O4 | 인가 화면: 잘못된 client·redirect_uri / PKCE 없음 / CSRF 없음 / 틀린 비밀번호 반복 / 거부 | 화면 오류(이동 없음) / `error=invalid_request` / 400 / 429 / `error=access_denied` |
| O5 | 승인 → 코드 교환. 틀린 verifier, 다른 redirect_uri, 만료 코드, 코드 재사용 | 정상 한 번만 토큰 발급. 재사용하면 그 연결까지 해제 |
| O6 | 갱신 토큰 교체, 옛 갱신 토큰 재사용 | 새 토큰 발급 / 재사용하면 연결 전체 해제 |
| O7 | OAuth 토큰으로 `tools/list`·`/v1/changes` | MCP는 성공, 동기화 API는 401 |
| O8 | PC에서 `GET /v1/devices` → `DELETE` | 승인한 앱이 `mcp` 기기로 보이고, 해제하면 접근·갱신 모두 실패 |
| O9 | 옛 서버 DB로 시작 | 표만 추가, 기존 기기 토큰 유지 |

결정:

- **DCR만 지원한다.** CIMD는 서버가 외부 주소를 받아 읽어야 해(SSRF 방어 필요) 넣지 않았고 메타데이터에도 알리지 않는다. 두 앱 모두 DCR로 연결할 수 있다.
- 인가 코드 5분·1회, 접근 토큰 1시간, 갱신 토큰 30일(쓸 때마다 교체, 유예 없음). 서버에는 SHA-256만 저장한다.
- 승인한 연결 하나가 `mcp` 기기 하나다. 갱신 토큰이 만료된 연결은 목록에서 지운다.
- 비밀번호를 새로 정해도 승인한 AI 연결은 남는다(다른 기기와 같음). 의심되면 '연결 해제'한다.

결과(클라우드 Linux, offscreen): `test_sync_oauth`를 포함한 동기화·MCP·설정 화면 시험 82건 통과. PC 안내 문구의 Windows 실제 화면은 미검증.

미검증(실제 HTTPS 서버 필요): claude.ai·ChatGPT·Claude Code의 실제 커넥터 추가와 승인, 휴대폰 앱에서의 승인 화면, 리버스 프록시 뒤 동작.

## 로그인·AI 연결 화면 보완 (2026-12-25, Windows 확인에서 나온 항목)

| ID | 조작 | 합격 기준 |
| --- | --- | --- |
| F1 | UI 쪽이 쓰기 잠금을 잡은 채 AI 토큰 목록 받기 | 목록이 오류 없이 보임(읽기 전용으로 열고, 잠금 오류는 한 번 더 시도) |
| F2 | 로그인·새 계정·예전 방식·로그인 정보 만들기 입력칸 | 칸마다 이름표. 예전 방식에서는 서버 주소·설치 토큰·연결만 보임 |
| F3 | 틀린 비밀번호로 로그인 | 비밀번호 칸만 비우고 커서를 둠. 결과 문구는 카드 안 단추 아래 |
| F4 | 로그인 뒤 첫 동기화 | '서버에서 업무 N건을 받았습니다.'(새로 받은 업무 수) 또는 실패 이유 |
| F5 | PC에서 로그인·가입·연결, 기기 목록 | 컴퓨터 이름(40자)이 `<이름> · PC`로 보임. AI 연결은 두 화면이 같은 `<앱> · AI 연결`, 이름이 겹칠 때만 짧은 ID |

승인 웹 화면은 낱말 단위로 줄바꿈하고 어두운 설정을 따른다. F1~F4는 `tests/test_qt_server_connection.py`·`tests/test_qt_sync_settings.py`(Linux offscreen). Windows 실제 화면과 승인 웹 화면의 모양은 미검증.
