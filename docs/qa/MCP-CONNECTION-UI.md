# AI 연결 화면과 안내 창(M3) 인수 시나리오

- 근거: [에이전트 연결(MCP) 설계](../design/AGENT-MCP.md) §4(전체)·§6(Codex 승인)·§7 M3, 목업 `mcp-ui.html` 1·2번과 6번 오른쪽. 등록 백엔드는 [MCP-REGISTRATION](MCP-REGISTRATION.md), 서버는 [MCP-SERVER](MCP-SERVER.md)(MCP-16 `agent.last_client`).
- 구현: `schedule_helper/qt_agent_connection.py` (`AgentConnectionPage`, `AgentSetupWizard`, `Backend`/`PreviewBackend`, `run_self_check`, `render_snapshots`). 이 단계에서는 앱 창에 연결하지 않는다(독립 위젯).
- 자동 시험: `tests/test_qt_agent_connection.py`(오프스크린 Qt, 가짜 백엔드와 가짜 서버 프로세스. 실제 하위 프로세스·설치·네트워크 없음. `subprocess.Popen`을 막고 실행한다).
- 화면 검수: `python -m schedule_helper.qt_agent_connection <폴더>`가 `widget.grab()` PNG를 저장한다(기본 폭과 760px). 전체 화면 캡처는 쓰지 않는다.

**공통 시작 상태:** LOCALAPPDATA·APPDATA·USERPROFILE·HOME·CODEX_HOME은 임시 폴더. 설정 저장소는 메모리 가짜 또는 임시 `DesktopStore`. 백엔드는 `PreviewBackend`(호출 기록, 결과 주입).

