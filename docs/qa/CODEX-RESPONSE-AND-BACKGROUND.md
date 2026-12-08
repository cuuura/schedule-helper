# Codex 응답 알림 완화와 백그라운드 등록 인수 시나리오 (2026-12-08)

- 근거: 사용자 실측(2026-12-08, 앱 RC43, Codex CLI 0.174.0). 진단 정보에 "자료 분석 · Codex 분석 응답 차단 [isolation] · 응답 차단 사유 · 응답 중 앱이 확인하지 못한 종류의 서버 알림이 도착했습니다. [response_notification] · CLI 자료 전송 시도 · 있음 · 등록 응답 수신 · 없음"이 남았고, 실제 등록은 되지 않았다.
  - 원인(Claude 재현, 2026-12-08): 공식 Codex 0.174.0 Windows 실행 파일(openai/codex 릴리스 rust-v0.174.0)로 `app-server`를 앱과 같은 제한 설정(`_requested_config`, 로그인 저장소만 파일)으로 띄워 대화 한 번을 돌렸다. 허용 목록에 없는 알림은 `remoteControl/status/changed`(params: status "disabled", serverName, installationId, environmentId) 하나였다. `codex_registration._JsonLines.receive`가 이 알림으로 응답 전체를 차단한다. 함께 온 `warning`은 앱이 예상한 코드 모드 비활성 문구와 같아 문제가 없다. 제한 설정 없이 돌리면 `mcpServer/startupStatus/updated`도 온다.
  - 재현 스크립트: 세션 스크래치 `probe_raw.py`(--app). 앱 전용 프로필은 로그인 정보를 Windows 자격 증명 관리자(keyring)에만 두므로 앱 경로 그대로는 재현하지 못했다.
- 사용자 지시: "JSON이나 정해진 규칙으로 반환받으면 그대로 입력하면 되는 것 아닌가", "전송하면 팝업이 닫히고 백단에서 알아서 등록".
- 결정(추천안):
  - 응답 중 앱이 모르는 알림은, 응답을 요구하지 않는 알림(`id` 없음)이고 알려진 위험 메서드(`_REJECTED_METHODS`)가 아니면 무시하고 계속한다. 무시한 메서드 이름을 진단 정보에 남긴다(값·내용은 남기지 않는다).
  - 그대로 막는 것: `id`가 있는 서버 요청, 명령 실행·파일 변경·외부 도구·계정 변경 등 `_REJECTED_METHODS`와 `_REJECTED_ITEMS`, 모델 경로 변경, 표시 제한(모더레이션), 형식이 깨진 프레임, 크기·개수 한도 초과.
  - 받은 응답(JSON)은 지금처럼 응답 형식(`_receipt_schema`)과 원문 근거로 검사해 등록한다.
  - [AI 분석]을 누르면 빠른 입력 창이 닫히고, 분석·검증·자동 등록은 백그라운드에서 진행된다. 끝나면 결과 알림을 보인다. 확인이 필요한 제안은 확인함으로 간다. 실패하면 자료는 미처리 자료함에 남고 이유를 알린다.

