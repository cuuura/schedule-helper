# 선택형 한국어 음성 입력

Windows 10 버전 2004 이후 또는 Windows 11 x64에서 설치된 MSIX를 통해 한국어 받아쓰기를 추가할 수 있습니다. 데스크톱 앱은 Python·PySide6로 실행됩니다. 별도 헬퍼는 .NET 8 WinRT 음성 API를 사용합니다. 데스크톱 앱은 해당 헬퍼의 실제 패키지 ID와 게시자 ID를 확인한 뒤 받아쓰기를 시작합니다.

## 빌드와 설치

빌드에는 .NET 8 SDK와 Windows SDK의 `MakeAppx.exe`와 `SignTool.exe`가 필요합니다. 서명에는 매니페스트와 같은 게시자 이름 `CN=ScheduleHelper Local Voice`로 발급된 코드 서명 인증서가 필요합니다. 승인된 인증서 지문으로 다음 명령을 실행합니다.

```powershell
.\windows_voice\Build-WindowsVoice.ps1 -HelperOnly -OutputDirectory .\voice-release -SigningThumbprint <인증서지문>
.\windows_voice\Install-WindowsVoice.ps1 -PackagePath .\voice-release\ScheduleHelperVoice.msix
```

인증서 신뢰 등록과 MSIX 설치에 필요한 권한은 대상 PC의 기관 정책을 따릅니다. 설치 스크립트가 유효한 서명과 게시자를 확인합니다. 설치하고 실행 중인 업무 비서를 다시 시작한 다음, 필요하면 Windows 앱 실행 별칭 설정에서 `ScheduleHelperKoreanVoice.exe`를 켭니다. [MSIX 서명과 자체 서명 인증서](https://learn.microsoft.com/en-us/windows/msix/package/create-certificate-package-signing)

## 음성 입력

빠른 입력의 **음성 입력…**에서 이번 실행의 음성 사용을 선택합니다. 이후 다음 방식으로 시작하고 멈출 수 있습니다.

- A는 **음성 입력**과 **음성 종료** 버튼을 사용합니다.
- B는 `Ctrl+Shift+F9`로 시작하거나 종료합니다.
- C는 `Ctrl+Shift+F10`을 누른 채 말하고 키를 놓으면 종료합니다.

음성은 Windows 온라인 음성 인식으로 Microsoft에 전송됩니다. 장치의 `ko-KR` 지원, 마이크 권한, 온라인 음성 인식이 필요합니다. 헬퍼가 없거나 음성을 사용할 수 없는 환경에서는 빠른 입력의 텍스트와 파일 입력을 사용하세요. 받아쓴 문장은 빠른 입력의 원본으로 로컬에 저장됩니다. Claude 분석은 해당 버튼을 선택할 때 실행됩니다. [Microsoft 음성 인식](https://learn.microsoft.com/en-us/windows/apps/develop/input/speech-recognition)

PTT 상태는 키 해제 감지부터 인식기 종료 이벤트 관측까지의 시간을 표시합니다. 마이크 수음 종료는 대상 장비에서 별도로 측정합니다. 패키지 서명과 설치, 한국어 업무 용어 인식, 온라인 인식 끄기, 500ms 경계는 대상 장비의 현장 기록표에 남깁니다. [현장 실행 기록표](../Windows_PoC4.md)