| ID | 점검 | 조작 | 합격 기준 | 검증 |
|---|---|---|---|---|
| UI-01 상태 칩 | 카드 상태 5종 | 설치 없음 / Codex 로그인 파일 없음 / 설치됨·미등록 / 등록됨(경로 다름 포함) / 정책 차단 | 칩 `설치 안 됨` `로그인 필요` `연결 안 됨` `확인 필요`(등록됨, 도구 호출 기록 없음) `연결됨`(도구 호출 기록 있음) `회사 정책으로 사용할 수 없음`. 경로가 다른 등록은 `연결 안 됨`+`다시 등록`. 차단은 버튼 없음 | 합성 |
| UI-02 다음 행동 하나 | 강조 버튼 | 위 상태별 | 강조 버튼은 카드마다 하나: `설치하고 연결` / `로그인하기` / `연결하기` / `다시 등록` / `연결 확인하기`(확인 필요) / `Claude 열기`·`ChatGPT 열기`(연결됨). 연결됨 카드에는 `연결 안내`(마법사의 연결됨 요약)가 더해진다. `다시 등록`·`연결 해제`는 등록된 뒤에만 | 합성 |
| UI-03 마지막 사용 | `agent.last_tool_call`, `agent.last_client` | claude-ai, claude-code, codex-mcp-client, 모르는 이름, 자체 점검 이름 / 도구 호출 없이 initialize만 | 도구 호출 기록은 이름에 맞는 카드에만 `마지막 사용 오늘 HH:MM`(어제/날짜 형식 포함). initialize만 있으면 `오늘 HH:MM에 업무 비서를 불러왔지만 아직 사용 기록 없음`. 모르는 이름·자체 점검 이름은 어느 카드에도 없음. 기록 없으면 `아직 사용 기록 없음` | 합성 |
| UI-04 추천 | 추천 카드 | 둘 다 없음 / Codex만 / 둘 다 / Claude 차단 | 설치된 쪽 먼저, 없으면 Claude, Claude가 막히면 Codex. 추천 카드에 테두리 강조와 `추천` 표시 | 합성 |
| UI-05 연결 해제 | 확인 | `연결 해제` → 취소 / 해제 | 페이지 안에서 `해제할까요? [해제][취소]`로 바뀐다. 취소하면 아무것도 지우지 않는다. 해제하면 `unregister`가 한 번 불리고 `connection_changed` | 합성 |
| UI-06 승인 방식 | `agent.codex_approval` | 기본 / `매번 확인` 선택 / 같은 값 다시 | 기본 `approve`. 선택은 설정에 저장되고 다시 열어도 유지. Codex가 등록돼 있으면 `register(codex, toml, <값>)`로 다시 등록하고 `connection_changed`, 등록 안 됐으면 저장만 | 합성+임시 DB |
| UI-07 예시·복사 | 예시 3개 | 각 `복사` | 클립보드에 문장(공문 예시는 괄호 없이). 버튼이 잠깐 `복사됨` | 합성 |
| UI-08 점검·보고 | `연결 점검`, `문제 보고 복사` | 정상/실패 점검, 점검이 `agent.last_client`를 자체 점검 이름으로 덮어씀 | 결과 문구 표시, 덮어쓴 값은 원래 값으로 복원. 보고는 `setup_report()` 결과를 클립보드로. 보고는 창을 열 때의 감지 값 대신 Codex 설정 파일을 **다시 읽고**(경로·`CODEX_HOME`·수정 시각·판정 사유·다른 서버 이름만·우리 항목 원문) `agent.last_client`·`agent.last_tool_call`을 함께 적는다(UI-35) | 합성 |
| UI-09 막히지 않는 UI | 느린 감지 | 감지가 끝날 때까지 기다리는 백엔드 + 표시 | `show()`가 바로 돌아오고 `확인 중`, 새로 확인 버튼 비활성. 끝나면 카드 갱신. 감지 실패는 문구+재시도 | 합성(스레드) |
| UI-10 요약 | `status_summary()` | 없음 / Claude / 둘 다 / 둘 다 차단 | `연결 안 됨` / 등록만 있으면 `연결 확인 필요` / 도구 호출이 있으면 `Claude 연결됨` / `Claude·ChatGPT(Codex) 연결됨` / `사용할 수 없음`, 처음에는 `확인 중`. 바뀔 때 `summary_changed` | 합성 |
| UI-11 시작 단계 | 이미 끝난 단계 건너뛰기 | 설치 안 됨 / 설치만 / Codex 로그인됨 / 등록됨 / 경로 다름 | 설치 → 로그인 → 등록 → 확인 중 첫 미완료 단계에서 시작. 앞 단계는 ✓. Claude는 로그인 감지가 없으므로 설치만 된 경우 로그인 단계에서 시작 | 합성 |
| UI-12 설치 대안 Claude | ①~④ | 자동 설치(winget) 실패(종료 0x8A150011) → ② 시간 초과 → ③ Store → ④ 안내 | ①이 `실패`+짧은 사유, 다음 줄이 강조 `진행`. ② 후 ③ 강조. ③은 Store URI를 연다, ④는 `https://claude.com/download`를 열고 번호 안내 3줄 | 합성 |
| UI-13 설치 대안 Codex | ①~④ | ① 실패 → ② `msstore` 단계 실패 → ③ → ④ | ② 단계는 install step 2(`9PLM9XGG6VKS`), ④는 `https://chatgpt.com/download` | 합성 |
| UI-14 설치 판정 | 설치 뒤 확인 | 종료 코드 0이지만 앱을 못 찾음 / winget 없음 | 앞은 `실패`(실행 파일 못 찾음)로 다음 대안, 뒤는 winget 줄을 처음부터 실패로 두고 자동 실행 안 함(Claude ②는 winget 없이 가능) | 합성 |
| UI-15 밖에서 설치 | 감지 폴링·`설치했어요` | 설치 전 폴링 / 설치 후 폴링 / 버튼 | 폴링이 설치를 알아차리면 로그인 단계로. 버튼은 아직이면 안내 문구. 설치 중에는 폴링하지 않음 | 합성 |
| UI-16 취소 | 진행 중 취소 | `설치 취소` / 창 닫기 | 취소 이벤트로 하위 프로세스를 끝내고(`agent_registration._run`이 프로세스 트리 종료) 줄이 `실패(취소했습니다)`, 다음 대안 강조. 창 닫기도 같은 신호 | 합성(스레드)+`_run` 단위 |
| UI-17 로그인 | 안내·감지 | Claude / Codex | 창을 연다(한 번). 문구: 로그인, Codex는 `앱에서 Codex를 선택하세요`. `로그인 했어요`로 진행. Codex는 `auth.json`이 생기면 자동 진행, Claude는 자동 진행 없음 | 합성 |
| UI-18 Claude 등록 | 재시작 → 등록 → 재실행 → 설정 재확인 | 실행 중: `다시 시작하고 연결` / 정상 종료가 안 됨 / 강제 종료도 안 됨 / 재실행 뒤 항목이 사라짐 / 실행 중 아님 | 버튼 한 번이 확인이다(안내문에 "보내지 않은 메시지는 사라질 수 있다"). 순서 quit(정상, 3초) → 안 되면 두 번째 확인 없이 quit(강제, 종료까지 최대 15초) → register(json) → launch → 5초 뒤 설정 파일을 다시 읽어 항목이 있으면 확인 단계로. 강제도 실패하면 이유 문구와 함께 다음 방법(.mcpb)이 강조되고 register 호출 0회. 재실행 뒤 항목이 없으면(Claude가 설정을 덮어씀) 첫 방법을 실패로 표시하고 다음 방법. 설정을 읽지 못하면(None) 막지 않음. 실행 중이 아니면 종료 없이 등록 | 합성 |
| UI-28 확인 단계 보조 신호 | Claude 로그 | `%LOCALAPPDATA%\Claude\logs\mcp-server-schedule-helper.log`(없으면 APPDATA)의 끝부분에 마법사 시작 뒤의 `Server started and connected successfully` | 읽기 전용. 있으면 대기 문구가 `Claude가 업무 비서를 불러왔습니다 — 이제 대화창에서 말해 보세요`로 바뀌지만 단계 완료는 `agent.last_tool_call`(실제 도구 호출)만 | 합성 |
| UI-29 포터블·끊긴 경로 | 앱 시작 복구와 안내 | 포터블 빌드 / 등록된 exe가 사라짐 / Claude 실행 중 경로 복구 | 포터블(frozen이고 `%LOCALAPPDATA%\Programs\ScheduleHelperPython` 밖)이면 한 줄 안내가 보인다. 등록된 exe가 없으면 칩 `연결 끊김`, 이유 문구, `다시 등록`과 `연결 해제`가 보인다. Claude가 실행 중이라 경로를 못 고쳤으면 카드에 `Claude를 다시 시작하면 새 위치로 연결됩니다` | 합성 |
| UI-19 Claude 대안 | ②③ 확장·직접 | JSON 실패(파일 깨짐) → ② → ③ | ①이 `실패`+사유, ②가 강조. ② `.mcpb`를 만들고 폴더를 열고 `설정 > 데스크톱 앱 > 확장 프로그램 관리 > 고급 설정 > 확장 설치…` 안내와 경로 복사. ③ 병합된 JSON 전체 복사·폴더 열기. `등록했어요`로 확인 단계. **Claude Code CLI는 Desktop 대안으로 나오지 않는다**(`claude_code` 대상일 때만) | 합성 |
| UI-20 Codex 등록 | ①~④ | toml 실패 → command 실패 → 값 보기 → TOML | 이름·명령·인수 복사 버튼(3개), TOML 블록 전체 복사·폴더 열기. 승인 방식 선택이 등록 호출에 전달(`prompt`). ③ `값 보기`는 `codex://settings/connections`도 연다(열림 여부는 자동 확인 불가: 글 안내를 함께 둔다). 확인 단계 문구에 `완전히 종료` | 합성 |
| UI-21 정책 차단 | 회사 PC | 둘 다 0 / JSON만 0 | 둘 다 0이면 정책 문구만(단계 표시줄·버튼 없음, 닫기만), 설치·등록 호출 0회. JSON만 0이면 ①을 `실패(회사 정책)`로 두고 ②부터 | 합성 |
| UI-22 자체 점검 | `run_self_check` | 정상 / 빈 도구 목록 / 오류 응답 / 무응답 / 즉시 종료 / exe 없음 / DB 없음 | 정상은 `initialize`→`initialized`→`tools/list`를 보내고 도구 목록이 비어 있지 않으면 `정상`(개수는 비교하지 않음: 서버와 점검이 같은 exe라 개수 차이는 개발 실수뿐이며, RC73에서 19 대 15로 모든 PC가 실패. 목록 일치는 `test_mcp_server`가 지킴). 그 밖에는 사유 코드(`tools` `protocol` `timeout` `exited` `exe_missing` `db_missing`)와 한국어 안내. 10초 제한, 프로세스는 항상 정리 | 가짜 프로세스 |
| UI-23 확인 대기 | `agent.last_tool_call`, `agent.last_client` | 마법사 시작 전 기록 / 다른 AI / 자체 점검 이름 / 일치 / initialize만 / 시간대가 다른(+09:00)·시간대 없는 기록 | **도구 호출**(`agent.last_tool_call`)이 마법사 시작보다 새롭고 같은 AI 계열일 때만 성공(→ 사용법, `verified` 신호). initialize(`agent.last_client`)만으로는 완료하지 않고 대기 문구가 `…불러왔습니다 — 이제 …`로 바뀐다. 시각은 문자열이 아니라 UTC 기준 aware datetime으로 비교(시간대 없는 값은 UTC). 자체 점검이 덮어쓴 값은 복원. 자체 점검 실패 시 대기하지 않고 `다시 점검` | 합성 |
| UI-24 3분 | 시간 초과 | 클록을 3분 넘김 / initialize만 있었음 / Codex 설정에서 항목이 사라짐 | 점검표 4개(완전 재시작·로그인·**Codex 화면(일반 ChatGPT 대화창이 아님)**·허용 창)와 `다른 등록 방법 보기`(다음 대안 강조) / `계속 기다리기`. initialize만 있었으면 `앱이 업무 비서를 불러오기는 했습니다 … Codex 화면에서 전송했는지 확인하세요`. 시간 초과 때 Codex 설정을 다시 읽어 항목이 없으면 UI-31 화면 | 합성 |
| UI-25 시험 대화 | Claude / Codex | 버튼 | Claude는 `claude://claude.ai/new?q=<퍼센트 인코딩 "업무 비서 연결 확인해줘. 오늘 할 일 보여줘">`을 연다. Codex는 `codex://new?prompt=<퍼센트 인코딩 같은 문장>`을 열고(앱의 Codex 화면에 문장이 들어간 새 대화) 문장을 클립보드에도 복사한다. 안내문 `ChatGPT 앱의 Codex 화면에 시험 문장이 들어가 있습니다. 전송을 누르세요. (일반 ChatGPT 대화창에서는 업무 비서를 쓸 수 없습니다.)`. 링크를 못 열면 앱을 직접 열고 `붙여 넣고 전송` 안내. 링크를 연 5초 뒤 Codex 설정을 다시 읽는다(UI-31) | 합성 |
| UI-26 사용법·공통 | 마지막 단계와 모든 단계 | `완료`, 모든 단계에서 `문제 보고 복사`, `나중에`, 닫은 뒤 늦은 결과 | 예시 3개 복사, `완료`는 accept. 보고는 모든 단계에서 복사. `나중에`는 등록·설치 호출 없이 닫고 타이머 정지. 닫은 뒤 도착한 결과는 무시. 모든 행동이 `agent_setup.log`로 가는 `Backend.log`에 남음 | 합성 |
| UI-27 화면 | 레이아웃 | `render_snapshots`, 기본 폭과 760px | 글자 잘림·겹침 없음(목업 1·2번과 같은 구성). 760px에서는 카드가 세로로 쌓임 | 눈으로 확인 |
| UI-30 Codex 등록 전 재시작 | 앱이 실행 중일 때 | 감지에서 `running`(ChatGPT.exe, 패키지 OpenAI.Codex) 또는 로그인 단계에서 우리가 앱을 연 경우 / 정상 종료 실패 / 강제 종료 실패 / 실행 중 아님 | 버튼이 `다시 시작하고 연결`(안내문: 앱은 시작할 때 설정을 읽고 실행 중에 파일을 다시 쓰기도 함, 보내지 않은 입력은 사라질 수 있음). 순서 quit_codex(정상 3초) → 안 되면 강제(두 번째 질문 없음) → 등록 → 앱 실행 → 5초 뒤 설정 다시 읽기 → 확인 단계. 종료 실패면 사유와 다음 방법. 실행 중이 아니면 종료·실행 없이 등록만 하고 확인 단계(앱은 시험 링크가 연다) | 합성 |
| UI-31 항목 사라짐 | 실행 5초 뒤 / 시험 링크 5초 뒤 / 3분 시간 초과 | 설정 다시 읽기에서 우리 항목 없음 / 읽을 수 없음(None) | 없음이면 등록 단계로 돌아와 `ChatGPT 앱이 설정 파일을 다시 써서 연결 항목이 사라졌습니다`와 [ChatGPT 앱 종료 후 다시 등록](종료 → 등록 → 실행 → 다시 읽기)·[직접 등록 안내](`codex://settings/connections`를 열고 ③ 값 복사). 등록 완료 표시는 취소. 읽을 수 없음(손상·잠금)은 사라짐으로 보지 않는다 | 합성 |
| UI-32 도구 호출 기록 | `mcp_server` | initialize / tools/list / 도구 성공 / 도구 실패·알 수 없는 도구 / 자체 점검 이름 / DB 없음 | 성공한 `tools/call`마다 `agent.last_tool_call`에 {name, version, tool, at(UTC)}. initialize·tools/list·실패·자체 점검 이름은 기록 없음. DB가 없으면 아무것도 만들지 않음 | 합성 |
| UI-33 제목줄 칩 | `agent_notice.connection_state` | 도구 호출 14일 안 / initialize만 14일 안 / 둘 다 14일 밖 / 시간대·미래 시각 | 도구 호출이 있으면 `● Claude 연결됨`(연결됨 표시). initialize만 있으면 `Claude 불러옴 · 사용 전`(연결됨 아님). 14일이 지났거나 하루 넘게 미래면 `AI 연결 안 됨`. 도구 호출이 만료되고 initialize가 최근이면 불러옴. 업데이트 직후에는 도구 호출 기록이 없으므로 다음 호출 전까지 `불러옴` | 합성 |
| UI-34 Codex 열기·사용법 | 카드 `ChatGPT 열기`, 사용법 단계 | 클릭 | 카드는 `codex://new`(앱의 새 Codex 대화), 사용법의 각 예시는 `Codex에서 열기`로 `codex://new?prompt=<예시>`. 안내문에 `일반 ChatGPT 대화창에서는 업무 비서를 쓸 수 없습니다` | 합성 |
| RO-01 다시 열기: 연결됨 | 도구 호출 기록이 있고 등록 항목이 현재 exe를 가리킴(Claude·Codex, 앱 실행 중/아님) | 카드 `연결 안내` 또는 `연결 안내 다시 보기` | 마법사가 `연결됨 요약`으로 열린다. 단계 표시줄 ①~⑤ 모두 ✓, `AI에 연결되어 있습니다. 마지막 사용 오늘 HH:MM`, 버튼 `시험 다시 하기` `사용법 보기` `닫기`(`나중에` 없음). 자체 점검·재시작 문구·등록·종료·실행 호출 0회 | 합성 |
| RO-02 요약의 버튼 | 위 상태 | `사용법 보기` / `시험 다시 하기` / `닫기` | 사용법 단계(첫 연결의 성공 화면과 같음). 시험은 확인 단계로 가서 마법사가 열린 뒤의 **새** 도구 호출만 인정(옛 기록·다른 AI는 무시), 성공하면 사용법. 닫기는 accept | 합성 |
| RO-03 다시 열기: 등록만 됨 | 등록됨, 도구 호출 없음(initialize만 있어도 같음) | 카드 `연결 확인하기` 또는 안내 | 확인 단계로 바로 열린다. ①~③ ✓, 첫 연결 직후 화면과 문구·버튼이 같다(`먼저 업무 비서 쪽을 점검하고…`, `시험 대화 열기`/`Codex에서 시험 문장 열기`). 자동 점검만 돈다 | 합성 |
| RO-04 재시작 문구 규칙 | 앱 실행 중 여부, 항목이 앱 시작보다 새것인지 | 실행 중+새 항목 / 실행 중+앱이 더 늦게 시작 / 실행 안 함 / 우리가 앱을 다시 시작한 직후 | 문구(`Claude를`/`ChatGPT 앱은` `완전히 종료했다가 다시 열어야 연결이 적용됩니다.`)는 **앱이 실행 중이고 설정 파일 수정 시각이 앱 시작 시각보다 늦을 때**(어느 한쪽을 모르면 말하는 쪽)에만 확인 단계에 붙는다. 앱이 꺼져 있거나 더 늦게 시작했거나 우리가 방금 다시 시작했으면 없다. 첫 연결과 다시 열기가 같은 규칙(`agent_registration.app_restart_needed`) | 합성 |
| RO-05 몰래 쓰지 않음 | 모든 열기 상태 | 등록됨/연결됨/경로 다름/항목 끊김 × 앱 실행 중/아님 | 열기만으로 `register` `quit` `launch` `install` 호출 0회. 경로가 다르거나 항목이 끊기면 등록 단계에서 시작해 버튼을 눌러야만 진행(앱 실행 중이면 `다시 시작하고 연결`) | 합성 |
| RO-06 카드와 마법사 | 카드 버튼 → 마법사 첫 화면 | 설치 안 됨 / 확인 필요 / 연결됨 `연결 안내` | 설치 단계 / 확인 단계 / 연결됨 요약. 머리글 `연결 안내 다시 보기`는 사용 중인 AI(최근 도구 호출) → 확인 필요 AI → 추천 AI 순으로 같은 마법사를 연다 | 합성 |
| RO-07 앱 재시작 | 새 `AgentConnectionPage`에 같은 설정·감지 | 확인 필요 / 연결됨 × 두 AI | 칩·상세 문구가 같다(상태는 설정의 `agent.last_tool_call`과 감지 결과에서만 나온다) | 합성 |
| RO-08 로그인 안내 | Claude 로그인 단계 | 설치만 된 Claude | `이미 로그인되어 있으면 바로 [로그인 했어요]를 누르세요.` | 합성 |
| RO-09 연결 해제 뒤 기록 | `agent.last_tool_call`·`agent.last_client` | 해제 확인 | 해제한 AI의 기록만 지운다(다른 AI 기록은 유지). 다시 등록해도 옛 기록 때문에 `연결됨`으로 보이지 않는다 | 합성 |
| RO-10 항목 끊김은 등록부터 | `registered`+`missing` | 마법사 열기 | 등록 단계에서 시작(카드의 `다시 등록`과 같다). 이전에는 확인 단계로 열렸다 | 합성 |
| UI-35 진단 보고 | `setup_report` | 파일 없음 / TOML 오류 / `[mcp_servers]` 없음 / 다른 서버만 / 등록됨 / `CODEX_HOME` 설정 | 항목마다 판정 사유(`file_missing` `toml_error`(줄 번호 포함) `no_mcp_servers` `entry_absent` `registered`), 읽은 경로, `CODEX_HOME`(없으면 `설정 안 됨`), 파일 크기·수정 시각, 다른 서버는 이름만, 우리 항목은 원문 블록, `agent.last_client`·`agent.last_tool_call`. 다른 항목의 값(토큰 등)과 홈 경로는 나오지 않음. 넘겨준 감지 값이 낡았을 수 있다는 문구 | 합성 |

