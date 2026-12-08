# AI 호출 단순화 인수 시나리오 (2026-12-08)

- 근거: 사용자 실측(RC43)에서 Codex 0.174.0의 무해한 알림 `remoteControl/status/changed` 하나로 등록 전체가 차단됐다. 그 뒤 "앱을 다시 열 때까지 AI 분석 중단"이 Claude 시험까지 막았다. Claude Code도 설치 2.1.339, 기준 2.1.332로 같은 위험이 있다.
- 사용자 결정(2026-12-08, "단순화"): "연결만 되면 AI가 답변만 제대로 주면 되는 것". Codex·Claude 모두 CLI의 일회성 실행에 출력 형식(JSON 스키마)을 지정해 최종 JSON 하나만 받는다. 응답 중 신호를 허용 목록과 대조하는 검사, 버전 고정, 전체 중단은 뺀다.
- 남기는 안전장치:
  - 외부 전송 정책(그대로 전송·가림·확인·금지)과 OCR 가림.
  - 빈 임시 작업 폴더에서 실행, 쓰기 금지(읽기 전용 샌드박스), 셸·웹 검색·MCP·플러그인·훅 끄기 옵션을 CLI 인자로 지정.
  - 받은 JSON의 형식 검사(`_receipt_schema`·`parse_receipt`), 원문 근거 검사(AR 규칙), 자동 등록 규칙, 5초 취소.
  - 시간 제한·취소, 응답 크기 제한.
- 빼는 것: app-server/stream-json 세션의 이벤트 허용 목록 대조, 도구 목록·실효 설정·계정 이벤트 검증, 정확한 버전 고정과 "검증한 버전" 개념, 원문 전 격리 사전 점검 턴, `session_block`(한 번 막히면 앱 전체 AI 중단), 앱 전용 Codex 프로필 강제(기본 Codex 로그인을 쓴다).
- 연결 확인: ①설치(실행 파일과 버전 읽기) ②로그인(`codex login status`, `claude auth status` 같은 자료 없는 확인) 두 단계. 합성 공문 시험은 문제 해결 › 진단의 선택 기능으로 남긴다(필수 아님).

| ID | 조작·자료 | 합격 기준 | 검증 |
|---|---|---|---|
| SA-01 Codex 호출 | 고정 CLI(가짜 실행 파일)가 스키마에 맞는 JSON을 마지막 메시지로 낸다 | `codex exec --skip-git-repo-check --ephemeral -s read-only --output-schema <파일> -o <파일> -c model_instructions_file=<파일> [기능 끄기 -c ...] -`에 자료 JSON을 표준 입력으로 넣고, 캡처는 `-i <파일>`로 붙인다. 받은 JSON이 기존 저장·재적용·자동 등록 경로로 처리된다 | 단위 |
| SA-02 Claude 호출 | 고정 CLI가 JSON을 낸다 | `claude -p`에 출력 형식(JSON 스키마)과 지시문(시스템 프롬프트), 도구 끄기·권한·MCP 차단·설정 원천 제한 인자를 주고 자료를 표준 입력으로 넣는다(캡처는 CLI가 지원하는 입력 방식으로). 이 PC의 Claude Code `--help`로 실제 인자를 확인해 쓴다 | 단위 |
| SA-03 CLI 잡음 | CLI가 표준 오류에 경고·진행 상황을 섞거나, 앞뒤에 다른 출력이 있음 | 최종 JSON만 읽어 처리한다. 경고는 진단 정보에 남긴다 | 단위 |
| SA-04 잘못된 응답 | JSON 아님·스키마 위반·빈 응답·시간 초과·로그인 만료 | 그 요청만 실패하고 이유를 알린다(미처리 자료함에 남음). 다음 요청은 정상 시도된다(전체 중단 없음) | 단위 |
| SA-05 버전 | 아무 버전(0.163·0.174·0.180, Claude 2.1.3xx) | 버전 때문에 막지 않는다. 진단에 버전을 기록한다. CLI가 필요한 인자를 모르면(옛 버전) "Codex를 업데이트하세요"처럼 안내한다 | 단위 |
| SA-06 연결 확인 | 설정 › AI 연결 | ①설치 ②로그인 두 단계와 다음 행동 하나. 앱 전용 Codex 로그인 요구 없음(기본 로그인 사용). 이전 "격리 미검증·버전 불일치" 문구 없음 | Qt + 캡처 |
| SA-07 전송 정책 | 가림·확인·금지 | 지금과 같다(전송 전 적용) | 단위 |
| SA-08 진단 | 진단 정보 복사 | 시도별 엔진·버전·명령 종류(인자 이름만)·소요 시간·종료 코드·표준 오류 요약(앞 500자, 원문 제외)·JSON 업무 수·거부 항목 수·자동 등록/확인 대기 수. 최근 5회 | 단위 |
| SA-09 대화 | AI 대화 경로 | 같은 단순화(일회성 실행 + JSON). 명령 계약 검증은 지금처럼 | 단위 |
| SA-10 정리 | 쓰지 않게 된 코드·시험 | 제거한다. 남은 시험은 새 계약 기준. 패키지 스모크(구독 진단·등록 시험 단계)와 `live_registration_acceptance.py`도 새 방식에 맞춘다 | 회귀 |
| SA-11 실측(Claude) | 미실행 | 통과: 실제 CLI(Codex 0.174.0 공식 실행 파일, Claude Code 2.1.311 max)로 앱의 엔진 호출 → 저장 → 재적용 → 자동 등록(위험 기반 모드)을 고정한 한국어 입력 7건에 실행. 두 엔진 모두 자동 등록 2/1/1건, 날짜 없는 3건은 확인 대기, 잡담은 업무 없음으로 이전 실측과 같은 수준. `--json-schema`와 `--tools ""`를 함께 써도 Claude가 구조화 출력을 돌려줌 | 실기(Claude) |
| SA-11 실측 | Claude가 이 PC의 실제 CLI로 고정 공문 7건(`live_messy.py`)을 새 경로로 처리 | Codex: 이 PC의 기본 로그인 0.165.0과 받은 0.174.0 실행 파일 둘 다. 자동 등록 결과가 이전 실측과 같은 수준 | 실기(Claude) |

