# Claude Code 개발 인수인계 · ScheduleHelper

이 문서는 cuuura/schedule-helper의 Windows x64용 Python/PySide6 앱을 검토할 개발자용이다. 사용자는 Codex 자료 분석 연동을 구현하되 **기존 전송 기준을 유지하고 합성 검증까지 진행**하기로 결정했다. 여기서 Claude는 저장소를 검토하는 개발 에이전트이고, 앱의 Claude Code 구독 엔진은 별도의 제품 기능이다.

## 검토 시작점

1. 저장소 루트에서 `git status --short --branch`, `git log -5 --oneline`으로 검토할 커밋을 기록한다. 제품은 `schedule_helper/`, Windows 배포와 시험은 `windows_python/`에 있다. 기존 C# 샘플은 이번 작업 범위에서 제외됐다. [개발 지침](../AGENTS.md)
2. **검토서 Q47~Q65 → 원본 명세의 [확정] → 목업 → 명세의 [설계안]** 순서로 판단한다. §4.1의 빠른 입력, §9의 엔진·인증, §11의 응답 계약, §12의 실행·전송 정책을 읽고 목업 3쪽의 접수→검토 화면과 비교한다. Q50은 PoC 실패 후의 별도 결정, Q57은 전송 정책 기본값, Q65는 응답 계약 오류 시 AI 중단·수동 복귀에 적용한다. [명세](design/ScheduleHelper_Design_v2.0.md) · [검토서](design/ScheduleHelper_Design_Review_v2.0.md) · [목업](design/ScheduleHelper_Mockup.pdf)
3. 인수표 상단은 현재 판정이고 뒤쪽에는 변경 전 감사 기록이 남아 있다. RC15에서 F 업무 데이터 초기화는 Windows 회귀 426건과 패키지 실기를 통과했다. O 구형 DOC/HWP 복합표는 실무 표본 검증이 남았고, 실제 Claude 구독의 두 페이지 등록도 별도 현장 시험이다. 이번 변경의 초점은 G다. [승인 계획](../IMPLEMENTATION_PLAN.md) · [인수표](../PLAN_ACCEPTANCE.md) · [RC15 근거](qa/RC15-RESULTS.md) · [G1 사전 시나리오](qa/F-G-O-REGISTRATION.md)

## Codex에서 따라갈 두 경로

| 경로 | 읽을 코드와 확인할 동작 |
|---|---|
| 실제 앱 | 설정에서 Codex 연결 확인·사용 선택 → 빠른 입력 → 전송 가능 여부. 설치·ChatGPT 구독 확인과 자료 전송 승인은 별개다. 연결 확인이나 설정 왕복에서 원문 전송과 자동 Claude 전환은 모두 0회여야 한다. 실행 파일의 서명, 선택 변경 이력, 전송 직전의 자료 버전·설정을 함께 본다. [공식 실행파일 탐지](../schedule_helper/codex.py) · [엔진 선택](../schedule_helper/ai_selection.py) · [빠른 입력](../schedule_helper/qt_input.py) · [전송 정책](../schedule_helper/transmission.py) |
| 합성 분석 | 테스트가 로컬 수신기에 텍스트·이미지를 보내고 고정 응답을 돌려준다. 요청과 다른 턴의 응답, 도구 호출, 잘린 출력, 취소 후 응답을 시험한다. 유효한 결과는 제품 등록 계약을 거쳐 미리보기로 가야 한다. 승인 전후 건수, 원본 연결과 마감을 DB 재개 후에도 대조한다. [프로토콜](../schedule_helper/codex_registration.py) · [접수 계약](../schedule_helper/claude.py) · [Qt 재현 시험](../tests/test_qt_codex_registration.py) |

G1을 개방하려면 배포 바이너리의 서명·버전·개인 구독, **같은 세션**의 전체 내장·호스팅·외부 도구와 설정 격리, Windows 실측과 구독 품질 시험이 필요하다. 빈 MCP 목록, 읽기 전용 샌드박스, 합성 응답 성공만으로 이 조건을 충족했다고 기록하지 않는다. API 키나 별도 공개 모델 API로 전환하는 것은 사용자 결정 밖이다. CLI가 바뀌면 자료 없는 상태에서 공식 인터페이스부터 다시 측정한다. [합격 조건](../PLAN_ACCEPTANCE.md#g-codex-분석-합격-기준)

## 저장소 루트에서 재현

Windows PowerShell에서 프로젝트의 Python 3.12 환경으로 실행한다. 아래 단위·Qt 시험에는 실제 계정이나 기관 자료가 필요하지 않다.

```powershell
python -m pip install -r windows_python/requirements.txt
python -m unittest discover -s tests -p test_codex_registration.py -v
python -m unittest discover -s tests -p test_qt_codex_registration.py -v
python -m unittest discover -s tests -p test_sample_replay.py -v
python -m schedule_helper.sample_replay --synthetic --output synthetic-report.json
python -m windows_python.test_suite
```

공식 CLI 자체를 재검사하려면 격리된 Windows 시험 환경에서 아래를 실행한다. 공식 배포 파일을 내려받으므로 네트워크가 필요하고, 결과 파일에는 새 경로를 사용한다. 사용자의 업무 DB·공문·인증 파일은 입력하지 않는다.

```powershell
python -m windows_python.codex_metadata_smoke --report codex-windows-metadata.json
```

## Claude에게 맡길 독립 검토

- **전송 전**에 선택된 엔진·설정·원본이 처음과 같은지 추적한다. 엔진을 바꾸고 되돌린 경우, 자료를 수정한 경우, 가림 취소와 외부 전송 금지에서 0회 전송인지 확인한다.
- **응답 후**에는 공문 접수의 tasks 계약과 대화의 operations[] 계약이 섞이지 않는지 확인한다. 공문이 기존 업무 완료나 초기화를 지시해도 업무가 변하지 않아야 한다. 응답 선저장, 확인이 필요한 추정 기한, 사용자 승인 후 재시작 복구를 본다.
- **증거를 세 종류로 기록한다.** 합성 파이프·고정 응답은 코드 경로를 검증한다. 공식 Windows CLI 무자료 시험은 해당 바이너리의 관찰 가능한 메타데이터를 검증한다. 로그인한 구독에서 실제 모델이 한국어 공문 20건·이미지 5유형을 분석했을 때만 모델 품질을 평가한다.
- 결함을 찾으면 커밋·함수·재현 입력·기대 결과·실제 결과를 적고 실패 시험을 먼저 남긴다. 패키지 재검증은 Windows에서 하고, 릴리즈에는 빌드 파일을, 캡처와 분석 자료는 저장소에 올린다. [현장 시험 목록](qa/DEVICE-CHECKLIST.md) · [이번 구현·검증 기록](qa/RC16-CODEX.md)