**실행 순서:** RO-01~10(다시 열기)은 UI-11 뒤 어느 때나. UI-11 → UI-12~16(설치) → UI-17(로그인) → UI-18~21·UI-30·UI-31(등록) → UI-22~25·UI-32(확인) → UI-26·UI-33~35. UI-27은 마지막.

**미검증으로 남길 것(실기):** 실제 winget·공식 설치 파일·Store 설치, Claude Desktop 종료와 재실행(`quit_claude_desktop`, `launch_claude_desktop`), Appx `shell:AppsFolder` 실행, `.mcpb` 설치, 실제 AI 앱에서의 도구 호출과 `claude://` 딥링크, 회사 정책 PC, 실제 `ScheduleHelper.exe --mcp`로 한 자체 점검(시험은 가짜 프로세스).

## 결정 기록

- **자체 점검이 `agent.last_client`를 덮어쓴다.** 서버(`mcp_server._remember_client`)는 접속한 모든 클라이언트를 기록하므로 점검이 `schedule-helper-selfcheck`로 실제 마지막 사용 기록을 덮는다. 서버 파일은 이 단계에서 고치지 않으므로 화면 쪽에서 점검 전 값을 저장했다가 점검 뒤 되돌린다(스레드가 아닌 Qt 스레드에서). 서버가 `schedule-helper-` 이름은 기록하지 않게 하면 이 복원은 필요 없다.
- **Claude는 로그인 감지가 없다.** 설치만 된 Claude는 항상 로그인 단계에서 `로그인 했어요`를 기다린다(설계 §4.4). 등록돼 있으면 로그인 단계를 건너뛴다.
- **취소**: `agent_registration._run`·`run_install`에 `cancel`(threading.Event) 매개변수를 더했다(기본값 None, 기존 동작 불변). 취소하면 프로세스 트리를 끝내고 `InstallResult.cancelled`를 돌려준다.
- **자동 실행은 ①만.** 실패 뒤 다음 대안은 강조 버튼으로만 보여 주고 자동으로 돌리지 않는다. 다른 줄은 언제든 눌러 다시 시도할 수 있다.
- **`다시 등록`** 은 그 AI 앱(Claude Desktop·ChatGPT 앱)이 실행 중이면 재시작 확인이 필요하므로 페이지에서 바로 쓰지 않고 안내 창을 `start_step=등록`으로 연다(RC56부터 Codex도 같다. 이전에는 Codex를 실행 중에도 확인 없이 바로 썼다). 실행 중이 아니면 바로 등록한다.