| ID | 조작·자료 | 합격 기준 | 검증 |
|---|---|---|---|
| CR-01 | 고정 응답 흐름 중간에 모르는 정보성 알림(예: `thread/foo/updated`, `item/plan/delta`) | 응답이 정상 처리된다. 진단 정보에 "무시한 알림: 메서드 이름"이 남는다 | 단위 |
| CR-02 | `id`가 있는 모르는 서버 요청 | 지금처럼 차단(`response_server_request`) | 단위 |
| CR-03 | 명령 실행·파일 변경·도구 호출 알림, 해당 item 종류 | 지금처럼 차단 | 단위 |
| CR-04 | 표시 알림(`_DISPLAY_NOTICES`)·`warning`의 params가 객체가 아님 | 지금처럼 차단 | 단위 |
| CR-05 | 모르는 알림이 매우 많음(한도 초과) | 지금처럼 개수·크기 한도로 차단 | 단위 |
| CR-00 | 실제 0.174.0 알림 `remoteControl/status/changed`(status disabled) | 허용 목록에 명시적으로 추가한다(정보성). 응답이 정상 처리된다 | 단위 |
| CR-06 | 진단 정보 복사 | 차단 사유가 `response_notification`·`response_server_request`·`stream_event`일 때 그 메서드(Claude는 이벤트 type/subtype) 이름이 함께 나온다 | 단위 |
| CR-07 | 진단 정보 확대(사용자 요청) | 마지막 분석 시도마다: 엔진·CLI 버전·단계별 소요 시간·주고받은 메시지 종류와 개수(메서드·이벤트 이름만, 내용·원문·토큰은 남기지 않음)·무시한 알림 목록·종료 사유·응답 JSON의 업무 수와 거부된 항목 수(이유 코드)·자동 등록/확인 대기 건수. 최근 5회 보관. 설정 › 문제 해결 › [진단 정보 복사]에 포함 | 단위 + Qt |
| BG-01 | 빠른 입력에 공문 붙여넣기 → [AI 분석] | 창이 바로 닫힌다. 패널·트레이에 "분석 중" 표시가 보인다. 앱 다른 화면을 계속 쓸 수 있다 | Qt |
| BG-02 | 분석 완료·자동 등록 | "자동 등록 N건 · 되돌리기" 알림(카드 또는 트레이). 되돌리기가 5초 취소와 같은 동작이다. 등록 업무가 진행판·패널에 바로 보인다 | Qt |
| BG-03 | 확인이 필요한 제안 | "확인할 제안 N건 · 확인함에서 보기" 알림. 확인함 배지가 늘어난다 | Qt |
| BG-04 | 분석 실패(연결·격리·형식) | "분석하지 못했습니다 · 이유 · 미처리 자료함에서 다시 시도" 알림. 자료는 미처리 자료함에 남는다 | Qt |
| BG-05 | 백그라운드 분석 중 앱 종료·재시작 | 종료 확인에 "분석 중 1건"이 나온다. 재시작 뒤 기존 복구 흐름(영수증 재적용)으로 결과가 등록되거나 미처리로 남는다 | Qt + 단위 |
| BG-06 | 분석 중 같은 자료를 다시 열기 | 진행 상태를 보여 주고 중복 분석을 시작하지 않는다 | Qt |
| BG-07 | "항상 확인" 모드 | 창은 닫히고, 결과는 확인함으로 간다(자동 등록 없음) | Qt |
| BG-08 | 회귀 | 전체 회귀, `windows_python.smoke`(승인 흐름은 창을 계속 쓰는 경로로 남겨야 하면 시험을 맞게 고친다), `packaged_ui_smoke.ps1` 흐름·문구, `verify_workspace_reset.py` | 회귀 |

## 실행 기록 (CR)

실행 환경: Windows, Python 3.12(py312direct), 합성 파이프만 사용(실제 모델 호출·로그인 없음). 구현 전에 시험을 먼저 추가해 실패를 확인했다.

| ID | 구현 전 | 구현 후 | 시험 |
|---|---|---|---|
| CR-00 | 실패(`remoteControl/status/changed`가 `response_notification`으로 차단) | 통과(정보성, params가 객체가 아니면 `invalid_response`) | `test_cr00_*` |
| CR-01 | 실패(차단) | 통과(무시하고 이름을 `trace.ignored`에 기록) | `test_cr01_*` |
| CR-02/03/04 | 통과 | 통과(그대로 차단) | `test_cr02_cr03_*`, `test_cr04_*` |
| CR-05 | 실패(한도 대신 알림 차단) | 통과(`_MAX_EVENTS` 한도로 `invalid_response`) | `test_cr05_*` |
| CR-06 | 모르는 이름은 진단에 없음 | `차단한 메시지 · 이름`이 분석 기록과 최근 시도에 표시, Claude는 `system/<subtype>`·`assistant/<block type>` | `tests/test_ai_attempt_diagnostics.py` |
| CR-07 | 없음 | 최근 5회 시도 기록(엔진·CLI 버전·단계별 ms·메시지 종류별 개수·무시한 알림·차단 사유·응답 업무 수·거부 항목 이유 코드·자동 등록/확인 대기), [진단 정보 복사]에 포함 | 같은 파일 + `test_qt_codex_registration.py` |
| 세션 차단 해제 | 격리·형식 오류 뒤 앱을 다시 열기까지 두 AI 모두 중단 | 실패한 요청만 실패, 다음 요청은 두 엔진 모두 다시 시도 가능 | 관련 시험 갱신 |