## 실행 기록 (SA)

실행 환경: Windows, Python 3.12(py312direct), 가짜 실행 파일(`tests/codex_cli_fixture.py`, `tests/claude_cli_fixture.py`)과 합성 입력만 사용했다. 실제 모델 호출·로그인은 없다. 구현 전 열은 새 시험을 `origin/main`(0bbbbab) 코드에 그대로 돌린 결과이고, 구현 후는 같은 시험의 결과다. SA-11 실측은 Claude가 한다.

사용하는 명령줄(자료는 모두 표준 입력, 앞의 값은 임시 폴더의 파일):

- Codex: `codex exec --skip-git-repo-check --ephemeral -s read-only --output-schema <schema.json> -o <answer.txt> -c model_instructions_file="<instructions.txt>" --ignore-user-config --ignore-rules --color never [-c cli_auth_credentials_store="<사용자 설정 값>"] -c web_search="disabled" --disable shell_tool --disable apps --disable plugins --disable hooks --disable multi_agent --disable browser_use --disable computer_use --disable image_generation [-i <capture-N.png> ...] -`
- Claude: `claude -p --input-format stream-json --output-format stream-json --verbose --system-prompt-file <instructions.txt> --json-schema <영수증 스키마> --tools "" --strict-mcp-config --mcp-config <mcp.json> --permission-mode dontAsk --permission-prompts none --disable-slash-commands --no-session-persistence --no-chrome --safe-mode --setting-sources "" --max-turns 3` (사용자 메시지 1줄과 캡처 base64를 표준 입력으로, 출력은 마지막 `result` 줄만 읽는다)
- 필수 옵션(`--output-schema`, `-o`, `-c model_instructions_file`, `-s`, `--system-prompt-file` 등)을 CLI가 모르면 `unsupported_cli`와 "업데이트" 안내, 그 밖의 옵션(기능 끄기 등)을 모른다는 오류가 이름과 함께 오면 그 옵션만 빼고 한 번 더 실행하며 진단 정보에 옵션 이름을 남긴다.
- 이 PC의 Codex 0.165.0과 받은 0.174.0, Claude 2.1.311에 같은 명령줄을 자료 없이(표준 입력 비움) 실행해 모든 옵션을 받아들이는 것까지 확인했다(Codex는 "No prompt provided via stdin", Claude는 종료 코드 0). 모델 응답 형식(`--json-schema`가 `--tools ""`와 함께 구조화 출력을 돌려주는지)은 실호출이 필요해 미검증이다.