## ChatGPT(Codex) 연결 흐름 수정 (RC55, 실사용 시험 실패 뒤)

**실사용 결과(RC54):** 등록과 자체 점검은 통과했고 시험 문장을 ChatGPT 앱에 붙여 넣었지만 일반 ChatGPT **대화 모드** 답변("업무 비서 플러그인 검색 결과 없음 …")이 나왔다. 그런데 연결 확인은 `last_client seen`으로 통과했고, 약 1분 뒤 진단은 `registered=False`였다.

**원인과 조치**
1. **로컬 stdio MCP는 앱의 Codex 화면에서만 동작한다**(ChatGPT 대화는 원격 MCP만 연결). 시험 문장을 붙여 넣을 곳이 일반 대화창이면 도구가 없다. → 시험은 `codex://new?prompt=<문장>`으로 Codex 새 대화에 문장을 채워 열고(앱 `app.asar`의 URL 처리: host `new` 또는 `threads/new`, 쿼리는 `prompt`만 허용), 안내문과 점검표에 "일반 ChatGPT 대화창에서는 쓸 수 없다"를 적는다. 복사는 대체 수단으로 남긴다.
2. **확인이 거짓 양성이었다.** Codex 앱은 시작할 때 설정된 모든 MCP 서버에 연결(initialize)하므로 `agent.last_client`만으로는 도구를 쓴 것이 아니다. → 서버가 성공한 도구 호출마다 `agent.last_tool_call`(클라이언트 이름·도구·UTC 시각)을 기록하고, 마법사 확인 단계는 마법사 시작보다 새 **도구 호출**만 성공으로 본다. initialize는 "불러옴"(중간 상태)으로만 표시한다(마법사 문구, 카드, 제목줄 칩).
3. **"항목이 사라짐" 진단.** `app.asar`(OpenAI.Codex 26.1201.5006, 읽기 전용 검사)에서 확인한 사실: 앱은 `process.env.CODEX_HOME ?? os.homedir()\.codex`의 `config.toml`을 읽는다(우리와 같은 경로·같은 규칙: 경로 불일치는 아님). 앱 코드가 이 파일에 쓰는 곳은 (a) 기존 텍스트에 `notify`를 끼워 넣는 쪽(원문 보존), (b) 데스크톱 설정(`[desktop]`)·플러그인·마켓플레이스 항목을 앱 서버의 설정 API로 쓰는 쪽, (c) Cowork 이전 시 `mcp_servers`에 항목을 **추가**하는 쪽이다. 우리 항목을 지우는 코드는 찾지 못했다. 이 PC의 실제 `config.toml`(읽기만 함)은 우리 등록 뒤 앱이 `[marketplaces.*]`·`[plugins.*]`를 더 쓴 뒤에도 `[mcp_servers.schedule-helper]`가 남아 있었다. 따라서 가장 유력한 설명은 다음이다. **진단 보고가 마법사를 연 시점의 감지 값(등록 전 `registered=False`, `running=False`)을 그대로 출력했다**(`Backend.report(self.detection)`). 실제 삭제를 확정할 수 없으므로 방어도 넣었다: 앱이 실행 중이면 닫고 쓴 뒤 다시 열고(UI-30), 5초 뒤·시험 링크 5초 뒤·시간 초과 때 파일을 다시 읽어 사라졌으면 안내한다(UI-31). 진단 보고는 항상 파일을 새로 읽어 사유를 적는다(UI-35).
4. **`codex://settings/connections`는 존재하는 설정 구역 이름이지만**, 앱 코드상 원격 연결(SSH·기기) 쪽 구역으로 보이며 MCP 서버 화면이 맞는지는 자동으로 확인할 수 없다. 그래서 수동 안내(③ 값 복사)의 글 설명을 함께 둔다. 알 수 없는 구역 이름은 설정 첫 화면을 연다.

