# MCP 4단계: 앱 안의 AI 화면 제거와 수동 등록 전용 화면 인수 시나리오

- 근거: [에이전트 연결(MCP) 설계](../design/AGENT-MCP.md) §5(사용자가 2026-12-08에 "화면은 지금 걷어 낸다"로 확정), 화면 목업 `mcp-ui.html` §3·4·5·6·7. 구현: `schedule_helper/qt_common.py`(공용 위젯), `qt_input.py`, `qt_inbox.py`, `confirmations.py`, `desktop.py`, `agent_notice.py`, `onboarding.py`, `qt_overlay.py`.
- 자동 시험: `tests/test_mcp_ui_removal.py`(새 시험 21건), `tests/test_packaged_smoke_strings.py`(UIA 이름 정적 검사), 고친 기존 시험 모듈. 화면 확인: `--snapshot` 캡처.
- 범위: 화면과 진입점만 걷어 냈다. `claude.py`·`codex.py`·`ai_cli.py` 같은 엔진 모듈과 시험은 M5에서 지웠다([MCP-CLEANUP](MCP-CLEANUP.md)).
- 사용자 결정: ① 예전 AI 제안 자료는 화면에 카드로 보이지 않는다(다른 담당이 `ready`를 `pending`으로 되돌리는 이관을 넣는다) ② 설정의 "AI가 바꿀 때"는 지운다(저장된 키는 그대로 두고 쓰지 않는다) ③ "AI 업무 습관"은 "업무 습관"으로 이름만 바꾼다.

**공통 시작 상태:** LOCALAPPDATA·APPDATA는 임시 폴더, DB는 합성 DB. 기준 날짜는 시험 실행일.

