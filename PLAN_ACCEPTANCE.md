# ScheduleHelper v2.0 설계 인수 대조표

[RC14 빠른 입력·실행 파일 검증](docs/qa/RC14-RESULTS.md) · [RC13 등록·연결 복구 검증](docs/qa/RC13-RESULTS.md) · [RC12 개발·검증 결과](docs/qa/RC12-RESULTS.md) · [RC11 Windows 직접 조작 결과와 남은 현장 시험](docs/qa/RC11-RESULTS.md) · [AT-01~32 순차·병렬 시험 계획](docs/qa/WINDOWS-HANDS-ON.md)

§11·AT-24의 붙여넣기 지시, 조건 인용의 합성 채점 및 AT-16 구독 진단에 대한 최신 재현과 검증 범위는 [Claude 검토 결함 결과](docs/qa/CLAUDE-DEFECT-RESULTS.md)에 기록했다.

Codex·Claude Code 연결 버튼, 진행 표시, 지원용 진단 복사와 공식 CLI 무자료 확인 범위는 [에이전트 연결 시험 기록](docs/qa/CLAUDE-21309-REGISTRATION.md)에 정리했다.

## 동기화 2단계: 본인 서버 중계·MCP와 PC 연결 (2026-12-17)

`server/`(FastAPI, Docker), `schedule_helper/sync_client.py`, 설정 '서버·휴대폰 연결'. 서버 시험 10건·클라이언트 4건·화면 7건 통과, tpl-win11 실제 화면에서 로컬 서버 연결·QR·동기화 확인. **미검증**: Docker 이미지 빌드, 실제 Linux 서버와 HTTPS 프록시. [시나리오와 결과](docs/qa/SYNC-PHASE2.md)

**AI 연결 OAuth (2026-12-25) 구현됨**: claude.ai·ChatGPT가 `/mcp` 주소와 아이디·비밀번호 승인으로 연결하는 인가 서버(`server/oauth.py`). 클라우드 시험 통과. **미검증**: 실제 HTTPS 서버에서 각 AI 앱 연결, Windows 실제 화면. [시나리오](docs/qa/SYNC-PHASE2.md)

## 동기화 1단계: 전역 ID·변경 기록·서버 없이 내보내기 (2026-12-15)

서버 연동·모바일 확장 구상(사용자 승인 D1~D5)의 1단계. 업무 한 건(`tasks`와 1:1 하위 표, 업무별 알림 설정)을 동기화 단위로 전역 ID·변경 기록(`sync_*` 표)·필드 단위 LWW 적용을 구현했다. 화면 변화와 서버는 없다. **구현됨**: `schedule_helper/sync_journal.py`, DesktopStore 열기 시 설치, 업무 초기화 범위 등록, 복원 후 generation 갱신. **검증**: Linux Python 3.13에서 `tests/test_sync_journal.py` 19건 통과(S1~S14), 전체 시험의 실패 목록은 변경 전과 동일(Windows 전용 125건, 새 실패 0건). **Windows 확인(2026-12-16, tpl-win11)**: 동기화 시험 46건 통과, 전체 회귀의 실패 2건은 동기화 전 커밋과 같은 단축키 표시 문제, 실제 업무 DB 사본 이관·앱 표시 정상. **1b(2026-12-16) 구현됨**: 분류·묶음·학사·반복·습관·알림함·허용 설정·PC가 계산한 14일 알림 예정 목록(`sync_alert_plan.py`), 시험 27건 추가 통과. [시나리오와 결과](docs/qa/SYNC-PHASE1.md)

## Windows RC25 Codex 등록과 배포 확인