**제목줄 칩 규칙:** 도구 호출이 14일 안이면 `● {AI} 연결됨`, 도구 호출 없이 initialize만 14일 안이면 `{AI} 불러옴 · 사용 전`(연결됨 아님), 그 밖에는 `AI 연결 안 됨`. 14일은 `agent_notice.CONNECTED_DAYS`. 업데이트 직후 이미 쓰던 사용자는 첫 도구 호출 전까지 `불러옴`으로 보인다. AI 변경 알림의 이름(`Claude가 2건 등록함`)은 도구 호출 기록의 이름을 먼저 쓴다.

**안 한 것:** 설정 파일을 앱이 지켜보는 동안 반복 확인하거나(감시) 앱 설정 DB를 건드리는 일. 실제 ChatGPT 앱은 이 작업 중 종료·실행하지 않았다(종료·실행 도우미는 가짜 프로세스 목록으로만 시험).

## 첫 연결과 다시 열기의 차이 (RC56, 사용자 보고 "처음과 닫았다 다시 열었을 때 과정이 다르다")

| # | 차이(수정 전) | 분류 | 조치 |
|---|---|---|---|
| 1 | 다시 열면 이미 연결·사용한 AI도 확인 단계로 열려 새 도구 호출을 또 요구했다 | 혼란 | 연결됨 요약(RO-01), `시험 다시 하기`는 요청할 때만 |
| 2 | Codex는 확인 단계 문구에 `완전히 종료했다가 다시 열어야…`가 항상 붙었다(앱이 꺼져 있어도, 우리가 막 다시 시작한 뒤에도) | 혼란 | 규칙 하나로(RO-04), Claude도 같은 규칙 |
| 3 | 카드는 등록만 돼도 `연결됨`+`열기`, 마법사는 `확인 전`, 제목줄 칩은 `AI 연결 안 됨`/`불러옴 · 사용 전` | 혼란 | 카드 칩 `확인 필요`+`연결 확인하기`, 요약 `연결 확인 필요` |
| 4 | `연결 안내 다시 보기`는 추천 AI(설치된 쪽 먼저=Claude)를 열어 Codex를 연결한 사용자가 엉뚱한 마법사를 봄 | 버그 | `guide_target` |
| 5 | Codex `다시 등록`은 ChatGPT 앱이 실행 중이어도 확인 없이 `config.toml`을 바로 씀(Claude는 마법사로) | 버그 | 둘 다 마법사의 재시작 확인으로 |
| 6 | 항목이 끊긴(exe 없음) 등록은 카드는 `다시 등록`인데 마법사는 확인 단계로 열림 | 버그 | 등록 단계로 |
| 7 | 연결 해제 뒤 옛 `last_tool_call`이 남아 다시 등록만 해도 `마지막 사용`이 보임 | 버그 | 해제 때 그 AI 기록 삭제 |
| 8 | 확인 단계는 열기 전의 도구 호출을 무시(마법사 시작 시각 이후만) | 의도(거짓 양성 방지) | 유지. 요약의 `시험 다시 하기`도 같은 규칙 |
| 9 | 단계 표시줄은 열 때 `done_steps`로 ①~③ ✓ (첫 연결 직후와 같음) | 의도 | 유지, 요약은 ①~⑤ ✓ |
| 10 | Claude는 로그인 감지가 없어 미등록이면 로그인 단계가 항상 먼저 | 의도(설계 §4.4) | 안내 한 줄 추가(RO-08) |
| 11 | 열기만으로 등록·종료·재시작하지 않음 | 의도 | 시험으로 고정(RO-05) |
| 12 | 연결 점검·자체 점검이 `agent.last_client`를 덮어씀 | 의도 | 기존 복원 규칙 유지 |