## 실행 기록 (BG)

2026-12-08, Claude(Opus 5.5). 시험: `tests/test_background_registration.py`(신규 10건), 전체 `windows_python.test_suite` 1300건 통과(RC44 0bbbbab 위에서), `windows_python.smoke` 통과. 합성 고정 응답(실제 모델·네트워크 없음), Qt offscreen. 구현: `schedule_helper/background_analysis.py`(분석 관리자·결과 알림), `qt_input.py`(`finish_analysis` 단일 완료 처리, 창은 관찰만), `desktop.py`(알림·상태·종료 확인), `qt_overlay.py`(패널 "분석 중" 칩·결과 카드).

| ID | 변경 전 (신규 시험으로 재현) | 변경 후 | 증거 |
|---|---|---|---|
| BG-01 | [AI 분석] 뒤 창이 열린 채 남음(`isVisible()` 참). 패널·트레이 표시 없음 | 창이 즉시 닫힘. 작업 화면 제목줄 "분석 중 N건", 패널 칩 "분석 중 N", 트레이 툴팁 "분석 중 N". 다른 화면 사용 가능 | `test_bg01_*`, 캡처 02·03 |
| BG-02 | 결과는 열린 창 안 문구뿐, 창이 닫히면 알 수 없음 | 카드 "자동 등록 N건 · 되돌리기"(확인 묻기 + `undo_auto`, 창의 취소와 동일). 업무가 바로 반영(`refresh`) | `test_bg02_*`, 캡처 04-registered |
| BG-03 | 알림 없음 | "확인할 제안 N건 · 확인함에서 보기", 확인함 배지 증가 | `test_bg03_*`, 캡처 04-review |
| BG-04 | 실패 사유는 열린 창에만 | "분석하지 못했습니다" + 사유 + "미처리 자료함에서 다시 시도"(+ AI 연결 설정 열기, 진단 정보 복사). 자료는 pending 유지. 실패 카드는 닫기 전까지 남음 | `test_bg04_*`, 캡처 04-failed |
| BG-05 | 종료 확인은 열린 창의 시도만 확인 | 관리자의 실행 목록으로 "빠른 입력 AI 분석" 표시(창이 닫혀도). 재시작은 기존 `resume_analyses` 영수증 재적용(변경 없음) | `test_bg05_*` (재시작은 단위), 일부: 실제 종료 대화상자 조작은 미실행 |
| BG-06 | 창을 닫으면 분석이 취소되거나 중복 분석 가능 | 같은 자료를 다시 열면 진행 상태("분석 중")와 [분석 취소]만 보이고 분석 버튼 비활성, 호출 1회 | `test_bg06_*` |
| BG-07 | 창 안에서 검토 | 창이 닫히고 결과는 확인함(자동 등록 0건). 확인함 행으로 자료를 열면 기존 검토·승인 화면 그대로 | `test_bg07_*`, smoke |
| BG-08 | - | 전체 회귀 1300건 통과. smoke: 독립 창 승인 흐름(그대로) + 데스크톱 배경 등록 2경로 추가. `packaged_ui_smoke.ps1`: Codex 등록 단계를 "창 닫힘 → 결과 카드(자동 등록 1건) 대기"로 변경, 문구 일관성은 `test_packaged_smoke_strings.py`(신규 1건). `verify_workspace_reset.py`: 로컬에서 돌 수 있는 seed·cancelled 통과(requested 이후는 패키지 UI 조작 필요, 미실행). `.ps1`은 실행하지 못함(정적 검토만) | 위 |

기존 시험 수정: 창이 닫히므로 실패·결과를 창에서 읽던 4개 시험(`test_qt_codex_registration`, `test_registration_usability`, `test_two_page_registration`)은 분석 뒤 `dialog.show()`(자료를 다시 연 것)를 먼저 호출한다.


배경 분석 보강(RC44 반영): 시도 진단(`ai_trace`)은 관리자 작업 스레드에서 시작하고(`AnalysisManager.submit`) 기록·결과 집계는 `finish_analysis`에서 한다(`test_background_run_records_the_attempt_diagnostics`). 분석 중 업무 데이터 초기화는 요청·검토 모두 "백그라운드에서 분석 중인 자료가 있습니다…" 안내로 거절한다(`test_workspace_reset_waits_for_a_running_analysis`).