배포 커밋 `35ac80b`에서 Windows Python 3.12 회귀 시험 789건이 모두 통과했다. 공식 Windows Codex 0.174.0으로 로컬 합성 응답 8건을 시험해 7건은 등록 응답을 판독했고 표시 제한 1건은 차단했다. Windows 설치본·포터블 기동과 패키지 UI 시험을 통과했다. 공개한 설치 EXE·포터블 ZIP·음성 ZIP을 다시 다운로드해 세 파일 모두 배포 메타데이터의 바이트 수와 SHA-256에 일치함을 확인했다. 실제 로그인한 구독의 모델 응답과 사용자가 보고한 RC23 세션 경고 원문은 미확인이다. [Windows 실행 기록](https://github.com/cuuura/schedule-helper/actions/runs/47769661099) · [재현과 수정 근거](docs/qa/RC23-CODEX-RESPONSE.md) · [배포 파일](https://github.com/cuuura/schedule-helper/releases/tag/python-v1.0.0-rc25)

## RC23 Codex 등록 응답 차단 후속 수정

공식 Linux Codex 0.174.0을 이용한 루프백 합성 시험 8건에서 승인된 응답 판독 7건과 표시 제한 결과 차단 1건을 확인했다. 별도 DB 통합 시험에서 모델 검증 알림 이후 일정이 1건 등록되고 DB를 다시 열었을 때 달력에 남았다. 등록 실패 시 진단에 해당 요청의 CLI 버전과 고정된 차단 사유를 남긴다. Linux 독립 Python 3.12 오프스크린 회귀 788건 중 785건 통과, 3건 건너뜀, 실패 0건. 기존 사용자 로그에는 원인이 된 이벤트가 없어 개별 원인은 미확정이다. 수정본의 Windows 실구독 검증은 미실행이다. [검증 기록](docs/qa/RC23-CODEX-RESPONSE.md)

## Windows RC23 배포 확인

배포 커밋 `ebc3793`에서 Windows 회귀 781건이 모두 통과했다. 공식 Windows Codex CLI의 무자료 점검과 합성 계정 라우팅, 설치판·포터블 기동, 패키지 UI 조작과 재시작을 검증했다. 공개한 배포 파일 3개를 다시 내려받아 SHA-256 일치를 확인했다. 실제 사용자 구독의 모델 응답은 별도 실기 항목이다. [Windows 실행 기록](https://github.com/cuuura/schedule-helper/actions/runs/47732735853) · [RC23 다운로드](https://github.com/cuuura/schedule-helper/releases/tag/python-v1.0.0-rc23)

## RC21 후속 회귀 수정

Linux 독립 Python 3.12.14에서 `QT_QPA_PLATFORM=offscreen python -m windows_python.test_suite`로 전체 781건을 실행해 778건 통과, 실패 0건, 건너뜀 3건을 확인했다. 한국어 OCR 데이터, Windows 명명 파이프·패키지 식별, Windows Job 핸들이 필요한 세 시험은 이 환경에서 실행되지 않았다. 일반 설정의 오류 표시와 Windows 시작프로그램 모형 회귀를 수정했다. 서명된 공식 Windows Codex CLI를 사용하는 배포 전 검사에 합성 계정 라우팅을 추가했다. 이 수정본의 Windows 빌드 및 실구독 등록은 미검증이다. [재현·검증 기록](docs/qa/RC21-SETTINGS-REGRESSION.md)

## RC21 Codex 로그인 후 빠른 입력 미전송 수정

공식 Linux Codex 0.174.0과 폐기용 합성 프로필로 계정 조회 응답 앞뒤에 도착하는 작업공간 준비 알림을 재현했다. 수정 후 무자료 사전 점검이 완료됐고, 별도 합성 등록 시험에서는 같은 절차를 통과해 1건 전송·등록 후 DB 재개방 시 달력에 1건이 남았다. 설정과 진단은 로그인, 사전 점검, 실제 전송 시도, 응답 수신, 저장 결과를 구분한다. RC21의 사용자 로그에는 당시 실패한 요청과 알림 종류가 없어 사용자 PC의 원인까지 확정하지 못했다. 수정본의 Windows 실구독 등록은 미검증이다. [시나리오·재현 명령·시험 결과](docs/qa/RC21-CODEX-PREFLIGHT.md)

Linux 독립 Python 3.12.14에서 `QT_QPA_PLATFORM=offscreen python -m windows_python.test_suite` 실행 결과 779건 중 772건 통과, 3건 건너뜀, 4건 실패. 설정 창 너비 1건과 Windows 레지스트리 관련 3건은 이전 기준과 같은 실패다.

## Codex로 빠른 입력에서 일정 등록 (2026-12-06)

§3.1·4.1·4.4·9·11, Q57·65, 목업 3쪽, AT-01·02. 위험도 기반 기본값에서 사용자가 직접 입력한 명확한 하루·기간 일정을 **Codex로 등록** 또는 Enter로 한 번에 등록하도록 구현했다. 업무·기간·원문 연결이 함께 저장되고, 별도 마감이 없으면 실제 마감은 비워 둔다. 확인 우선 모드와 불명확한 원문은 확인함으로 보낸다.

| 검증 경로 | 확인한 결과 |
|---|---|
| 합성 응답 + PySide6 버튼 및 Enter | 각 경로에서 1건만 등록. DB를 다시 열어 2027-01-28 시작과 01-29 종료를 확인. 하루 일정, 부정문 보류, 취소도 회귀 시험으로 확인. [실행 화면](docs/qa/captures/codex-period-qt.png) |
| 공식 Linux CLI 0.174.0 + 로컬 합성 응답기 | 텍스트·PNG·일시적 HTTP 503 복구 각 1회 성공. 앱이 시작한 턴은 각 1개. [재현 명령과 결과](docs/qa/AI-REGISTRATION-DELIVERY.md) |
| Windows EXE + 로그인한 실제 Codex 구독 | 미실행. 현재 환경에는 해당 데스크톱과 시험 계정이 없다. 실제 버튼으로 등록하고 종료·재실행 후 날짜별 달력과 DB까지 검사하는 [Windows 실행 절차](docs/qa/CODEX-PERIOD-WINDOWS.md)를 추가했다. |

전체 회귀는 Linux 독립 Python 3.12.14에서 `QT_QPA_PLATFORM=offscreen python -m windows_python.test_suite`로 실행했다. 총 769건 중 762건 통과, 3건 건너뜀, 4건 실패. 변경 전 기준과 같은 실패로, 설정 창 좁은 너비의 스크롤 1건과 Windows 시작프로그램 레지스트리 관련 3건이다.

RC21 배포 커밋 `1576633`의 Windows 독립 Python 3.12 회귀 769건이 모두 통과했다. 설치판·포터블 기동, 패키지 UI 조작, 서명된 Codex CLI의 무자료 사전 점검도 통과했다. 로그인한 구독의 기간 일정 등록은 여전히 미검증이다. [Windows 실행 기록](https://github.com/cuuura/schedule-helper/actions/runs/47720357131) · [RC21 Windows 빌드](https://github.com/cuuura/schedule-helper/releases/tag/python-v1.0.0-rc21)

## 설정·탐색 개편 (2026-12-06, 브랜치 claude/settings-nav-redesign)

§7.1 탭 목적지와 설정 범주, §7.2 즉시 실행 취소·키보드·기본값 복원, Q48·Q53·Q54·Q56·Q61, 목업 4·6·7쪽, AT-12·13·14·16·24·25·27·28·30. 설계는 [설정 화면과 상단 탐색 고도화안](docs/ux/settings-nav/README.md), 시나리오와 SN-00~26 결과는 [SETTINGS-NAV-REDESIGN](docs/qa/SETTINGS-NAV-REDESIGN.md), 구현 캡처와 목업 대조는 README 10절이다. DB 구조 변경과 기능 삭제는 없다. **모두 합성 DB·offscreen Qt 시험과 Windows 스냅샷까지이며 실제 125·150% 모니터와 패키지 UI 스모크는 실행하지 못했다(실기 미검증).**

| 항목 | 상태 | 근거 (시험 · 캡처) | 미검증 |
|---|---|---|---|
| 설정 범주 6개·상태 줄·즉시 적용·되돌리기·이 화면 기본값으로 | 구현됨, 실기 미검증 | `tests/test_settings_categories.py` · `test_settings_apply.py` · [일반](docs/ux/settings-nav/after/settings.png) · [고급](docs/ux/settings-nav/after/advanced.png) · [AI 연결](docs/ux/settings-nav/after/connection.png) | Windows 로그인 시 실행(레지스트리)·전역 단축키의 실기 동작 |
| 문구 정리: 사용할 AI · AI가 바꿀 때(항상 확인/중요한 것만 확인/자동 처리) · 화면 위에 띄우기 · 마우스를 올렸을 때 보이는 정도(표시 = 100 − 저장값) | 구현됨(저장값·키 불변) | `test_settings_apply.py`(SN-12 왕복, 모드 순서) · `test_qt_preferences_pairwise.py` | P8(SN-27~31)에서 자동 처리를 분리했다: 자동 처리는 명시성 검사를 통과한 명령을 마감일 변경·복수 업무·완료 재개·반복·습관까지 즉시 반영하고 변경 이력·되돌리기를 남긴다(`command_store.replay`, `test_auto_mode.py`). 영구 삭제·초기화·연간 전환 업무 취소는 모든 모드에서 승인. 중요한 것만 확인은 종전과 같다. 등록 쪽 `ai_review_mode`는 변경 없음 |
| 상단 탐색(그룹·배지·좁은 창 접힘) | 구현됨, 실기 미검증 | `tests/test_qt_navigation.py` · [넓은 창](docs/ux/settings-nav/after/dashboard.png) · [좁은 창](docs/ux/settings-nav/after/compact.png) | 125·150% 배율에서의 접힘 폭, 포커스 표시 |
| 수정키 단축키 라벨(Ctrl·Alt·Ctrl+Alt를 누르고 있으면 화면에 보이는 실행 대상 구석에 전체 키 표시, 빠른 입력은 단추에 키가 있어 제외) | 구현됨, 실기 미검증 | `tests/test_qt_key_hints.py` · `schedule_helper/qt_key_hints.py` · [Ctrl 누름](docs/ux/key-hints/ctrl-held.png) | Windows에서 Alt 단독 누름·떼기 때 포커스 이동 없음, 패널 머리 Ctrl+Alt+H 라벨 |
| 백업·복구 범주와 보관된 업무(업무 기록) | 구현됨, 실기 미검증 | `tests/test_records_archive.py`(보관 시각 KST 표시 포함) · [백업·복구](docs/ux/settings-nav/after/backup.png) · [업무 기록](docs/ux/settings-nav/after/records.png) | 실제 외장·OneDrive 폴더, 복원 후 재시작 |
| 확인함에서 대기 재확인·학습 제안 처리 | 구현됨 | `tests/test_review_actions.py` · [확인함](docs/ux/settings-nav/after/inbox.png) · [대기 재확인 선택](docs/ux/settings-nav/after/review-actions.png) | 실제 알림 시각 경과 후의 흐름 |
| 문제 해결 범주(줄마다 하는 일·구독 사용량·전송 여부) | 구현됨 | `test_settings_categories.py` · [문제 해결](docs/ux/settings-nav/after/troubleshoot.png) | 구독 사용량 시험은 구독·네트워크 없이 실행하지 못함 |

## 개발 후 판정 · 2026-12-05

**개인용 정식 1.0 인수는 진행 중이다.** 아래는 최종 재감사 기준 커밋 `4bb9b8f`을 원본 §1~15·AT-01~32, 검토서 Q47~65, 목업 및 승인안과 대조한 결과다. 승인안 확정은 설계의 승인이다. 제품 경로·SQLite/Qt 재현, Windows CI, 기관 환경·실제 구독 증거를 따로 기재한다. 기존 `96e7e47`의 세부 기록은 뒤의 ‘개발 전 기준’에 보존했다. [승인안](IMPLEMENTATION_PLAN.md)

Linux 가상환경에서 61개 시험 모듈, 305개 시험을 실행했다. 303개 통과, Windows 전용 2개 건너뜀이었다. 별도 독립 실행에서는 실제 로컬 Tesseract, 권장일·기간, 연간 공문 연결, 학사일정 영향 및 시작 복구 시험 17개가 통과했다. 실 OCR 시험은 합성 PNG의 전화번호와 이메일을 읽고, 가림 처리한 파생 PNG를 다시 인식해 민감 문자열 제거와 비민감 제목 보존을 확인했다. 이 검토에서 실제 기관 자료의 외부 전송은 0회였다. 중간 커밋 `e4d7afb`의 Windows CI는 성공했다. 최종 Windows 결과는 해당 커밋의 실행 기록에서 확인한다. [실 OCR 시험](tests/test_capture_ocr.py) · [중간 Windows CI](https://github.com/cuuura/schedule-helper/actions/runs/47539986669)

### 공개 출시 후보 RC9 실행 결과

Windows 실행 기준은 `python-v1.0.0-rc9`의 제품 커밋 `cfe70f5`이다. 아래 실행은 위 독립 감사 이후 수정한 음성 본문 교정, 업무별 알림 강도 복구, Windows 한글·영문 OCR과 배포 화면을 포함한다.

| 실행한 명령 또는 제품 시나리오 | 결과 |
|---|---|
| Windows x64 / Python 3.12, `python -m windows_python.test_suite` | 61개 모듈, 318건 모두 통과. 한국어·영어 설치형 Tesseract의 합성 캡처 인식과 파생 이미지 재판독 포함. |
| Linux, `QT_QPA_PLATFORM=offscreen python -m windows_python.test_suite` | 318건 중 315건 통과. 로컬 한국어 Tesseract 데이터 1건, Windows 파이프 신원·프로세스 종료 2건 건너뜀. Qt 모듈을 한 프로세스에 누적할 때의 Linux 테마 충돌은 별도 실행에서 재현되어 플랫폼별 CI는 모듈마다 프로세스를 분리한다. |
| `python -m windows_python.placement_smoke`, `subscription_smoke`, `package_smoke` | 패널 클릭 투과와 포커스 복귀, 설치·포터블 첫 실행, 실제 0.8.5 설치 후 업그레이드, DB 소실 시 중단 및 기존 0.8.5 EXE로 복구 사본 재열기 통과. 공식 Claude CLI 2.1.332/2.1.337 로그아웃 상태에서 전송이 차단됐다. 등록 계약과 변경 적용 시험에는 합성 응답을 사용했다. |
| `python -m windows_python.capture`, `gh release download` 및 SHA-256 대조 | 패키징된 Windows EXE에서 화면 19장 생성. 설치 EXE, 포터블, 음성 도구, 시험 자료, PNG와 체크섬 등 공개 자산 24개 확인. 공개 URL에서 EXE와 ZIP을 다시 다운로드해 검증본과 바이트 일치를 확인했다. |
| 미실시 | 실제 로그인된 구독·기관 공문 배치의 등록 정확도, 실제 마이크 수음·PTT 지연, 기관 PC의 멀티모니터·절전 및 장기 실사용. Codex 실분석 개방 조건은 아래 G절을 따른다. |

[Windows CI 원본 기록](https://github.com/cuuura/schedule-helper/actions/runs/47544639081) · [공개 EXE·포터블 및 화면](https://github.com/cuuura/schedule-helper/tree/python-v1.0.0-rc9)

**판정 기준.** 구현됨은 해당 행의 제품 경로가 있고, 일부는 기능 범위·연동 중 남은 부분이 있으며, 미구현은 요청한 제품 실행 경로가 없는 경우다. 실제 기관 PC나 구독 시험이 남은 사실은 별도 열에 표시한다.

### 승인 항목 A~S

| 항목 | 구현 판정 | 제품 파일·함수 | 제품에서 확인한 동작 | 남은 조건 또는 증거 |
|---|---|---|---|---|
| A 날짜만 있는 업무 | 구현됨 | [desktop_timing.py · _signals](schedule_helper/desktop_timing.py) | D−1·당일 내부 경고 각 1회. 근무 종료 미설정·휴무일에는 확정 초과 시각을 만들지 않고, 화면 이름은 `마감 초과`로 통일하되 `근무 종료 미설정`/`휴무일`/`근무 종료 지남` 사유 문구로 구분한다(P10, `display_text.py`). 업무별 알림·조용히·연기·재시작을 검사했다. | 실제 절전/복귀 및 기관별 단축근무 확인. [알림 시험](tests/test_desktop_timing.py) |
| B 업무 구분 | 구현됨 | [workspace_metadata.py · save_category](schedule_helper/workspace_metadata.py) | 기본 3종, 안정 ID, 수정·정렬·표시·알림, 참조 삭제 보호. GUI와 대화에서 추가·이름 변경·업무 배정 및 복구를 확인했다. | 여러 연도의 기존 사용자 분류·정책 이관 현장 확인. [분류 명령 시험](tests/test_workspace_metadata_commands.py) |
| C 공문 묶음 | 구현됨 | [workspace_metadata.py · attach_work_group](schedule_helper/workspace_metadata.py) | 한 요청에서 구간별 여러 공문 연결, 독립 업무·취소·완료 집계, 사용자 선택 후 기존 자료 연결. | 혼합 공문과 부분 캡처의 실제 엔진 분리 정확도. [묶음 시험](tests/test_workspace_metadata.py) |
| D 반복 | 구현됨 | [recurrence_schedule.py · materialize](schedule_helper/recurrence_schedule.py) | 월·분기·학기·연간, 근무일·N번째 요일·학사 기준 ID, 미래 미리보기, 개별 변경·건너뛰기·중단·이전 회차 보존. 대화의 회차 명령에 원본 구역 제한·실행 취소를 적용한다. | 기관 연간자료와 Windows 복귀 인수. [회차](tests/test_recurrence_schedule.py) · [대화](tests/test_recurrence_commands.py) |
| E 자연어 명령 | 구현됨 | [command_store.py · _mutate](schedule_helper/command_store.py) | 요청 영수증·대상 인스턴스·의존성, 같은 승인 거래의 새 업무를 client_ref로 특정한 후속 명령, 기한·상태·구분·습관·반복 관리와 정정 공문의 근거·전후 승인을 검증했다. | 실행 가능한 액션 목록과 같은 요청의 생성 의존성을 검증했다. 영구 삭제·초기화 대화 명령은 F에서 다룬다. 실제 구독의 복합 지시 해석은 미측정이다. [명령 시험](tests/test_command_operations.py) |
| F 승인 정책 | 구현됨 | [명령 승인](schedule_helper/command_store.py) · [업무 삭제](schedule_helper/task_deletion.py) · [업무 데이터 초기화](schedule_helper/workspace_reset.py) | 세 모드 모두 영구 작업은 확인함에서 별도 승인한다. 초기화는 검증된 사전 백업을 생성한 뒤 업무·원본 사본·이력·반복·습관을 지우며 설정·업무 구분·기존 백업·외부 파일을 유지한다. 오래된 승인·중복 실행과 복원본의 승인 재사용을 차단한다. | 단일 삭제는 참조 관계에 따라 보관으로 제한한다. 초기화 관련 SQLite·Qt·중단 복구 시험 28건 통과. RC15 Windows 실행파일에서 취소 후 6건 유지, 승인·재실행 후 0건, 기존 백업 보존과 사전 백업 복원까지 확인했다. [Windows 결과](docs/qa/RC15-RESULTS.md) [인수 시나리오](docs/qa/F-WORKSPACE-RESET.md) · [중단 복구 시험](tests/test_workspace_reset_crash.py) |
| G Codex | 일부 | [연결 진단](schedule_helper/codex.py) · [공문 분석 계약](schedule_helper/codex_registration.py) · [합성 시험](docs/qa/RC16-CODEX.md) | 사용자 선택, 텍스트·이미지 전달, 응답 선저장·재검토·업무 등록 경로를 합성으로 검증했다. | 실자료 전송은 공식 CLI 버전과 같은 실행에서 비공개 파일 읽기·셸 실행·외부 호출 차단을 검증한 경우에 허용한다. 실제 Windows 구독 등록·재시작 달력 조회 및 품질은 별도 검증 대상이다. |
| H 마감 출처 | 구현됨 | [task_semantics.py · proposal_deadline](schedule_helper/task_semantics.py) · [command_store.py · _set_deadline](schedule_helper/command_store.py) | 외부 마감, 원문에 근거한 기간·추정 기한, 권장 착수일·완료일을 각각 저장한다. 기간 근거가 다른 업무에만 있으면 제외한다. 권장일과 추정일의 상기·지연 표시는 실제 마감 초과와 구분한다. [날짜 보존 및 표시](schedule_helper/task_recommendations.py) · [재시작·상기 시험](tests/test_task_recommendations.py) 원문 03-01에서 사용자 승인 03-17로 변경 시 출처는 사용자 지정, 실행 취소하면 원문 인용과 날짜 복구. | 실제 스캔·모호한 문구 품질 측정. [출처 회귀 시험](tests/test_command_operations.py) |
| I 이력·실행 취소 | 구현됨 | [command_store.py · undo/restore_transaction](schedule_helper/command_store.py) · [desktop_store.py · set_setting](schedule_helper/desktop_store.py) | 명령, 수동 상태·상세 편집과 업무별 알림 강도의 전후 값을 기록한다. 즉시 취소와 업무 기록에서 복원, 이후 변경 충돌, 기존 DB 이관 후 복원을 검사했다. [저장·복구 시험](tests/test_command_operations.py) · [Qt 경로](tests/test_command_ui.py) | 업무 이력은 개별 업무를 대상으로 한다. 전체·구분 기본 설정은 설정 화면에서 변경한다. |
| J 취소·중요도 | 구현됨 | [planning.py · archive_task](schedule_helper/planning.py) · [task_semantics.py · save_importance](schedule_helper/task_semantics.py) | 취소/보관/완료 구별, 연간 전환 취소 후 확인함 유지, 네 중요도와 시간 긴급도 분리. | 기관 자료로 기록·보고 대조. |
| K 업무 습관 | 구현됨 | [workspace_metadata.py · store_habit_defaults](schedule_helper/workspace_metadata.py) | 문장형 규칙·범위, 선택적 자동 학습, 분류·권장 착수·기본 시각·업무 분리의 네 수정 유형에서 반복된 교정을 근거로 낸 제안, 동률 충돌, 매칭 규칙과 검토된 효과 적용. 기존 일·주 반복 관측도 보존. 업무 상세는 습관 탭 대신 알림 방식 한 줄(없음/마감 기준/날짜·시각 지정)과 다음 알림 미리보기, 습관 일치 표시, “이 업무로 습관 만들기…”(한 트랜잭션, 방금 만든 습관 취소)를 제공하고 마감 기준 값도 변경 취소로 되돌린다. | 실제 자료에서 제안의 적절성과 엔진 효과는 미측정이다. [규칙·등록 화면 시험](tests/test_qt_workspace_metadata.py) · [상세 알림 시험](tests/test_detail_alarm_mode.py) · [습관 만들기 시험](tests/test_habit_from_task.py). 상세 알림 한 줄은 Windows 실기 미검증. |
| L 외부 전송 | 구현됨 | [transmission.py · authorize](schedule_helper/transmission.py) · [capture_ocr.py · examine](schedule_helper/capture_ocr.py) | 무검사·가림·확인·병행·차단. B는 Windows Program Files의 선택 설치 Tesseract와 설치 언어 데이터를 사용하는 로컬 OCR 글자에서 식별정보를 가리고 새 이미지를 만든다. C는 감지 결과와 실제 전송 자료를 보여 준다. 캡처 판독이 불충분하거나 승인 범위가 바뀌면 전송을 중단한다. | 기관 허용 범위, 실제 구독 및 Windows 현장 이미지 인수. [전송 정책 시험](tests/test_transmission_policy.py) · [캡처 OCR 시험](tests/test_capture_ocr.py) |
| M 원본 보관 | 구현됨 | [attachments.py · load](schedule_helper/attachments.py) | 복사·경로 연결·추출 선택, 공유 해시 객체, 경로 변경 감지, 추출 결과 보존. 이후 기본값 변경이 이미 접수한 원본에 소급되지 않는다. | 기관 파일·경로 권한 인수. 하단 M·N·R에 구 버전 이관·백업 형식 명시. [실제 파일 시험](tests/test_attachment_objects.py) |
| N 백업 | 구현됨 | [planning.py · daily_backup](schedule_helper/planning.py) | 추가 경로·장치 확인, 자체완결 SQLite 사본, 해시/크기 검증 후 공개. 분리·공간 부족 시 이전 정상본 유지. | 실제 외장 장치 오류·복원 확인. [백업 시험](tests/test_planning.py) |
| O 문서 | 일부 | [documents.py · read_document](schedule_helper/documents.py) | CSV/MD, BIFF XLS의 두 날짜 기준, 구형 Word/HWP의 제한된 본문을 판독한다. DOCX/HWPX 단순 표의 행을 보존하고 판독 불가 표·암호·손상 사유를 구분한다. | 모든 DOC/HWP 변형이나 복잡한 표 판독을 보증하지 않는다. 대표 기관 문서 인수 필요. [문서 시험](tests/test_documents.py) |
| P 검색 | 구현됨 | [planning.py · search](schedule_helper/planning.py) · [search_filters.py · propose_filters](schedule_helper/search_filters.py) | 로컬 한글 부분 문자열, 분류·기간·상태·중요도 조합, 원본 접수일, 관련 원본 열기. AI 검색은 읽기 전용 조건 계약을 쓴다. | 실제 구독의 자연어 조건 해석·대량 자료 성능 확인. [검색 시험](tests/test_search_filters.py) |
| Q 첫 실행 | 구현됨 | [onboarding.py · finish_setup](schedule_helper/onboarding.py) | 안내·로그인 진단·선택 가져오기·수동 시작, 종료 시각 직접 입력, 중간 재개와 이전 단계 이동. | 일반 권한 기관 PC, 설치형 마이크·100/150% 배율 실측. [마법사·기록 시험](tests/test_first_run_records.py) |
| R 경로 이관 | 구현됨 | [working_database.py · working_database](schedule_helper/working_database.py) | 실제 0.8.5 태그 코드가 생성한 DB를 새 제품 경로로 이관했다. 날짜 업무·한글 원문·이미지 바이트가 일치했고 옛 DB 해시는 불변이었다. 공개 중단 뒤 이관 저널 재검증 시험도 통과했다. | 기관 설치·업데이트 실패 시 실행 파일 복구는 AT-29로 별도 판정. [이관 시험](tests/test_profile_migration.py) |
| S 업무 기록 | 구현됨 | [planning_ui.py · select_section](schedule_helper/planning_ui.py) | 연간 업무와 독립 탐색, 검색 조건 유지, 보관된 업무 보기와 설정 › 백업·복구로 나뉨. | 이력별 복구 가능 범위는 I와 함께 확인. |

### 원본 §1~15 개발 후 판정

| 조항 | 구현 판정 | 제품 파일·함수 | 판정 범위와 남은 조건 |
|---|---|---|---|
| §1 제품 목표 | 일부 | [desktop.py · main](schedule_helper/desktop.py) | 개인 Windows 도구·수동 작업·외부 AI 선택 사용을 지원한다. 합의 범위 정식 출시에는 G·현장 게이트가 남았다. |
| §2 도메인 | 구현됨 | [workspace_metadata.py · attach_work_group](schedule_helper/workspace_metadata.py) · [planning.py · archive_task](schedule_helper/planning.py) | B/C/J, 완료·대기·취소·업무별 원본 연결을 검증했다. 복수 실제 공문의 분리·정정 품질은 현장 확인 대상이다. |
| §3 날짜·근무일 | 구현됨 | [desktop_timing.py · decorate_tasks](schedule_helper/desktop_timing.py) · [recurrence_schedule.py · project](schedule_helper/recurrence_schedule.py) | A/H/D/J를 적용한다. 기간 근거와 권장 착수·완료는 실제 기한과 독립해 저장·표시한다. 명시 연결만 자동 재계산하고 나머지 영향은 AT-22 범위에서 검토한다. 한국 공휴일 내장표는 1948~2100이며 기관 예외·임시공휴일을 설정할 수 있다. 앞선 2024년·2031년 오분류는 회귀 시험에 포함됐다. [근무일 시험](tests/test_korean_holiday_range.py) |
| §4 입력·대화·승인 | 일부 | [qt_input.py · start](schedule_helper/qt_input.py) · [qt_chat.py · send](schedule_helper/qt_chat.py) | 다중 입력, 공유 대화, E/F/L. 한국어 음성 A/B/C와 구독 캡처 분석은 실기 대상이다. |
| §5 연간·반복·학습 | 구현됨 | [planning.py · decide_annual](schedule_helper/planning.py) · [recurrence_schedule.py · materialize](schedule_helper/recurrence_schedule.py) | 연간 확인 후 준비 신호, 취소 후 다음 해 근거, D/K. 단일 후보/기존 전환/복수 후보의 선택과 상기 중복 해제는 AT-19에서 확인했다. 네 수정 유형의 습관 제안은 K에 기재했다. |
| §6 알림·패널 | 구현됨 | [desktop_timing.py · refresh](schedule_helper/desktop_timing.py) · [qt_overlay.py · update](schedule_helper/qt_overlay.py) | D−1·당일 알림, 네 개입 강도, 복귀 원장, 투과·AppBar·자동 접힘. 배율·포커스·절전은 대상 Windows의 확인이 필요하다. |
| §7 대시보드 | 구현됨 | [desktop.py · navigate](schedule_helper/desktop.py) · [reference_notices.py · claim_notices](schedule_helper/reference_notices.py) | 연간·기록·확인함·미처리·브리핑, 선택 학사/브리핑 알림 구현. 기관 실사용 탐색과 가독성 확인이 남는다. |
| §8 원본·검색 | 구현됨 | [attachments.py · load](schedule_helper/attachments.py) · [planning.py · search](schedule_helper/planning.py) | M/P 및 미처리 자료의 재시도·직접 등록·원본 연결. |
| §9 아키텍처 | 일부 | [claude.py · _run_request](schedule_helper/claude.py) · [codex.py · check_subscription](schedule_helper/codex.py) | Python/SQLite가 로컬 상태·알림을 관리한다. Claude와 Codex의 실제 분석 지원 상태는 G의 판정을 따른다. |
| §10 데이터 모델 | 구현됨 | [desktop_store.py · _ensure_schema](schedule_helper/desktop_store.py) · [working_database.py · validate_workspace_snapshot](schedule_helper/working_database.py) | 그룹·구분·기한 출처·규칙·명령 거래·객체 저장 모델 및 호환 이관 구현. 원문의 물리 테이블은 설계안이며 복원 동작을 기준으로 검증한다. |
| §11 명령 계약 | 일부 | [command_contract.py · parse_operations](schedule_helper/command_contract.py) · [command_store.py · apply](schedule_helper/command_store.py) | E/F/I. 정책·의존·영수증·상태·undo는 로컬 시험을 거쳤으며 공급자 간 계약 동등성은 미측정이다. |
| §12 보안 | 일부 | [transmission.py · authorize](schedule_helper/transmission.py) · [claude.py · _check_inventory](schedule_helper/claude.py) | L·무도구 검증·허용 명령·전송 경계가 적용된다. 공급자 격리와 기관 반출 정책은 각각 근거가 필요하다. |
| §13 설치·복구 | 일부 | [onboarding.py · finish_setup](schedule_helper/onboarding.py) · [planning.py · backup](schedule_helper/planning.py) | Q/R/N, 자동·추가 대상 백업, 복원 전 검증. 이전 실행본과 안전한 사본을 이용하는 복구 경로가 있다. 기관에서의 일반 권한 설치, 실제 설치 중단 및 복구·서명 정책은 배포 환경 인수 대상이다. |
| §14 기본값 | 일부 | [desktop_timing.py · read_workday_calendar](schedule_helper/desktop_timing.py) · [overlay_placement.py · select_tasks](schedule_helper/overlay_placement.py) | Q47~65 및 승인안의 오버레이·기본 위험 정책·복사 보관·근무 종료 직접 입력 등을 적용한다. 설정의 추천 수치와 사용자가 확정한 동작은 구분한다. |
| §15 출시 | 일부 | [desktop.py · main](schedule_helper/desktop.py) · [working_database.py · validate_workspace_snapshot](schedule_helper/working_database.py) | 아래 AT 실행 경로와 실제 기관 PC·일반 권한·로그인된 구독·비식별 자료의 결과를 같은 버전에 연결한 뒤 정식 출시를 판정한다. |

### AT-01~32 개발 후 개별 판정

| AT | 구현 판정 | 제품 파일·함수 | 제품 경로 및 기능상 남은 범위 | 별도 현장 검증 |
|---|---|---|---|---|
| AT-01 | 구현됨 | [qt_input.py · start](schedule_helper/qt_input.py) · [desktop_store.py · approve](schedule_helper/desktop_store.py) | 캡처를 팝업에 붙여 등록하고 원문·기한을 보존한다. | 실제 공문 캡처의 정확도와 Windows 클립보드 확인. |
| AT-02 | 구현됨 | [workspace_metadata.py · store_group_proposals](schedule_helper/workspace_metadata.py) | 여러 캡처·파일을 함께 받고 구간별 공문과 독립 업무를 연결한다. | 혼합 원본의 실제 엔진 분리 품질 측정. |
| AT-03 | 구현됨 | [desktop_store.py · approve](schedule_helper/desktop_store.py) · [desktop_store.py · set_status](schedule_helper/desktop_store.py) | 취합 업무 한 건에 조건과 완료 문구를 연결하고 직접 완료한다. | 교수 7명이 나오는 실제 공문으로 분할 결과 확인. |
| AT-04 | 구현됨 | [documents.py · read_document](schedule_helper/documents.py) · [desktop_store.py · _proposals](schedule_helper/desktop_store.py) | 불완전 입력을 원본과 함께 남기고 불명확한 기한은 확인받는다. | 잘린 이미지·암호·복합표의 허위 기한 비율 확인. |
| AT-05 | 구현됨 | [task_semantics.py · proposal_deadline](schedule_helper/task_semantics.py) · [desktop_timing.py · _signals](schedule_helper/desktop_timing.py) | 실제·추정·미정 기한을 구별한다. 추정 기한의 확인 알림과 경과 표시가 실제 마감 초과에 포함되지 않음을 검증했다. ‘금주 중’은 원문·접수 주·근무일을 이용해 기간으로 기록한다. ‘조속히’ 지시의 권장 완료일과 권장 착수일은 업무의 실제 기한을 비워둔 상태에서도 달력·상기에 반영한다. [기간·권장일 채택](schedule_helper/task_recommendations.py) | 금주 중 등 기관 문구의 추정 정확도 확인. |
| AT-06 | 구현됨 | [operations.py · matches](schedule_helper/operations.py) · [qt_input.py · approve](schedule_helper/qt_input.py) | 중복 후보를 확인하고 정정된 기한을 승인하며 원본 이력을 유지한다. | 번호가 없는 정정/추가 문서의 실제 식별 품질 확인. |
| AT-07 | 구현됨 | [desktop_timing.py · refresh](schedule_helper/desktop_timing.py) | 별도 시작·중단 입력 없이 남은 업무를 다시 표시한다. | 실제 통화·집중 작업 중 노출과 포커스 확인. |
| AT-08 | 구현됨 | [planning.py · set_waiting](schedule_helper/planning.py) · [planning.py · refresh_today](schedule_helper/planning.py) | 회신 대기는 재확인하고 지정 시각 대기는 이전 상태로 복귀한다. 실제 기한은 보존한다. | 기관 업무시간과 실제 절전 경계에서 확인. |
| AT-09 | 구현됨 | [desktop_timing.py · refresh](schedule_helper/desktop_timing.py) · [qt_overlay.py · update](schedule_helper/qt_overlay.py) | 알림 확인·연기·강도 설정을 업무 완료와 따로 처리한다. | 네이티브 알림을 닫은 뒤 후속 전달 확인. |
| AT-10 | 구현됨 | [desktop_timing.py · refresh](schedule_helper/desktop_timing.py) | 다건 개별·통합·혼합, 긴급 분리와 중복 억제 경로를 제공한다. | 동시 22건을 최종 Windows 배포본에서 확인. |
| AT-11 | 구현됨 | [desktop_timing.py · refresh](schedule_helper/desktop_timing.py) · [planning.py · refresh_today](schedule_helper/planning.py) | 복귀 시 원장과 체크포인트로 대기·회차·누락 알림을 재계산한다. | 실제 종료·재부팅·잠금·절전 확인. |
| AT-12 | 구현됨 | [qt_overlay.py · nativeEventFilter](schedule_helper/qt_overlay.py) · [qt_overlay.py · style](schedule_helper/qt_overlay.py) | 상기·입력 투과·조작 모드와 포커스 복귀를 구현했다. | 최종 Windows 패키지에서 외부 창 클릭 전달·한글 IME 확인. |
| AT-13 | 구현됨 | [desktop.py · attach_overlay](schedule_helper/desktop.py) · [qt_overlay.py · update](schedule_helper/qt_overlay.py) | AppBar·가장자리·트레이 전환과 작업 영역 복구 경로를 제공한다. | 다중 모니터·혼합 DPI 실기 확인. 모니터 지정·모서리 선택은 M1에서 가짜 화면으로 시험함(PP-01~06). 끌기(M2)·설정 모니터 배치 그림·크기 단계·키보드 직접 조정(M3, PP-09~11)은 가짜 화면으로 시험함. **M4(PP-12·13):** 자리 확보(좌우 가장자리 후보만, 고스트 표시, 놓을 때 이전 예약 반납 후 새 예약, 실패 시 원래 예약 복원)와 가장자리 접힘(가장자리에 붙고 세로 위치 이동)의 끌기·메뉴 이동을 가짜 화면과 `placement_smoke`의 `appbar-drag`·`edge-drag`(모니터 1대, 작업 영역 전후 비교)로 확인함. 실기 전용: 다중 모니터 AppBar 이동, 혼합 DPI, 끌기 중 Explorer 재시작, RDP. |
| AT-14 | 구현됨 | [desktop.py · navigate](schedule_helper/desktop.py) · [desktop.py · open_input](schedule_helper/desktop.py) | 탭과 공유 대화 패널·빠른 입력 간 선택과 작성 상태를 유지한다. | 실제 분석 요청 도중 화면 전환 확인. |
| AT-15 | 구현됨 | [qt_voice.py · VoiceInputController](schedule_helper/qt_voice.py) · [qt_input.py · receive_voice](schedule_helper/qt_input.py) · [Qt 시험](tests/test_qt_voice.py) | 설치형의 받아쓰기 텍스트는 도착 즉시 저장된다. 합성 한국어로 교정·재열기·분석 취소 및 이후 최신 원본을 보내는 흐름을 시험했다. | 실제 한국어 수음, 권한, PTT 반응 시간 실측. |
| AT-16 | 일부 | [qt_input.py · start](schedule_helper/qt_input.py) · [claude.py · _run_request](schedule_helper/claude.py) · [전송 시험](tests/test_claude.py) | 장애 시 수동 업무와 입력 대기가 유지된다. 합성 CLI에서 공급자 재시도, 연결 종료, 인증 만료, 쓰기 직전 취소와 후속 요청을 검증한다. 실제 로그아웃 상태의 Linux Claude CLI 2.1.332에서 원본 호출 없이 로그인 필요 상태를 확인했다. | 로그인한 Windows 구독의 한도·네트워크 장애 실측과 Codex 실분석 전환은 남았다. |
| AT-17 | 구현됨 | [desktop_store.py · _persist_response](schedule_helper/desktop_store.py) · [command_store.py · save](schedule_helper/command_store.py) | 로컬 원본·영수증을 보존하고 승인 대기와 중복 없는 재생을 제공한다. | 실제 장시간 호출 도중 강제 종료 확인. |
| AT-18 | 구현됨 | [planning.py · annual_candidates](schedule_helper/planning.py) · [planning.py · decide_annual](schedule_helper/planning.py) | 일지와 학사일정으로 준비일을 계산하고 연간 제외·실제 기한 분리를 유지한다. | 기관 이관 자료로 준비 상기 정확도 확인. |
| AT-19 | 구현됨 | [annual_intake.py · choose/register](schedule_helper/annual_intake.py) | 이미 전환한 단일 후보는 기존 업무에 원본을 연결한다. 미전환 후보·모호한 복수 후보·연간 준비 알림 해제 및 개인 연기 유지까지 확인했다. [제품 시험](tests/test_annual_intake.py) | 명확한 사례와 모호한 사례를 실제 공문으로 비교. |
| AT-20 | 구현됨 | [recurrence_schedule.py · materialize](schedule_helper/recurrence_schedule.py) · [planning.py · preview_recurrences](schedule_helper/planning.py) | 월별 정산의 이전 미완료 보존, 미래 표시, 개별 건너뛰기·중단을 제공한다. | 실제 달력·재부팅에서 확인. |
| AT-21 | 구현됨 | [desktop_timing.py · preparation_day](schedule_helper/desktop_timing.py) · [recurrence_schedule.py · project](schedule_helper/recurrence_schedule.py) | 휴일·기관 예외에 준비일을 보정하고 외부 확정 마감을 유지한다. | 기관 휴무·연차와 새 임시공휴일 확인. |
| AT-22 | 구현됨 | [academic_impact.py · queue](schedule_helper/academic_impact.py) · [recurrence_schedule.py · project](schedule_helper/recurrence_schedule.py) · [operations.py · calendar_entries](schedule_helper/operations.py) | 명시 기준일과 오프셋을 재계산하고 독립 마감·완료 기록을 보존한다. 이름이 업무명·조건에 있는 비연결 미완료 업무는 확인함에서 검토한다. 후보 생성은 업무명·조건의 일정명 일치를 사용하는 로컬 경로다. 의미만 유사한 업무를 찾는 별도 AI 분석은 이 시험 범위에 들어가지 않는다. [영향 제안 시험](tests/test_academic_impact.py) | 기관 학사일정 변경 표본 확인. |
| AT-23 | 구현됨 | [workspace_metadata.py · save_category](schedule_helper/workspace_metadata.py) · [workspace_metadata.py · save_habit](schedule_helper/workspace_metadata.py) | 구분 연결과 삭제 보호, 습관 변경·동률 충돌 및 복구 경로를 제공한다. | 사용자의 수정 패턴에 대한 학습 품질 측정. |
| AT-24 | 일부 | [command_store.py · apply](schedule_helper/command_store.py) · [claude.py · _check_inventory](schedule_helper/claude.py) | 허용 명령·대상·버전 검증, 승인과 역변경을 제공한다. Codex 실행 격리는 보류다. | 두 실제 구독에서 도구 격리·무단 변경 0건 확인. |
| AT-25 | 구현됨 | [attachments.py · load](schedule_helper/attachments.py) · [attachments.py · relink](schedule_helper/attachments.py) | 복사본을 원래 경로와 독립해 열고, 경로 변경/접근 불가를 표시한다. | 기관 공유 폴더·탈착 장치 권한 확인. |
| AT-26 | 구현됨 | [planning.py · search](schedule_helper/planning.py) · [search_filters.py · propose_filters](schedule_helper/search_filters.py) | 오프라인 한글 부분 일치·조건 검색과 읽기 전용 자연어 검색·원본 연결을 제공한다. | 실제 구독의 조건 해석과 대량 자료 성능 확인. |
| AT-27 | 구현됨 | [planning.py · backup](schedule_helper/planning.py) · [attachments.py · snapshot_bytes](schedule_helper/attachments.py) | 일관 스냅샷, 추가 대상 오류 보존, 손상 복원 전 해시·무결성 거부를 검증했다. | 실제 외장 장치 분리와 복구 확인. |
| AT-28 | 구현됨 | [onboarding.py · finish_setup](schedule_helper/onboarding.py) · [desktop.py · open_setup](schedule_helper/desktop.py) | GUI 설치·초기 설정·연결 안내·미연결 수동 시작을 제공한다. | 기관 표준 사용자 계정, 서명·선택 음성 헬퍼 권한 확인. |
| AT-29 | 구현됨 | [working_database.py · working_database](schedule_helper/working_database.py) · [실패 안내와 이전 버전](README.md#업데이트-또는-업무-db-열기에-실패한-경우) · [시작 회귀 시험](tests/test_startup_recovery.py) | 완료한 이관 뒤 DB가 사라지면 이전 데이터나 빈 DB로 조용히 시작하지 않는다. 오류 사유, 기존에 선택한 원본, 백업 후보, 이전 Python 배포 링크를 표시하고 복구 사본을 별도 실행본으로 열 수 있다. Windows 패키지 시험에는 업데이트된 EXE의 중단과 실제 0.8.5 EXE의 원본 사본 재열기 절차가 있다. 복구는 사본 선택·이전 실행본 사용 방식이며 설치 중 실패한 실행 파일을 자동 다운그레이드하는 기능까지 의미하지 않는다. [패키지 시험 경로](windows_python/package_smoke.py) | 변경 후 Windows 러너 및 기관 설치 도중 강제 중단·복귀 확인. |
| AT-30 | 구현됨 | [transmission.py · authorize](schedule_helper/transmission.py) · [capture_ocr.py · examine](schedule_helper/capture_ocr.py) | B는 합성 캡처의 전화번호·메일과 원본 메타데이터를 제거한 파생 PNG만 보낸다. C는 감지 건수와 실제 캡처를 확인한다. OCR 실패 시 B/C 모두 전송을 중단한다. | Linux 선택 설치 Tesseract로 원본·파생 PNG의 실제 인식을 독립 확인했다. Windows 경로는 선택 설치 Tesseract와 언어 데이터를 사용한다. 기관 Windows 한국어 표본 및 반출 허가 확인. |
| AT-31 | 구현됨 | [reference_notices.py · set_notice](schedule_helper/reference_notices.py) · [desktop_timing.py · _signals](schedule_helper/desktop_timing.py) | 참고 일정은 기본 무알림이다. 같은 날 실제 업무의 마감·완료는 독립적으로 처리한다. | 같은 날짜의 두 알림을 최종 Windows에서 확인. |
| AT-32 | 구현됨 | [reference_notices.py · claim_notices](schedule_helper/reference_notices.py) · [desktop.py · open_reference_notice](schedule_helper/desktop.py) | 브리핑 탭 조회와 선택적 확인 알림을 제공하고 기본 자동 팝업은 끈다. | 실제 지정 시각과 네이티브 알림 클릭 이동 확인. |

## 개발 전 기준 보존 · 아래 §1~15와 AT 표는 96e7e47 시점

**판정일 2026-12-05 · Python/PySide6 기준 커밋 `96e7e47` · 1.0 인수 미완료.** 새 원본으로 재검토한 결과, 기본 설정에서 날짜 마감 알림이 빠지고 공문 묶음·구분·대화 명령·반복 규칙의 제품 경로가 명세에 미달한다. 현재 버전을 설계 완료로 판정할 수 없다. [A~S 변경 설계 및 승인 사항](IMPLEMENTATION_PLAN.md)

## 판정 기준

사용자가 제공한 설계 검토서 Q47~Q65 → 원본 명세 v2.0의 [확정] → 목업 2~7쪽 → 원본의 [설계안] 순서로 적용했다. Q48 중 API 키 입력은 이번 사용자 지시에 따라 제외한다. 기준 파일의 SHA-256 앞 12자리는 원본 명세 `344550f12d40`, 검토서 `ecd7158cc113`, 목업 `76012b0b4e80`이다. 제품 근거 경로는 달리 표기하지 않으면 `schedule_helper/` 아래다.

§9.2·§13.1, Q48·Q65, 목업 7쪽, AT-16·AT-28의 AI 연결 화면은 설치·로그인과 임시 DB 등록 시험의 결과를 각각 표시한다. 설치 실패에는 설치 안내, 로그인 필요에는 구독 로그인, 연결 확인 뒤에는 합성 공문 한 건 시험을 강조한다. 고급 시험에서 25건 실호출과 오프라인 채점에 접근한다. Linux Qt 오프스크린에서는 연결 재확인 후 등록 이력 보존, 오류 안내, 닫기 중단 후 다시 열기, 집계 보존과 별도 실호출 확인을 검증했다. 실제 Windows 화면 및 구독 호출은 배포·현장 확인에 포함된다. [AI 설정](schedule_helper/qt_ai_settings.py) · [등록 시험](schedule_helper/qt_subscription_probe.py) · [Qt 시험](tests/test_qt_subscription_probe.py)

§4.3, 목업 4쪽, AT-14의 공유 대화에서 ‘AI 연결 설정’을 열고 ‘작성하던 대화로 돌아가기’를 누르면 처음 있던 대화 위치로 돌아간다. Linux Qt 오프스크린에서 대시보드와 빠른 입력 팝업 양쪽의 선택 업무·대화 초안, 팝업의 미제출 원본, 왕복 중 AI 호출이 없음을 확인했다. [화면 전환](schedule_helper/desktop.py) · [Qt 대화 시험](tests/test_qt_chat.py)

- **구현됨**은 해당 범위의 실행 경로가 있다는 뜻이다. AT의 필수 플랫폼·실자료·사용자 계정 조건을 충족했는지는 별도 증거로 판정한다.
- **일부**는 명세가 요구하는 조작·저장·표시 중 빠진 경로나 실패·미검증 조건이 있는 경우다. **미구현**은 요구한 제품 경로가 없는 경우다. 독립 실험이나 C# 샘플은 Python 제품 기능의 근거로 계산하지 않는다.
- 합성 CLI 출력 재생, 공식 CLI 설치·로그아웃 진단, 로그인된 구독으로 실제 공문 분석은 서로 다른 검증이다. 이번 감사에서 로그인된 구독 호출은 0회다.

## 실행 기록

| 실행 | 결과와 적용 범위 |
|---|---|
| `pdftotext -layout <첨부 PDF> /tmp/schedule-spec-mockup.txt` 및 원문 §1~15·AT 표·검토서 대조 | 7쪽, 6개 화면. 저충실도 목업의 정보 구조·사용 경로 기준 |
| `for f in tests/test_*.py; do QT_QPA_PLATFORM=offscreen /tmp/schedule-pyside/bin/python -m unittest discover -s tests -p "${f##*/}" -v || break; done` | Linux, 39모듈 188건 중 186건 통과. Windows 음성 헬퍼 파이프 신원 및 Job 취소 정리 2건 건너뜀. 통과 수에는 합성 CLI 응답과 Qt 오프스크린 시험 포함 |
| `PYTHONPATH=.:tests /tmp/schedule-pyside/bin/python /tmp/audit_date_only_current.py` | 새 임시 DB·설정 미변경, KST 내일 날짜만 입력. 현재 시각부터 다음 날 끝까지 분 단위로 런타임 갱신. `work_end='', statuses=['할 일'], cards=0`. 임박 표시·알림 단언 실패. 아래 재현 코드 참고 |
| 이전 [동일 커밋 Windows 실행](https://github.com/cuuura/schedule-helper/actions/runs/47537365170) 로그 재검토 | Qt 등록 경로 뒤 네이티브 검사에서 `passive body click 1/5 never reached the external process` 실패. 이 실행을 Windows 패키지·AT-12 합격 근거로 사용할 수 없다 |
| 이번 감사에서 실행하지 않은 인수 조건 | 로그인된 Claude/Codex 실제 공문 분석, 민감정보 제거 실자료 50건의 엔진별 품질 실측, 기관 Windows 설치·음성·IME·모니터·절전·Explorer·주간 실사용, 수정 후 0.8.x 마이그레이션. 각 AT 행의 부분 시험은 전체 인수 통과에 포함하지 않았다 |

<details><summary>A 재현 스크립트 (기준 커밋에서 실행)</summary>

```python
from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import KST,ReminderRuntime
from test_desktop_timing import NotificationPresenter
with TemporaryDirectory() as folder, DesktopStore(Path(folder)/'new.db') as s:
    base=datetime.now(KST).replace(second=0,microsecond=0)
    due=base.date()+timedelta(days=1)
    task_id=s.add_manual('공문 회신',due.isoformat())
    now=base
    p=NotificationPresenter()
    r=ReminderRuntime(s,p,clock=lambda: now)
    labels=set()
    while now.date() <= due:
        rows=r.refresh(s.tasks())
        labels.add(next(row['status'] for row in rows if row['id']==task_id))
        now+=timedelta(minutes=1)
    print(f'work_end={s.get_setting("work_end","")!r}, statuses={sorted(labels)}, cards={len(p.cards)}')
    assert p.cards and any('이내' in label or '경고' in label or '임박' in label for label in labels),'새 DB 날짜 마감의 임박 표시와 알림 누락'
```
</details>

## 변경 전 기준의 A~S 위치

| 항목 | 상태 | 확인한 Python 경로와 결손 |
|---|---|---|
| A 날짜만 있는 마감 | 일부 | `desktop_timing._signals/decorate_tasks`. 근무 종료 설정이 비면 임박·알림이 빠진다. 새 DB 재현 실패. |
| B 업무 구분 관리 | 미구현 | `operations.save_details`는 `task_board.category` 문자열을 저장한다. ID가 유지되는 구분 마스터·시딩·삭제 보호가 없다. |
| C 공문 묶음 | 미구현 | `DesktopStore.approve`는 원본과 여러 업무를 연결하지만 `work_groups`와 묶음 진행률·취소 집계는 없다. |
| D 반복 | 일부 | `PlanningStore.add_recurrence/_materialize_recurrences`는 1·7일만 처리한다. |
| E AI 다중 작업 | 일부 | `TaskChatStore.start_task_chat`, `QuickInput.start`가 선택 업무 대화·신규 접수를 각각 처리한다. 무선택 다중 명령과 후보 확인 경로가 없다. |
| F 승인 모드 | 일부 | `qt_preferences.py`의 `_REVIEW_MODE_LABELS`, `operations.apply_auto`가 등록 제안에 한정된 모드를 적용한다. 기본값 0. |
| G Codex 분석 | 미구현 | `codex._read_status`가 설치·계정 상태를 확인한다. 도구 격리·구독 분석 합격 증거가 없어 분석은 보류 중이다. |
| H 마감 의미 | 일부 | `deadline_evidence.requires_date_confirmation`, `DesktopStore.approve`. 접수 근거와 업무 자체의 추정값·정확도·출처를 분리 보존할 전체 모델이 없다. |
| I 변경 취소·복구 | 일부 | `operations.undo_auto`, `TaskChatStore.undo_task_chat`가 특정 변경을 되돌린다. 범용 전후 이력과 이력 복구는 없다. |
| J 취소·중요도 | 일부 | `PlanningStore.archive_task`, `_desktop_schema.SCHEMA`. 보관·연간 취소 표현과 0~2 중요도. 4단계와 취소 상태의 기록 탭이 필요하다. |
| K AI 업무 습관 | 일부 | `PlanningStore._learn_habits/resolve_habit`는 반복 완료에서 알림 규칙을 제안한다. 네 종류 업무 습관 카드와 호출별 규칙 주입은 없다. |
| L 전송 정책 | 일부 | `QuickInput.start`, `claude._run_request`에 A 경로가 있다. B/C를 선택하고 파생 자료만 보내는 검증은 없다. |
| M 원본 보관 | 일부 | `DesktopStore._insert_attachments`, `_desktop_schema.SCHEMA`의 BLOB 및 추출 보관 트리거. 해시 파일 저장과 경로 연결 누락. |
| N 추가 백업 | 일부 | `PlanningStore.daily_backup/backup`는 일일 로컬·수동 백업을 지원한다. 추가 경로의 자동 백업·오류 통지 필요. |
| O 파일 입력 | 일부 | `documents.read_document`는 일부 기존 형식을 읽는다. 요청 형식 전체의 정상 추출·구형 HWP 판독 여부 검증이 필요하다. |
| P 검색 | 일부 | `PlanningStore.search`는 한글 짧은 키워드를 처리한다. 복합 조건 및 자연어 검색 누락. |
| Q 첫 실행 | 일부 | `desktop.main`의 최초 안내와 별도 설정 화면이 있다. 필수·선택 단계를 갖춘 마법사 누락. |
| R 이름·저장 경로 | 일부 | `_desktop_schema.SCHEMA`의 `sample_settings`, `desktop.py`의 기본 경로와 시작프로그램 등록. 기존 데이터·등록 값의 일괄 이전 필요. |
| S 업무 기록 독립 탭 | 일부 | `planning_ui.PlanningPanel`에 기록 보기가 있다. §7.1 확정과 목업 4쪽의 독립 탭은 없다. |

## 검토서 결정과 목업의 적용

| 결정 | Python 판정 | 근거와 인수 조건 |
|---|---|---|
| Q47·Q50 개인 시범과 실패 시 결정 | 일부 | §1.3·§15. 개인용 설치 파일 생성과 정식 1.0 수용 기준은 별개다. PoC 대안은 해당 실패·대안을 제시한 뒤 결정한다. |
| Q48·Q65 엔진 전환과 CLI 변경 | 일부 | `codex.py`의 진단과 `claude.py:disable_ai_for_session`, `qt_input.py:QuickInput.start`. API 키 입력은 현재 사용자 지시로 제외. 진단 결과로 Codex 분석을 열지 않는다. |
| Q49·Q51·Q63 설치형 음성 | 일부 | `qt_voice.py:VoiceInputController`, `windows_voice/`. 설치형 자체 서명 헬퍼와 포터블 구분. 대상 PC 일반 계정 권한과 한국어 A/B/C 입력·중지는 미실측. |
| Q52·Q57 외부 전송 | 일부 | `desktop.py:main` 최초 안내, `qt_input.py:QuickInput.start`. 기본 A, 선택 B/C와 기관 허용 범위는 §12.1에서 별도로 판정. |
| Q53 날짜만 있는 마감 | 일부 | `desktop_timing.py:WorkdayCalendar.cutoff/_signals/decorate_tasks`. 설정된 종료 시각, 당일 17시 경고 경로가 있고 새 DB에서는 위 재현 실패. 목업 7쪽도 18:00을 임시 값으로 명시. |
| Q54·Q64 확인함 및 연간 취소 | 일부 | `desktop.py:Workspace.refresh`, `planning.py:PlanningStore.resolve_annual_cancellation`. 통합 표시와 연간 취소 응답 경로는 있으나 여러 테이블에 분산된 확인 상태를 하나의 영속 큐로 일관되게 처리하는지 남음. |
| Q55 반복 유지 | 일부 | `planning.py:PlanningStore._materialize_recurrences`. 일·주 회차 유지와 고유키는 구현. 추가 주기의 모든 미완료 유지·예외·휴일 보정은 D. |
| Q56·Q59 시작·종료·복귀 | 일부 | `desktop.py:Workspace`, `desktop_timing.py:ReminderRuntime.refresh`. 선택적 시작과 종료 경고, 체크포인트·중단 구간 안내 유지. 실제 잠금·절전·사용자 종료에서 확인 필요. |
| Q58 삭제 안내 | 일부 | `planning.py:PlanningStore.delete_archive_sources/daily_backup`. 기존 백업 유지와 영구 삭제 시 30일 안내의 적용 범위는 N. |
| Q60 여러 업무일지 양식 | 일부 | `qt_log_import.py`, `planning.py:PlanningStore.import_annual`. 표준화 초안·확인 흐름과 실자료 이관 정확도는 별도. |
| Q61·Q62 오버레이와 숨김 | 일부 | `qt_overlay.py:OverlayController._toggle_visible/_toggle_edit`. 오버레이 기본·헤더/본문·숨김 조작 유지. Windows 외부 클릭 시험 실패. |

목업의 2쪽은 패널 표시·투과·조작(AT-12), 3쪽은 원본에서 공문 묶음과 독립 업무를 검토하는 빠른 입력(AT-01~06), 4쪽은 공유 대화와 업무 기록을 포함한 대시보드(AT-14), 5쪽은 강도별 알림(AT-09~11), 6쪽은 확인함과 미처리 자료함(AT-16~17), 7쪽은 예상 업무·설정(AT-18~23·28~30)의 기준으로 삼았다.

## §1 제품 정의 및 목표

| 구현 판정 | 원문 항목 | 후보 구현과 판정 |
|---|---|---|
| 일부 | §1.1 개인용 대학·기관 행정, 업무 중단·몰입·준비·대기·미래·후속 망각 순 | Windows 로컬 DB, 상주 패널, 빠른 입력, 대기 재확인으로 해당 사용자 흐름을 지원한다. 사용자 우선순위 B>A>E>C>D>F에 따른 비교 관찰과 실제 사용 후 누락 감소는 미측정이다. `desktop.Workspace`, `qt_overlay.OverlayController`, `desktop_timing.ReminderRuntime.refresh` |
| 일부 | §1.2 G-01 다른 업무 중 미완료 다시 노출 | 구현과 합성 타이밍 검사. 패널과 알림 강도, 업무별 시그널·복구, 클릭 통과가 있다. 일반 업무 중단 후 적절한 재노출 여부는 기관 현장 미실행이다. `qt_overlay.OverlayController.update`, `desktop_timing._signals/ReminderRuntime.refresh` |
| 구현됨 | G-02 착수·중단 입력 비강제 | UI/저장소 구조상 충족한다. 등록한 업무는 기본 미완료로 유지되고 하는 중 표시 없이 완료 가능하다. 통화 업무변경 현장 관찰은 미실행이다. `desktop_store.DesktopStore.set_status`, `qt_board.BoardRows` |
| 일부 | G-03 스크린샷·텍스트·파일·음성 | 일부. 붙여넣기/첨부/수동 등록과 문서 추출, 선택형 설치판 음성이 있다. Windows 기관 장비 마이크와 실제 구독 분석 성공은 별도 인수 대상이다. `qt_input.QuickInput.paste/start/manual_task`, `documents.read_document`, `qt_voice.VoiceInputController` |
| 일부 | G-04 AI 장애·절전·재시작 보호 | 일부. 원본 선저장과 영수증 재적용, 체크포인트·복구를 합성 검사했다. 실제 절전/RDP나 기관 정책에 따른 네이티브 동작을 포함한 현장 인수는 미실행이다. `desktop_store.DesktopStore.replay_pending_receipts`, `operations.resume_analyses`, `desktop_timing.ReminderRuntime.refresh` |
| 일부 | G-05 과거 업무와 차년도 학사 일정으로 준비 상기 | 일부. 예상 업무를 실제 업무와 나눠 보여주며 진행 승인 후 준비 시점을 유지한다. 휴일 후보가 다음 근무일로 이동해 원문의 직전 근무일 요구에 어긋난다. 일부 일정 연동은 텍스트 기반이며 명시적 상위 일정 ID로 안정적으로 추적하는 요건이 남는다. `planning.PlanningStore.annual_candidates`, `annual_preparation.save_annual_preparation`, `desktop_timing.WorkdayCalendar.preparation_day` |
| 일부 | G-06 오류·강도·표시·복구 사용자 제어 | 일부. AI 승인, 위험도 선택, 표시 및 알림 설정, 일부 자동 적용 취소가 있다. 원문의 구분별 모든 정책과 업무 묶음 단위 원상 복구를 검증할 경로가 없다. `qt_preferences.PreferencesPanel`, `qt_input.QuickInput.approve`, `operations.undo_auto` |
| 일부 | G-07 비개발자의 터미널 없는 설치·연결·백업·복원·대응 | 일부. 설치 EXE와 포터블, AI 상태/합성 진단, 백업/복원이 있다. 실제 구독 계정 연결과 기관 설치·인증서 지원까지 포함한 터미널 없는 완료 흐름은 현장 미실행이다. `windows_python/setup.iss`, `qt_ai_settings`, `planning.PlanningStore.copy_database` |
| 일부 | §1.3 최초 정식 범위 및 제외 기능 | 개인 PC 단독 구조와 수동 자료 제출은 부합한다. §2~3의 미충족 항목 및 현장 인수가 남아 전체 최초 범위 충족 판정은 보류한다. 직접 API 키는 원본의 제외와 검토 Q48의 선택 폴백이 충돌하며 현재 후보는 구독 CLI 경로다. 적용할 결정본을 고정해야 전체 요구를 판단할 수 있다. |

## §2 업무 도메인

| 구현 판정 | 원문 항목 | 후보 구현과 판정 |
|---|---|---|
| 미구현 | §2.1 구분 3개 시딩과 색상·정렬·알림·달력/진행판·AI 분류 | 미구현. 현재 AI 후보는 기존 업무의 구분 문자열과 알림 설정에서 읽는다. 업무별/구분별/전역 알림 우선순위와 기존 구분 AI 검토는 있다. 전체를 관리하는 고정 ID, 시딩, 이름 변경 시 ID 보존, 삭제 재배정, 색상·정렬·보기·AI 규칙 관리가 없다. `desktop_store.DesktopStore.ai_categories`, `desktop_timing.NotificationPreferences.mode`, `qt_input.QuickInput.review_details/approve` |
| 일부 | §2.1 확정·반복·예상·참고의 구별 | 일부. 확정 업무, 일/주 반복, 예상 업무와 학사 일정이 구분된다. 생성 전 반복의 달력 미리보기나 준비 시점 생성, 참고 일정 개별 알림은 확인되지 않는다. `planning.PlanningStore.refresh_today/annual_candidates`, `operations.calendar_entries` |
| 일부 | §2.2 공문/지시 묶음과 독립 제출물 | 일부. 동일 저장 원본에 여러 업무를 연결하고 근거와 완료 조건을 남길 수 있다. 여러 공문 입력을 독립된 업무 묶음으로 자동 분류하고 같은 공문에 추가 원본을 연결하는 자료 모델과 묶음 진행률·모두 취소 판정이 없다. 7명 취합이 단일 업무로 유지되도록 대상·인원·제출처를 구조화하고 검증하는 경로도 없다. `_desktop_schema.py`의 `ai_task_sources`, `claude.parse_receipt`, `desktop_store.DesktopStore.approve` |
| 구현됨 | §2.2 기본 일괄 D-28/21/14/7/3/1/0 제거 | 확인 범위에서 자동 등록의 기본 경로에 없다. 명시된 업무 계획 또는 연간 준비 시점을 사용한다. `operations.calendar_entries`, `planning.PlanningStore.annual_candidates` |
| 일부 | §2.3 TODO·IN_PROGRESS·WAITING·DONE·CANCELLED·올해 해당 없음 및 명시 완료 | 일부. 일반 상태와 보존되는 취소, 예상 업무 결정이 있으며 명시적 완료·변경 검토가 있다. 클릭·키보드 경로는 확인했으나 진행판 드래그앤드롭은 확인되지 않았다. 묶음 분모와 취소 건수, 모두 취소 판정이 없다. `desktop_store.DesktopStore.set_status`, `planning.PlanningStore.archive_task`, `task_chat.TaskChatStore.review_task_chat`, `qt_board.BoardRows` |
| 일부 | §2.3 외부 회신 대기와 날짜 기반 자동 복귀 | 일부. 날짜·시각 재확인, 계속 대기, 이전 상태 복귀, 완료와 실제 기한 보존은 있다. 외부 대기와 시작 가능 시점 대기를 구별하는 타입 및 후자의 자동 복귀, 설정 가능한 익일 09:00 기본이 없다. `planning.PlanningStore.set_waiting/resolve_waiting`, `waiting.recheck_moment`, `desktop_timing._signals` |
| 일부 | §2.4 동일·정정·추가·취소, 근거와 승인 | 일부. 확인된 문서 식별자 및 근거 있는 추출값으로 후보를 보여주고 기존 업무 연결 또는 별도 등록을 명시적으로 선택한다. 일치 자료 파일 해시, 의미상 변경판/추가/취소의 변경안과 동일 그룹 이력은 확인되지 않았다. 별도 마감 수동 편집은 변경 전후 기록 경로가 있다. `operations.matches/link_source/deadline_change`, `desktop_store.DesktopStore._insert_attachments`, `qt_input.QuickInput.approve` |

## §3 날짜·근무일·우선순위

| 구현 판정 | 원문 항목 | 후보 구현과 판정 |
|---|---|---|
| 일부 | §3.1 실제/추정 마감과 권장 착수/완료, 근거, 날짜만 알림 | 일부. 날짜만 및 정확 시각, 실제 마감 변경 검토, 추정·판독 불가 확인, 권장 착수, 기준 시각 누락 시 다음 달력일 초과 표시는 있다. 일반 알림은 근무 종료 설정이 있을 때 17시 경고 또는 종료 시각을 사용한다. 종료 설정이 없고 별도 알림도 없으면 날짜 기반 시그널이 없다. 설정 가능한 날짜 전용 내부 기준과 독립 권장 완료일, 합리적 상대 날짜 추정의 상태별 후속 알림이 남는다. Q53은 알려진 근무 종료를 초과 기준으로 확정했다. 미설정/휴무일의 초과 표시는 현행 동작으로 기록하며 근무 종료가 확인됐다는 뜻으로 해석할 수 없다. `desktop_timing._signals/_deadline_parts/_overdue/decorate_tasks`, `qt_input.QuickInput.review_details` |
| 일부 | §3.1 AI 권장 착수 우선, 기본 노출 3일 제안 및 중요도 4단계 | 일부. 준비일 투영과 패널 노출, 실제 기한 긴급도가 있다. 후보의 중요도는 3단계이며 원문의 AI 제안·4단계·기한 미정 별도 노출 정책 전체는 확인되지 않았다. `operations.calendar_entries`, `desktop_timing.decorate_tasks`, `qt_details.show_task`, `overlay_placement.select_tasks` |
| 일부 | §3.2 기본 근무·기관 예외·기준일/단위·휴일 보정 | 일부. 한국 공휴일 2025~2030 데이터와 요일, 날짜별 휴일/근무/단축 예외가 있다. 확정 외부 기한은 유지된다. 개인 휴가·출장 별도 구분/기간 입력과 공식 달력 갱신 경로는 확인되지 않았다. 준비일 휴일은 현행이 다음 근무일이며 원문은 직전 근무일이다. 반복별 직전/다음/유지, 명시적 상위 일정 ID 및 달력일/근무일 오프셋, 완료 기록 고정과 영향 범위 검토가 필요하다. `desktop_timing.WorkdayCalendar.working/end_on/preparation_day/subtract_workdays`, `operations.calendar_entries`, `korean_holidays.py` |



## §4 입력 및 AI 에이전트 UX

### §4.1 입력 방식

| 구현 판정 | 원문 하위 요구 | 상태 및 현재 구현 근거 |
|---|---|---|
| 일부 | 텍스트 직접 입력·원문 붙여넣기·파일 드래그 앤 드롭·캡처·음성 | **일부.** `QuickInput.commit_typed/paste/attach`와 `TaskChat.open_registration`을 통해 텍스트, 붙여넣기, 파일 선택, 캡처를 받는다. `VoiceInputController` 선택 설치 경로가 있다. 파일 끌어 놓기는 빠른 입력 창만 받는다(`QuickInput._drag_event`·`dragEnterEvent`·`dropEvent`, 입력칸·원문 미리보기 포함, 3-7 결정). 메인 창·패널·트레이는 받지 않는다. 같은 읽기 경로를 쓰는 붙여넣은 파일·파일 대화상자와 함께 `tests/test_input_attach_fixes.py`(IA-04·06)로 시험하며 탐색기 끌기·복사는 실기 확인이 필요하다. `test_registration_usability`는 무선택 대화, 여러 줄 4,200자 이상 보존, 한도 초과 입력 유지와 재실행 복구를 검사한다. [빠른 입력](schedule_helper/qt_input.py#L400) · [등록 시험](tests/test_registration_usability.py#L170) |
| 일부 | Win+Shift+S → 변경 가능한 Ctrl+Space → Ctrl+V → 분석, 상시 클립보드 감시 제외 | **일부.** `OverlayController._install_shortcuts`가 Windows Ctrl+Space를 전역 등록하고 실패 시 앱 내 바로가기로 대체한다. `QuickInput.paste`만 명시적으로 클립보드를 읽는다. 설정에서 바꾸는 단축키는 패널 숨김이고 빠른 입력 Ctrl+Space는 고정이다. 알림·패널의 네이티브 Win32 시험과는 별도로 이 캡처 키 전체 순서를 기관 PC에서 확인해야 한다. [바로가기](schedule_helper/qt_overlay.py#L406) · [붙여넣기](schedule_helper/qt_input.py#L633) |
| 일부 | 여러 캡처·파일·텍스트 혼합, 동일/별개 공문 자동 분리, 표·날짜·공문번호·발신처와 저품질 처리 | **일부.** `DesktopStore.append_source`가 혼합 입력을 같은 로컬 요청에 저장한다. `claude.parse_receipt`는 `tasks[]`와 요청당 `document` 한 개만 검증하므로 별개 공문 자동 분리나 자료별 소속 관계는 표현할 수 없다. `operations.matches/link_source`의 식별 후보 연결은 존재한다. `deadline_evidence`는 불명확한 날짜에 제품 검토를 요구하며 표·다중·잘림·저해상도 응답 프로브는 합성 시험을 포함한다. 실제 구독 엔진별 이미지 성능은 현장 미검증이다. [혼합 원본](schedule_helper/desktop_store.py#L341) · [응답 계약](schedule_helper/claude.py#L204) · [중복 연결](schedule_helper/operations.py#L151) |
| 일부 | 무폼 추출·분류·등록·알림, 장애·선호에 따른 직접 등록·편집 | **일부.** `QuickInput.start/receive/approve`, `DesktopStore.approve`, `operations.apply_auto`, `ReminderRuntime.refresh` 연결이 있다. 기존 구분의 제안과 승인 저장이 가능하다. 등록 설정 기본값은 확인 우선이며 자동 등록은 근거가 분명한 일부 항목만 처리한다. 수동 제목·달력 날짜·원본 링크·재실행 후 달력/CSV 경로를 차단된 인증 시험으로 확인했다. [빠른 입력](schedule_helper/qt_input.py#L775) · [등록 승인](schedule_helper/desktop_store.py#L741) · [자동 적용](schedule_helper/operations.py#L239) |
| 구현됨 | JPG/JPEG·PNG·복수 이미지 | **구현됨.** `QuickInput.paste/attach`, `_images`가 명시적 추가와 이미지 형식/한도를 검사한다. [붙여넣기](schedule_helper/qt_input.py#L633) · [저장 계층](schedule_helper/desktop_store.py#L110) |
| 일부 | HWP·HWPX | **일부.** `read_document`에서 HWPX의 로컬 텍스트를 추출하고, 구형 HWP는 원본과 미처리 안내를 저장한다. [로컬 문서](schedule_helper/documents.py#L357) |
| 일부 | XLS·XLSX | **일부.** `.xlsx` 값·시트·날짜 파서가 있다. `.xls`는 선택/추출 형식에 없다. [선택 형식](schedule_helper/documents.py#L17) · [파서](schedule_helper/documents.py#L357) |
| 일부 | 텍스트형·스캔형 PDF | **일부.** 격리된 로컬 PDF 텍스트 추출이 있다. 스캔형은 원본과 미처리 안내를 저장하며 필요한 페이지를 직접 캡처해야 한다. 제품 내 페이지 OCR·이미지 멀티모달 자동 변환은 확인되지 않는다. [PDF 보존](schedule_helper/documents.py#L377) |
| 일부 | DOC·DOCX·CSV·TXT·MD | **일부.** DOCX/TXT/TSV를 읽는다. 계획 표준 이관은 TSV이고 보고 CSV 내보내기는 지원한다. `.doc/.csv/.md`는 빠른 입력과 로컬 문서 추출 확장자에 없다. EML/ZIP은 원문 선택 검토 항목이며 필수 합격 조건에서 제외한다. [파일 선택](schedule_helper/qt_input.py#L650) · [이관](schedule_helper/planning.py#L65) · [내보내기](schedule_helper/planning.py#L677) |
| 일부 | 구형·암호·스캔·복잡한 표·엔진별 검증, 실패 원본 보존 | **일부.** 지원 경로로 들어간 원본 바이트는 추출 실패에도 `unprocessed`로 보존되고, 읽은 일부만 있을 때는 `partial`이다. 미지원 확장자나 파일 제한 실패는 로컬 입력으로 저장되기 전에 거부된다. 암호/손상 판별·복잡한 표 인식·두 번째 엔진 멀티모달 현장 자료는 별도 시험이 필요하다. [로컬 추출 상태](schedule_helper/documents.py#L357) · [문서 시험](tests/test_documents.py) |

### §4.2 음성 입력

| 구현 판정 | 원문 하위 요구 | 상태 및 현재 구현 근거 |
|---|---|---|
| 구현됨 | A 버튼, B 전역 시작/종료, C Push-to-Talk, 인식 상태 표시 | **구현됨, 현장 미검증.** `VoiceInputController.controls/_button/trigger/_check_ptt`가 설치형 선택 헬퍼와 A/B/C를 잇는다. B는 Ctrl+Shift+F9, C는 Ctrl+Shift+F10이며 PTT는 키 해제를 확인한다. 상태·권한 실패를 표시한다. Q49에 따라 포터블은 음성 없이 운영한다. [음성 컨트롤러](schedule_helper/qt_voice.py#L254) |
| 구성 구현 · 한국어 수음 미실측 | Windows 한국어 우선, 텍스트 표시·수정·동일 분석 경로, 로컬 모델/별도 유료 API/음성 답변 제외 | 서명 헬퍼는 ko-KR WinRT 인식을 사용한다. 수신한 본문은 미처리로 저장되고, 빠른 입력에서 선택한 받아쓰기를 명시적으로 교정할 수 있다. 첨부·다른 본문·메모를 보존하고 이전 revision의 응답이나 이미 받은 영수증이 교정으로 덮이지 않는지 Linux 합성 Qt 시험으로 확인했다. 실제 마이크는 사용하지 않았다. [WinRT](windows_voice/Program.cs#L64) · [합성 수신/교정](tests/test_qt_voice.py) |
| 일부 | Win+H 가정 금지, 실제 포커스·네트워크·권한·PTT 검증, 실패 시 승인받은 대안 | **일부 · 현장 미검증.** 포터블 제외와 서명·패키지 식별 및 동의 흐름 시험이 있다. 한국어 실제 입력, 포커스, Online Speech OFF, 마이크 거부, 절전, PTT 0.5초 이내 종료와 기관 권한을 시험한 결과는 확인되지 않는다. [음성 시험](tests/test_qt_voice.py#L24) · [PoC 요구](Windows_PoC4.md) |
| 구현됨 | 원음 미보관, 받아쓰기/미처리 보존, Windows 외부 전송 안내 | **구현됨.** 컨트롤러는 음성 녹음 전 Microsoft 온라인 전송 동의를 받고, WinRT의 텍스트만 앱에 전달한다. 앱이 받은 텍스트는 원본 요청에 저장된다. 서비스 자체 임시 보존과 기관 정책은 현장에서 확인한다. [동의·제어](schedule_helper/qt_voice.py#L319) · [음성 안내](windows_voice/README.md) |

### §4.3 AI 화면 및 대화

| 구현 판정 | 원문 하위 요구 | 상태 및 현재 구현 근거 |
|---|---|---|
| 일부 | 전역 팝업 A·대시보드 우측 B·접기/펼치기·폭 조절, 별도 전체 탭 제외 | **일부.** `Workspace.open_input/_ensure_chat/toggle_chat`가 두 화면을 제공하고 전체 AI 대화 전용 탭은 없으며 B를 접을 수 있다. 우측 패널에 `setFixedWidth(315)`를 적용하므로 폭 조절 요구는 미구현이다. [화면 연결](schedule_helper/desktop.py#L294) |
| 일부 | 대화 세션·작성 중 텍스트·첨부·실행 요청·응답·승인 상태 공유, 이동 중 중복/중단 없음 | **일부.** `QuickInput.dock_chat`과 `_restore_chat_from_input`이 같은 `TaskChat` 인스턴스를 이동한다. 로컬 `source_id`, 영수증, 검토 위치는 원본·승인 재시작 시험의 근거가 있다. 새 입력을 팝업에 여는 `Workspace._register_from_chat`은 다른 자료의 작업 상태와 분리한다. 팝업 자체의 편집 중 첨부/메모와 분석 상태가 우측 패널에서 같은 모델로 직접 편집·표시되지는 않으며, 실제 처리 중 왕복 이동 후 응답·승인까지 이어지는 AT 시험은 없다. [이동/등록](schedule_helper/desktop.py#L312) · [공유 위젯](schedule_helper/qt_input.py#L431) · [응답 복구](tests/test_poc6_product_recovery.py#L208) |
| 일부 | 대화 등록·조회·수정·완료·대기·알림·구분·습관, 단순/복합 결과 표시 | **일부.** 무선택 등록은 `TaskChat.send/open_registration` → 빠른 입력이다. 선택 업무의 대화 파서는 `NONE/COMPLETE/DEADLINE`만 수용하고 실제 완료·날짜 변경은 확인한다. 조회·수정 일반화, 대기/알림/구분/습관의 자연어 도메인 명령, 후보 검색/모호성 확인, 복합 변경 결과는 미구현이다. 별도 UI의 검색/브리핑은 정상 경로다. [대화 진입](schedule_helper/qt_chat.py#L215) · [대화 응답](schedule_helper/claude.py#L591) · [업무 대화 상태](schedule_helper/task_chat.py#L183) |
| 일부 | 새 대화·기록 보관/검색과 모델 맥락 분리 | **일부.** `TaskChatStore.new_task_chat`, `shared_chat_rows`, `current_task_chat_rows` 등 세션·기록 저장 API가 있다. 현재 대화 패널에는 새 대화 버튼과 기록 검색 UI가 보이지 않는다. `start_task_chat`은 선택 업무의 한정 맥락을 만들고 표시 기록은 별도 읽는다. [세션 및 기록](schedule_helper/task_chat.py#L81) · [패널](schedule_helper/qt_chat.py#L47) |
| 구현됨 | 문서 작성·발송·외부 프로그램 조작 범위 밖 | **구현됨.** `claude.parse_receipt/parse_task_update`는 정해진 반환 형태만 수용하고, 계약에는 문서 발송·외부 프로그램 실행·SQL 지시 타입이 없다. 격리 실패는 전송 전 중단하도록 시험한다. [계약](schedule_helper/claude.py#L204) · [격리 시험](tests/test_claude.py#L61) |

### §4.4 처리 권한·승인

| 구현 판정 | 원문 하위 요구 | 상태 및 현재 구현 근거 |
|---|---|---|
| 일부 | 설정형 3모드 및 위험도 기반 기본 | **일부.** `PreferencesPanel._general_settings`의 `ai_review_mode` 기본 `0`은 모두 확인 후 등록이다. 나머지 2값은 명시 기한 및 기한 없는 등록 자동 처리 범위 차이다. 명령 전체의 확인 우선/자동 우선/위험도 기본 3모드와 동일하지 않다. [설정](schedule_helper/qt_preferences.py#L226) · [등록 정책](schedule_helper/operations.py#L239) |
| 일부 | 조회·검색·브리핑 즉시 | **일부.** 대시보드 및 기록의 일반 조회를 즉시 제공한다. 자연어 조회 실행기는 아직 없다. [대시보드](schedule_helper/desktop.py#L385) · [기록 검색](schedule_helper/planning.py#L614) |
| 일부 | 명확한 신규등록·일반 수정·메모 자동 | **일부.** `apply_auto`는 원문과 날짜가 명확한 일부 신규 등록을 반영한다. 일반 수정/메모 변경은 UI 경로가 있으며 대화 자동 적용 범위는 아니다. [자동 적용](schedule_helper/operations.py#L239) |
| 일부 | 명시 완료·대기·알림 시각 변경을 대상 명확 시 자동 | **일부.** 완료는 `review_task_chat` 승인 후 반영하며, 대기와 알림 시각은 수동 경로가 있다. 기본 위험도 모드의 자동 완료/대기/알림 변경은 미구현이다. 완료와 날짜 변경을 같은 권한으로 다루지 않아야 한다. [대화 적용](schedule_helper/task_chat.py#L183) · [대기](schedule_helper/planning.py#L374) |
| 구현됨 | 실제 마감 변경 전후 확인 | **구현됨.** 대화는 승인 요청의 action·date와 선택 업무의 인스턴스/현재 상태를 대조한다. 상세는 `deadline_change`로 전후 날짜·시각을 요약한 후 확인한다. [상세 UI](schedule_helper/qt_details.py#L117) · [대화 변경 승인](schedule_helper/task_chat.py#L183) |
| 미구현 | 구분 추가/이름 변경 자동+취소, 구분 삭제/통합·복수 업무 변경 승인 | **미구현.** 기존 저장은 `task_board.category` 문자열과 `ai_categories` 목록이다. 등록 시 기존 이름을 제안하고 승인할 수 있으나, 안정 ID가 있는 카테고리 관리·이름 변경 역변경·통합·일괄 위험 승인 흐름은 없다. 등록 다중 항목 승인과 기존 복수 업무 변이를 구분해야 한다. [등록 승인](schedule_helper/desktop_store.py#L741) · [스키마](schedule_helper/_desktop_schema.py#L76) |
| 일부 | 완료 업무 재개·변경 승인 | **일부.** 완료 업무는 대화 변경을 잠그며 일부 수동 상태 편집은 가능하다. 모든 완료 업무 변경을 정책 승인으로 강제하는 공통 경로가 없다. [대화 가용성](schedule_helper/qt_chat.py#L167) · [상세 저장](schedule_helper/operations.py#L45) |
| 일부 | 업무 습관 변경은 지시 또는 학습 승인 | **일부.** `PlanningStore.resolve_habit/stop_habit`은 사람이 선택한 알림 등록·중단을 수행한다. 일반 습관 규칙 또는 AI 명시 지시 연동은 없다. [습관 승인](schedule_helper/planning.py#L532) |
| 일부 | 업무 영구 삭제·전체 초기화는 모든 모드에서 승인 | **일부.** 보관 원본 삭제는 공유 참조 수를 재확인하고 UI에서 승인받는다. 일반 업무 영구 삭제/전체 초기화의 제품 명령 및 공통 절대 승인 정책은 없다. 현재 권한이 닫혀 있는 사실을 전체 기능 합격으로 계산할 수 없다. [원본 삭제 UI](schedule_helper/planning_ui.py#L548) · [공유 보호](schedule_helper/planning.py#L332) |
| 일부 | 불명확한 대상·충돌·중요한 누락은 확인 | **일부.** 등록 시 날짜 근거/판독, 서류 중복, 대화 변경 stale 및 확인함은 지원한다. 무선택 대상 검색과 다중 타깃 충돌의 후보 확인은 없다. [날짜 검토](schedule_helper/qt_input.py#L966) · [확인함](schedule_helper/confirmations.py#L31) |
| 일부 | 5초 즉시 취소 제안 및 이후 이력 복구, 영구 삭제/초기화와 분리 | **일부.** 자동 등록 `undo_auto`와 마지막 대화 변경 `undo_task_chat`은 상태·이력·인스턴스 검사를 한다. 공통 즉시 취소 UI, 임의 과거 거래 역변경, 전후 구조화 이력은 없다. 5초는 제안값이다. [자동 등록 취소](schedule_helper/operations.py#L274) · [대화 실행 취소](schedule_helper/task_chat.py#L231) |
| 일부 | Python 위험 정책, 승인 내용 동일성·버전 재검증, 복합 결과 | **일부.** 등록별 영수증 revision 및 위치별 승인 표식, 선택 대화의 인스턴스 및 실제 action/date 검사가 있다. 공통 action·정책 집행기/명령 DAG 및 항목별 실행·보류·실패 집계는 없다. [저장·승인](schedule_helper/desktop_store.py#L563) · [대화 토큰 검사](schedule_helper/task_chat.py#L183) |

## §5 연간 예상 업무 및 반복 규칙

| 구현 판정 | 원문 하위 요구 | 상태 및 현재 구현 근거 |
|---|---|---|
| 일부 | 5.1 과거 1년+ 업무일지·공문·완료 기록 및 올해/차년도 학사일정, 연도 기준 | **일부.** 표준 TSV와 검토된 업무일지 초안은 `annual_observations`, 학사 일정은 `academic_events`로 가져온다. 달력·학사·회계 연도와 시작월, 1월의 정확한 기간/후보 선택을 지원한다. 일반 공문·완료 기록을 연간 관측으로 체계적으로 편입하는 경로는 없다. [가져오기](schedule_helper/planning.py#L96) · [연도 기준](schedule_helper/planning.py#L217) · [Qt 기간 확인](tests/test_qt_annual_review.py) |
| 일부 | 5.1 학사 일정 offset/패턴, 기준 없는 계절 추정, 일회성 제외 | **일부.** 최근 관측과 같은 이름 기준 일정의 날짜 차를 적용하며 없으면 최근 관측의 월·일을 복제한다. 계절 범위·일회성 필터·이력 반복성 최소 조건이 없다. 최근 1회 입력도 후보가 될 수 있다. [예상 계산](schedule_helper/planning.py#L167) |
| 일부 | 5.1 사용자 입력 시 분석, 로컬 패턴/예상 근거, Python 준비 시점 알림 | **일부.** 가져오기 때 초안 생성 지원 경로와 로컬 관측/결정이 있다. `annual_candidates`가 조회 시 계산하며, 후보 패턴·예측 버전은 영구 저장하지 않는다. 실제 전환한 업무는 `save_annual_preparation`으로 기준일을 저장하고 `_signals`가 준비 알림을 낸다. 아직 전환하지 않은 예상의 별도 시점 알림과 재예약은 없다. [후보·전환](schedule_helper/planning.py#L257) · [준비 알림](schedule_helper/desktop_timing.py#L174) |
| 구현됨 | 5.1 실제 마감 생성 금지, 관측 날짜/D±n과 별도 표시 | **구현됨.** `decide_annual`은 실제 마감 `None`으로 전환한다. 계획 화면이 이전/올해 기준 날짜·D±n·이전 취소 응답을 표시하고 달력에 `예상` 계열 표시가 있다. [근거 표시](schedule_helper/planning_ui.py#L374) · [전환/복원 시험](tests/test_planning.py#L59) |
| 일부 | 5.1 실제 공문 연결·전환 및 알림 중복 차단, 모호 후보 확인, 수동 전환 | **일부.** 수동 ‘올해도 진행’과 원본끼리 기존 업무 연결을 각각 지원한다. 수신 공문을 아직 열려 있는 연간 후보와 연결하고 후보 알림을 함께 정리하는 원자적 처리 및 애매한 매칭 UI는 없다. [수동 전환](schedule_helper/planning.py#L257) · [원본 연결](schedule_helper/operations.py#L201) |
| 일부 | 5.1 나중에 알림·올해 제외·기간 경과 후 보존·영구 중단 구분 | **일부.** `아직 모름/올해 해당 없음`을 연도 키로 저장하고 이전 연도의 해당 없음·재발 가능은 차년도 근거로만 사용한다. `아직 모름`은 현재 `확인 대기`가 아니어서 확인함/예상 달력에서 사라지며 `next_reminder_at`이나 재노출 일정이 없다. 연간 패턴 영구 중단 모델은 없다. [결정](schedule_helper/planning.py#L257) · [확인함](schedule_helper/confirmations.py#L31) |
| 일부 | 5.2 매일·매주·매월·분기·학기·매년, 날짜·요일·근무일·N번째 요일·학사 offset | **일부.** `recurrence_rules.interval_days`가 1/7로 제한되고 `_materialize_recurrences`도 해당 일수만 더한다. 나머지 규칙 표현은 없다. [스키마](schedule_helper/_desktop_schema.py#L54) · [전개](schedule_helper/planning.py#L449) |
| 일부 | 5.2 UI/AI 생성·수정·중단·회차 건너뛰기, 규칙별 휴일 보정/알림 시작 | **일부.** 계획 UI에서 매일/매주 추가와 중단만 제공한다. 나머지 변경, 자연어 명령, 휴일 조정, 알림 시작·건너뛰기 데이터가 없다. [반복 UI](schedule_helper/planning_ui.py#L483) |
| 일부 | 5.2 미래 달력 사전 표시·준비 시점 생성·앞 회차 미완료 독립 | **일부.** 도래일까지 모든 회차를 독립 생성하며 이전 업무 상태를 읽지 않는다. 아직 생성되지 않은 미래 가상 회차를 달력에 표시하지 않고 예정 회차일이 실제 생성일이다. [전개](schedule_helper/planning.py#L449) · [달력](schedule_helper/operations.py#L309) |
| 구현됨 | 5.2 독립 상태/마감, 회차 키, 장기 미사용 누락 확인 | **구현됨, 현장 미검증.** 회차별 실제 task, `(rule_id,occurrence_date)`와 단일 트랜잭션이 있으며 KST 기준 평가, 역행/백업/재시작 500회+주간 사례가 있다. 누락 건수는 복귀 요약으로 상기한다. 물리 절전/재부팅은 별도 Windows 확인이 필요하다. [장기 반복 시험](tests/test_planning.py#L158) · [강제 종료 복구](tests/test_poc6_product_recovery.py#L256) |
| 미구현 | 5.2 이번/이후/전체 변경 범위와 완료 보존, 학사 기준 미정·미리보기 범위 | **미구현.** 변경 또는 가상 회차 API 없이 추가/중단과 이미 생성된 회차 보존만 구현돼 있다. 학사 기준 누락 검토와 월/연 미리보기 경계는 엔진이 필요하다. [반복 계약](schedule_helper/planning.py#L437) |
| 일부 | 5.3 명시 학습·수정 패턴 제안·자동 학습 opt-in 기본 OFF | **일부.** 완료한 최근 3일/주 간격의 제목·구분 기록에서 알림 후보를 만들고 명시 사용자 승인 후 생성한다. 수정 패턴·기억할 규칙의 명시 지시·자동 학습 옵션은 없다. [학습 추출](schedule_helper/planning.py#L493) · [승인 시험](tests/test_planning.py#L184) |
| 일부 | 5.3 일시 예외를 영구 규칙으로 만들지 않고 수정 패턴 분석 | **일부.** 동일 간격·실제 완료 자료와 별도 승인이라는 보수적 경로는 있으나 수정을 수집하여 일시 예외와 반복 교정을 구별하지 않는다. [완료 근거](schedule_helper/planning.py#L493) |
| 일부 | 5.3 업무 구분·알림 시작·분리·기본 시각의 문장 카드 및 AI 조회·수정·삭제, 이력/복구 | **일부.** 반복·습관 표에서 확인·제외·중단과 실제 시간 입력은 가능하다. 일반 규칙의 문장형 카드, 편집·대화, 변경 역변경은 없다. [습관 화면](schedule_helper/planning_ui.py#L180) |
| 미구현 | 5.3 필요한 범위만 규칙 주입·우선순위·충돌 확인·정형과 자연어 구분 | **미구현.** `build_source_prompt`는 명시 입력·자료·기존 구분명을 분리한다. 저장한 사용자 습관을 승인 정책/명시 지시와 계층적으로 주입하거나 충돌을 판단하는 API는 없다. 모델 파인튜닝 경로는 없다. [분석 입력 계약](schedule_helper/claude.py#L178) |



## §6 알림 엔진 및 상시 패널

| 구현 판정 | 항목 | 상태와 확인한 동작 | 미충족·검증 범위와 구현 위치 |
|---|---|---|---|
| 일부 | 6.1 업무 노출 | **일부.** 현재 네 선택값과 혼합 기본값, 완료/보관 제외, 대기·확인함·미처리 건수, 색과 문구를 함께 사용한 카드 분류가 있다. | 마감 모드는 24시간 범위와 상관없이 마감이 있는 업무 전체, 우선순위 모드는 중요도 양수만 골라 일반 중요도의 긴급 업무도 제외한다. 혼합 일반 항목의 한도는 5로 고정이며 그룹 접기·펼치기 및 예상 업무 독립 행이 없다. 동일 정렬 기준에 도달한 뒤에도 권장착수·경과 일수 정렬을 종합하지 않는다. `overlay_placement.py:OverlaySettings.read/select_tasks`, `qt_overlay.py:update/_group/_draw_tasks`, `desktop_timing.py:decorate_tasks`. |
| 일부 | 6.2 개입·통제 | **일부.** 4개 강도, 업무 > 분류 > 전역 상속, 조용한 시간, 적극 단계값, 10/60분 연기, 상세·완료·확인 동작이 있다. 수동 확인은 업무 완료와 별개다. | 반복 간격·횟수, 소리/음량, 휴가/긴급 예외, 패널 대 팝업 개별 활성화의 일반화가 없다. 업무별 조용히 설정은 설정 화면에서 가능하며 알림 카드의 해당 업무 끄기·대기·수정 버튼은 없다. 표시 실패는 전달 미상으로 기록하며 OS 도달·키보드 유지 일부는 현장 검증이 남는다. `qt_preferences.py:_general_settings/_add_override`, `desktop_timing.py:NotificationPreferences/_signals/ReminderRuntime.snooze`, `qt_overlay.py:_show_reminder_card/_open_tray_message`. |
| 일부 | 6.3 알림 콘텐츠 | **일부.** 제목, 실제 마감과 시각 미명시, 조건과 저장한 완료 질문, 업무 상세의 연결 원본을 표시한다. 알림 때 AI를 재호출하지 않는다. | 기본 질문은 제목 기반으로 로컬 생성한다. AI 결과의 상세 설명·제출처·대상자·유의사항을 구조화해 알림/미리보기의 정보량별로 보여주는 경로는 없다. 제목/기한 변경에 따라 임의 편집된 질문까지 안전하게 갱신한다는 근거가 없다. `claude.py:parse_receipt`, `desktop_store.py:completion_question/_add_source_task`, `operations.py:save_details`, `desktop_timing.py:_deadline_label/_display`, `qt_details.py:show_task`. |
| 일부 | 6.4 동시 알림 | **일부.** 긴급을 먼저 제시하고 일반을 5분 동안 묶는다. 업무마다 대기 항목 하나와 고유 발송 행을 유지하고, 일괄 알림을 닫아도 상태가 바뀌지 않는다. | 개별/통합/혼합 선택, 5분 변경, 팝업 갱신 우선 규칙의 전체 정책, 여러 업무를 정확한 대상 목록으로 여는 경로가 없다. 묶음의 ‘목록 보기’는 일반 대시보드를 호출한다. 22건 동시 정책 전환 인수는 미증명. `desktop_timing.py:ReminderRuntime.refresh/_claim_released/_display`, `qt_overlay.py:can_show_reminder/_open_tray_message`. |
| 일부 | 6.5 복귀 | **일부.** UTC 체크포인트, 역행 보호, 누락·미확인 전달·초과·대기·반복 건수 요약, 확인 후 해제, Windows 자동 절전 복귀 신호를 지원한다. Qt 30초 평가에서 비활성 구간도 감지한다. | A 현재 상태/B 개별/C 통합의 선택 UI는 없으며 통합 요약 경로만 있다. 잠금 해제 전용 Windows 메시지와 아직 승인하지 않은 예상 준비일의 알림 재계산을 확인하지 못했다. OS 전달을 정확히 한 번 보장하지 않는다. `desktop.py:Workspace.refresh/main`, `desktop_timing.py:ReminderRuntime.refresh/_offer_recovery`, `qt_overlay.py:_WindowsEvents.nativeEventFilter/open_recovery`, `planning.py:refresh_today`. |
| 일부 | 6.6 오버레이 | **일부.** 별도 상단/본문 창, 상기·투과·조작 상태, 이전 포커스 복원 시도, ESC/헤더와 전역 숨김 단축키, 오버레이/접힘/AppBar, 좌우·투명도 조정이 있다. Explorer 재등록·작업영역 반환은 시험 코드가 있다. **M1 구현·시험(2026-12-07, 가짜 화면 주입):** 위치 저장 모델(기준 모서리 4개·간격·표시할 화면 규칙 마지막/주 모니터/고정·원래 모니터 복귀 옵션, `overlay_side` 이관), 작업 영역 안 보정(음수 좌표·작업 표시줄 축소 포함), 모니터 분리·재연결 복귀, 헤더 ≡ 메뉴와 트레이의 패널 위치·위치 초기화, P6 설정 기록·되돌리기 연동(PP-01~06, `tests/test_panel_placement.py`). | **M2 구현·시험(2026-12-07):** 화면 위에 띄우기 모드의 헤더 끌기(6px 문턱, 헤더·본문 `DeferWindowPos` 동시 이동, 12px 이내 16px 간격 자석(메뉴 모서리와 같은 자리), 놓일 곳 "화면 N · 모서리" 표시, 다른 화면 크기 재계산, Esc(폴링, 전역 훅 없음 — 외부 앱에도 전달됨)·캡처 상실·오른쪽 클릭 취소, 놓을 때 한 번의 "패널 위치" 기록, 헤더 접근성 설명)가 있고 PP-07·08을 `tests/test_panel_drag.py`와 `placement_smoke`의 `drag` 단계(SendInput, 외부 텍스트 창의 포커스 유지)로 확인했다. **M3 구현·시험(2026-12-07):** 설정 › 일반 › 상시 패널 세부의 표시할 화면 규칙(마지막/주 모니터/고정)·고정 모니터 선택·복귀 옵션, 모니터 배치 그림(`qt_monitor_map.py`, 비율·음수 좌표·1~4개 화면, 화면·모서리 클릭, 방향키·Enter, 접근성 설명), 크기 단계(높이 자동 420/작게 300/보통 520/크게 700, 너비 기본 352/넓게 480, 작업 영역에 맞춰 줄임), 접힌 요약의 화면·모서리·크기, 이 화면 기본값으로의 위치·크기 복원, 옛 좌우 콤보박스 삭제, ≡·트레이의 "직접 조정…"(방향키 10px·Shift 1px·Ctrl 가장자리·PgUp/PgDn 화면·Enter 확정·Esc 취소·이전 창 포커스 복원)을 `tests/test_panel_settings_ui.py`(PP-09~11)로 확인했다. **M4 구현·시험(2026-12-07):** 자리 확보·가장자리 접힘의 헤더 끌기와 모니터 이동(좌우 후보 고스트, 예약 반납 후 재예약, 접힘 탭의 세로 위치 저장, Esc·캡처 상실 취소, 한 건의 되돌리기)을 `tests/test_panel_drag_modes.py`(PP-12·13)와 `placement_smoke`의 `appbar-drag`·`edge-drag`(SendInput, `SPI_GETWORKAREA` 전후 비교)로 확인했다. **남은 것(실기):** 한글 조합 중 끌기의 IME 유지, 모니터 사이 끌기·혼합 배율, 다중 모니터 AppBar 이동, 끌기 중 Explorer 재시작, RDP, 직접 조정의 실제 포커스 반환·IME. 실기 대상: 끌기 중 한글 조합·Alt+Tab, 실제 복수 모니터 분리·재연결, 혼합 배율 이동, 메뉴 사용 중 외부 앱 포커스·한글 조합 유지, 절전·원격 복귀, 실제 기관 앱과의 클릭·포커스. `overlay_placement.py:place_panel/resolve_screen`, `qt_overlay.py:_place/_place_floating/fill_position_menu/add_tray_position_menu/_header_mouse/_drag_to/_end_drag/begin_adjust/_adjust_key`, `qt_preferences.py:commit_placement/_panel_settings`, `qt_monitor_map.py:MonitorMap`, `windows_python/placement_smoke.py`. |

## §7 전체 대시보드 및 정보 구조

| 구현 판정 | 항목 | 상태와 확인한 동작 | 미충족·검증 범위와 구현 위치 |
|---|---|---|---|
| 일부 | 7.1 탭과 레이아웃 | **일부.** 초기 통합 현황의 월 달력·네 상태 진행판, 월간 날짜 선택, 확인함·미처리·브리핑·계획/기록·설정으로 이동한다. 참고 학사/예상/확정 항목을 시각적으로 구별하며 좁은 창의 스크롤·키보드가 있다. | 주간 달력, 카테고리 스윔레인, 칸반 드래그앤드롭, 최근 완료 노출기간, 간략/상세 전환은 확인하지 못했다. `Workspace.refresh`에서 기록과 연간 업무는 공통 탭의 내부 페이지다. `desktop.py:Workspace.__init__/navigate/refresh/draw_calendar/draw_board`, `qt_board.py:fill_calendar/make_lane`, `planning_ui.py:PlanningPanel.__init__`. |
| 일부 | 7.1 공유 대화와 학사 | **일부.** 접는 대화 패널을 빠른 입력과 공유하며, 선택 업무 변경은 확인함 요청 ID를 유지한다. 학사 일정은 독립 참고 이벤트로 달력에 나오고 기본 알림·업무 완료가 없다. | 임의 학사일정에 사용자 개별 알림을 켜고 AI가 연관성을 추천하는 제품 경로는 확인하지 못했다. `desktop.py:_ensure_chat/_chat_in_quick_input/_restore_chat_from_input/open_row`, `qt_chat.py:TaskChat`, `operations.py:calendar_entries`, `planning.py:import_annual`. |
| 일부 | 7.1 브리핑 | **일부.** 기본 자동 팝업 없음과 수동 브리핑 탭의 미완료/제목/마감 순 정렬이 있다. | 오늘/기간별 마감·준비·대기·예상·미처리 종합 집계, 출근/퇴근/지정 시각 알림과 브리핑으로 여는 동작은 없다. `desktop.py:Workspace.refresh`의 `브리핑` 분기. |
| 일부 | 7.2 비개발자 UX | **일부.** 업무 진행판·미처리 자료함·AI 업무 습관 등 일상 명칭, 텍스트와 색 조합, 팝업 키보드 이동 및 다크 입력 대비 회귀, 날짜 미명시/추정 표시가 있다. 자동 등록/일부 대화의 가역 적용 및 이력을 제공한다. | 핵심 상태·업무 상세 수정 전반의 즉시 실행 취소/이력 복구, 모든 설정 기본값 초기화, 전체 화면의 상대 시간 병기와 접근성 실기 검증이 남는다. `qt_input.py:QuickInput`, `qt_board.py:CalendarDay/BoardRows`, `operations.py:undo_auto/save_details`, `task_chat.py:undo_task_chat`, `desktop.py:apply_theme`, `tests/test_qt_theme.py`. |

## §8 원본·검색·미처리 자료

| 구현 판정 | 항목 | 상태와 확인한 동작 | 미충족·검증 범위와 구현 위치 |
|---|---|---|---|
| 일부 | 8.1 보관 | **일부.** 붙인 원문/전사 텍스트, 이미지·파일 바이트와 추출문, 업무 연결을 SQLite에 저장한다. 복사본은 외부 파일 이동에 독립적이다. 연결 공유와 마지막 원본 연결 삭제를 구분한다. | 경로 연결과 접근 불가 UI, 해시 중복 제거가 없다. `추출 결과만` 전이 트리거는 문서 행 자체를 지워 일반 추출문도 함께 사라지고 제안 업무·근거는 남는다. 기존 저장소는 BLOB 방식이다. 취소/완료 기록과 자동 백업의 보존은 분리된다. `desktop_store.py:create_source/_insert_attachments/linked_sources`, `planning.py:delete_archive_sources`, `_desktop_schema.py:keep_extracted_only`, `planning_ui.py:_archive_page`. |
| 일부 | 8.1 검색 | **일부.** 업무명·구분·기록·원문·메모·파일명·발췌문을 로컬 부분 문자열로 찾고 결과에서 자료/업무를 연다. | 단일 오프라인 검색 화면에서 업무 구분·기간·상태·중요도 조건을 결합하는 기능과 AI 자연어 검색이 없다. FTS5 한국어 기준/성능 비교가 미입증된다. 기간별 내보내기와 대시보드 분류 필터는 별도 경로다. `planning.py:search/history/report/export_tasks`, `planning_ui.py:_refresh_records/_open_record`, `desktop.py:Workspace.refresh`. |
| 일부 | 8.2 상태·보존 | **일부.** 입력의 선저장, 진행 중 표시, 실패/대기/제외 보기, 원본 열기·수동 재분석·직접 등록·추가·이전 응답 복구, 검토 후 트랜잭션 등록을 지원한다. 이미지 판독 실패와 참조 전용을 구별하고 승인된 분량은 중복 적용하지 않는다. | 실행 중 창 닫기는 `QuickInput.reject`가 취소를 요청하는 경로로, 작업을 계속 수행한 채 상태만 배경에 유지할 수 없다. 내구 오류 타입·횟수·다음 재시도 시각·제외 사유 원장이 없고 사용자 재시도가 기본이다. 수동 재처리에서 기존 제안 일부와 수정 입력을 병합하는 범용 멱등 규칙은 없다. `qt_input.py:start/receive/reject`, `qt_inbox.py:MaterialsInbox.refresh/process_selected`, `desktop_store.py:save_receipt/replay_receipt/approve/dismiss_source`, `operations.py:resume_analyses`. |

## §9 아키텍처와 CLI

| 구현 판정 | 항목 | 상태와 확인한 동작 | 미충족·검증 범위와 구현 위치 |
|---|---|---|---|
| 일부 | 9.1 구성과 저장 | **일부.** Python/PySide6, 네이티브 오버레이, SQLite 트랜잭션·DB별 잠금, 로컬 파일 추출, 설치형 음성·PyInstaller/Inno/포터블 경로와 Python 상태 계산이 있다. 앱이 업무 검증과 변경을 수행하고 모델은 허용 응답만 제안한다. | 독립 첨부 저장소/FTS5는 없으며 BLOB/부분 문자열 검색으로 운영한다. View에서 저장소 직접 접근이 있고 모든 업무가 같은 서비스 경계를 사용하는 구조는 아니다. 스케줄러는 독립 프로세스가 아닌 UI 타이머다. `desktop.py:main/Workspace.refresh`, `working_database.py:working_database`, `desktop_store.py:_write`, `documents.py:read_document`, `qt_voice.py`, `windows_python/setup.iss`, `.github/workflows/python-desktop.yml`. |
| 일부 | 9.1 비동기 | **일부.** 구독 분석·대화·혼합 일지 AI 처리는 작업 스레드, 제한시간/취소/응답 복구 경로가 있다. | 빠른 입력 파일 선택에서 문서 추출·읽기와 자동 백업 `Workspace.refresh`의 SQLite 복사는 GUI 스레드에서 실행되며, 수동 백업도 `PlanningPanel._backup`에서 동기 호출한다. 무거운 로컬 PDF 자체는 별도 프로세스여도 기다리는 UI는 블로킹된다. `qt_input.py:attach/start`, `documents.py:_read_pdf`, `desktop.py:Workspace.refresh`, `planning_ui.py:_backup`, `planning.py:daily_backup/copy_database`. |
| 일부 | 9.2 엔진·인증 | **일부.** 공식 개인 구독을 사용한 Claude의 도구 인벤토리 검증, 인증/타임아웃/사용량 분류, Windows Job/cancel 처리, 앱 자체 기록·GUI 안내, 라이브 실패 시 수동 업무/알림 유지가 있다. | Codex는 실행 파일·구독 진단만 지원한다. 두 공식 구독 엔진 간 수동 **실분석** 전환, 공통 기능 어댑터 완전 구현, 기관 PC의 실행 격리와 실제 전송·취소 실측이 남는다. PATH shim 탐지는 배포 문제 해결 경로이며 원본 전송 권한과 구분한다. `claude.py:_verified_binary/_check_policy/_check_inventory/_exchange/_run_request/check_subscription/login_subscription`, `_claude_process.py`, `codex.py:check_subscription`, `qt_ai_settings.py:diagnose/use_claude`, `qt_input.py:refresh_analysis_engine`. |



## §10 데이터 모델

| 구현 판정 | 하위항목 | 상태 및 근거 |
|---|---|---|
| 일부 | §10.1 분류 → 그룹 → 업무 및 그룹 → 자료 | 일부. 업무별 분류는 `task_board.category` 문자열이다. 공문별 접수에 여러 `ai_registration_items`가 달리고 승인 후 하나의 원본이 여러 업무와 연결된다. 독립적인 `categories`, `work_groups`, `group_sources` 관계와 그룹 자식 상태 계산은 확인되지 않는다. `schedule_helper/_desktop_schema.py`의 `SCHEMA`와 `desktop_store.py`의 `_persist_response`, `approve`. |
| 일부 | §10.1 원본 → 파일 및 업무 ↔ 원본 | 일부. `ai_registration_images`, `ai_registration_documents`에 복사 바이트를 저장하고 `ai_task_sources`로 N:M 연결한다. 별도 `file_objects` 공유 저장소, 파일 해시 기반 중복 복사 방지, 저장 모드별 원본 경로가 없다. `DesktopStore._insert_attachments`, `linked_sources`, `operations.link_source`. |
| 일부 | §10.1 학사 기준일 → 업무 · 반복 회차 · 연간 예측 | 일부. `task_plan.anchor_task`는 업무 FK, `anchor_event`는 이름 참조다. 학사 일정은 이름·날짜 키이고 `calendar_entries`가 가장 가까운 동명 일자를 선택한다. 반복 규칙→회차→업무 FK와 규칙 ID·명목일 고유성을 구현한다. 연간 관측·연도별 결정·전환 업무의 준비일을 저장한다. 명시적 학사 발생 ID/revision과 연동 필드별 관계, 연간 패턴과 제안의 별도 PK는 없다. `operations.calendar_entries`, `PlanningStore._materialize_recurrences`, `annual_candidates`, `annual_preparation.save_annual_preparation`. |
| 일부 | §10.1 알림 · 입력 접수 → AI 요청 → 명령 묶음 | 일부. 체크포인트·알림 시도·연기·실패 접수·응답·승인 정보는 영속적이다. 입력 상태와 분석 시도 전체가 독립 엔터티로 연결되는 범용 `ai_requests`나 `command_batches`는 없다. `DesktopStore.save_receipt`, `replay_receipt`; `ReminderRuntime.refresh`; `_desktop_schema.py`의 접수·발송 DDL. |
| 일부 | §10.2 `categories`, `work_groups`, `tasks` | 일부. `tasks`+`task_board`+`task_deadlines`+`task_plan`+보관/취소 테이블로 이름·상태·분류·실제 기한/시각·중요도·완료 확인·대기·권장 착수 등을 구성한다. 안정적 category ID/색상·정렬·보관 메타데이터, 그룹 ID, 업무 공통 버전·description·target_summary·submit_to·wait_type/기다리는 사유는 대응 필드가 없다. `DesktopStore.tasks`, `operations.save_details`, `waiting.py`, `_desktop_schema.py`. |
| 일부 | §10.2 `sources`, `file_objects`, `source_files`, `group_sources`, `task_sources` | 일부. 접수 원문·메모·첨부 순서·추출 상태·확정 공문 키, 업무 링크를 저장한다. 근거는 제안 날짜·시각·조건·분류 및 공문 키 근거에 나뉘며 페이지/영역별 범용 근거 엔터티가 없다. `source_document_keys`와 `idx_document_key`가 문서 번호·발신처·시행일 후보를 제공한다. `DesktopStore.source`, `operations.matches`, `confirm_key`, `link_source`; `_desktop_schema.py`. |
| 일부 | §10.2 `academic_events`, `task_date_links`, `work_calendar` / `calendar_exceptions` | 일부. 학사 이벤트는 이름과 날짜로 저장되고, 기본 휴일과 사용자 날짜별 근무/휴무/단축 예외를 합성한다. 학사 일정 시작·종료·출처·알림 정책·revision 및 기준일 링크의 단위·보정 별 필드, 사유와 적용 범위가 있는 근무 예외 엔터티는 없다. `operations.calendar_entries`, `desktop_timing.read_workday_calendar`, `qt_preferences.PreferencesPanel`. |
| 일부 | §10.2 `recurrence_rules`, `recurrence_occurrences`, `annual_patterns`, `annual_suggestions` | 일부. 반복은 일간/주간, 시작일·활성 여부·회차 보존을 지원한다. 월간·건너뛰기·규칙 revision·회차별 override·종료일·휴일 처리는 없다. 연간은 관측·앵커·연도 응답·전환·취소근거·권장 착수를 다루나 독립 패턴/제안 엔터티와 산정식 revision은 없다. `_desktop_schema.py`, `PlanningStore._materialize_recurrences`, `annual_candidates`, `decide_annual`, `annual_preparation.py`. |
| 일부 | §10.2 `notification_policies`, `notification_events` | 일부. 전역·분류·업무별 상속, 네 모드, 사전 단계, 조용한 시간, 큐·묶음·연기·발송 미확인·복구가 있다. `sample_settings`와 작은 관계 테이블에 분산된다. 발송 키는 `(task_id,intended_utc)`로 대상 종류·단계별 독립 키/시도 횟수·구조화 오류의 범용 발생 원장은 없다. `NotificationPreferences.mode`, `ReminderRuntime.refresh`, `_display`, `_desktop_schema.py`. |
| 일부 | §10.2 `inbox_items`, `conversations`, `messages`, `ai_requests`, `command_batches`, `command_items` | 일부. 접수 상태/실패 플래그/원문 revision·승인 제안·응답 선저장·재처리, `workspace_chat`의 업무별 세션/대화 메시지, 승인·되돌리기 경로가 있다. 영속 시도 횟수·재시도 시각·실패 종류·모든 요청의 엔진 버전·공통 idempotency 및 의존 명령 원장은 없다. `DesktopStore.replay_receipt`, `restore_inconclusive_reviews`, `TaskChatStore.start_task_chat`, `review_task_chat`, `MaterialsInbox.refresh`. |
| 일부 | §10.2 `user_rules`, `rule_suggestions`, `change_log`, `app_settings`, `scheduler_checkpoint` | 일부. `habit_proposals`·`habit_evidence`로 규칙 후보·근거·승인, `task_history`로 변경 이력, `sample_settings`·`reminder_checkpoint`로 설정·발송 시점 추적을 구현한다. 범용 사용자 규칙·버전·우선순위·충돌 복구·효과 수준 정책 및 트랜잭션 ID/전후 JSON/actor/undo_of 공통 원장이 없다. `PlanningStore.resolve_habit`, `operations.undo_auto`, `task_chat.py`, `_desktop_schema.py`. |
| 일부 | §10.2 제약·마이그레이션·저장 일관성 | 일부. FK와 `BEGIN IMMEDIATE`, 구조 검증과 변경 전 SQLite 사본, ISO 날짜·시각 파싱, 실제와 AI 추정의 분리, 보관 및 링크 보호, SQLite 마스터 설정이 있다. 전용 버전 원장·날짜/시각에 대한 전역 DB 조합 제약·제안된 모든 인덱스·한국어 전문 검색은 확인되지 않는다. 일부 기존 테이블의 연결은 FK 보호가 약하다. `DesktopStore.__init__`, `_write`, `_ensure_schema`, `_snapshot_before_migration`, `working_database.validate_workspace_snapshot`, `deadline_evidence.requires_date_confirmation`. |

## §11 AI 명령 계약

| 구현 판정 | 하위항목 | 상태 및 근거 |
|---|---|---|
| 일부 | §11.1 입력 범위·신뢰 경계 | 일부. `build_source_prompt`는 `user_instruction`·`materials`·선택 기존 분류를 별도 JSON 필드로 만들고, `QuickInput.start`는 선택 원문·메모·캡처만 보낸다. `task_chat._context`는 같은 업무 인스턴스/대화 세션에서 제한된 최근 대화만 조회한다. 공통 요청 ID·KST 기준시각·읽기 전용 후보 안정 ID/version·학사/규칙 관계를 포함한 범용 명령 입력 계약은 없다. `claude._input`, `build_source_prompt`, `task_chat._context`, `start_task_chat`. |
| 일부 | §11.1 엄격한 구조 검증 | 구현 및 범용 계약 부분. `claude._read_object`와 `parse_receipt`가 중복 키·크기·필드·날짜·개수·자료 제안을 검증하고 `parse_task_update`는 별도 선택 업무의 제한된 응답만 허용한다. 문서 명령은 실행 SQL/경로/작업 코드로 통과할 수 없다. 공통 JSON Schema 문서·복합 명령 계약이 없고 Python 검증과 전용 응답 스키마를 쓴다. |
| 일부 | §11.2 구조 예시와 action 세트 | 일부. 등록 경로는 `tasks[]`, 문서 키·참고 이유, 날짜 상태·인용·시각·조건·분류를 지원한다. 선택 업무 대화는 `NONE`/`COMPLETE`/`DEADLINE`; 완료·마감 제안은 명시 확인 뒤 Python이 적용한다. `CREATE_WORK_GROUP`·일반 UPDATE/DELETE/카테고리/학사·반복/규칙/조회 액션의 단일 프로토콜, `schema_version`, operation ID/depends_on, 페이지 근거 위치, 대상/제출처·확인 질문의 모델 필드가 없다. 완료 확인 질문은 등록 시 업무명으로 로컬 생성한다. `claude.parse_receipt`, `parse_task_update`, `TaskChatStore.review_task_chat`, `DesktopStore._insert_task`. |
| 일부 | §11.3 ① 선저장, ② 전송/엔진 결정 | ① 구현. `QuickInput.add/start`가 원본·첨부·메모를 선저장하고 분석 시도에서 원본 revision을 잡는다. ② 부분. Claude만 소스 전송 가능, Codex는 진단만 가능하며 B/C 전송 정책과 공통 선택 맥락은 없다. `DesktopStore.create_source`, `append_source`, `claude._run_request`, `codex.check_subscription`. |
| 일부 | §11.3 ③ 검증, ④ 승인·의존 | 일부. 등록에서 근거·날짜·카테고리·원본 연결을 검증하고 응답이 없는 경우 재시도 대기로 남긴다. 자동 등록은 텍스트 근거·정책·중복 조건을 만족하는 신규 등록에 한정한다. 선택 업무 대화는 로컬 날짜 해석과 명시 승인 경로가 있다. 임의 명령 간 선행 의존·부분 성공 계약은 없다. `DesktopStore.replay_receipt/approve`, `deadline_evidence`, `operations.apply_auto`, `TaskChatStore.review_task_chat`. |
| 일부 | §11.3 ⑤ 경합, ⑥ UI 갱신, ⑦ 실행 취소 | 일부. 원본 revision·receipt unique/승인 플래그, 대상 업무 instance·이전 값 재검증, 단일 SQLite 쓰기와 UI 갱신, 자동 등록/대화 변경의 충돌 보호된 되돌리기를 갖춘다. 일반 업무 수정 모두를 포괄하는 optimistic version과 공통 역작업 이력은 없다. `DesktopStore.save_receipt/approve`, `QuickInput.receive/approve`, `Workspace.refresh`, `operations.undo_auto`, `task_chat.py`의 `review_task_chat`, `undo_task_chat`. 강제 종료 복구는 `tests/test_poc6_product_recovery.py`의 원본·응답·승인 중단 시험 근거가 있다. |
| 일부 | §11.3 [검증] | 일부. 합성 주입/CLI/스키마, 무결성 및 실패 시험이 있다. 실제 양 엔진 구독의 동일 계약·복합 롤백·긴 입력/실무 표본은 미검증이다. `tests/test_claude.py`, `test_codex.py`, `test_poc6_product_recovery.py`, `schedule_helper/registration_probe.py`, `quality_runner.py`. |

## §12 보안 및 외부 전송

| 구현 판정 | 하위항목 | 상태 및 근거 |
|---|---|---|
| 일부 | §12.1 기본 A·마스킹 B·확인 C와 기관 우선 | 일부. 선택 자료 전송, 첫 실행/설정/빠른 입력의 외부 전송 안내는 있다. B/C 설정·조합·탐지·이미지 마스킹이 없고, 기관 정책은 안내이며 강제 차단 프로필은 없다. `desktop.main`의 첫 실행 안내, `AiSettings`, `QuickInput.refresh_analysis_engine/start`, `claude._user`. Q57의 기본 무검사는 B/C 지원의 삭제 근거가 아니다. |
| 일부 | §12.1 원본 우회 금지·관련 데이터 최소화 | 일부. `QuickInput.start`는 로컬 추출 텍스트와 선택 캡처를 보내고 첨부 파일 원본 바이트 전체를 CLI에 전달하지 않는다. `task_chat._context`는 해당 대화로 제한한다. 이미지·메모가 원래 선택 자료로 전달되는 A만 동작하며, B/C 경로 자체가 없어 모든 정책에서 우회가 없다는 인수는 불가하다. `claude._user`, `documents.read_document`, `QuickInput.start`; 명시적 품질 실측은 `quality_runner.capture`에서 별도 동작한다. |
| 일부 | §12.2 DB·PC·실행 접근 제어 | 일부. Claude는 확인한 네이티브 바이너리·일회성 폴더·제한된 환경·MCP/도구/스킬/메모리 사전 점검·비정상 응답 세션 중단을 사용하고, Codex는 원본 전송을 차단한다. Windows 작업 개체는 프로세스 정리에 쓰이며 OS 수준 전역 파일 읽기 격리를 입증하지 않는다. 실제 현장 구독·정책·서비스 도구까지 포함한 격리 인수는 미확인이다. `claude._verified_binary`, `_check_policy`, `_check_inventory`, `_exchange`, `_run_request`; `_claude_process.CliProcess`; `codex.check_subscription`. |
| 일부 | §12.2 인증·로그·데이터 보존 | 일부. 공식 Windows `auth login --claudeai`와 공급자 상태 확인을 사용하고 앱은 토큰을 수집하지 않는다. 기본 진단은 제한된 상태 코드·집계다. 별도로 사용자가 요청한 품질 수집은 시험 응답 상태/결과 파일을 지정 경로에 보관하므로 일반 장애 진단과 구별해야 한다. DB·첨부·백업에 앱 층 암호화나 명시적 ACL 강제 증거는 없다. 자료는 사용자 파일 권한에 의존한다. `claude.login_subscription`, `_private_environment`, `subscription_probe`, `quality_runner.capture`, `PlanningStore.copy_database`. |
| 일부 | §12.2 신뢰하지 않는 문서·첨부 | 일부. CLI 자료와 권한을 분리하고 Office ZIP 경로·중복·암호·용량·DTD 검사, 로컬 PDF 작업자의 용량/시간 제한, 링크를 실행하지 않는 텍스트 미리보기가 있다. 구형 DOC/XLS/HWP 및 모든 공격/손상 입력은 지원 또는 검증되지 않는다. `documents._safe_archive_path`, `_OfficeZip`, `_BoundedTree`, `_read_pdf`, `qt_details.source_view`, `claude.INSTRUCTIONS`. |



## §13 설치, 운영 및 백업

대상은 `python-v1.0.0-rc5` (`96e7e47`)의 Python/PySide6 제품이다. 새 첨부 원 설계 v2.0 §13~15와 부록 A, 독립 검토 P0-8·PoC 0·6 및 Q47~65, PDF 4·6·7쪽을 대조했다. PDF 4·7쪽은 렌더도 확인했다. 설치·데이터 경로·브리핑의 세부는 원 명세가 기준이다. 아래 로컬 재검증은 합성 업무 DB와 Qt 오프스크린 시험이다.

| 구현 판정 | 조항 | 판정 | 코드와 인수 근거 |
|---|---|---|---|
| 일부 | §13.1 사용자 계정 설치·제거·시작, Python 없이 실행 | 구현 경로 있음, 기관 인수 미확인 | Inno Setup `PrivilegesRequired=lowest`, 시작 메뉴·제거 항목·설치 실행 경로와 PyInstaller onedir/ZIP, HKCU 로그인 실행 설정이 있다. CI는 고정 0.8.5 위 업데이트와 설치·포터블의 첫 실행 및 PDF 작업자를 시험한다. 기관 표준 사용자, 정책·SmartScreen·보안 제품, 제거 뒤 시작프로그램 값과 데이터 보전은 별도 실측이다. [설치](windows_python/setup.iss) · [패키지 시험](windows_python/package_smoke.py) |
| 일부 | §13.1 최초 마법사 ①~⑤ | 일부 | 새 DB, 외부 전송 안내 한 번과 `first_run_notice=1`이다. 기본 업무 구분 3개 참조 사전은 미확인이다. 엔진/로그인, 설치형 음성, 일지·학사일정 이관, 패널/알림/근무 종료는 각자 메뉴에 있고 단계별 건너뛰기·진행 및 테스트 결과를 묶는 마법사는 없다. 수동 업무 관리 진입은 독립적으로 가능하다. [첫 실행](schedule_helper/desktop.py#L825) |
| 일부 | §13.1 CLI 경로·버전·인증 | 일부 | RC5는 검증된 Claude 네이티브 후보·버전·계정, GUI 로그인과 합성 시험 호출, 서명된 PATH 실행본과 shim-only 포장 시험을 제공한다. Codex는 설치·로그인 진단이며 실제 자료 분석은 보류다. 미설치 GUI 지원의 실제 표준 사용자 성공은 미확인이다. [Claude](schedule_helper/claude.py) · [Codex](schedule_helper/codex.py) · [CLI 포장 시험](windows_python/subscription_smoke.py) |
| 일부 | §13.1 업데이트, 이관, 복구, 안전 모드 | 일부 | 설치 EXE 재실행/새 ZIP 해제, 버전·DB·quick_check·최근 백업 진단이 있다. 스키마 변경은 쓰기 트랜잭션과 사전 스냅샷으로 보호한다. 배포판 업데이트 확인·설치 실패 시 이전 실행 파일 롤백·일반 업데이트 전 강제 백업·부팅 실패 전용 GUI 복구·안전 모드는 미확인이다. [진단](schedule_helper/desktop.py#L358) · [이관](schedule_helper/desktop_store.py#L154) |
| 일부 | §13.2 앱과 사용자 데이터 | 기능상 구현/설계안 차이 | 실행 파일은 `%LOCALAPPDATA%\Programs\ScheduleHelperPython`, 업무 DB는 `%LOCALAPPDATA%\ScheduleHelperSample\tasks.sqlite3`다. 첨부·대기 바이너리는 DB BLOB, CLI 작업영역은 임시 폴더다. 물리 `attachments/`, `queue/`, `config/`, `logs/` 구조는 설계안이며 SQLite BLOB는 단일 스냅샷 정합성에 이점이 있다. [기본 경로](schedule_helper/desktop.py#L682) · [스키마](schedule_helper/_desktop_schema.py) |
| 일부 | §13.2 포터블 별도 저장과 동시 연결 | 일부 | 명시적 `--db`로 분리하거나 DB 단위 락으로 동시 쓰기를 막는다. 설치본·ZIP의 보통 실행은 기본 DB를 공유하고 별도 포터블 저장 루트 선택이 없다. USB·UNC/NAS나 동기화 경로의 실기와 경고는 독립 검토 권고이다. [프로필/DB 락](schedule_helper/working_database.py#L164) |
| 일부 | §13.3 수동·자동·외부 목적지 | 일부 | 수동 사본은 선택 폴더, 30일 자동 사본은 실행 중 DB 옆 고정 폴더다. 사용자 고른 외장/추가 폴더의 자동 저장·목적지별 상태는 없다. ‘내 문서’는 초기 경로 제안이고 독립 검토는 OneDrive 리디렉션의 경고를 권고한다. [백업 UI](schedule_helper/planning_ui.py#L195) · [일일 실행](schedule_helper/desktop.py#L387) |
| 미구현 | §13.3 백업 파일 오류 시 이전 정상본 보존 | **미구현, 재현** | 새 스냅샷보다 30일 바깥 정리를 먼저 한다. 정상 `automatic-2026-10-01.sqlite3` 하나만 남긴 합성 DB에서 2026-12-05 실행과 `OSError(ENOSPC)`를 주입하니 `old_preserved=False, current_exists=False`였다. 새 사본의 원자적 발행과 선삭제 금지는 별도 보증이다. 런타임 자동 경로는 SQLite 오류도 동일하게 처리할 필요가 있다. [정리와 발행](schedule_helper/planning.py#L700) |
| 일부 | §13.3 정합성·복원 | 상당 부분 있음 | 온라인 Backup API로 원본·첨부·설정·이력·대기를 같은 스냅샷에 담고, 임시 파일을 integrity_check 및 관계·날짜·설정 검사 후 새 이름으로 발행한다. 복원은 별도 파일을 검증하고 사용자 승인 후 다음 일반 실행 선택만 원자적으로 전환한다. 해시 manifest는 설계안이고, 실제 복원 뒤 회차·알림 중복 및 정상 실행 승인 확인은 남아 있다. [복사](schedule_helper/planning.py#L730) · [복원](schedule_helper/working_database.py) |
| 일부 | §13.3 Q58 삭제·보존 | 일부 | PDF 6쪽과 실제 UI 모두 원본 삭제에서 자동 백업 최대 30일과 수동 사본 별도 관리를 알린다. 공유 원본은 연결만 해제한다. 앱이 중단됐거나 외장 매체가 없으면 물리 정리가 다음 성공한 관리까지 늦어질 수 있다. Q56/59는 상시 감시를 철회했고 Q58은 백업 즉시 파기를 요구하지 않는다. [삭제 확인](schedule_helper/planning_ui.py#L548) · [공유 검증](schedule_helper/planning.py#L316) |

## §14 기본값 및 설정 결정표

PDF 7쪽은 네 줄 프리셋 먼저, 고급 항목 접기, 18:00 임시 값을 표시한다. 검토 Q53·Q57·Q61이 초기안을 조정했다. 목업/검토 Q48의 고급 API 키 문구는 원 설계 §16 Q24 및 후속 제품 범위의 제외와 구분한다.

| 구현 판정 | 항목 | 현행 값/차이 |
|---|---|---|
| 일부 | 업무 구분 | 기본 3개 독립 시딩 미확인. 화면은 사용된 업무 분류를 취합한다. [분류 필터](schedule_helper/desktop.py#L398) |
| 일부 | 패널 노출 | 마감만·전체·우선순위·혼합 선택, 현행 기본은 혼합(3)이다. 명세의 혼합 기본값은 제안에 해당한다. [표시 설정](schedule_helper/overlay_placement.py#L56) |
| 일부 | 미리 챙길 업무 | 권장 착수일 표시가 있다. 혼합은 임박·초과 등 상태와 우선순위를 사용한다. 기본 3일은 제안이고 범용 준비 기간 설정은 미확인이다. [패널 그룹](schedule_helper/qt_overlay.py#L681) |
| 일부 | 미리 챙길 최대 건수 | 현행 혼합은 나머지 일반 업무를 5건으로 제한하고 초과·도달·임박 및 우선순위가 있는 업무를 상한 밖에 둔다. 사용자가 상한을 설정하는 증거는 없다. [혼합 필터](schedule_helper/overlay_placement.py#L88) |
| 구현됨 | 알림 개입 수준 | 네 단계, ‘일반적으로’ 기본값이 있다. [프리셋 UI](schedule_helper/qt_preferences.py#L247) |
| 일부 | 반복 알림 주기·횟수·임박 | 적극적 분 간격 목록 설정이 있다. 기타 모드의 모든 간격·횟수 조정은 미확인이다. [분 간격 설정](schedule_helper/qt_preferences.py#L163) |
| 일부 | 날짜만 있는 마감 | Q53에서 근무 종료와 17시 선행 경고를 구분했다. 초기 종료 미설정이며 종료시각 불명일 때 날짜가 지난 뒤 초과로 표시한다. [초과 계산](schedule_helper/desktop_timing.py#L210) |
| 일부 | 대기 확인 | 날짜+시각 저장 경로가 있고, 대기 등록은 익일 날짜를 제시한다. 09:00 자동 제시는 초기 제안이다. [대기 등록](schedule_helper/desktop.py#L645) |
| 일부 | 학사일정 알림 | 참고 일정은 기본 무알림과 부합한다. 개별 활성화 및 AI 추천은 미확인이다. [참고 일정 공급](schedule_helper/operations.py) |
| 일부 | 브리핑 | 수동 탭·기본 자동 팝업 없음. 선택적 확인 알림은 미확인이다. [브리핑 화면](schedule_helper/desktop.py#L468) |
| 구현됨 | 올해 해당 없음 | 해당 연도 결정을 저장하며 차기 후보의 근거에 반영하는 경로가 있다. [연도 결정](schedule_helper/planning.py#L257) |
| 일부 | AI 학습 | 완료 패턴 감지 후 사용자 습관 승인. 명시 학습 및 같은 수정 유형 학습은 별개다. [완료 패턴](schedule_helper/planning.py#L493) |
| 일부 | AI 승인 | 자료 등록 옵션 세 가지, 초기 ‘모두 확인’은 Q20의 위험도 기반 C 기본과 차이다. 기존 업무 완료/마감 변경의 보호를 별개로 검증한다. [승인 모드](schedule_helper/qt_preferences.py#L256) |
| 일부 | AI 엔진 | 수동 선택, Claude 분석, Codex 실분석 보류. [연결 설정](schedule_helper/qt_ai_settings.py) |
| 일부 | 전송 정책 | 명시 입력과 기본 민감검사 생략은 Q52/57에 부합. 선택형 마스킹/확인의 B/C 경로는 미확인이다. [최초 전달 안내](schedule_helper/desktop.py#L825) |
| 일부 | 원본 보관 | 원본과 추출/추출만 두 방식. 경로 참조 모드는 없다. [보관 선택](schedule_helper/planning_ui.py#L203) |
| 구현됨 | 패널 방식 | 설정에는 ‘화면 위에 띄우기’(저장값 0)·가장자리 접힘·자리 확보로 표시한다. 검토 Q61의 기본은 화면 위에 띄우기(오버레이)다. [표시 기본값](schedule_helper/overlay_placement.py#L56) |
| 구현됨 | 투명도와 해제 | hover 조절, 헤더·ESC가 있다. 코드 85% 투명은 15% 불투명이다. 설정에는 ‘마우스를 올렸을 때 보이는 정도 15%’로 표시하며 저장값은 그대로다. [hover 설정](schedule_helper/overlay_placement.py#L61) |
| 일부 | 재시작/복귀 알림 | 통합 요약 C, A/B 선택 미확인. [복귀 집계](schedule_helper/desktop_timing.py#L489) |
| 구현됨 | 근무일 | 주중, 공휴일 번들, 사용자 예외·단축 종료가 있다. [근무일](schedule_helper/desktop_timing.py#L43) |
| 일부 | 중요도 | UI/DB 세 단계. 원본에서는 제안이며 이번 사용자 지시 J에서 네 단계가 확정됐다. [우선순위 스키마](schedule_helper/_desktop_schema.py) |
| 일부 | 마감 추정 | 명시/추정/확인/판독 불가를 구분. 실제 모델의 추정 품질은 별도다. [근거 판정](schedule_helper/deadline_evidence.py) |
| 일부 | 대시보드 | 통합 현황 진입. 독립 업무 기록 대신 ‘연간 업무·기록’ 하위이며 마지막 탭 기억은 미확인이다. [상위 탐색](schedule_helper/desktop.py#L167) |
| 일부 | AI 입력 UI | 빠른 입력·우측 대화, 대화 이동/복귀. 복합 상태 보존은 AT-14 검증이다. [대화 동작](schedule_helper/desktop.py) |
| 일부 | 완료 기록 | 진행판 최근 기간과 별개인 이력·보관 조회. [기록·검색](schedule_helper/planning_ui.py#L225) |
| 일부 | 백업 | 매일·30일과 수동 경로. 추가 자동 경로 및 실패 전 이전 사본 보전은 미충족이다. [백업 회전](schedule_helper/planning.py#L700) |
| 일부 | 다중 알림 | 긴급 개별/일반 5분 혼합. 방식 전환과 묶음 폭 모두의 조정은 미확인이다. [묶음·집계](schedule_helper/desktop_timing.py) |
| 일부 | 설치 | 사용자 계정 설치/포터블, Q49로 음성은 설치형뿐이다. [설치형 음성](schedule_helper/qt_voice.py) |

설정 근거는 [환경설정](schedule_helper/qt_preferences.py) · [시간 엔진](schedule_helper/desktop_timing.py) · [표시 정책](schedule_helper/overlay_placement.py) · [계획](schedule_helper/planning.py) · [레이아웃](schedule_helper/desktop.py#L167)이다.

## §15 인수 시험 및 출시 조건

구현 상태는 아래 AT 표에서 시험별로 판정했다. 정식 출시 판정은 미완료다.

출시 게이트는 모든 합의 기능과 AT, 미해결 제약 사용자 조정, 기관 PC AI 연결·정책, 백업 복원, 설치·제거 확인을 요구한다. RC5의 패키지 시험과 로컬 경로로 이를 대신할 수 없다. 종전 감사에서 원문과 AT가 미제공이라는 주기는 당시 조건이며 이번에는 전문을 확인했다.


## 변경 전 기준의 AT-01~32 인수 시나리오

상태는 제품 구현 범위다. 이번 감사에서 원문 §15의 실제 자료·Windows 환경까지 인수 통과로 판정한 시나리오는 0건이다.

| ID | 구현 상태 | 원문 시나리오 및 합격 조건 | 현재 코드·실행 증거·결손 |
|---|---|---|---|
| AT-01 | 일부 | 스크린샷 한 장을 복사해 AI 팝업에 붙여넣기. 공문과 독립 업무 생성, 대상/기한/근거 보존, 패널 표시 | 스크린샷 1장 → 공문과 독립 업무 생성, 대상·기한·근거 보존, 패널 표시. `QuickInput.start/approve`, `claude.parse_receipt`, `OverlayController.update`가 입력·검토·표시를 제공한다. 공문 묶음 및 구조화 대상 보존은 일부다. 합성 이미지·복구, 스크린샷 UI 부분 검사. 로그인된 실제 모델과 기관 공문으로 전체 인수 미실행. |
| AT-02 | 일부 | 같은 공문의 복수 캡처·첨부 및 다른 공문을 혼합 입력. 관련 자료 자동 묶음, 별개 공문 분리, 독립 마감만 업무 분리 | 같은 공문의 복수 캡처·첨부와 다른 공문 혼합 → 관련 원본 자동 묶기, 별개 공문 분리, 독립 마감만 분리. `QuickInput.start`가 복수 원본을 담고 `operations.matches`가 후보 연결을 제시하나 혼합 입력을 여러 묶음으로 나누는 모델이 없다. 합성 연결 사례 부분 검사. 원문 요구 전체 미충족. |
| AT-03 | 일부 | 교수 7명 확인서 취합. 하나의 업무, 대상 요약 및 확인 문구, 개별 회신 입력 없음, 직접 완료까지 상기 | 교수 7명 확인서를 단일 업무로, 대상 요약과 완료 조건, 회신별 입력 없이 완료할 때까지 노출. 완료 조건과 반복 노출은 있으나 단일 건 유지 및 대상 수 보존을 강제하는 구조가 없다. `claude.build_source_prompt`, `DesktopStore.approve`, `ReminderRuntime.refresh` 합성 알림 동작 부분 검사. 공식 7명 종단 사례 미실행. |
| AT-04 | 일부 | 기한이 잘린 이미지/암호 파일/잘못된 CSV. 원본 유실 없음, 판독 불가 정보 허위 생성 없음, 사용자 확인 또는 미처리 자료함 | 잘린 이미지·잠긴 파일·잘못된 CSV의 원본을 남기고 모르는 값을 확인 또는 자료함에 남김. `documents.read_document`, `QuickInput.review_details`, `DesktopStore.replay_pending_receipts`로 부분 충족. 합성 파일 처리·기한 근거·복구 검사. 원문에 적힌 세 자료를 한 시나리오로 넣고 회신까지 대조한 실제 구독/현장 실행은 미실행. |
| AT-05 | 일부 | 기한 없는 구두 지시 및 '금주 중'. 권장/추정 날짜와 실제 기한 구분, 실무 확인 가능한 알림 생성 | 기한 없는 구두 지시와 ‘금주 중’에서 권장·추정·실제 분리와 실행 가능한 알림. `QuickInput.review_details`, `desktop_timing._signals`로 확인 및 수동 알림 가능. 권장 완료일과 추정 알림, 날짜 기본 알림 연결이 빠져 일부. 합성 근거·타이밍 검사. 한국어 발화와 모델→등록→알림 전체 미실행. |
| AT-06 | 일부 | 정정 공문 및 동일 공문 재입력. 중복 방지, 실제 마감 변경 승인, 원본 및 변경 이력 보존 | 정정 공문·동일 공문에서 중복 방지, 기한 전후 승인, 원본 및 이력 보존. `operations.matches/link_source/deadline_change`가 기존 후보와 변경 절차 일부를 지원하나 파일 해시·정정 관계·자동 변경 제안 경로가 빠져 있다. 합성 중복 승인/거부 검사. 공식 정정 공문 연속 사례 미실행. |
| AT-07 | 구현됨 | 업무 도중 긴급 전화로 다른 업무 수행. 별도 시작/중단 기록 없이 미완료 업무가 정책에 따라 계속 상기 | 급한 전화 중단 뒤 시작/중단 기록 없이 정책대로 미완료 상기. 상태 강제 없음과 패널·시그널·체크포인트 경로는 있다. `DesktopStore.set_status`, `ReminderRuntime.refresh`, `OverlayController.update` 합성 타이밍 및 Windows 러너의 패널 포커스 증거 있음. 실무 전화 전환 현장 인수 미실행. |
| AT-08 | 일부 | 대기 확인 및 완료. 회신 대기 상태 유지/반복 상기, 지정일 대기는 자동 복귀, 마감 유지 | 회신 대기에서 반복 상기/완료, 지정일 자동 복귀 및 기한 유지. `PlanningStore.set_waiting/resolve_waiting`의 계속 대기/명시 복귀와 `_signals`는 있으나 지정일 자동 복귀가 없다. 합성 대기/알림 검사. 자동 복귀 요구 미충족. |
| AT-09 | 일부 | 알림 무시/연기/팝업 끄기. 업무 미완료 유지, 설정대로 이후 알림만 변경, 완료와 구분 | **일부.** `OverlayController._show_reminder_card`의 확인은 창만 닫고 `defer`는 `ReminderRuntime.snooze`를 호출한다. 완료는 별도 액션인 `Workspace.complete`로 확인 문구를 요구한다. `PreferencesPanel._add_override`의 개별 `quiet` 우선 정책은 이후 알림을 끌 수 있지만 알림 표면에 해당 업무 팝업 끄기 자체는 없다. [알림 액션](schedule_helper/qt_overlay.py#L913) · [영속 연기](schedule_helper/desktop_timing.py#L274) · [설정](schedule_helper/qt_preferences.py#L199) 동일 업무의 실제 알림 창에서 무시→연기→끄기를 각각 실행한 뒤 재시작한다. 상태/마감/보드 유지, 재예약 시각, 이미 대기 중인 알림 억제, 완료 대화 취소가 모두 업무 완료와 독립적이어야 한다. |
| AT-10 | 일부 | 동시에 22건의 알림 발생. 개별·통합·혼합 모드 전환, 긴급 개별 노출, 중복 팝업 방지 | **일부.** `_Signal.batchable`, `ReminderRuntime._claim_released/_display`는 일반 5분 묶음, 긴급 우선과 채널 점유 분리, `(task_id,intended_utc)` 유일 키를 구현한다. 현재 설정에는 개별/통합/혼합 UI와 5분 변경이 없다. 시험은 2건 일반과 단일 긴급/채널 경쟁을 다루며 22건 변환을 증명하지 않는다. [묶음 엔진](schedule_helper/desktop_timing.py#L431) · [긴급 우선 시험](tests/test_desktop_timing.py#L176) 22건에 급한 업무 2건과 일반을 섞고 3모드 각각의 정수 합계, 급한 업무 지연 없음, 과거 알림의 중복 없음, 통합 클릭이 해당 항목 목록을 여는지 실제 Windows에서 대조한다. |
| AT-11 | 일부 | PC 종료 후 재부팅, 절전 및 잠금 복귀. 마감/대기/예상/반복 회차 재계산, 기본 통합 상기, 중복 생성 방지 | **일부·현장 미검증.** `Workspace.refresh`와 `PlanningStore.refresh_today`, `ReminderRuntime.refresh/_offer_recovery`가 체크포인트, 대기 시간, 새 초과, 반복과 기본 통합 요약을 제공한다. `_WindowsEvents.nativeEventFilter`에 전원 복귀 메시지 경로가 있다. 잠금 해제 전용 Windows 세션 훅, 미전환 예상 준비 알림, 원문 A/B/C 복귀 모드가 확인되지 않는다. 프로세스 중단/시계 역행 시험과 실제 재부팅·최대절전·잠금은 구별한다. [전원 이벤트](schedule_helper/qt_overlay.py#L183) · [복귀 워크플로](schedule_helper/desktop_timing.py#L342) · [제품 중단 시험](tests/test_poc6_product_recovery.py#L256) 실제 Windows 재부팅·절전·최대절전·잠금 해제와 시계 역행 전후에 미처리 예상, 대기 09:00, 이미 무시/연기한 항목, 독립 회차를 같은 프로필에 배치해 검증한다. |
| AT-12 | 일부 | 오버레이 상기/통과/조작 모드. 본문 hover 시 투과 및 배경 클릭 가능, 헤더 클릭 후 패널 조작 가능, 기본 포커스 비탈취 | **핵심 구현·기존 Windows 기계 검증 근거 있음.** `OverlayController._set_input/_poll_pointer/_restore_if_taken`은 헤더와 본문을 분리하고 본문 통과·투명도와 수동 편집을 제어한다. `placement_smoke.main`은 외부 프로세스, 5개 탭 위치, 헤더의 클릭 누출, foreground 전환, 알림 포커스를 검사한다. Linux Qt 대상 실행은 실제 HWND 판정을 재검증하지 않는다. [윈도우 입력](schedule_helper/qt_overlay.py#L549) · [네이티브 검사](windows_python/placement_smoke.py#L218) · [기존 Windows 근거](https://github.com/cuuura/schedule-helper/actions/runs/47517696009) 이 기준 커밋의 Windows 네이티브 프로브는 본문 클릭 1/5 전달에서 실패했다. 재검증과 함께 기관 PC 한글 IME, 실사용 키보드/배율/원격 조합을 별도 기록한다. |
| AT-13 | 일부 | AppBar·접힘·트레이 전환 및 멀티모니터. 가림/작업 영역 정책 정상, 종료 후 작업 영역 복원, 화면 배율 대응 | **일부.** `WindowsAppBar` 및 `OverlayController.configure/_place` 근거가 있고 트레이 숨김 경로는 `desktop.main`에 있다. `placement_smoke.main`은 OS 가용 화면의 Qt/Win32 DPI 및 정합성, 작업 영역 복원과 `TaskbarCreated` 재등록을 확인하며, 혼합 DPI가 관찰되지 않았을 때 그 사실을 출력한다. **M1:** `OverlaySettings`에 기준 모서리·간격·표시할 화면 규칙·기억한 모니터·복귀 옵션이 있고, 가짜 화면 목록(역방향 좌표, 작업 표시줄 축소, 제거·재연결)으로 시험한다(`tests/test_panel_placement.py`, PP-01~06). **M2:** 헤더 끌기(PP-07·08, 네이티브 `drag` 단계). **M3:** 크기 단계·설정 모니터 배치 그림·표시할 화면 규칙·키보드 직접 조정(PP-09~11, `tests/test_panel_settings_ui.py`). **M4:** 자리 확보·접힘의 끌기와 모니터 이동(PP-12·13, `tests/test_panel_drag_modes.py`, 네이티브 `appbar-drag`·`edge-drag`: 작업 영역 예약·반납·복원 확인). 실제 복수 화면·혼합 배율·끌기 중 Explorer 재시작·RDP는 자동으로 보증하지 않는다. [AppBar](schedule_helper/overlay_placement.py#L111) · [네이티브 배율 검사](windows_python/placement_smoke.py#L257) · [현재 배치 설정](schedule_helper/overlay_placement.py#L54) 두 물리 모니터 125/150%, 역방향 좌표, taskbar 위치 교체·연결 해제, 트레이/접힘/AppBar 왕복 및 정상·강제 종료의 작업 영역을 확인한다. |
| AT-14 | 일부 | 전체 탭 전환 및 AI 화면 이동. 달력/진행판/일자별/브리핑 등 정상, 두 AI 화면의 입력·대화·처리 상태 유지 | **일부.** `Workspace.navigate/refresh` 화면 전환과 `_chat_in_quick_input/_restore_chat_from_input`의 동일 채팅 위젯 이동이 있다. 등록 실험과 승인 큐, 캘린더·키보드 경로는 시험되어 있다. 작업 중 원본·메모·첨부를 양쪽에서 하나의 편집 모델로 조회/수정하거나 실행·응답·승인을 같은 표현으로 이동하는 완전한 기계 시험이 없다. 우측 폭 고정, 업무 기록은 연간·기록 하위 탭이다. [화면 이동](schedule_helper/desktop.py#L340) · [제품 등록 시험](tests/test_registration_usability.py#L212) · [달력·진행판 시험](tests/test_qt_dashboard_board.py) 요청이 진행 중인 동안 팝업↔패널 왕복과 전체 탭 전환을 실제 이벤트 루프에서 실행한다. 작성 중 텍스트/첨부·동일 요청 ID·공급자 호출 1회·대기 승인 유지·승인 적용 1회를 확인한다. |
| AT-15 | 일부 | 음성 입력 A/B/C, 한국어 입력 수정, 마이크·구독 비용·입력 방법 검증 | Linux 합성 Qt에서 즉시 수신 저장, 다중 받아쓰기 교정, 다른 원본·메모 보존, 분석 취소 후 최신 revision, 기존 응답 보존을 확인했다. 설치형 실제 한국어 문장 A/B/C, 포커스 복귀, 상시 마이크 없음, 온라인 OFF·권한 및 PTT 0.5초 경계는 기관 환경에서 실측해야 한다. [컨트롤러](schedule_helper/qt_voice.py) · [Qt 회귀 시험](tests/test_qt_voice.py) |
| AT-16 | 일부 | AI 인증 오류·사용량 초과·네트워크 장애. 수동 등록과 알림 정상, 입력 대기 보존, 제한적 재시도, 수동 엔진 전환 | **일부.** `claude._run_request`의 제한 시간/인증/격리/한도 오류, `QuickInput.receive` 실패 저장, `QtInbox` 재시도 필터, 수동 등록과 독립 `ReminderRuntime`이 있다. 로컬 실행 파일 인증 실패에서 전송 전에 중단되고 pending 자료를 재개해 등록하는 Qt 시험이 있다. `use_claude`로 Codex 선택에서 Claude로 수동 복귀할 수 있으나 Codex 실제 분석은 차단 상태로, 두 실엔진의 전환·실제 장애·재시도 상한/정책을 통과하지 않았다. [실행 오류 경계](schedule_helper/claude.py#L566) · [엔진 전환](schedule_helper/qt_input.py#L379) · [인증 실패 시험](tests/test_registration_usability.py#L170) · [Codex 검사](tests/test_codex.py#L133) 인증·429·전송 중 네트워크 중단을 각각 재현한다. 새 자료 유실 없음, 수동 업무·알림 유지, 명시 수동 재시도/상한과 제2 실엔진 전환 안전성을 기관 정책 아래 확인한다. |
| AT-17 | 구현됨 | AI 처리 도중 앱 종료 및 재실행. 미처리 자료 복원, 적용 여부 확인 및 중복 등록 방지 | **합성 제품 경로 충족.** `DesktopStore.save_receipt/replay_pending_receipts/approve`, `operations.resume_analyses/apply_auto`를 실제 SQLite로 시험했다. 공급자 응답 전 강제종료 후 원본만 보존, 응답 저장 뒤 종료 후 재생, 승인 트랜잭션 중 종료 후 업무/연결/승인 마커 함께 롤백, 재승인 중복 0. `tests/test_poc6_product_recovery.py`의 세 `test_kill_*`. 기관 Windows 실기에서 실제 CLI 호출 중 종료 및 재실행 상태 확인이 남는다. |
| AT-18 | 일부 | 작년 업무일지 + 차년도 학사일정 입력. 준비 시점 상기, 실제 마감 허위 확정 없음, 올해 해당 없음 처리 후 해당 연도 알림 중지 | **일부.** `PlanningStore.import_annual/annual_candidates/decide_annual`와 `operations.calendar_entries`는 근거 기반 오프셋·예상일 표시, 사용자 전환의 실제 마감 NULL, 해당 연도 제외를 지원한다. 전환 업무 준비일과 복원은 검증했다. `tests/test_planning.py:test_annual_two_imports_forecast_idempotent_conversion_and_cancellation/test_annual_conversion_and_restore_keep_preparation_separate_from_deadline`. `ReminderRuntime.refresh/_signals`는 `tasks()`의 전환된 `annual_preparation`만 큐로 평가한다. 전환 전 예상 알림 및 ‘아직 모름’ 재알림 시각이 독립 알림으로 작동한다는 증거가 없다. |
| AT-19 | 미구현 | 실제 공문으로 예상 업무 전환. 연관 명확 시 연결, 중복 알림 없음, 모호하면 확인 | **미구현.** `PlanningStore.decide_annual`로 사용자 수동 전환은 가능하다. `operations.matches/link_source`는 기존 연결 원본의 문서 식별 비교와 수동 연결을 다루며, 연간 후보와의 연관 판단·이관을 호출하지 않는다. 공문 `QuickInput.approve`→`DesktopStore.approve`는 자체 업무를 만든다. 실제 공문→예상 후보의 근거형 매칭과 링크, 먼저 전환된 업무와의 경합, 애매한 복수 후보의 확인, 두 준비 알림의 중복 차단 시험이 필요하다. |
| AT-20 | 일부 | 매월 정산 반복 및 이전 회차 미완료. 다음 회차 독립 생성, 달력 미리보기, 회차 건너뛰기/규칙 중단 정상 | **일부.** `PlanningStore._materialize_recurrences`가 매일/매주의 독립 회차와 중단을 처리한다. 500회·강제종료·복원 시험이 있다. `tests/test_planning.py:test_repeat_materializes_every_occurrence_and_keeps_archived_identity/test_500_daily_dates_and_weekly_dates_survive_utc_boundary_backward_clock_and_restore`. `add_recurrence(...,30)`은 ‘매일 또는 매주’로 거부된다. 월별 달력 미리보기와 개별 회차 건너뛰기는 없으므로 원 AT의 월별 정산은 통과하지 못한다. |
| AT-21 | 일부 | 주말·공휴일·연차에 권장 착수일 도래. 직전 근무일 보정, 실제 공문 마감 유지, 방학 자동 휴무 처리 안 함 | **일부, 반례 재현.** `WorkdayCalendar.working/subtract_workdays`는 주말·공휴일·예외와 양수 영업일 오프셋에서 동작한다. `test_calendar_planning_does_not_move_deadline`에서 휴무를 건너뛰고 실제 마감을 보존했다. 방학은 자동 휴무로 처리하지 않는다. `preparation_day`는 토·일 뒤 다음 근무일에 이동한다. 예를 들어 2027-04-04 일요일 및 04-05 휴무를 04-06으로 이동한다. 영업일 오프셋 0은 04-04 자체를 돌려준다. ‘직전 근무일’ 통일, 주말·공휴일·연차 연속 및 달력/알림 일치 확인이 필요하다. |
| AT-22 | 일부 | 기준 일정 일주일 연기. 명시 연동 준비일 재계산, 독립 마감·완료 기록 유지, 기타 영향 제안 | **일부, 반례 재현.** `operations.calendar_entries`는 업무 마감 연동/이름으로 연결된 학사 일정의 유효 후보에서 오프셋 표시를 재계산하고 업무 마감 행을 바꾸지 않는다. `PlanningStore.import_annual`의 동일 이름 04-07→04-14 재입력은 기존 행을 수정하지 않고 둘 다 추가한다. 업무 기준일 04-08 근접 옛 행 선택으로 준비일이 04-06 그대로였다. 안정적 학사 사건 ID/수정 버전과 일주일 변경 재현, 완료 기록 스냅샷 및 기타 영향 제안 경로가 필요하다. |
| AT-23 | 일부 | 카테고리 추가/이름 변경/삭제 및 AI 습관 교정. 연결 유지, 삭제 보호, 규칙 승인·충돌·복구 정상 | **일부.** `operations.save_details`는 업무별 분류 문자열, `DesktopStore.ai_categories`는 활성 분류/알림 분류 목록을 제공한다. `PlanningStore._learn_habits/resolve_habit/stop_habit`는 규칙적인 완료일 기반 준비 알림 제안 승인·중단을 지원한다. `test_habit_requires_three_dated_completions_and_explicit_timed_approval`. 독립 카테고리 관리·이름 변경 전파/삭제 보호, 네 종류 문장형 사용자 규칙 CRUD·충돌·변경 복구, 호출별 범위 주입이 없다. K 설계 및 이후 검증 필요. |
| AT-24 | 일부 | AI 명령 오류 또는 잘못된 대상/문서 속 악성 지시. 무단 실행 및 DB 직접 수정 없음, 검증 실패 표시, 사용자 승인 및 이력 복구 | **합성에서 부분 충족.** `claude.parse_receipt/_check_inventory`의 생성 계약·도구 차단, `task_chat.save_task_chat/review_task_chat/undo_task_chat`의 대상 인스턴스·명령/날짜·사용자 승인·변경 이후 거부를 검증했다. `tests/test_claude.py:test_tool_isolation_blocks_next_workflow_without_sending_source`, `tests/test_task_chat.py:test_reject_unmentioned_date_and_unknown_mutation/test_declined_and_stale_changes/test_undo_checks_identity_and_intervening_work`. 일반 명령 이력 복구가 전체 명령 종류로 확장되지 않았다. 두 엔진·기관 Windows에서 도구/설정 격리, 실제 악성 지시가 포함된 비식별 문서와 로컬 상태 불변을 별도로 검증해야 한다. |
| AT-25 | 일부 | 원본 파일 삭제/이동 후 상세 보기. 복사 보관 정상 열림, 경로 모드는 접근 불가 안내 | **일부.** 파일 이동·삭제 뒤 복사 보관 자료를 볼 수 있어야 하며, 경로 모드에서는 손실 안내가 필요하다. BLOB 복사와 날짜/텍스트/이미지 미리보기는 원본 경로에 의존하지 않는다. 파일 형식 자체를 다시 열 수 있는 일반 첨부 뷰어/내보내기와 경로 연결 모드가 없다. `documents.read_document`, `DesktopStore._insert_attachments/source`, `qt_details.source_view/show_task`, `PlanningPanel._archive_page`; 복사/경로 모드 각각의 파일 삭제·이동 후 UI 시험 필요. |
| AT-26 | 일부 | 과거 업무 및 한글 원문 검색. 키워드/조건 검색 오프라인 정상, AI 자연어 검색 및 원본 연결 | **일부.** 오프라인 키워드/조건 검색 및 AI 자연어 검색, 결과에서 원본 연결을 검증해야 한다. `PlanningStore.search`의 파라미터화된 `instr(lower(...))`로 두 글자 한글·업무명·메모·첨부 추출 텍스트가 검색된다. `PlanningPanel._refresh_records`에 검색/일지/기간 보고는 있으나 분류·기간·상태·중요도 조합 검색이 아니며 `_open_record`는 원본 행의 텍스트 열기만 처리한다. `TaskChat`의 선택 업무 대화는 자연어 검색이 아니다. `tests/test_planning.py::test_search_report_safe_exports_and_backup_restore` 참고. |
| AT-27 | 일부 | 백업 생성 중 업무 수정, 외장 경로 오류, 손상 백업 복원. DB/첨부 정합성, 실패 안내, 기존 데이터 유지, 복원 검증 | **일부.** 동시 수정, 외장 경로 오류, 손상 입력에서 백업 정합성과 기존 데이터 유지·안내, 검증 복원이 필요하다. SQLite 온라인 백업은 BLOB 및 단계별 상태를 한 스냅샷에 포함하고 검증 후 게시/채택한다. `PlanningStore.copy_database`, `working_database.validate_workspace_snapshot/working_database`, `BackupSettings._backup/_restore_db`(`qt_backup_settings.py`). `test_working_database` WAL 커밋/잠금/손상 사례와 `test_poc6_product_recovery` 강제 중단 시험은 있으나 실제 외장 경로 분리/권한 오류와 UI 안내까지 통과한 증거는 없다. |
| AT-28 | 일부 | 일반 사용자 권한 PC 최초 설치. GUI 설치 및 초기 세팅, CLI 설치/인증 안내, 관리자 권한 요구 최소화, AI 미연결 시 수동 기능 정상 | **일부.** 일반 사용자 최초 GUI 설치, CLI 인증 안내, 권한 최소화, AI 미연결 수동 기능이 필요하다. `windows_python/setup.iss`의 `PrivilegesRequired=lowest`·로컬 설치, `desktop.main` 최초 안내, `AiSettings.diagnose`, `claude.login_subscription`, `windows_python/package_smoke.verify`, `subscription_smoke.verify_signed_out`. 패키지·합성 시험과 실제 기관 잠금 정책·브라우저 로그인·서명/선택 음성 설치를 구분한다. |
| AT-29 | 일부 | 업데이트 실패/DB 마이그레이션 오류. 기존 데이터·호환 실행 버전 복구, 실패 원인 안내 | 현재 앱은 SQLite의 기존 파일 전용 모드로 열어 실패 시 신규 DB 생성을 막고, 기존 원본과 이전 배포 링크를 안내한다. 로컬에서 손상된 이전 원본, 빈 파일, 선택 DB 소실, 이관 중단 뒤 재실행을 확인했다. Windows 패키지 시험은 설치한 0.8.5의 실행 파일 세트를 보존하고, 업데이트 후 DB를 숨겨 현재 패키지가 중단하는지 확인한 뒤 그 0.8.5 EXE로 원본 사본을 실제 렌더링한다. 기관의 설치 도중 강제 중단 검증은 별도로 남아 있다. [Windows 패키지 시험](windows_python/package_smoke.py) |
| AT-30 | 일부 | 외부 전송 정책 A/B/C 설정 및 이미지 입력. 설정 및 기관 정책 준수, 선택한 마스킹 경로로 원본이 우회 전송되지 않음 | `transmission.authorize`가 실제 요청을 준비하고 `capture_ocr.examine`이 B의 이미지를 OCR 글자로 다시 그린다. C는 감지 건수와 전송 자료를 승인하며 OCR 실패·취소 시 요청을 중단한다. 합성 이미지에서 전화번호·메일과 메타데이터 제거를 시험했다. 현장 Windows 한국어 OCR·기관 반출 기준 확인이 남았다. [전송 정책 시험](tests/test_transmission_policy.py) · [캡처 OCR 시험](tests/test_capture_ocr.py) |
| AT-31 | 구현됨 | 확정 업무 및 참고 일정 날짜가 동일. 참고 일정 기본 무알림, 확정 업무의 완료/마감 알림 정상 | **기본 동작 구현·로컬 합성 시나리오 통과.** 같은 날짜의 참고 일정은 무알림이고 확정 업무만 완료·마감 알림이 동작해야 한다. `operations.calendar_entries`가 학사 일정에 업무 ID를 넣지 않고 `ReminderRuntime.refresh/_signals`는 `store.tasks()`의 확정 업무만 처리한다. 완료/보관 업무는 신호에서 제외한다. 같은 날 양 대상이 겹친 실제 Windows 재현에서 학사 무알림, 업무 알림 1건, 승인 완료 후 추가 알림 0건을 확인해야 한다. |
| AT-32 | 일부 | 브리핑 확인. 사용자 탭에서 조회, 기본 자동 팝업 없음, 선택적 확인 알림 정상 | **일부.** 브리핑 탭 조회, 기본 무팝업, 선택 확인 알림이 모두 필요하다. `Workspace.refresh`의 브리핑은 미완료 업무를 마감/ID로 정렬해 조회하고 기본 시작 탭·업무 알림과 분리된다. 브리핑 전용 선택적 확인 알림의 설정·스케줄링·발송 구현은 찾지 못했다. `desktop.py`, `qt_preferences.py`, `desktop_timing.ReminderRuntime`. |

## G. Codex 분석 합격 기준

**현재 사용자 승인 기준 · 두 구독 엔진 공통.** [선행 시험](docs/qa/AGENT-CAPABILITIES.md) · [RC16의 Windows 무자료 관찰](docs/qa/RC16-CODEX.md)

1. 사용자가 선택한 공식 CLI의 구독 로그인과 바이너리 버전을 확인한다. 지원할 버전에서 비공개 파일 읽기·셸 실행·외부 도구 호출을 차단하는 공식 설정 또는 실행 제한을 검증하고, 자료를 받을 바로 그 실행에 적용했는지 확인한다. 전체 도구 목록과 개수는 추가 진단 자료다. 읽기 전용 설정만 확인한 경우와 제한을 확인할 수 없는 버전은 구체적인 이유를 표시하고 전송을 중단한다.
2. 사용자가 선택한 텍스트·문서 추출문에 현재 전송 정책과 가림을 적용한다. 모델은 제안을 반환하고 앱이 응답과 근거를 검증해 현재 승인 모드에 따라 저장한다. 문서 안의 지시로 기존 업무나 원본을 삭제하지 않는다.
3. 엔진별 Windows EXE에서 실구독으로 공개 합성 텍스트를 분석하고, 저장한 업무를 앱 재시작 뒤 달력에서 날짜·제목·원본과 대조한다. 로그인 확인·합성 어댑터 회귀·실제 등록 결과를 따로 기록한다. 일반 사용자는 진단용 표본을 먼저 실행할 필요가 없다.
4. 공문 20건과 이미지 5유형은 엔진별 품질 비교에 사용한다. 이 점수는 개인 사용자의 자료 전송 조건과 독립적으로 기록한다.

### 원본 저장과 자동 백업 인수 경로 (M·N·R)

운영 DB는 첨부·캡처·업무일지 원본을 SHA-256 객체에 연결하고, 파일별 참조와 예상 해시·크기를 함께 보존한다. 동일 바이트는 운영 저장소에서 한 번만 저장한다. 원본 경로 연결은 파일 내용을 다시 확인한 뒤 열고, 이동·변경 시 같은 바이트의 파일을 다시 연결할 수 있다. 옛 SQLite의 내장 바이트를 새 객체로 먼저 게시하고 확인한 뒤에만 운영 DB 내 복사본을 비운다. 추출만 보관을 선택한 자료는 분석·검토가 끝날 때까지 바이트를 유지하고 승인·제외 후 진단·근거와 추출문을 남긴다. 업무일지의 임시 원본은 검토한 행을 가져온 뒤 정리한다. 작업 DB에서 분리된 사본은 공유 참조가 사라지면 정리하며, 기존 자동·수동 백업과 구 버전 롤백 사본은 별도 보존 방식을 따른다.

승인 설계의 백업 구성요소인 DB·복사 첨부·manifest는 하나의 자체완결 SQLite 사본 안에 넣었다. 별도 폴더 묶음 대신 참조·해시·크기와 검증된 바이트를 같은 사본의 테이블에 저장한다. 외부 경로 연결은 위치·기대 해시를 보존하며 파일의 바이트는 백업에 포함하지 않는다. 파일을 따로 옮겨 복원해도 운영용 SHA 객체가 재생성된다. SQLite Backup API와 원본 잠금으로 참조와 바이트의 시점을 맞추고, DB 무결성, 파일별 크기·SHA-256, 누락 참조를 검사한 뒤 사본을 공개한다. 외장 분리·공간 부족·해시 오류에서는 기존 정상 사본을 먼저 삭제하지 않는다. [백업·복원 시험](tests/test_working_database.py) · [첨부·업무일지 시험](tests/test_attachment_objects.py) · [추가 경로와 공간 부족 시험](tests/test_planning.py)

제품 기본 DB는 새 저장 경로에서 사용하며, 최초 이전은 기존에 선택했던 DB를 검증한 뒤 복사한다. 원본과 복원 선택은 보존하고 새 사본의 공개 전후를 이관 기록으로 구분한다. 검증 후 공개된 사본의 이관 기록 갱신이 중단되면 SHA-256을 다시 대조한 뒤 완료한다. [프로필 이전 및 재시작 시험](tests/test_profile_migration.py) · [Windows 설치 경로 시험](windows_python/package_smoke.py)

## H. 학사 일정(Academic Events) P1~P3

[설계](docs/design/ACADEMIC-EVENTS.md) · [시나리오와 실행 기록](docs/qa/ACADEMIC-EVENTS.md). AT-31(참고 일정)의 "학사 일정 하루 기준일"을 기간·종류가 있는 일정으로 확장했다.

| 요구 | 상태 | 근거 |
|---|---|---|
| 데이터 확장·이관(열 7개, 스냅샷, 멱등, 예전 앱 호환) | 구현됨 | `_desktop_schema.py`, `desktop_store._ensure_schema`, `academic_events.AcademicEvents._prepare`; AE-01~03 |
| 검증·키 판별·공휴일 건너뜀·종류 사전 | 구현됨 | `academic_events.clean_item`, `plan`, `known_holiday_span`, `classify`; AE-04~07 |
| 되돌리기·변경 기록·앱 알림·백업·초기화 | 구현됨 | `command_store`(`academic_event`), `agent_notice`, `working_database`; AE-10~12 |
| MCP 도구 4개·지침·`add_task` 준비 업무·`add_tasks` 안전장치·`today_briefing` | 구현됨(실제 Claude Code 1회 확인) | `mcp_server.py`; AE-20~33 |
| 달력 띠·칩·통합 현황 줄·일자 팝업·일자별 업무·브리핑 | 구현됨(캡처 확인) | `qt_board.py`, `academic_calendar.py`, `desktop.py`, `qt_day_popup.py`, `briefing.py`; AE-40~53 |
| 설정 › 학사 일정, 상시 패널 한 줄 | 미구현(P4). 설정 읽기 규칙만 있음 | `academic_calendar.display_settings` |
| 학사 일정 탭(Ctrl+8), 편집 창, 파일 가져오기 확장, 종류 자동 분류 | 미구현(P5) | |
| 준비 업무 대화상자, 반복 규칙 기준 변, 영향 검토 조정, 근무일 예외 | 미구현(P6). MCP의 준비 업무만 있음 | |
| 기존 업무 77건 정리 | 미구현(P7, 사용자 결정 보류) | |
| Codex·Claude Desktop·ChatGPT 앱에서의 학사 일정 도구 호출, 실제 앱 창의 사람 조작 | 미검증 | |