## 실행 기록

| 일시 | 환경 | 명령 | 결과 |
|---|---|---|---|
| 2026-12-08 | Windows 11, py312direct, 임시 LOCALAPPDATA/APPDATA/USERPROFILE/HOME/CODEX_HOME, 오프스크린 | `python -m unittest tests.test_qt_agent_connection tests.test_agent_registration` | 121개 통과(M3 66 + M2 55) |
| 2026-12-08 | 같음, `QT_QPA_FONTDIR=C:\Windows\Fonts` | `python -m schedule_helper.qt_agent_connection <폴더>` | PNG 14장 저장. 기본 폭·760px에서 잘림·겹침 없음 확인 |
| 2026-12-08 | 같음 | `python -m windows_python.test_suite` | 125개 모듈, 1378개 시험, 실패·오류 0, 건너뜀 2 |
| 2026-12-08 | 같음, 수정 3건(재시작 흐름·로그 신호·포터블 복구) 뒤 | `python -m unittest discover -s tests -p test_qt_agent_connection.py` / `test_agent_registration.py` | 74개 / 66개 통과. 새 시험: 정상 종료 실패 → 강제 → 성공, 강제 실패 → 문구와 다음 방법, 재실행 뒤 항목 없음 → 다음 방법, 설정 읽기 실패는 통과, 5초 지연 재확인, 로그 신호 문구, 포터블 한 줄, 끊긴 경로 카드, 재시작 안내, `repair_on_start` 6개, 로그 신호·항목 확인·강제 종료 대기 4개 |
| 2026-12-08 | 같음 | `python -m windows_python.test_suite` | 모듈 85개 실행, `Ran` 합계 976개(M5 961), 실패·오류 0 |


