# ScheduleHelper 추가 검토 및 개발 착수

기준 문서는 `ScheduleHelper_Design_Review_v2.0.md`와 `ScheduleHelper_Mockup.pdf`다. Q47~Q65에 따라 본인 사용부터 시작하며, 기본 오버레이·선택 시작프로그램·설치형 음성 헬퍼를 적용한다. 최신 사용자 결정에 따라 분석은 구독 로그인 CLI를 사용한다. 엔진은 사용자가 직접 선택하며, 호출에 실패하면 저장된 원본으로 다시 시도하거나 수동으로 등록할 수 있다. [Windows 샘플 사용법](README.md)

## v7.2 샘플과 릴리스 검증

v7.2 배포 대상은 포터블 Windows x64 EXE와 SHA-256, 현재 사용자용 설치 프로그램, 자체 서명 음성 MSIX 키트다. Windows 워크플로는 EXE 자가검사, 빠른 입력·대시보드·오버레이·문서 가져오기 시험, CLI 계약·전송 검사, 음성 패키지와 설치 프로그램 빌드를 실행한다. 결과 파일과 화면 캡처는 릴리스에서 확인한다. [v7.2 릴리스](https://github.com/cuuura/schedule-helper/releases/tag/v0.7.2-sample) · [Windows 워크플로](.github/workflows/windows-sample-release.yml)

- 빠른 입력은 붙여넣은 캡처·텍스트·첨부를 로컬에 먼저 저장한다. HWPX·DOCX·XLSX와 텍스트 PDF의 본문은 로컬에서 추출하고, 이미지 PDF·구형 HWP·누락 영역은 원본을 보관해 캡처 또는 수동 입력을 이어갈 수 있다. 분석 결과는 원문 명시·추정·판독 불가를 구분한다.
- 대시보드, 기본 상시 오버레이, 가장자리 접힘과 AppBar를 제공한다. 앞선 Windows 러너에서 오버레이 표시 전후의 포커스, 본문 통과 클릭, 헤더 조작·복원, 지속 알림의 포커스 유지를 확인했다. [Windows 러너 기록](https://github.com/cuuura/schedule-helper/actions/runs/47511847142)
- 알림 복구는 놓친 알림과 표시 여부 미상을 구분하고, 대기 재확인 도래와 새 반복 회차를 함께 집계한다. Windows 표시와 SQLite 기록 사이에 종료된 알림은 다음 실행에서 표시 여부 미상으로 남긴다.
- 한국 표준시 기준으로 2025–2030년 공휴일·대체공휴일을 적용하고 사용자 지정 휴일·근무일·단축 근무를 우선한다. 명시된 마감 날짜와 시각은 원문 값을 유지한다. 날짜만 있는 마감은 해당 근무일 종료 시각을 사용하며, 종료가 17시와 같거나 빠르면 17시 사전 경고를 생략한다. 일반 근무 종료 시각의 초기값은 비어 있다. [공휴일 출처](THIRD_PARTY_NOTICES.md)
- SQLite 백업은 새 파일에 저장하고 복원은 새 DB에 적용한다. 자동·업데이트 백업은 앱의 백업 관리 과정에서 30일 경과분을 정리한다. 추출 결과만 보관하도록 선택해도 기존 백업 속 원본은 해당 백업의 보존 기간 동안 남을 수 있다. 수동 백업 파일은 사용자가 관리한다.
- 설치형 음성 앱은 서명된 별도 MSIX, 한국어 인식기, 마이크 권한과 Windows 온라인 음성 인식을 사용한다. 서명·패키지 빌드, 실제 기관 PC에서 인증서를 신뢰 등록하고 설치할 수 있는지에 대한 판정, 마이크 성능 실측을 각기 기록한다. [음성 설치와 로그](windows_voice/README.md)

## 완료 판정 현황

| 범위 | 확인한 결과 | 남은 판정 |
| --- | --- | --- |
| PoC-0 대상 PC 반입 | 실행 절차와 합성 공문 준비 | 기관 Windows PC에서 일반 사용자 권한으로 설치·로그인·합성 호출·실행 파일 구동, 기관 자료 전송 허용 여부 확인 |
| PoC-1·3 구독 CLI와 도구 격리 | 합성 공문 20건으로 스키마·오류·취소 계약 검사. Windows에서 공식 Claude Code의 로그아웃 감지와 빈 도구·MCP 인벤토리 관측, 합성 CLI의 Windows 프로세스 정리를 시험 | 대상 PC에서 실제 구독으로 합성 이미지 등록 성공 확인. Codex는 설치·로그인 상태 확인 경로를 제공하고, 자료 분석은 도구 차단과 설정 격리 조건을 확인한 뒤 다시 판정 |
| PoC-2 이미지 정확도 | 합성 이미지와 채점 기준 준비 | 실제 엔진의 마감·공문번호 정확도, 항목별 분모 및 판독 불가 이미지의 허위 마감 0건 확인 |
| PoC-4 음성 | 자체 서명 MSIX와 설치 프로그램 빌드 절차, A/B/C 현장 기록표 | 대상 PC에서 일반 사용자 인증서 신뢰 등록·설치, 한국어 정확도, PTT 실제 수음 종료 500ms, 온라인 인식 꺼짐 확인 |
| PoC-5 상시 패널과 AppBar | Windows 러너에서 기본 오버레이의 클릭·포커스 및 지속 알림 포커스 시험 | 대상 PC에서 IME·혼합 DPI·절전·RDP와 AppBar 강제 종료 후 작업 영역 복원 확인 |
| PoC-6 SQLite | 합성 배치 원자 적용·롤백, 재시도, 500회차 중복 방지, 백업·복원과 시계 역행 검사 | 기관 PC의 파일 정책과 실제 중단·복귀 조합 확인 |
| 제품 수용 | 아키텍처 검토서와 목업 확보 | 원본 제품 명세와 AT-01~32 절차를 확보해 현장 결과와 대조 |

실제 구독 등록 검사는 `--verify-ai-registration`으로 실행한다. 앱이 합성 공문 이미지에서 업무명과 명시 마감일을 추출하고 승인한 업무만 임시 DB에 남기는지, 다시 승인해도 중복 생성하지 않는지 확인한다. 기관 PC에서 기술적으로 호출할 수 있는지와 기관 자료의 외부 전송이 허용되는지는 각각 판정한다. [구독 등록 검사 명령](README.md#검증과-다시-빌드)

## 적용 결정과 검증 자료

- 모델이 보고한 근거는 참고 정보로 사용한다. 앱이 요청 종류와 허용 액션을 판단한다. 기존 업무 완료·삭제·알림 중단은 화면에서 대상과 변경 내용을 확인한다. Q65는 새 CLI 버전도 공식 실행 파일과 실제 호출에서 설정·도구 격리를 확인한 후 사용할 수 있다는 결정이다.
- 원본 저장 → 응답 저장 → 승인·업무 적용을 순서대로 처리한다. 응답을 저장한 뒤에는 저장본에서 재개한다. 자동으로 등록할 수 있는 범위는 사용자가 선택한 승인 설정을 따르며 날짜 근거가 불확실하면 확인을 남긴다.
- Linux 합성 실험에서는 적용 중 강제 종료 후 전체 롤백, 500회차 복구, 온라인 백업과 손상 후보 거부, 알림 표시 경계의 분류, 시계 역행 후 중복 방지를 확인했다. [오프라인 검증 실행법](README.md#python-cli와-poc-자료)
- 설정 조합의 산술값은 4×4×3⁶ = 11,664다. 축과 유효 조합이 확정되면 프리셋과 쌍 조합을 평가하고, DB와 알림을 함께 바꾸는 예외를 따로 검사한다.
- [PoC-0 대상 PC 반입](Windows_PoC0.md) · [PoC-4 음성](Windows_PoC4.md) · [PoC-5 패널과 AppBar](Windows_PoC5.md)
- [PoC-1 합성 공문 20건](poc1_korean_notices.json) · [PoC-2 합성 이미지와 정답표](poc2_fixtures/answers.json)

## 공식 기술 자료

- [Microsoft 음성 인식 및 패키지 ID](https://learn.microsoft.com/en-us/windows/apps/develop/input/speech-recognition)
- [Microsoft WM_NCHITTEST](https://learn.microsoft.com/en-us/windows/win32/inputdev/wm-nchittest)
- [Codex 비대화형 실행](https://learn.chatgpt.com/docs/non-interactive-mode)
- [Claude Code CLI 옵션](https://code.claude.com/docs/en/cli-reference) · [Claude Code 사용 조건](https://code.claude.com/docs/en/legal-and-compliance)
- [SQLite Online Backup API](https://sqlite.org/backup.html)