| ID | 구현 전 | 구현 후 | 시험 |
|---|---|---|---|
| SA-01 Codex 호출 | 실패(app-server 세션 프로토콜, 새 시험 17건 오류) | 통과: 위 명령, 자료는 stdin, 캡처는 `-i`, 최종 JSON을 저장·재적용·자동 등록 경로로 처리 | `tests/test_codex_registration.py` |
| SA-02 Claude 호출 | 실패(stream-json 세션과 격리 사전 점검 턴, 16건) | 통과: 위 명령, 시스템 프롬프트·스키마·도구 끄기·MCP 차단·권한 | `tests/test_claude.py`, `tests/test_registration_usability.py` |
| SA-03 CLI 잡음 | 실패 | 통과: stderr 경고·진행 줄, 코드 펜스, `structured_output`, 앞뒤 일반 출력을 무시하고 JSON만 읽음. 경고는 진단 정보에 남음 | 위 두 파일 |
| SA-04 잘못된 응답 | 일부(전체 중단) | 통과: JSON 아님·빈 응답·크기 초과·한도·로그인 만료·시간 초과·취소가 그 요청만 실패하고 다음 요청은 정상 실행 | 위 두 파일 |
| SA-05 버전 | 실패(버전 고정·불일치 차단) | 통과: 0.163/0.174/0.180(Codex), 2.0.1/2.9.9(Claude) 모두 실행하고 진단에 버전 기록. 모르는 옵션은 이름과 함께 안내 | 위 두 파일 |
| SA-06 연결 확인 | 실패(3단계, 전용 프로필·격리·버전 문구) | 통과: ①설치 ②로그인 두 단계와 다음 행동 하나. 기본 Codex 로그인 사용 | `tests/test_codex.py`, `tests/test_qt_ai_engine_panels.py`, `tests/test_operations_fixes.py`. 실제 캡처는 패키지 스모크에서 |
| SA-07 전송 정책 | 통과 | 통과(그대로): 가림·확인·금지가 CLI 호출 전에 적용 | `tests/test_qt_codex_registration.py` |
| SA-08 진단 | RC44 형식(메시지 종류·무시한 알림) | 통과: 시도별 엔진·버전·명령 종류·옵션 이름·소요 시간·종료 코드·표준 오류 요약(앞 500자, 원문과 겹치는 줄 제외)·업무 수·거부 항목·자동 등록/확인 대기. 최근 5회 | `tests/test_ai_attempt_diagnostics.py` |
| SA-09 대화 | 실패 | 통과: 대화·검색·업무 일지·업무 명령이 같은 `claude -p` 일회성 호출을 쓰고 명령 계약 검증은 그대로 | `tests/test_chat_fixes.py` 외 |
| SA-10 정리 | 해당 없음 | 제거: `codex_capabilities.py`, app-server/stream-json 세션·이벤트 허용 목록·도구 목록·계정 검증, 버전 고정·`session_block`, 전용 프로필 로그인, `codex_metadata_smoke`·`codex_preflight_auth_smoke`·`codex_turn_contract_smoke`와 해당 CI 단계. 남은 시험은 새 계약 기준으로 고침 | 전체 회귀 |

회귀: `python -m windows_python.test_suite` 1205건 통과(구현 전 1301건 중 옛 프로토콜 시험을 지우고 일회성 호출 시험을 더함), `python -m windows_python.smoke` 통과. `packaged_ui_smoke.ps1`의 Codex 문구와 `tests/test_packaged_smoke_strings.py`를 새 화면 문구에 맞췄다. 패키지 실행 자체는 이 PC에서 돌리지 않았다.

### RC46 반영 (백그라운드 등록과의 합류)

- 백그라운드 등록(`background_analysis.py`, `finish_analysis`/`report_analysis`)과 RC46의 CLI 설치 사전 확인을 그대로 두고 새 전송 방식을 얹었다. `claude.analyze_receipt.preflight`는 실행 파일 해시 고정표 없이 설치 여부만 보고, Codex도 같은 방식의 `codex_registration.analyze_receipt.preflight`(실행 파일 존재만 확인)를 가진다.
- 사전 확인은 시험용 가짜 실행 파일이 전송을 대신하면(`_verified_binary`, `codex._signed_installation`·`_launcher` 교체) 실제 PC를 보지 않는다. CI 러너(CLI 없음)와 이 PC(CLI 있음) 모두에서 같은 결과가 나온다. 확인: PATH에서 `.local\bin`·Codex 폴더를 빼고 USERPROFILE·APPDATA·LOCALAPPDATA를 임시 폴더로 바꾼 전체 회귀, 그리고 CLI가 있는 상태의 전체 회귀가 모두 통과(1221건).
- 응답 읽기: Codex는 `-o` 최종 답 파일(없으면 표준 출력의 JSON 객체)만 읽고 `turn/moderationMetadata`·`model/verification`·`remoteControl/status/changed`·`warning`·서버 요청 줄 등 어떤 알림도 보지 않는다. Claude는 마지막 `result` 줄만 읽고 `rate_limit_event`(`rejected` 포함)·`system/*`·`control_*`·`stream_event`·`api_retry`는 실패 원인이 되지 않는다. 같은 줄을 넣은 시험: `tests/test_claude.py`(noise), `tests/test_codex_registration.py`(events).