**남은 경우(문서화):** 포터블 폴더를 지운 뒤 앱을 다시 실행하지 않으면 등록 항목이 없는 exe를 가리킨 채 남는다. 이때 Claude는 서버 오류를 보여 준다. 복구는 (1) 다른 사본이나 새 위치의 앱을 한 번 실행하면 앱 시작 때 `repair_on_start`가 고친다(Claude가 실행 중이면 설정 파일은 건드리지 않고 AI 연결 화면이 `Claude를 다시 시작하면 …`을 보여 준다), (2) 삭제 전에 AI 연결 화면의 `연결 해제`를 누르면 깔끔하다. 앱을 다시 실행할 수 없으면 사용자가 Claude 설정의 `schedule-helper` 항목을 직접 지워야 한다. 설치 버전은 제거 프로그램이 `--mcp-unregister`로 지운다.
**수정 사항 3 한계:** 설치본과 포터블을 번갈아 실행하면 항목이 마지막으로 실행한 쪽을 가리킨다(다른 ScheduleHelper exe를 항상 현재 exe로 바꾸는 사양). Claude Desktop JSON의 자동 복구는 Claude가 실행 중이 아닐 때만 한다.

**RC55 Codex 흐름 수정 실행 기록 (2026-12-08):**

| 환경 | 명령 | 결과 |
|---|---|---|
| py312direct, 임시 LOCALAPPDATA/APPDATA/USERPROFILE/CODEX_HOME, 오프스크린 | `python -m unittest discover -s tests -p test_qt_agent_connection.py` | 95개 통과(새 시험: 딥링크 인코딩, 복사 대체, initialize만으로는 미완료, 시작 뒤 도구 호출로 완료, 시작 전·다른 AI·시간대 다른 기록 무시, 항목 사라짐 감지와 다시 등록, 종료 실패, 카드·사용법 링크) |
| 같음 | `test_agent_registration.py` / `test_mcp_server.py` / `test_mcp_ui_removal.py` | 77개 / 58개 / 23개 통과 |
| 실제 `codex exec`(번들 codex.exe 0.174.0-alpha.17), 임시 CODEX_HOME(auth.json 복사본은 끝난 뒤 삭제)와 임시 DB, 서버는 py312direct + `schedule_helper_app.py --mcp --db` | `codex exec -s read-only "…today_briefing 호출…"` | 도구 호출 성공. 설정값: `agent.last_client` = codex-mcp-client 0.174.0-alpha.17(initialize), `agent.last_tool_call` = codex-mcp-client … tool=today_briefing(약 6초 뒤). 진짜 `~/.codex`는 쓰지 않음 |
| 같음 | `python -m windows_python.test_suite` | 전체 87개 모듈 모두 OK(종료 코드 0), 시험 1014개 이상(Ran 합계), 실패·오류 0 |
| 같음 | `python -m windows_python.smoke <임시>` / `verify_workspace_reset <빈 임시> seed` | smoke: `PASS Qt paste, inbox keep, manual registration, agent notice and undo, sample seed`(종료 0) / verify_workspace_reset seed: 고정 자료 준비 완료(종료 0) |
| 같음 | `windows_python.placement_smoke` | 실행하지 않음: 설치된 ScheduleHelper 오버레이가 화면에 있는 이 PC에서는 RC53도 똑같이 실패하는 것으로 알려져 있음 |

**미검증(실기):** 실제 ChatGPT 앱에서 `codex://new?prompt=` 가 문장을 채운 Codex 화면을 여는지(이전 시험에서는 열렸음), `codex://settings/connections`가 보여 주는 화면, 앱이 실행 중일 때 우리 항목을 실제로 지우는 경로(재현 못 함), 실제 앱 종료·재실행(`quit_codex_app`, `launch_codex_app`).

**RC56 첫 연결/다시 열기 일치 실행 기록 (2026-12-09):**

| 환경 | 명령 | 결과 |
|---|---|---|
| py312direct, 임시 LOCALAPPDATA/APPDATA/USERPROFILE/HOME/CODEX_HOME, 오프스크린(`QT_QPA_FONTDIR=C:\Windows\Fonts`), 가짜 백엔드 | 재현 스크립트(첫 연결 a·중간에 닫음 b·성공 뒤 c·앱 재시작 d·앱 실행 여부 e × Claude·Codex, `widget.grab`) | 수정 전 차이 12건 확인(위 표). 수정 뒤 같은 절차로 연결됨 요약·확인 단계·카드가 위 기대와 일치 |
| 같음 | `python -m unittest tests.test_qt_agent_connection` | 112개 통과(새 시험 RO-01~10 14개 + 기대가 바뀐 기존 시험 9개 수정) |
| 같음 | `python -m windows_python.test_suite` | 종료 코드 0, 실패·오류 0 (`Ran` 합계 1031) |
| 같음 | `python -m windows_python.smoke <임시>` / `verify_workspace_reset <빈 임시> seed` | 둘 다 통과(종료 0) |
| 같음 | `windows_python.placement_smoke` | 실행하지 않음(설치된 ScheduleHelper 오버레이가 화면에 있는 이 PC에서 알려진 실패) |