| ID | 점검 | 조작 | 합격 기준 | 검증 |
|---|---|---|---|---|
| UR-01 빠른 입력 버튼 | 빠른 입력 열기 | 창의 버튼을 모두 본다 | [붙여넣기][파일 추가][원본·공문 정보][처리 제외][직접 등록…][입력함에 보관]만 있고 AI 분석·분석 취소·날짜 확인·선택 업무 등록·방금 자동 등록 취소·AI 대화·AI 연결 설정 열기·진단 정보 복사·분류/습관 함께 보내기가 없다. 안내문은 "AI 앱이 연결되어 있으면 Claude나 ChatGPT(Codex)에서 "업무 비서 입력함 정리해줘"라고 말하세요. 바로 등록하려면 직접 등록을 누르세요." | 합성(UR 시험) |
| UR-02 입력함에 보관 | 글을 쓰고 Enter / [입력함에 보관] | 원문·메모·캡처를 `pending` 자료 하나로 저장하고 창이 닫힌다. 업무는 만들지 않는다. 보관할 것이 없으면 안내만 하고 열려 있다 | 합성 |
| UR-03 직접 등록 | 저장된 자료에서 [직접 등록…] | 업무가 만들어지고 원본이 연결되어 자료함에서 빠진다. 같은 공문(번호·발신처·시행일)이 있으면 "기존 업무에 연결…/새 업무로 등록/돌아가기"를 먼저 묻는다 | 합성 |
| UR-04 예전 자료 열기 | `ready`·분석 실패 표시 자료를 연다 | 대기 자료처럼 원문이 보이고 [직접 등록…]이 된다(예전 제안이 남아 있어도 첫 제안으로 등록) | 합성 |
| UR-05 미처리 자료함 | 탭 | "처리 대기 n"·"제외함 n" 두 탭만. 분석 중·재시도 대기·"응답 복구 대기" 문구가 없고, 예전 상태 자료도 처리 대기에 있다. AI 앱 안내 한 줄. [원본 보기][처리 화면 열기][제외 취소][영구 삭제…]는 그대로 | 합성 |
| UR-06 확인함 | 확인함 행 | 자료 검토·대화 변경·대화 명령 행이 없다. 대기 재확인·학습 제안·연간·학사 영향·데이터 초기화 확인은 그대로 | 합성 |
| UR-07 대화 제거 | 제목줄·패널 | AI 대화 토글, 대화 패널, 설정의 "작성하던 대화로 돌아가기"가 없다. 변경 되돌리기는 업무 기록 › 변경 이력 "복구…"와 상태 표시줄 "변경 취소"로 한다 | 합성 |
| UR-08 설정 | 설정 범주 | 일반(AI가 바꿀 때 없음), 업무 구분, 업무 습관, AI 연결, 백업·복구, 문제 해결. AI 연결 쪽은 `make_agent_page()`가 만든다: `qt_agent_connection.AgentConnectionPage`가 있으면 그것, 없으면 "AI 연결 화면 준비 중". 범주 상태 문구는 `status_summary()` | 합성 |
| UR-09 문제 해결 | 설정 › 문제 해결 | 버전·저장소 진단, 처음 설정 다시 열기, 업무 데이터 초기화만. 진단 창에 "사용할 AI"·"캡처 OCR" 줄이 없다 | 합성 |
| UR-10 AI 검색·초안 | 업무 기록 · 업무일지 | [AI 자연어 검색…]과 [Claude로 초안 제안…]이 없다. TSV 가져오기는 그대로 | 합성 |
| UR-11 분석 표시 | 제목줄·패널·트레이 | "분석 중 n건" 칩, 패널 "분석 중", 트레이 "분석 중 n", 종료 확인의 "빠른 입력 AI 분석"이 없다. 시작할 때 예전 AI 응답을 다시 적용하지 않는다(진행 중이던 명령·초기화 복구는 한다) | 합성 |
| UR-12 AI 앱 알림 | MCP 도구 호출 뒤 | 새 묶음마다 한 번만 "Claude가 N건 등록함 / ChatGPT(Codex)가 … / AI 앱이 …"와 [보기][되돌리기]. 같은 묶음은 다시 안 나온다. 시작 전에 있던 묶음은 알리지 않는다 | 합성(MCP 서버 직접 호출) |
| UR-13 되돌리기 | 알림의 [되돌리기] | 확인한 뒤 그 묶음만 되돌린다. 다른 묶음과 사용자가 직접 한 변경은 그대로. 이미 되돌렸거나 이후 바뀌었으면 이유를 알린다 | 합성 |
| UR-14 제목줄 칩 | `agent.last_tool_call`(도구 호출) | 14일 안이면 "● Claude 연결됨"/"● ChatGPT(Codex) 연결됨"/"● AI 앱 연결됨", 도구 호출 없이 initialize만 14일 안이면 "{AI} 불러옴 · 사용 전"(연결됨 아님), 아니면 "AI 연결 안 됨". 누르면 설정 › AI 연결 | 합성 |
| UR-15 첫 실행 | 마법사 | 0쪽에 "자료를 외부로 보내지 않습니다". 1쪽은 AI 앱 연결(선택)과 [AI 연결 안내 열기](`qt_agent_connection`이 있을 때만 활성). 저장된 `setup_step` 0~4가 같은 쪽으로 이어지고 음성 확인은 2쪽에서만 | 합성 |
| UR-16 UIA 이름 | `packaged_ui_smoke.ps1` | 쓰는 이름·AutomationId가 모두 제품에 있다. 제거한 `masthead.chat`·`quick.chat`·`ai.*`를 쓰지 않는다 | 정적(`test_packaged_smoke_strings`) |
| UR-17 캡처 | `--snapshot` | capture, materials, inbox(확인함), settings, troubleshoot, agent-notice, setup, setup-ai, connection, overlay가 만들어지고 글자가 잘리지 않는다 | 실행 캡처 |

**실행 순서:** UR-02 → UR-03(보관한 자료로 직접 등록), UR-12 → UR-13(같은 묶음), 나머지는 독립.

## 실행 기록 (2026-12-08)

- 환경: py312direct(venv 아님), LOCALAPPDATA·APPDATA 임시 폴더, Qt offscreen. 캡처는 일반 Windows 플랫폼으로 위젯만 그렸다(바탕화면 전체 캡처 없음).
- 시험 합계: 변경 전 1312건(124개 모듈) → 변경 후 1157건(112개 모듈, 새 시험 21건 포함). 모두 통과. 제거한 화면의 시험 약 170건은 지웠다.
- `windows_python.smoke`, `placement_smoke`, `verify_workspace_reset … seed`: 모두 통과(placement_smoke는 실제 Windows 창에서 실행).
- 캡처: `scratchpad/m4_shots/` 의 capture·materials·inbox·settings·troubleshoot·agent-notice·setup·setup-ai·connection·overlay. 빠른 입력 하단 안내문이 두 줄로 나뉘는 것 외에 잘림은 없었다. 설정 문제 해결에서 AI 점검 행이 모두 빠졌다.
- 미검증: `packaged_ui_smoke.ps1`은 패키지 exe와 실제 데스크톱이 필요해 이 환경에서 돌리지 않았다. 이름·AutomationId 존재만 정적으로 확인했다(UR-16). CI 첫 실행 결과를 확인해야 한다.
- 미검증: `qt_agent_connection`(M3)이 합쳐진 뒤의 AI 연결 화면, 마법사의 [AI 연결 안내 열기] 실제 동작.
