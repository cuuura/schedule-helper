# RC14 빠른 입력과 AI 연결 검증

## 설계와 실기에서 발견한 문제

공문 접수는 목업 3쪽의 빠른 입력에서 시작한다. 업무 대화는 사용자가 대화 버튼으로 여는 별도 조작이다. 앞선 실행에서 공문 이미지만 넣었을 때 빈 텍스트 미리보기가 분석 버튼을 밀어냈다. 그 문제를 고친 뒤에는 원문 입력란에서 Enter를 누르면 이전 AI 대화까지 열리는 문제가 Windows 캡처에서 발견됐다. [수정 전 두 화면과 재현 기록](RC13-RESULTS.md) · [공문 두 장과 시험 절차](RC13-REGISTRATION.md)

PC에 저장된 두 캡처는 각 업무의 마감일과 시각·분류를 검증하는 합성 공문이다. 합성 CLI로 연결 실패 → 설정 복귀 → 명시 재시도 → 사용자 승인 → 새 프로세스 재조회 순서를 시험했다. 실제 개인 구독에 로그인한 Claude의 이미지 판독과 업무 제안 품질, 기관 PC의 혼합 배율·한글 입력기 동작은 현장 검증 대상으로 남아 있다. [현장 체크리스트](DEVICE-CHECKLIST.md)

## 원문 입력란의 Enter

원문과 메모 입력란은 Qt의 기본 텍스트 처리를 마친 후 Enter 이벤트 전파를 끝낸다. 원문에서 Enter 한 번은 원문 한 번 추가, 메모에서 Enter 한 번은 메모 저장으로 동작한다. 포커스가 ‘업무 대화’ 버튼에 있을 때의 Enter는 대화를 여는 키보드 조작으로 유지했다. Qt 독립 검토 26건에서 원문 중복 0건, 전송 0회, 창 크기 유지와 이전 대화 초안 복원을 확인했다. 한글 조합·확정은 Qt 입력 이벤트를 사용했다. [입력 구현](../../schedule_helper/qt_input.py) · [키보드 회귀 시험](../../tests/test_quick_input_design.py)

제품 버전은 `b78e0fc`이다. `QT_QPA_PLATFORM=offscreen python -m windows_python.test_suite`로 Linux 70개 모듈을 실행해 393건이 통과했고 3건을 건너뛰었다. 이 환경에 없는 한국어 OCR 데이터, Windows 음성 파이프 신원, Windows 프로세스 종료 동작이 각각 1건이다.

## 배포 EXE와 공개 파일 확인

Windows에서 `python -m windows_python.test_suite`를 실행해 70개 모듈 396건이 모두 통과했다. 태그 빌드의 `windows_python/packaged_ui_smoke.ps1`은 1024×768, 배율 100%, 작업 영역 1024×720에서 Windows 클립보드·키보드·마우스로 설치형과 같은 제품 실행 파일을 조작했다. 이미지 전용과 혼합 입력 모두 분석 버튼 전체가 작업 영역에 있었고, Enter 전후 빠른 입력 크기는 760×640으로 같았다. CLI를 찾을 수 없는 상태에서 설정을 왕복하고 앱을 재시작한 후에도 같은 두 페이지·메모·원문이 유지됐다. `python -m windows_python.verify_capture_recovery`가 DB를 읽기 전용으로 다시 열어 각 PNG의 픽셀과 순서, 미처리 공문 1건, 분석 응답·제안 0건, 별도로 직접 등록한 업무 1건을 확인했다.

| Windows 실제 조작 | 캡처 |
|---|---|
| 이미지 둘과 메모를 붙여넣은 뒤 | [이미지 전용 빠른 입력](../ux/rc14/ScheduleHelper-ui-smoke-06-capture-preview.png) |
| 원문에 Enter를 눌러 추가한 뒤 | [혼합 입력, 대화 닫힘](../ux/rc14/ScheduleHelper-ui-smoke-10-capture-mixed-preview.png) |
| 연결 실패와 설정 복귀 | [CLI를 찾지 못한 상태](../ux/rc14/ScheduleHelper-ui-smoke-07-capture-service-unavailable.png) · [원래 공문으로 복귀](../ux/rc14/ScheduleHelper-ui-smoke-08-capture-returned-from-settings.png) |
| 재시작 후 같은 공문을 열고 직접 대화를 선택 | [두 페이지와 원문 복구](../ux/rc14/ScheduleHelper-ui-smoke-09-capture-reopened-after-restart.png) · [명시적으로 연 대화](../ux/rc14/ScheduleHelper-ui-smoke-11-capture-chat-opened-explicitly.png) |
| Codex 선택 후 Claude 진단 열기 | [연결만 확인 가능, Claude 자료 전송 비활성](../ux/rc14/ScheduleHelper-ui-smoke-10-codex-diagnostic-guard.png) |

`python -m windows_python.subscription_smoke`에서 공식 Windows Claude 2.1.332와 2.1.337 각각 로그아웃을 판별하고 자료 전송 0건을 확인했다. `python -m windows_python.package_smoke`의 설치·포터블 실행 및 0.8.5 업그레이드·복구, 선택형 Windows 음성 도구 빌드도 통과했다. [Windows 태그 빌드](https://github.com/cuuura/schedule-helper/actions/runs/47610619776)

공개 릴리즈에서 `gh release download python-v1.0.0-rc14`로 설치 EXE 31,397,731바이트, 포터블 ZIP 44,661,913바이트, 선택형 음성 ZIP 39,943,232바이트를 다시 받았다. 세 파일의 SHA-256이 릴리즈 메타데이터와 일치했고 Windows 태그 빌드 파일과도 바이트 단위로 일치했다. [RC14 릴리즈](https://github.com/cuuura/schedule-helper/releases/tag/python-v1.0.0-rc14)