**미검증(실기):** 실제 프로세스 시작 시각(`Win32_Process.CreationDate`)과 설정 파일 수정 시각 비교(`app_restart_needed`)는 가짜 시각으로만 시험했다. 실제 ChatGPT·Claude 앱은 실행·종료하지 않았다.

## RC59 연결 화면·첫 실행·문구 수정 (UI 감사 UA-10·13·13a·14·15·17·24·33~36)

| 항목 | 시험(자동) | 결과 |
|---|---|---|
| UA-10 마법사가 화면보다 큼 | `test_rc59_connect.WizardFitTests`: 가용 영역 910×512에서 Codex 직접 편집 단계(가장 긴 쪽)와 모든 단계의 높이 ≤ 472, 단계 표시줄·`문제 보고 복사`·`나중에` 버튼이 창 안, 넉넉한 화면은 680×640 유지 | 통과. 본문만 스크롤(`window_fit.fit_to_available`, 표시될 때도 한 번 더 맞춤) |
| UA-13 카드 상태와 버튼 | `CardStateTests`: 경로가 달라진 카드는 칩 `다시 등록 필요`, 기본 버튼 `다시 등록`, 보조 버튼 `등록 지우기`(확인 문구도 다름). 등록 안 된 카드는 `연결 해제` 없음. 연결됨은 `연결 해제` 그대로 | 통과 |
| UA-13a 승인 방식 | `ApprovalPlacementTests`: `ChatGPT(Codex)가 업무를 바꿀 때 묻기`가 Codex 카드 안, Codex가 없으면 숨김, 선택 쪽에 `✓` | 통과 |
| UA-15 개발자 용어 | `PlainFailureTests`: 단계 제목·설명·실패 이유에 config.toml·종료 코드·오류 코드·MCP 서버·winget·mcpb·claude mcp가 보이지 않고 `자세히`(접힘)와 문제 보고(log_lines)에만 있음. 직접 편집 코드 상자는 내용 높이로 맞춰 안쪽 스크롤 없음(UA-16) | 통과 |
| UA-14·17 첫 실행 | `test_rc59_lists.FirstRunTests`: 다시 열기는 저장된 `setup_step`과 상관없이 0쪽, 중단된 첫 실행은 이어가기 유지, 910×512에서 창 ≤ 472 높이와 이전/설정 완료/나중에 계속 버튼 보임, 안내 창 820×640도 맞춤. 쪽 본문은 스크롤 영역. Aero 스타일의 빈 띠(UA-18)는 Modern 스타일로 없앰 | 통과 |
| UA-24 오른쪽 클릭 | `ListMenuTests`: 미처리 자료함(원본 보기·처리 화면 열기(직접 등록)·처리 제외 / 제외함: 원본 보기·제외 취소·영구 삭제…, 처리 제외와 영구 삭제는 기존 확인 창), 확인함(대기 재확인: 계속 대기·이전 상태 복귀·완료, 준비 알림 제안: 확인…·제외, 그 밖: 열기). 업무 행은 기존 업무 메뉴 유지 | 통과 |
| UA-33~36 옛 문구 | `WordingTests`: 구독 사용량·분석 응답·분석을 마친·AI 분석 문구가 화면 문구에 남지 않음(`mcp_*.py`의 AI용 안내 제외) | 통과 |

**문구 변경:** `연결 안내 다시 보기`/`AI 연결 안내 열기` → `연결 안내`/`연결 안내 열기`, 카드 칩 `연결 안 됨`(경로 달라짐) → `다시 등록 필요`, 자동 설치(winget) → 자동 설치, `종료 코드`/`오류 코드` → 이유는 쉬운 말, 코드는 `자세히`, `설정 > MCP 서버 > 서버 추가` → `앱 설정 화면에서 직접 추가`(경로는 `자세히`), 음성 헬퍼 없음 → `이 PC에서는 음성 입력을 쓸 수 없습니다…`, 위험 영역 안내의 `구독 사용량도 쓰지 않습니다` 삭제, 받아쓰기 교정 오류의 `분석 응답이 저장되었습니다` 삭제, `자료 검토나 분석을 마친 뒤` → `자료를 확인한 뒤`, 이전 버전 제안 메모의 `AI 분석`을 `이전 버전`으로.

| 환경 | 명령 | 결과 |
|---|---|---|
| py312direct, 임시 LOCALAPPDATA/APPDATA/USERPROFILE/CODEX_HOME, 오프스크린(`QT_QPA_FONTDIR=C:\Windows\Fonts`), 가짜 백엔드, `widget.grab`만 사용 | 전후 캡처 스크립트(1240×760·900×760·1240×620 설정 › AI 연결, 910×512 가용 영역의 마법사 두 가지와 첫 실행) | 캡처 저장(scratchpad `rc59_connect`의 `before__*`/`after__*`) |
| 같음 | `python -m windows_python.test_suite` | 89개 모듈, `Ran` 합계 1118. 첫 실행에서 `test_mcp_server` 1개 실패(이전 제안 메모에서 `실패` 낱말 삭제 때문) → 낱말을 되살려 해당 모듈 77개 재실행 통과, 나머지 모듈은 첫 실행에서 모두 OK. `smoke <임시>`: `PASS Qt paste, inbox keep, manual registration, agent notice and undo, sample seed`(종료 0), `verify_workspace_reset <빈 임시> seed`: 고정 자료 준비 완료(종료 0), `test_packaged_smoke_strings` 12개 통과, `placement_smoke`는 실행하지 않음(설치된 오버레이가 화면에 있는 이 PC에서 알려진 실패) |

**미검증(실기):** 실제 Windows 화면 배율 150 %에서의 가용 영역 계산(`QScreen.availableGeometry`)은 910×512를 가정한 재정의(`window_fit.AVAILABLE_OVERRIDE`)로만 시험했다. 실제 ChatGPT·Claude 앱은 실행하지 않았다.
