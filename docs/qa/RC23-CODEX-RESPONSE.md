# RC23 Codex 등록 중 자료 전송 후 격리 오류

§4.1·9·11·12, Q57·65, 목업 3쪽, AT-01·16·17·24. 사용자 관찰은 원본 전송 시도 뒤 세부 코드 없는 `isolation`이다. RC21의 전송 전 오류와 발생 단계가 다르다. 이 기록만으로 서버가 자료를 받았는지, 어떤 이벤트가 실패를 일으켰는지 알 수 없다. [관련 전송 전 시나리오](RC21-CODEX-PREFLIGHT.md)

| 순서 | 재현 조작 | 합격 기준 |
|---|---|---|
| 1. 정상·대조 | 폐기용 DB에서 Codex를 선택하고 공개 합성 일정 한 건을 빠른 입력으로 등록한다. 합성 파이프에 공식 0.174.0의 비실행 알림을 `turn/start` 응답 직전, 응답 이후, 완료 직전에 각각 넣는다. | 해당 턴·스레드의 허용 이벤트만 통과한다. 최종 영수증 1건, 승인 모드에 따른 업무 1건, 재시작한 달력의 날짜와 원본 연결이 맞는다. 대조군은 중간 알림이 없는 정상 응답이다. |
| 2. 거절·중단 | 같은 경로에 서버의 도구 실행·승인 요청, 실행 도구 항목, 미확인 이벤트를 각각 넣는다. 계정 변경·타 플랜 통지, 다른 턴의 답변, 중복 최종 답변, 취소 후 지연 답변도 분리한다. | 원래 요청으로 허용되지 않은 변경·영수증 적용 0건. 신뢰할 수 없는 실행 요청은 차단한다. 재전송이나 대체 엔진 호출 없이 원본이 남고 수동 등록이 가능하다. |
| 3. 진단·현장 | 실패 직후 설정에서 진단을 열어 복사한다. Windows EXE의 실제 구독으로 동일 공개 텍스트를 한 번만 재시험한다. | 실제 단계, 전송 시도 여부, 영수증 수신 여부, 분류된 거절 사유를 읽을 수 있다. 경로·계정·원문·모델 답·임의의 서버 문자열을 기록하지 않는다. 실구독 결과는 합성 시험과 구분한다. |

**원인 후보.** 기존 응답 판독기는 요청 ID가 붙은 서버 프레임, 허용 목록 밖 알림, 비허용 항목 종류에 같은 격리 오류를 사용한다. 최종 턴의 항목 검사에서도 같은 결과가 나올 수 있다. 실제 도구 요청과 정상 비실행 알림이 각각 어떤 코드로 거절되는지 먼저 재현하고, 공식 의미가 확인된 이벤트만 개별 검토한다. [응답·항목 검증](../../schedule_helper/codex_registration.py) · [진단 기록](../../schedule_helper/ai_diagnostics.py)

수정 전 독립 대조에서 기존 Codex 등록·구독 통합·진단 회귀 30건은 모두 통과했다. 합성 입력으로 모델 검증 메서드 알림, 셸 실행 승인 요청, 도구 항목 시작을 각각 넣었을 때 세 경우 모두 원본 턴 시도 1회 뒤 세부 코드 없는 `isolation`이 재현됐다. 따라서 기존 로그로 어느 경우였는지는 구별할 수 없다. 실제 계정·공문은 사용하지 않았다.

## 공식 CLI 무계정 재현

