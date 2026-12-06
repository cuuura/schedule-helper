# RC16 · Codex 공문 분석

설계 §4.1·9·11·12와 목업 3쪽은 사용자가 선택한 구독 엔진으로 원본을 분석하고, 제안의 근거를 확인한 뒤 업무를 등록하는 흐름을 정한다. Q57에 따라 자료 전송 정책을 지키고 Q65에 따라 응답 계약이 깨지면 처리를 중단한다. 공식 CLI에서 격리 확인에 실패했을 때의 결정은 Q50을 따른다. [실행 전 시나리오 G1a~d](F-G-O-REGISTRATION.md) · [승인된 G 개방 조건](../../IMPLEMENTATION_PLAN.md#g--codex-분석-개방)

## 확인한 공식 인터페이스

Codex의 공식 Windows npm 런처는 설치한 플랫폼 패키지에서 네이티브 실행 파일을 찾는다. 앱도 중첩 설치, 같은 범위에 설치된 플랫폼 패키지, 런처 안에 포함된 네이티브 파일을 찾아 게시자 서명 검증을 거친다. Windows 명령 스크립트를 통해 공문을 전달하지 않는다. [공식 0.174.0 런처](https://github.com/openai/codex/blob/rust-v0.174.0/codex-cli/bin/codex.js) · [앱의 탐지 코드](../../schedule_helper/codex.py)

공식 앱 서버의 `thread/start`와 `turn/start`는 텍스트·이미지 입력 및 구조화 응답을 지원한다. 빈 `dynamicTools`는 앱이 추가하는 도구를 비우는 설정이다. 별도의 MCP 목록은 외부 서버에 관한 정보만 제공한다. 두 값으로 모델이 사용할 수 있는 내장·호스팅 도구가 모두 비었다고 판정할 수 없다. [공식 앱 서버](https://developers.openai.com/codex/app-server/) · [앱 인수표](../../PLAN_ACCEPTANCE.md#g-codex-분석-합격-기준)

## 공식 Windows CLI 무자료 실측

Windows 러너에서 공식 x64 0.174.0의 OpenAI 게시자 서명과 SHA-256을 확인했다. 공개·실험 스키마의 요청 메서드 110종·191종을 검사했고 두 프로필 모두 전체 도구 목록 요청에 오류 `-32600`을 반환했다. 아래 수치는 해당 Windows 실행에서 읽은 값이다. [실행 로그](https://github.com/cuuura/schedule-helper/actions/runs/47624078583) · [검증 코드](../../windows_python/codex_metadata_smoke.py)

| 관찰값 | 새 임시 프로필 | 시험 지시·설정을 추가한 임시 프로필 |
|---|---:|---:|
| 지시 파일 출처 | 0 | 2 |
| 목록에 보인 MCP 서버 / MCP 도구 | 0 / 0 | 1 / 0 |
| 목록에 보인 스킬 | 6 | 7 |
| 모델 요청 / 공문 전송 | 0 / 0 | 0 / 0 |

두 프로필은 로그아웃 상태였다. 이 결과로 공식 바이너리에서 실자료 전송을 보류할 이유를 확인했다. 로그인한 구독의 분석 결과와 이미지 판독 품질은 미측정이다.
