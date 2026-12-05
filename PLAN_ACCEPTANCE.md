# ScheduleHelper 설계 인수 대조표

2026-12-05 검토. 기준 자료는 첨부된 `ScheduleHelper_Design_Review_v2.0.md`의 P0-1~8과 Q47~65, `ScheduleHelper_Mockup.pdf`의 2~7쪽이다. 원본 제품 명세와 AT-01~32 개별 시험 절차는 확보하지 못했다. 아래 표는 확인 가능한 결정과 샘플 구현을 대조하며, 전체 제품 수용 판정은 남아 있다.

## 배포와 증거의 범위

| 대상 | 확인한 사실 | 인수 범위 |
| --- | --- | --- |
| C# 0.7.1 | 공개 사전 릴리스. 58f760c의 Windows CI 성공 | 그 커밋의 실행 파일과 러너 검사. 기관 PC나 실제 구독·음성 성능은 별도 실측 |
| C# 0.7.2 | 8a122ce까지 원본 뷰어와 시각 디자인 변경. 검토 당시 GitHub 릴리스는 초안이고 Windows CI 실패 | 새 패키지와 스크린샷은 성공한 동일 커밋으로 재검증 필요 |
| Python / PySide6 | Python 이식은 별도 제품 경로. 기존 Python CLI의 수동 업무·SQLite 기능과 C# 구현의 증거를 구분 | GUI 실행·등록·재시작, 0.7.x 데이터 보존, Python으로 빌드한 Windows 패키지 및 실제 AI 경로를 각각 검증 |

