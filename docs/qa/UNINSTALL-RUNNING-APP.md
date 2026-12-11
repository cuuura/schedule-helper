# 실행 중인 앱의 제거 (D2)

## 시나리오
1. 설치본(RC73 이후)에서 ScheduleHelper.exe(화면)와 Claude Desktop/ChatGPT가 띄운 `--mcp` 서버가 실행 중이다.
2. 사용자가 앱을 끄지 않고 제거한다. 설정의 앱 제거 또는 `unins000.exe`, 무인 제거(`/VERYSILENT`)도 같다.
3. 기대: 제거 프로그램이 설치 폴더(`{app}`)의 ScheduleHelper.exe를 모두 종료하고 프로그램 파일을 전부 지운다. `data`·`backups`·`logs` 폴더는 남는다.

## 수정 전 (RC73, 실기 로그)
- `--mcp-unregister`는 성공(exit 0)하지만 앱은 계속 실행된다.
- "Failed to delete the file; it may be in use (5)", "Failed to delete directory (145)"가 반복되고 "Removed all? No"로 끝난다.
- 앱은 반쯤 지워진 폴더에서 계속 돌고, 종료한 뒤에도 ScheduleHelper.exe를 포함한 프로그램 파일 44개가 남는다.
- 원인: 설치 프로그램은 `CloseApplications=force`(Restart Manager)로 앱을 닫지만, 제거 프로그램은 Restart Manager를 쓰지 않는다. `AppMutex`는 `--mcp` 프로세스가 모든 설치를 막으므로 쓰지 않는다.

## 수정 후
`windows_python/setup.iss`의 `[Code]`에서 `usUninstall` 단계 시작 때 `CloseRunningApp`을 호출한다.
- WMI `Win32_Process`에서 이름이 ScheduleHelper.exe인 프로세스를 찾고, `ExecutablePath`가 `{app}\` 아래인 것만 `Terminate`한다. 다른 폴더의 포터블 복사본은 건드리지 않는다.
- 최대 10회(300ms 간격) 다시 검사해 남은 프로세스가 없을 때까지 반복하고, 종료 직후 파일 잠금이 풀리도록 한 번 더 기다린다.
- 설치 프로그램의 강제 종료와 같은 수준이다(SQLite 트랜잭션이므로 추가 데이터 손실 위험 없음). 화면에 별도 안내나 확인 창을 띄우지 않는다.
- `--mcp-unregister`는 `[UninstallRun]`에서 새 프로세스로 실행되며 종료 대상이 아니다. 앱 쪽 종료 신호(IPC)는 없어서 강제 종료만 쓴다.
- `data`·`backups`·`logs`는 `uninsneveruninstall` 그대로다.

## CI가 확인하는 것
- `tests/test_installer_korean_isl.py::test_uninstall_ends_running_app_from_install_folder`: setup.iss에 WMI 종료 코드, `{app}` 전체 경로 비교, `usUninstall` 시작 때 호출, `--mcp-unregister`, `AppMutex` 없음, `[UninstallDelete]` 없음이 있는지 정적 검사(컴파일은 하지 않음).
- `windows_python/package_smoke.py`의 `check_uninstall_closes_running_app`(python-desktop.yml의 설치 프로그램 시험 단계): 설치 후 화면 앱과 `--mcp`를 실행하고, 다른 폴더 복사본의 `--mcp`도 띄운 뒤 무인 제거를 실행한다. 설치 폴더에서 실행 중인 ScheduleHelper.exe가 없고, 복사본은 살아 있고, ScheduleHelper.exe와 `_internal`이 없고, `data`(시험용 파일 포함)·`backups`·`logs`가 남는지 확인한다.

## 검수자가 실기에서 확인할 것 (다음 RC 설치 프로그램)
1. 새 설치 프로그램으로 설치하고 앱을 실행한다. 가능하면 Claude Desktop이 `--mcp`를 띄운 상태로 둔다.
2. 앱을 끄지 않고 설정의 앱 제거로 제거한다(무인 제거도 한 번).
3. 앱이 종료되고, 설치 폴더에 `data`·`backups`·`logs`만 남는지, 제거 로그에 "Failed to delete"가 없는지 본다.
4. 다른 폴더의 포터블 ScheduleHelper.exe를 켜 둔 채 제거해도 그쪽은 계속 실행되는지 본다.
5. Inno Setup 컴파일은 CI(ISCC)에서만 확인되므로, 컴파일 오류가 없는지 CI 결과를 먼저 본다.
