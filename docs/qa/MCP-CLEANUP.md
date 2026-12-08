# MCP 5단계: 앱 안의 AI 분석 엔진 코드 제거(M5)

- 근거: [에이전트 연결(MCP) 설계](../design/AGENT-MCP.md) §5·§7(M5), 앞 단계 [MCP-UI-REMOVAL](MCP-UI-REMOVAL.md)이 "엔진 모듈과 시험은 M5에서 지운다"고 남긴 범위. 앱은 더 이상 Claude·Codex CLI를 직접 실행하지 않는다. AI 앱이 MCP 서버(`--mcp`)로 들어와 업무를 등록한다.
- 범위: 화면에서 닿지 않는 엔진 코드와 그 시험만 지웠다. DB 표·마이그레이션은 건드리지 않았다(예전 DB가 그대로 열리고 예전 AI 제안·응답 자료도 읽힌다).
- 자동 시험: `tests/test_mcp_cleanup.py`(지운 모듈이 없고 어디서도 import되지 않음, 모든 모듈이 import됨, `--mcp`·`--mcp-unregister`·`--local-pdf-worker`·`--local-document-worker` 진입점 분기, 지운 `--subscription-check`·`--quality-capture`가 별도 분기를 갖지 않음). 예전 DB 상태를 만드는 `tests/legacy_ai_fixtures.py`.

## 지운 것

| 구분 | 파일(줄 수) | 이유 |
|---|---|---|
| CLI 실행 | `claude.py`(782) `codex.py`(164) `ai_cli.py`(195) `codex_registration.py`(267) `codex_login.py`(67) | 앱이 Claude·Codex를 직접 부르는 길. 화면 진입점은 M4에서 없어졌다 |
| 분석 관리 | `background_analysis.py`(131) `ai_trace.py`(186) `ai_diagnostics.py`(370) `ai_selection.py`(80) `transmission.py`(248) `capture_ocr.py`(302) | 분석 스레드, 전송 기록·진단, 엔진 선택, 전송 정책, 전송 전 OCR 점검. OCR 검사는 전송 정책에서만 쓰였다 |
| 점검·품질 | `subscription_probe.py`(455) `registration_probe.py`(128) `sample_replay.py`(260) `quality_runner.py`(277) `field_quality.py`(330) 루트 `subscription_probe.py`(6) | 구독 확인, 등록 점검, 합성 응답 재생, 현장 품질 수집·채점. `--subscription-check`·`--quality-capture` 진입점도 지웠다 |
| 대화 명령 | `command_contract.py`(162) `workspace_habit_commands.py`(52) | 대화 응답이 돌려주던 명령(JSON) 계약과 검증. 쓰는 곳이 없어졌다 |
| 초안 | `historical_log.py`(83) | Claude로 업무일지 초안을 만드는 길. 표준 양식 헤더 `HEADER`는 `qt_log_import.py`로 옮겼다 |
| 스크립트 | `windows_python/live_registration_acceptance.py`(331) | 실제 구독 CLI로 하던 개발자 인수 시험. CI와 `packaged_ui_smoke.ps1`은 쓰지 않았다 |

**일부만 지운 것:** `command_store.py`(대화 명령 접수·응답 재생·조회·승인 실행·검토 모드 등 약 870줄. 데이터 초기화 확인·취소·변경 이력·되돌리기만 남김), `task_chat.py`(`TaskChatStore` 등 약 300줄, 날짜 언급 추출만 남김), `recurrence_commands.py`(대화 반복 규칙 명령. 스냅샷·복원만 남김), `operations.py`(`apply_auto`·`undo_auto`·`resume_analyses`·근거 판정), `relative_dates.py`(`explicit_grounded`·`inferred_grounded`), `task_recommendations.py`(`auto_period_grounded` 등), `desktop_store.py`(`save_receipt`·`replay_receipt`·`replay_pending_receipts`·`mark_analysis_failed`·`ai_engine` 설정 처리), `search_filters.py`(`propose_filters`), `task_deletion.py`·`command_intent.py`·`workspace_metadata.py`의 대화 전용 함수, `qt_preferences.py`의 쓰지 않던 `command_review_mode` 연결.

설정 값 `ai_engine`·`transmission_policy`·`analysis_context`·`ai_review_mode`·`codex_login_verified_utc`·`chat_session`을 읽고 쓰던 코드는 모두 없어졌다. 이미 저장된 값은 그대로 두며 아무도 읽지 않는다(`chat_session`·`task_chat_session/*` 키는 데이터 초기화가 계속 지운다).

