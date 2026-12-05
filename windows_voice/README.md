# 설치형 음성 헬퍼

Windows 10 버전 2004 이후 또는 Windows 11 x64에서 사용하는 별도 MSIX 패키지입니다. 음성용 앱은 .NET Framework 4.8에서 실행됩니다. 헬퍼는 독립 실행형 .NET 8 빌드이며 패키지 ID와 게시자 ID를 확인한 뒤에만 Windows 음성 인식기를 엽니다. 일반 포터블 앱에는 음성 버튼과 음성 단축키가 없습니다.

## 빌드와 설치

빌드에는 .NET 8 SDK와 Windows SDK의 `MakeAppx.exe`가 필요합니다. 다음 명령은 미서명 `ScheduleHelperVoice.msix`와 설치용 `ScheduleHelperInstalled.exe`를 생성합니다. CI에서도 같은 명령을 실행할 수 있습니다.

```powershell
.\windows_voice\Build-WindowsVoice.ps1 -OutputDirectory .\voice-release
```

개인 시험용 자체 서명 인증서를 사용할 경우 게시자 이름은 매니페스트와 같은 `CN=ScheduleHelper Local Voice`여야 합니다. 기존 코드 서명 인증서 지문을 빌드 스크립트에 넘기면 Windows SDK의 SignTool로 MSIX를 서명합니다.

```powershell
.\windows_voice\Build-WindowsVoice.ps1 -OutputDirectory .\voice-release -SigningThumbprint <인증서지문>
```

대상 PC에서 인증서의 공개 부분을 기관이 허용한 저장소에 신뢰 등록한 뒤 다음 명령을 실행합니다. 설치 스크립트는 패키지 서명과 게시자를 확인합니다. 인증서 신뢰 등록이나 정책 변경을 대신 수행하지 않습니다. 일반 사용자 권한으로 가능한지는 대상 PC에서 확인합니다. [MSIX 서명과 자체 서명 인증서](https://learn.microsoft.com/en-us/windows/msix/package/create-certificate-package-signing)

```powershell
.\windows_voice\Install-WindowsVoice.ps1 -PackagePath .\voice-release\ScheduleHelperVoice.msix -CompanionApp .\voice-release\ScheduleHelperInstalled.exe
```

설치 스크립트가 출력하는 `%LOCALAPPDATA%\Programs\ScheduleHelperVoiceSample\ScheduleHelperSample.exe`를 실행합니다. 헬퍼의 실행 별칭 `ScheduleHelperKoreanVoice.exe`가 Windows 앱 실행 별칭 설정에서 꺼져 있으면 일반 텍스트 입력을 사용할 수 있습니다.

## 음성 입력과 현장 확인

- A는 빠른 입력의 **음성 입력** 버튼으로 시작하고 **음성 종료** 버튼으로 멈춥니다.
- B는 다른 창에 포커스가 있을 때도 `Ctrl+Shift+F9`를 눌러 시작하거나 종료합니다.
- C는 `Ctrl+Shift+F10`을 누른 채 말하고 키를 놓으면 종료합니다. 단축키가 이미 등록되어 있으면 해당 모드를 사용할 수 없다는 상태를 표시합니다.

한국어 받아쓰기는 장치에서 `ko-KR`이 지원되고 마이크 및 Windows 온라인 음성 인식이 사용 가능해야 합니다. 받아쓰기는 Microsoft의 온라인 음성 서비스로 음성을 전송합니다. 한국어 인식기, 마이크 권한 또는 온라인 인식이 사용 불가능하면 텍스트 입력으로 돌아갈 수 있습니다. [Microsoft 음성 인식 안내](https://learn.microsoft.com/en-us/windows/apps/develop/input/speech-recognition) · [장치 지원 언어 확인](https://learn.microsoft.com/en-us/windows/apps/develop/input/specify-the-speech-recognizer-language)

`%LOCALAPPDATA%\ScheduleHelperSample\voice-probe.log`에는 시험 ID, 입력 방식, 키 해제 감지 또는 종료 요청 QPC, 인식기 Idle 또는 Completed 관측 QPC, 타이머 주파수와 상태가 기록됩니다. 인식된 문장은 로그에 기록되지 않습니다. 키 해제는 20ms 주기로 감지하며, 인식기 이벤트는 실제 마이크 신호 자체를 측정하지 않습니다. 설치 성공, 한국어 정확도, 키 해제 후 실제 수음 종료까지의 500ms 기준, 온라인 인식이 꺼진 상태의 결과는 대상 장비에서 확인합니다. [현장 실행 기록표](../Windows_PoC4.md)