[0.7.1 릴리스](https://github.com/cuuura/schedule-helper/releases/tag/v0.7.1-sample) · [0.7.1 Windows 검사](https://github.com/cuuura/schedule-helper/actions/runs/47514365646) · [0.7.2 후보 검사](https://github.com/cuuura/schedule-helper/actions/runs/47515383988)

## Q47~65 결정별 판정

다음 구현 증거는 C# 샘플 기준이다. Q48은 원문 확정 뒤 사용자가 API 키 사용을 제외한 최신 지시를 적용한다.

| 결정 | 구현·확인 근거 | 남은 검증 또는 결정 |
| --- | --- | --- |
| Q47 본인 사용 우선 | 현재 사용자용 설치와 포터블 샘플 | 타 기관 확대 시 공급자 조건·서명 재검토 |
| Q48 수동 엔진 전환 | AI 엔진 설정에서 수동 선택. Claude 구독 분석, Codex 서명·설치·로그인 상태 확인. API 키 제외 | Codex의 도구·설정 격리와 분석 경로 미확인. 실제 구독 Claude 등록 실측 필요 |
| Q49 설치형 전용 음성 | 별도 음성 MSIX와 앱의 음성 컨트롤러 | 설치형에서 한국어 A/B/C 실제 수음 확인 |
| Q50 PoC 실패 시 건별 판단 | 미검증 Codex 경로는 원본 전송 보류, 수동 등록 제공 | 각 실제 실패에 대한 대체안은 결과 뒤 결정 |
| Q51 자체 서명 | 음성 패키지 서명 빌드 경로 | 대상 PC의 인증서 신뢰·배포 시 갱신 확인 |
| Q52 기관 정책·외부 전송 안내 | 첫 실행 안내와 분석 전 전송 안내, PoC-0 기록표 | 기술 성공과 기관 자료 외부 전송 허가를 따로 기록 |
| Q53 날짜만 있는 마감 | 근무 종료 시각부터 초과. 종료가 17시와 같거나 빠르면 사전 경고 생략. 기본 종료 시각 미설정 | 실제 근무 종료·단축근무 일정은 사용자 설정 및 현장 확인 |
| Q54 단일 확인함 | 대시보드에서 추정 날짜·재확인·연간·학습·AI 제안 등을 모아 표시. 패널에 건수 | 코드상 여러 저장 테이블을 집계한다. 원문의 단일 큐 요구와 구현 구조는 구분 |
| Q55 모든 미완료 회차 보존 | 매일·매주 개별 업무, 500회 생성·재실행·복원 검사 | 샘플 지원 반복 규칙 외의 범위는 원본 명세로 확인 |
| Q56 시작·종료 | 시작프로그램 명시 선택, 종료 경고·트레이 | 기관 PC에서 로그인 시작·종료 동작 |
| Q57 민감정보 | 기본 경로에 사전 민감정보 검사를 강제하지 않음 | 기관 자료 전송 여부는 Q52 정책에 따름 |
| Q58 영구삭제·백업 | 공유 원본 보존, 삭제 확인, 자동 백업 30일 보존 안내. 수동 백업은 별도 관리 | 장기간 미실행 시 만료 파일은 다음 관리 시 정리. 수동 사본 삭제 여부 별도 |
| Q59 중단 구간 안내 | 체크포인트, 놓친 알림과 발송 미상 분리, 다시 시작할 때 요약 | 실제 절전·충돌·Windows 표시 중단 조합 |
| Q60 업무일지 이관 | 표준 행 가져오기, 원본 보존·AI 초안·사용자 검토 후 반영 | 실제 혼합 양식 표본의 변환 정확도와 외부 전송 허용 |
| Q61 기본 오버레이 | 헤더·본문 2창, 오버레이·가장자리·AppBar 선택 | 한국어 IME·혼합 DPI·원격·절전 및 AppBar 작업 영역 복원 |
| Q62 발표 중 숨김 | 기존 패널 숨김 단축키, 충돌 처리·변경 설정 | 현장 키 충돌 및 포커스 복귀 |
| Q63 음성 설치 권한 | 일반 사용자 설치·신뢰 확인 절차 마련 | 대상 PC에서 승격 없이 설치 가능한지. 실패 시 선택 설치·대안 건별 결정 |
| Q64 전환된 연간 업무 취소 | 취소 확인을 저장해 ‘올해 해당 없음/다시 올 수 있음’ 처리 | 현장 사용자 확인함 흐름 |
| Q65 CLI 변경 대응 | 서명·격리 확인, 응답 검증, 실패 시 원본·수동 등록 유지 | 새 버전과 실제 계정 검증. 실패 뒤 세션 전체 AI 중단 여부와 수동 재시도 허용은 구분 |

[업무 저장 및 UI](windows_sample/) · [음성 패키지](windows_voice/) · [착수 검증 기록](ScheduleHelper_Kickoff.md)

## P0 위험과 PoC 0~6

| PoC · 위험 | 현재 증거 | 현장 합격 판정 |
| --- | --- | --- |
| 0 · P0-8 기관 반입, P0-1 구독 | 합성 공문과 4단계 기록표 | 기관 PC에서 관리자 권한 없이 CLI 설치·구독 로그인·합성 호출·미서명 EXE 실행, 보안 프로그램 차단 없음 |
| 1 · P0-1 헤드리스 | 합성 공문 20건 계약, Windows 프로세스 취소·격리 및 실제 CLI 로그아웃 검사 | 실제 지원 엔진 각각 20건 스키마 100%, 오류 구분, 취소 후 잔존 프로세스 0 |
| 2 · P0-5 잘못된 추출 | 이미지 5사례·정답표·채점기 | 엔진별 마감일·공문번호 분모와 정답 수, 판독 불가 허위 날짜 0건. 정답률 목표는 미합의 |
| 3 · P0-4 도구 격리, P0-5 권한 | Claude 공식 CLI의 빈 도구 목록과 설정 검사, 합성 주입·승인 검사. 자료 분석은 신규 제안으로 제한 | 실제 구독 호출에서 도구 실행 0, 문서 지시로 허용 외 업무 변경 0 |
| 4 · P0-2 음성 | 자체 서명 설치형 패키지·운영 절차 | 한국어 A/B/C 시작·종료, PTT 해제 후 0.5초 이내 중지, 온라인 인식 꺼짐·설치 권한 |
| 5 · P0-3 오버레이 | 별도 Win32 실험과 Windows 러너의 클릭·포커스 검사 | 뒤쪽 앱 클릭 누락 0, 알림 포커스 이동 0, AppBar 강제 종료 후 영역 복원. 혼합 DPI·절전·RDP |
| 6 · P0-6 중단·복구 | SQLite 강제 중단, 재시도, 백업 중 수정, 시계 역행, 500회·손상 복원 합성 검사 | 실제 대상 파일 정책과 종료·복귀 조합에서 유실·중복 없음 |

P0-7의 출시 판단은 Q50을 따른다. PoC 하나의 성공으로 다른 기능이나 전체 출시를 승인하지 않는다. [Windows 반입](Windows_PoC0.md) · [음성](Windows_PoC4.md) · [패널](Windows_PoC5.md) · [복구 실험](recovery_probe.py)

## 목업 여섯 화면

| 목업 | C#에서 확인할 사용자 경로 | 남은 증거 |
| --- | --- | --- |
| 2쪽 상시 패널 | 수동·투과·조작 모드, 별도 헤더, 클릭 전달과 숨기기 | 현장 포커스·IME·혼합 DPI |
| 3쪽 빠른 입력 | 캡처·문서·본문 선저장 → 구독 분석 → 날짜 근거 및 추정 확인 → 등록·실행 취소. 실패 시 재시도·수동 처리 | 실제 구독으로 캡처 판독. 0.7.2 직접 연결 원본 뷰어와 변경된 화면의 패키지 검증 |
| 4쪽 통합 현황 | 달력·업무 진행판·일자별 보기·대화·변경 승인 | 실제 요청을 통한 대화-업무 연결, 화면 갱신과 키보드 사용성 |
| 5쪽 4단계 알림 | 강도 설정, 연기·확인·완료 분리, 묶음·재시작 요약, 종료 경고 | 현장 Windows 표시, 복귀, 포커스·소리 |
| 6쪽 확인함·미처리 자료함 | 불확실한 날짜·대기·예상·학습 확인, 원본 보존·공유 원본 삭제 방지 | 실제 자료로 확인함 건수와 처리 결과 대조 |
| 7쪽 연간 업무·설정 | 표준 이관 → 후보·준비 시점 → 사용자 확인 후 업무 전환. 프리셋·엔진 수동 선택 | 실제 학사 일정·혼합 업무일지, 음성·두 번째 엔진의 현장 적합성 |

## Python 후보 인수

Python GUI의 정상 진입점에서 한글 업무 등록 → 재열기 → 알림 도래 → 완료를 직접 확인한다. C# 0.7.x DB를 가져올 때 원본과 별도 목적 경로, 업무 ID·완료·마감·보관·반복·원본 자료 보존을 확인한다. 기존 C# 기능 중 Python에서 실행하지 않은 기능은 이식 완료 건수에 포함하지 않는다. 구독 분석은 실제 호출과 합성 어댑터 결과를 따로 기록한다.

Python 후보를 Linux의 PySide6 오프스크린에서 독립 실행했다. 0.7.1 C# 실행 코드가 만든 시험 DB의 복사본을 열어 기존 36개 테이블의 모든 행을 개방 전후 대조했고 차이 0건을 확인했다. 실제 대시보드의 ‘직접 등록’ 버튼을 눌러 입력창에 한글 제목을 등록하고 DB를 다시 열었을 때 해당 업무는 정확히 1건이었다. 별도 빈 DB에서도 윤일 마감일을 저장하고 대시보드가 열리는 것을 확인했다. 이 검사는 Python 화면과 저장소를 함께 사용하며, Windows EXE 실행·전체 0.7.1 기능 이식·실제 구독 인증은 별도 검증 항목이다.

Windows 러너에서 Python 후보 `be5fec5`의 데이터·CLI·Qt 화면 검사, PyInstaller 실행 파일과 설치 프로그램 빌드를 확인했다. 같은 실행 파일을 열어 대시보드·빠른 입력·검토·오버레이·설정·연간 업무·업무 대화 PNG 7개를 저장했다. 이 실행에서 검사한 파일은 빌드 폴더의 실행 파일이다. 설치 직후와 포터블 압축 해제 직후의 새 사용자 경로는 별도 검사 대상으로 기록한다. [Windows 실행 기록](https://github.com/cuuura/schedule-helper/actions/runs/47517068692)

### Python 구독 PoC 재실행

저장소 루트에서 다음 명령을 사용한다.

```powershell
python subscription_probe.py --offline
python subscription_probe.py --auth-only
python subscription_probe.py --live --report claude-live.json
python subscription_probe.py --cancel-only --cancel-after 5 --report claude-cancel.json
python subscription_probe.py --registration-only --report claude-registration.json
```

Windows에서 압축 해제하거나 설치한 실행 파일은 Python 없이 같은 모드를 지원한다. 아래 명령은 콘솔 없는 프로그램이 끝날 때까지 기다려 종료 코드와 JSON 보고서를 확인한다. `--offline`을 `--auth-only`, `--live`, `--cancel-only`, `--registration-only` 중 필요한 모드로 바꿀 수 있다. 각 실행에는 새 보고서 파일을 지정한다.

```powershell
$p = Start-Process .\ScheduleHelper.exe -ArgumentList '--subscription-check --offline --report "claude-offline.json"' -Wait -PassThru
$p.ExitCode
Get-Content -Encoding UTF8 .\claude-offline.json
```

`--offline`은 고정 답안으로 Python 제품 응답 파서와 채점기를 검사한다. `--auth-only`는 문서를 보내기 전에 공식 Windows CLI의 Anthropic 서명 또는 알려진 검증 해시와 개인 Claude 구독 상태를 확인한다. 2.1.332는 프로토콜 기준 버전이며, 공식 서명 버전에도 같은 도구·설정 격리와 응답 검사를 적용한다. `--live`는 같은 제품의 `analyze_receipt` 경로에 합성 공문 20건과 이미지 5사례를 입력한다. 사례마다 도구 검사에 쓰이는 합성 선행 요청이 있어 구독 사용량이 최대 50개 모델 응답에 반영될 수 있다. `--cancel-only`도 합성 자료 1건을 사용하며 타이머가 취소를 요청한 뒤 반환까지의 시간을 기록한다. 취소가 처리된 시점의 CLI 단계와 잔존 PID는 이 타이머 보고서에서 측정하지 않는다. `--registration-only`는 공식 구독에 합성 공문 한 건을 보내고 임시 SQLite DB에서 검토 승인과 저장 후 재열기를 확인한다. 사용자의 업무 DB에는 연결하지 않는다.

보고서에는 건수, 날짜·시각·조건·문서 번호의 일치 수, 판독 불가 사례의 허위 날짜, 응답 시간과 오류 코드만 담는다. 0e78c84의 제품 제안은 마감 시각·인용 근거·조건을 구조화하고 화면에서 검토하게 한다. 프로브는 명시 시각과 조건 인용을 별도로 집계한다. 고정 답안에 대한 검사 결과는 시각 9/9건, 조건 13/13건이다. 격리 또는 응답 스키마에 실패하면 앱을 다시 실행하기까지 자료 분석·업무 대화·업무일지 AI 초안이 중단되고 수동 등록과 검토는 계속 사용할 수 있다. 검증되지 않은 Codex 경로는 설치·로그인 상태 확인에만 쓴다.

2026-12-05 실행에서 오프라인 고정 답안 20/20건과 5/5사례가 제품 스키마를 통과했다. 정해진 텍스트에서 원문에 연결된 마감 시각은 9/9건, 조건 문구는 13/13개를 일치시켰다. 확정된 정답을 사용한 파서와 채점기 검증이며, AI 판독 실측은 0건이다. 기본 설치 경로의 `--auth-only` 결과는 `unavailable`이었다. 별도로 SHA-256을 대조한 공식 Linux CLI 2.1.332에 빈 시험 프로필을 적용하자 구독 미인증으로 자료 전송 전에 중단됐다. 합성 프로세스를 사용한 도구 차단, 실제 파이프 중단과 취소 검사는 통과했다. 실제 로그인한 구독에서의 정확도, 응답 시간과 취소 실측은 남아 있다. [재실행 도구](subscription_probe.py) · [CLI 프로세스 시험](tests/test_claude.py)

## Python 실행본의 Q47~65 인수표

이 표는 Python 제품 진입점과 SQLite 경로를 기준으로 한다. 아래의 Windows 러너에는 기관 보안 프로그램, 구독 로그인, 한국어 마이크가 준비되어 있지 않다. [Python 진입점](schedule_helper_app.py) · [Windows 시험 정의](.github/workflows/python-desktop.yml)

| 결정 | Python 구현 및 증거 | 남은 인수 |
| --- | --- | --- |
| Q47 본인 사용 | 현재 사용자용 Inno 설치본과 포터블. [설치 정의](windows_python/setup.iss) | 타 기관 확대 전 공급자 조건·서명 방식 검토 |
| Q48 수동 엔진 전환 | Claude 구독으로 분석한다. 설정에서 Codex의 공식 서명·설치·ChatGPT 로그인을 확인한다. 이전 Codex 선택은 유지되며, 사용자가 **Claude Code로 전환**한 뒤 저장된 원본을 다시 분석할 수 있다. [엔진 설정](schedule_helper/qt_ai_settings.py) · [Codex 진단](schedule_helper/codex.py) · [전환 시험](tests/test_codex.py) | 원본 전송 전에 모든 도구와 설정의 격리를 입증하는 Codex 실행 계약이 필요하다. 두 엔진의 실제 분석 전환은 미완료 |
| Q49 설치형 음성 | 설치 레지스트리 값과 현재 번들 실행 경로를 대조한다. 설치형에서 승인 후 한국어 WinRT 별칭·패키지 ID로 A/B/C를 연결한다. [컨트롤러](schedule_helper/qt_voice.py) · [설치 정의](windows_python/setup.iss) | 대상 PC에 서명된 헬퍼 설치 후 수음·PTT 중단 실측 |
| Q50 PoC 결과별 판단 | CLI·음성 사용 불가 시 수동 원본·업무 등록을 계속한다. [빠른 입력](schedule_helper/qt_input.py) | 실패한 PoC의 제품 정책 결정은 사용자에게 남음 |
| Q51 자체 서명 | 러너에서 비내보내기 개인키로 MSIX를 서명하고 내장 서명·서명자를 확인한다. 선택 키트에 공개 인증서·SHA-256과 설치 설명을 넣는다. [서명 스크립트](windows_python/voice-kit.ps1) · [Windows 서명 단계](https://github.com/cuuura/schedule-helper/actions/runs/47517696009) | 대상 장비의 인증서 신뢰와 갱신 |
| Q52 기관 외부 전송 | 첫 실행 안내, 빠른 입력의 구독 전송 안내, 입력 원본 선저장. 일반 설치 앱의 안내 창을 Windows 러너에서 확인했다. [첫 실행](schedule_helper/desktop.py) · [빠른 입력](schedule_helper/qt_input.py) | 기관 PC에서 실제 반입·전송 정책 확인 |
| Q53 날짜 마감 | 근무 종료·날짜별 단축근무 설정과 17시 경고 경계를 계산한다. [시간 엔진](schedule_helper/desktop_timing.py) · [경계 시험](tests/test_desktop_timing.py) | 실제 기관 근무표 |
| Q54 단일 확인함 | SQLite 임시 뷰 `confirmations`가 자료·대화 승인·대기·연간·취소·습관의 영속 행을 한 큐로 조회한다. 화면 목록과 패널 건수가 같은 진입점을 사용한다. [뷰 정의](schedule_helper/confirmations.py) · [대시보드](schedule_helper/desktop.py) | 현장 자료의 건수·처리 동선 |
| Q55 반복 전부 유지 | 날짜별 회차를 독립 업무로 유지하고 같은 회차를 재생성하지 않는다. [반복 엔진](schedule_helper/planning.py) · [회차 시험](tests/test_planning.py) | 장기간 실제 자료 관찰 |
| Q56 시작·종료 | 사용자 선택으로 로그인 시작을 등록하고 종료 시 알림 중단을 경고한다. 별도 상시 감시 프로세스나 작업 스케줄러를 사용하지 않는다. [설정](schedule_helper/qt_preferences.py) · [종료](schedule_helper/desktop.py) | 대상 PC 로그인 시작 |
| Q57 민감정보 | 기본으로 민감정보 검사를 실행하지 않는다. 사용자가 분석을 요청한 원본만 해당 경로에 보낸다. [입력 처리](schedule_helper/qt_input.py) | 자료별 반출 판단은 기관 정책 적용 |
| Q58 삭제와 사본 | 자동 백업은 30일 보관하고 공유 참조가 있는 원본은 유지한다. 수동 백업은 사용자가 관리한다. [백업·삭제](schedule_helper/planning_ui.py) · [보존 시험](tests/test_planning.py) | 삭제 확인창에도 자동 사본 최대 30일과 수동 사본 별도 관리를 표시 |
| Q59 중단 복구 | 체크포인트와 발송 시도 상태를 저장하고 재기동 때 누락과 발송 미상을 구분한다. [복구 엔진](schedule_helper/desktop_timing.py) · [회귀 시험](tests/test_desktop_timing.py) | 실제 절전·복귀·강제 종료 뒤 화면과 알림음 |
| Q60 혼합 업무일지 | 선택한 파일과 추출 본문을 초안에 먼저 저장한다. 앱을 다시 열어도 원본 사본을 내보낼 수 있다. 검토한 표준 행을 이관하면 작업 DB에서 초안용 파일 사본을 정리한다. [이관 화면](schedule_helper/qt_log_import.py) · [검증](tests/test_historical_log.py) | 실제 혼합 양식의 구독 초안 정확도 |
| Q61 패널 기본 | 오버레이가 기본이며 가장자리·AppBar를 제공한다. 두 실제 프로그램 사이의 클릭 전달·포커스 및 작업 영역 점유·복원이 Windows 러너를 통과했다. [배치](schedule_helper/overlay_placement.py) · [Windows 검사](https://github.com/cuuura/schedule-helper/actions/runs/47517696009) | 혼합 DPI·RDP·IME·Explorer 재시작 |
| Q62 발표 모드 | 기존 전역 패널 숨기기 단축키와 변경·충돌 처리를 제공한다. [설정](schedule_helper/qt_preferences.py) · [오버레이](schedule_helper/qt_overlay.py) | 기관 단축키 충돌 |
| Q63 설치 권한 | 설치 스크립트가 헬퍼 서명·게시자를 검사하고 현재 사용자 패키지 등록을 요청한다. [설치 절차](windows_voice/README.md) | 대상 PC에서 승인된 인증서 신뢰·비승격 설치 가능 여부 |
| Q64 연간 취소 | 연간 업무로 전환 후 취소하면 확인함에서 두 답 중 하나를 선택한다. [연간 엔진](schedule_helper/planning.py) · [승인 시험](tests/test_planning.py) | 실제 연간 업무 표본 |
| Q65 CLI 변경 | Windows는 검증된 해시 또는 공식 게시자 서명을 요구한다. 이어서 실제 도구·설정 격리와 응답 계약을 확인하고 계약 실패 시 이번 세션의 AI를 중단한다. 수동 등록은 유지한다. [CLI](schedule_helper/claude.py) · [구독 프로브](subscription_probe.py) · [계약 시험](tests/test_claude.py) | 변경된 공식 버전·실제 로그인 계정의 첫 호출/실패 경로. Linux의 미등록 해시는 허용되지 않으며 Codex는 진단 전용 |

### 설계서의 일곱 단계와 현재 증거

| 단계 | 확인된 Python 경로 | 외부 증거와 한계 |
| --- | --- | --- |
| 1. PoC 0~6 | 0 기관 반입 기록표, 1·2·3 구독/이미지/격리 프로브, 4 선택 음성 키트, 5 네이티브 AppBar, 6 중단·복구 시험. [PoC 0](Windows_PoC0.md) · [구독](subscription_probe.py) · [음성](Windows_PoC4.md) · [배치](windows_python/placement_smoke.py) · [복구](recovery_probe.py) | 기관 PC와 실제 구독·마이크 항목이 남아 있어 원문의 선행 통과 조건은 미충족 |
| 2. 핵심 루프 | 수동 등록·패널 상기·완료·재시작, 업무 진행판과 다시 열린 DB에서 확인. [대시보드](schedule_helper/desktop.py) · [반복·알림](tests/test_desktop_timing.py) | 실제 일상 사용과 절전 복귀 |
| 3. AI 입력 | 원본 자료함, Claude 구독 어댑터, 제한된 제안, 건별 확인·취소·수동 복구. [입력](schedule_helper/qt_input.py) · [승인](schedule_helper/operations.py) · [Qt 시험](windows_python/smoke.py) | 실제 구독 판독 표본, Codex 두 번째 분석 어댑터 |
| 4. 시간 엔진 | 근무·휴일 예외, 반복 회차 누적, 대기 재확인, 선행 업무·학사일정에 따른 착수일 재계산. [시간 엔진](schedule_helper/desktop_timing.py) · [재계산](schedule_helper/operations.py) · [반복](schedule_helper/planning.py) | 실제 단축근무표·기관 달력 |
| 5. 연간·검색·습관 | 관측과 학사 사건에 따라 연간 후보·착수일을 표시한다. 검색·내보내기, 완료 이력에서 제안하고 확인 후 알림을 등록한다. [기능](schedule_helper/planning.py) · [시험](tests/test_planning.py) | 실제 연간 업무일지·학사 연도 경계 |
| 6. 설치·업데이트·복원·진단 | Inno 설치본, 포터블 ZIP, SQLite 온라인 백업, 새 파일로 복원 후 다음 일반 실행 DB로 채택, 버전·저장소 진단. [패키지 검사](windows_python/package_smoke.py) · [복원 채택](schedule_helper/working_database.py) · [설치 정의](windows_python/setup.iss) | 문서 아래 Windows 결과에는 검사한 커밋만 기록. 기관 PC의 배포 정책은 별도 |
| 7. 표시 모드·프리셋 | 일반 설정에 알림 강도·패널 방식·업무 범위·AI 확인의 네 줄을 두고 세부 설정을 접는다. 오버레이·가장자리·AppBar 및 패널 조작·투과를 제공한다. [패널](schedule_helper/qt_overlay.py) · [설정](schedule_helper/qt_preferences.py) | 실제 한국어 IME·화면 배율·키보드/알림 동시 사용 |

설계 원본의 AT-01~32 시험 정의와 해당 업무 표본은 첨부에 없어 개별 AT 통과 판정은 보류한다. 목업 대조용 Windows 패키지에서 생성된 대시보드·입력·검토·오버레이·연간·설정·채팅 PNG 7개를 직접 열어 한글 글자와 컨트롤 표시를 확인했다. [Windows 패키지와 스크린샷](https://github.com/cuuura/schedule-helper/actions/runs/47517068692)

Python 후보 `572e82f`의 Windows 실행은 정상 종료했다. 설치형과 포터블은 한글·공백 경로의 새 프로필에서 실제 첫 실행 안내 창과 빈 DB를 열었다. 고정된 0.8.0 설치본 위에 새 버전을 설치했을 때 기존 설치 위치, 레거시 업무 ID와 제목을 보존했다. 각 배포 실행 파일의 PDF 추출, 서명 음성 키트, 두 프로세스 간 네이티브 클릭·포커스·AppBar, 7개 패키지 화면 생성과 아티팩트 업로드를 확인했다. 실제 마이크 수음과 기관 PC 설치는 이 러너에서 검사하지 않았다. [Windows 통합 인수 결과](https://github.com/cuuura/schedule-helper/actions/runs/47518219412)

## Python 0.8.1 Windows 배포 결과

`e18845f`의 Windows x64 검사 64건이 모두 통과했다. 실제 Qt 입력·승인 창으로 마감 시각과 조건을 선택해 업무를 등록한 뒤 DB를 다시 열어 날짜·시각·조건·원본 연결을 확인했다. AI 응답은 합성 시험 응답을 사용했다. 설치형·포터블의 새 사용자 첫 실행, PDF 추출, 0.8.0에서 업데이트 후 업무 보존, 다른 프로세스로의 클릭 전달과 포커스 복귀, AppBar 작업 영역 반환을 확인했다.

공개 사전 릴리스에는 설치 EXE, 포터블 ZIP, 선택 음성 키트, 패키지 EXE의 화면 10장과 SHA-256 목록이 있다. 내려받은 실행본·ZIP·PNG 13개 파일의 해시와 음성 키트 공개 인증서 지문을 대조했다. 화면에는 합성 자료를 사용했다. [Windows 인수 실행](https://github.com/cuuura/schedule-helper/actions/runs/47518757402) · [배포 파일과 실제 화면](https://github.com/cuuura/schedule-helper/releases/tag/python-v0.8.1-preview)


공식 패키지의 Codex CLI 안정판 0.174.0과 미리보기 0.176.0-alpha.18에서 `exec --help`와 일반·실험 앱 서버 스키마를 대조했다. `--ignore-user-config`는 사용자 `config.toml` 로드를 건너뛰고, 읽기 전용 샌드박스는 명령 실행 권한을 제한한다. `features.shell_tool`·`features.apps`·`web_search`는 각각 명령·연결 앱·검색을 제어한다. 로그인하지 않은 임시 프로필에서 같은 앱 서버 연결로 `thread/start`, `mcpServerStatus/list`, `skills/list`를 호출했다. 빈 `dynamicTools`를 지정한 실행에서 지시 파일과 MCP 목록은 비었으나 스킬은 6건이 조회됐고, 전체 목록을 확인하기 위해 보낸 `tools/list`는 알 수 없는 메서드로 거부됐다. 모델 턴은 실행하지 않았다.

TypeScript SDK 0.174.0은 `codex exec`를 실행해 입력을 넘기고, Python SDK 0.174.0은 같은 버전의 앱 서버에서 스레드와 턴을 시작한다. 두 경로에서 원본을 제출하기 전에 내장·호스팅 도구 전체를 차단하고 빈 목록을 검증하는 공식 계약을 확인하지 못했다. ChatGPT 로그인 토큰으로 추론하는 공식 예시는 공개 Responses API를 호출하므로 구독 CLI만 쓰는 범위에서 제외했다. Codex 경로는 정해진 버전·로그인 상태 명령으로 제한하고 원본 전송을 보류한다. [Codex 설정](https://developers.openai.com/codex/config-reference) · [Codex 명령](https://developers.openai.com/codex/cli/reference) · [앱 서버 프로토콜](https://developers.openai.com/codex/app-server) · [Codex SDK](https://developers.openai.com/codex/sdk) · [ChatGPT 로그인 추론](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)

### 0.8.3 취소와 알림 검증

빠른 입력에서 취소 후 늦게 도착한 유효 응답을 자동 등록 모드로 재현했다. 취소된 자료에는 원본과 메모가 남고 업무가 생성되지 않으며, 재시도한 응답으로 등록할 수 있다. Windows에서는 제품 CLI의 프로세스 제한으로 합성 자식 프로세스가 차단되는지, 취소와 시간 초과 양쪽에서 부모의 커널 핸들이 종료를 나타내는지 검사한다. [빠른 입력 회귀 시험](tests/test_quick_input_cancel.py) · [Windows 프로세스 종료 시험](tests/test_windows_cli_cleanup.py)

패널에 권장 착수와 실제 마감을 구분해 표시하고, 긴급 알림과 일반 5분 묶음을 따로 전달한다. 자동화는 합성 데이터로 실행했다. 기관 PC의 알림 표시 및 실제 로그인 계정의 응답은 현장 검증 범위에 남는다. [알림 시험](tests/test_desktop_timing.py)

등록 검토에서 기존 분류와 인용 근거를 보여주며, 분류 사용을 선택한 업무만 해당 분류로 저장한다. 저장된 분류는 대시보드 필터 및 분류별 알림에 적용된다. 같은 공문번호·발신처·시행일을 확인할 수 있는 자료에는 기존 업무 연결, 새 업무 등록, 돌아가기 선택지를 표시한다. [분류 검토 시험](tests/test_quick_input_categories.py) · [Windows 실행본 캡처](windows_python/capture.py)

### 0.8.4 Windows 화면 대조

목업 2~7쪽을 기준으로 상시 패널, 빠른 입력, 달력·진행판, 알림, 확인함, 연간 업무 표의 배치와 표시 방식을 다듬었다. 날짜와 권장 착수, 확정·검토 대상, 선택 업무와 그 근거를 글자와 색으로 함께 구분한다. 대시보드에서 우측 대화를 열어도 달력과 네 상태 열을 유지하며 빠른 입력에서는 선택·확인 후 DB에 저장하는 흐름을 유지한다. Windows EXE의 실제 캡처와 현장 IME·혼합 배율·절전 검증은 각각 별도 증거로 취급한다.

### 0.8.5 독립 감사 반례 재검증

원문에 없는 날짜, 취소된 기한, 다른 업무·표 열의 날짜를 확정 마감으로 승인하는 경로를 검사한다. 저장한 자료를 다시 열어도 같은 날짜 근거를 적용한다. 캡처처럼 텍스트 근거를 독립적으로 대조할 수 없는 제안은 확인이 필요하다. 합성 기한의 확인 화면과 미처리 자료함을 Windows 실행본으로 캡처한다.

업무 상세에서 날짜 또는 시각을 바꾸면 변경 전후를 확인하고 사용자 지정 이력을 남긴다. 달력·진행판·상시 패널은 같은 마감 초과 판정을 사용한다. 종료 시각을 모르는 경우 날짜가 지난 뒤 초과로 표시한다. 중단 후 복귀 구간과 그동안 새로 초과한 업무는 복구 요약에서 확인한다. 연간 취소 응답은 다음 해 후보의 근거에 남기고 확인함은 해당 계획 연도를 연다. 실제 구독·기관 PC·음성 인수는 기존 현장 검증 범위다.

### 1.0 출시 후보 인수 점검

- AI가 연도 없는 날짜나 상대 기한을 누락하거나 자료가 일부만 판독된 경우, 자동 등록과 일반 승인은 검토자가 날짜 또는 기한 없음을 확인할 때까지 기다린다. 참고 사유와 업무 제안이 모두 비어 있으면 원본과 메모를 유지하고 재시도 대기에 남긴다.
- 실제 업무 DB에서 500개 반복 회차 생성 도중 별도 연결로 백업하고 작성 프로세스를 종료한다. 재실행·복원 뒤 기존 업무와 명목 날짜의 유일성을 확인한다. 불완전한 스키마와 잘못된 시각이 담긴 복원 사본은 업무 DB로 채택하기 전에 검출한다.
- 빠른 입력의 편집 컨트롤에서 캡처 붙여넣기, 고배율 작업 영역과 키보드 이동, 일부 첨부 실패 뒤 저장된 파일 보존, 완료된 업무의 지속 알림 교체를 회귀 시험한다. Windows 설치 검사는 직전 0.8.5에서 같은 설치 경로로 업데이트한다.
- 실제 로그인된 구독의 분석 품질, 두 번째 어댑터의 원본 전송 전 격리, 기관 PC의 설치·음성·화면 동작, 비식별 자료 50건과 2주 실사용, 원본 AT-01~32 대조는 정식 출시 전 남은 항목이다.