고정 해시의 공식 Linux x64 Codex 0.174.0과 자격 증명이 없는 새 프로필을 사용했다. 세 사례 모두 루프백 합성 응답기 이외의 공급자에게 본문을 보내지 않았다. 아래 활성 턴 알림을 각각 내보내게 하자 기존 RC23 판독기가 수신 중 `isolation`으로 중단됐다. [공식 알림 변환](https://github.com/openai/codex/blob/rust-v0.174.0/codex-rs/app-server/src/bespoke_event_handling.rs#L421-L449) · [공식 알림 필드](https://github.com/openai/codex/blob/rust-v0.174.0/codex-rs/app-server-protocol/src/protocol/v2/model.rs#L243-L270)

| 알림 | 허용하는 경우 |
|---|---|
| `turn/moderationMetadata` | 인라인 표시 또는 명시적으로 제한이 없는 최종 답변 상태다. 차단·대안 안내 또는 표시 제한이 담긴 답변은 영수증으로 넘기지 않는다. |
| `model/verification` | 고정 버전이 정의한 검증 권고 목록이다. 앱은 권고를 실행하지 않는다. |
| `model/safetyBuffering/updated` | 모델 선택을 실행하지 않는 버퍼링 표시이며 필수 필드와 선택 필드의 형식이 맞는다. |

수정 후 위 세 사례와 제한이 없는 최종 답변 상태에서 같은 스레드·턴의 영수증을 확인했다. 표시 제한이 있는 답변은 `response_moderation`으로 차단됐다. 각 사례는 CLI 턴 시작 1회, 루프백 요청 1회, 도구 선언 0건이었다. 일반 텍스트·PNG·CLI 내부 재연결 대조군도 통과했다. 사전 제한을 바꾸는 설정 알림, 모델 재라우팅, 셸·파일·MCP·인증 요청, 모르는 알림은 차단한 뒤 고정 사유만 기록한다. 다른 턴의 표시 알림도 허용하지 않는다. 이 실험은 사용자 Windows 세션에서 세 알림 중 하나가 발생했다고 확정하지 않는다. [회귀 시험](../../tests/test_codex_registration.py)

```bash
python -m windows_python.codex_turn_contract_smoke --binary /absolute/path/to/codex \
  --scenario moderation --scenario moderation_clear --scenario moderation_blocked \
  --scenario verification --scenario buffering
```

**수정 후 독립 검증.** Linux Qt 오프스크린 집중 시험 5개 모듈 53건이 통과했다. 현재 스레드·턴에 속하고 형식이 일치하는 표시용 알림 세 종류는 정상 영수증 반환을 막지 않았다. 서버 실행 요청·파일 쓰기·외부 도구·미확인 알림·타 턴 표시·계정 변경은 거절됐으며, 진단에는 원문 대신 구분된 사유가 남았다. 공식 Linux Codex CLI 0.174.0과 로컬 합성 응답기로 텍스트·이미지·재연결·moderation·verification·buffering 6건의 영수증을 모두 판독했다. 각 사례의 앱 턴 시작은 1회였고 재연결의 루프백 요청은 2회였다. Windows CI에도 기존 서명 검증 공식 바이너리로 같은 합성 턴을 실행하는 단계가 연결됐다. 이번 독립 실행은 Windows 구독 계정을 사용하지 않았으며, 사용자가 실제로 받은 이벤트는 미확인이다. [공식 CLI 재현](../../windows_python/codex_turn_contract_smoke.py) · [Windows 워크플로](../../.github/workflows/python-desktop.yml)

최종 네이티브 루프백 시험은 8건이었다. 텍스트·이미지·재연결·인라인 표시·명시적 허용·모델 검증·버퍼링 7건에서 등록 응답을 판독했고, 표시가 제한된 결과 1건은 등록 전에 차단됐다. 모든 사례에서 앱이 시작한 턴은 1개였다. 별도 합성 통합 시험은 계정 라우팅과 모델 검증 알림이 같은 요청에 도착해도 일정 한 건이 저장되고 DB 재개방 후 달력에 나타나는지 검사한다. 응답 실패 진단은 등록에 사용한 CLI 실행 파일에서 확인한 버전을 표시한다. [통합 시험](../../tests/test_codex_subscribed_registration.py) · [실행 요청이 차단된 빠른 입력 화면 · Linux Qt 합성 시험](captures/codex-blocked-response.png)

## RC24 단독 실행 파일 대조

Windows CI의 자격 증명 없는 합성 턴에서 `turn/start` 응답 앞에 `warning`이 관측됐다. 같은 공식 0.174.0 Linux 실행 파일을 보조 파일이 없는 임시 폴더에 복사하고 기존 RC24 판독기를 실행했다. 이 경우에도 첫 응답에 보조 Code Mode 실행 파일이 없다는 공식 경고가 나타났고 판독기가 응답을 차단했다. 보조 파일이 있는 Linux npm 배포 폴더에서는 기존 시험이 통과했다. 이 대조로 보조 파일 유무가 어떤 경고를 만드는지 확인했다. 사용자 세션의 경고 원문이나 내용은 기록하지 않았다. [공식 보조 파일 탐지](https://github.com/openai/codex/blob/rust-v0.174.0/codex-rs/install-context/src/lib.rs#L175-L206) · [공식 경고 조립](https://github.com/openai/codex/blob/rust-v0.174.0/codex-rs/core/src/tools/code_mode/mod.rs#L116-L130)

수정된 등록 프로필은 Code Mode 호스트를 명시적으로 끈다. 앱은 시작 설정과 실효 기능 목록에서 호스트가 꺼진 상태를 확인한다. 확인한 실행과 스레드에서 의도적으로 끈 호스트의 고정 알림만 읽고 등록을 계속한다. 파일이 없다는 경고, 직접 도구로 전환한다는 경고, 다른 스레드·알 수 없는 경고는 계속 차단한다. 제어 요청이나 새 도구를 허용하지 않는다. [공식 비활성 호스트](https://github.com/openai/codex/blob/rust-v0.174.0/codex-rs/code-mode/src/disabled.rs#L8-L24) · [검증된 세션](../../schedule_helper/codex_capabilities.py) · [경고 대조 시험](../../tests/test_codex_registration.py)

수정 후 보조 파일 없는 공식 Linux 실행 파일에서 로컬 합성 8건 모두 기대대로 처리됐다. 각 턴에서 정확한 호스트 비활성 알림 1건과 도구 선언 0건을 관찰했다. 보조 파일이 포함된 Linux 배포에서도 텍스트 대조를 통과했다. 이 시험은 루프백 합성 공급자만 사용했고, 실제 Windows 구독 계정의 결과는 별도로 확인한다. [재현 시험기](../../windows_python/codex_turn_contract_smoke.py)
