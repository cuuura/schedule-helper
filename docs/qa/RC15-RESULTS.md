# RC15 업무 데이터 초기화 검증

설정 → 일반 → 세부 설정 → 업무 데이터 초기화…에서 시작한다. 확인함에 들어간 요청을 열어 삭제 범위와 복구 경로를 확인한다. 취소하면 업무가 남는다. 승인하면 업무 데이터가 비워지고 앱이 종료된다. 재실행하면 사용자 설정과 업무 구분을 그대로 쓸 수 있다. [사전 인수 시나리오](F-WORKSPACE-RESET.md)

| 시험 | 관찰한 결과 |
|---|---|
| Qt의 실제 설정 버튼, 확인함, 최종 확인창 | 설정 버튼이 Qt의 클릭 상태를 요청 문장으로 잘못 전달하던 문제를 재현하고 수정했다. 같은 요청은 한 건만 표시되고 확인창의 기본 버튼은 취소였다. |
| 승인 요청 뒤 업무 변경 | 이전 확인창에서 승인해도 초기화되지 않았다. 변경된 데이터로 새 요청을 열 수 있었다. |
| 복원 뒤 예전 승인 재제출 | 초기화 직전 사본, 수동 백업, 일일 백업의 복제본에서 초기화 승인을 무효화했다. 원래 경로와 같은 파일 식별자에 복원한 경우에도 이전 승인 적용은 0건이었다. |
| 삭제 전·중·후 프로세스 강제 종료 | 별도 프로세스에서 SQLite 삭제 도중 종료해 재실행하자 업무와 원본을 다시 열 수 있었다. 커밋 후 종료한 경우에는 초기화가 유지됐다. |
| 잠긴 원본 사본 | 파일 잠금을 모사한 시험에서 정리 대기 상태와 안내가 남았다. 잠금을 푼 뒤 쓰기 가능한 작업공간을 다시 열면 남은 사본이 제거됐다. |
| 0.8.5 업무 DB 이관 | 이관된 시험 DB의 복제본에서 업무 6건이 0건으로 줄고, 업무 구분 4개와 근무 종료 시각 16:45가 유지됐다. 원래 DB의 해시는 같았다. |

초기화는 로컬 기능이다. 시험에는 폐기용 업무와 원본을 사용했다. [명령·승인 시험](../../tests/test_command_workspace_reset.py) · [Qt 조작 시험](../../tests/test_qt_workspace_reset.py) · [프로세스 중단 시험](../../tests/test_workspace_reset_crash.py) · [백업 복원 시험](../../tests/test_workspace_reset_backup.py)

## Windows 실행파일

Windows x64의 1024×768 화면에서 `windows_python/packaged_ui_smoke.ps1 -Scenario Reset`가 패키지 버튼을 눌러 초기화를 두 번 요청했다. 첫 요청을 취소한 뒤 6개 업무·3개 원본의 내용 해시는 같았다. 두 번째 요청에서 전체 경로를 펼친 뒤 승인했고 앱은 정상 종료됐다. 같은 프로필에서 다시 실행한 뒤 12개 업무 데이터 테이블이 모두 비어 있었다. 17:37 근무 종료 설정과 사용자 업무 구분, 외부 원본·기존 백업 해시가 유지됐고 새 백업에서 이전 업무와 연결 원본을 복원했다. [Windows 실행 로그](https://github.com/cuuura/schedule-helper/actions/runs/47618855062)

| 확인할 화면 | Windows 캡처 |
|---|---|
| 초기화 요청과 취소 | [확인함](../ux/rc15/ScheduleHelper-ui-reset-01-confirmation-inbox.png) · [삭제 범위와 복구 경로](../ux/rc15/ScheduleHelper-ui-reset-02-reset-scope-and-cancel.png) · [취소 후 확인함](../ux/rc15/ScheduleHelper-ui-reset-03-cancelled.png) |
| 최종 승인 | [승인 직전](../ux/rc15/ScheduleHelper-ui-reset-04-before-approval.png) |
| 재실행 | [빈 업무 조회](../ux/rc15/ScheduleHelper-ui-reset-05-restarted-empty-workspace.png) · [유지된 설정](../ux/rc15/ScheduleHelper-ui-reset-06-restarted-settings.png) · [재실행 후 업무 구분 목록](../ux/rc15/ScheduleHelper-ui-reset-07-restarted-work-categories.png) |

`python -m windows_python.test_suite`에서 Windows 회귀 426건이 모두 통과했다. `python -m windows_python.package_smoke`로 설치·포터블 실행과 실제 0.8.5 설치본의 DB 이관 후 초기화도 확인했다. Windows 자동화에서 설정 컨트롤 비교 오류와 경로 펼침 버튼의 영문 표시를 발견해 각각 수정하고 전체 시나리오를 다시 실행했다. 마지막 캡처에서 사용자 정의 네 번째 구분의 이름은 목록 아래쪽에 가려진다. 해당 이름은 Windows 접근성 트리에서 조회했고 전체 구분 값은 DB에서 대조했다. 기관 사용자의 실제 업무 DB에서 초기화를 실행하지 않았다.

## 공개 배포 파일 대조

`gh release download python-v1.0.0-rc15`로 공개 파일 세 개를 다시 받아 크기·SHA-256을 확인했다. 모두 태그 빌드 산출물과 바이트 단위로 일치한다. 이 문서의 캡처 7장도 같은 태그에서 가져왔다. [RC15 릴리즈](https://github.com/cuuura/schedule-helper/releases/tag/python-v1.0.0-rc15) · [태그 빌드와 시험](https://github.com/cuuura/schedule-helper/actions/runs/47619267294)

| 파일 | 바이트 | SHA-256 |
|---|---:|---|
| ScheduleHelper-Python-Portable.zip | 44,686,114 | `1d1a0ddba0505e2deb2b43d6c6750943b77065859faaafade71342016995c09b` |
| ScheduleHelper-Python-Setup.exe | 31,423,675 | `1dbea0a050292cd4ed68a11c3e8f5eba2c0448eb5380a2b91d64b1f261fdd6bb` |
| ScheduleHelper-Voice-Signed.zip | 39,943,225 | `268d134f441f3927965014950c785cbd3a2dc6033131855119fbc0a9e304dd6a` |