## 옮긴 것

- `HEADER`(업무일지 표준 양식 열 이름) → `qt_log_import.py`.
- `CommandService.resume()`는 지금은 "앱 안의 대화가 없어져 처리하지 못한 요청"만 닫는다(초기화 확인은 남김). 시작 시 `operations.resume_startup`이 부른다.
- `RESET_WORKSPACE` 상수 → `command_store.py`. `command_store._reset_scope`는 더는 선택한 엔진·검토 모드를 범위에 넣지 않는다(예전에 만든 초기화 확인 행은 범위가 달라 "다시 확인" 상태가 되어 새로 만들어진다).
- 날짜 근거 판정 중 `task_chat._mentioned_dates`·`task_semantics`·`deadline_evidence`는 수동 등록에서 쓰므로 그대로 둔다.

## 일부러 남긴 것

| 항목 | 이유 |
|---|---|
| `_claude_process.py` | 이름만 남은 공용 자식 프로세스 도우미. 문서·PDF 읽기(`documents.py`)와 서명 확인(`_windows_signer.py`)이 쓴다 |
| `CommandService`의 `undo`·`pending`·`review`·`apply`(초기화)·`dismiss`·`last_applied`·`task_change_history`·`restore_transaction`·`recent_task_change` | MCP `undo_last`, AI 앱 알림의 되돌리기, 업무 기록 › 변경 이력 복구, 데이터 초기화 확인이 쓴다 |
| `DesktopStore.save_proposals`·`approve`·`_persist_response`·`_proposals`·`register_source_manually`·`migrate_legacy_analysis`·`legacy_ai_note` | 예전 DB의 AI 제안 행을 읽고 `pending`으로 옮기는 이관, 수동 등록이 쓴다. 시험이 예전 상태를 만드는 데도 쓴다 |
| `operations.matches`·`link_source`·`confirm_key`·`retain_capture_key`, `relative_dates`의 날짜 해석, `task_recommendations.adopt_schedule` 등 | 수동 등록·중복 확인·직접 입력 날짜가 쓴다 |
| DB 표(`ai_registration_*`, `command_*`, `change_*` …)와 마이그레이션 | 사용자 DB를 그대로 열고 예전 자료를 읽어야 한다 |
| `poc1_korean_notices.json`·`poc2_fixtures`(저장소), 루트 `*_probe.py`·`score_image_poc.py` | 저장소 시험과 PoC 기록이 쓴다(`smoke.py`가 `table.png`를 읽는다). 패키지에서는 뺐다 |
| `examples/field-quality`, `FIELD_QUALITY.md`, CI의 `ScheduleHelper-Quality-Notices.zip` 단계 | 정답 대조 도구가 없어졌지만 기록 문서로 남긴다. 릴리즈에 올라가지 않는 CI 산출물이다 |
| `.github/scripts/*.cs`, `windows-sample-release.yml` | 이전 C# 샘플용이라 수정 대상이 아니다 |

## 패키징 변경

`python-desktop.yml`의 PyInstaller 명령에서 `--add-data "poc1_korean_notices.json:."`와 `--add-data "poc2_fixtures:poc2_fixtures"`를 뺐다. 실행 중에 읽던 곳은 삭제한 `subscription_probe.py`뿐이다.

## 시험

- 시험 합계: 변경 전 1246건(113개 모듈) → 변경 후 961건(85개 모듈, 새 시험 7건 포함). 모두 통과(`python -m windows_python.test_suite`).
- 지운 시험: 지운 모듈의 시험 모듈 29개(보조 파일 3개 포함 32개)와 대화 명령·자동 등록·응답 계약 시험. 일부만 지운 모듈은 대화·응답 재생을 쓰던 시험만 지웠다. 그중 지우기 아까운 것은 다시 짰다: 초기화 확인·복구 사본 시험(`test_command_workspace_reset`, `test_workspace_reset_store`, `test_workspace_reset_backup`), 공문 키 일치·연결 시험(`test_operations`), 충돌 복구 시험(`test_poc6_product_recovery`).
- 예전 DB 상태(저장된 AI 응답, 분석 실패 표시)가 필요한 시험은 `tests/legacy_ai_fixtures.py`가 SQL로 만든다.
- 미검증: 지운 시험이 덮던 "AI 응답 → 등록 → 취소" 흐름은 이제 MCP 시험(`test_mcp_server`)과 실제 Claude Code 확인이 맡는다. 자동 등록의 날짜 근거 판정 규칙(`explicit_grounded` 등)은 서버 쪽에 필요가 없어 함께 지웠다.
