# Claude Code 개발 인수인계 · ScheduleHelper

이 문서는 cuuura/schedule-helper의 Windows x64용 Python/PySide6 앱을 검토할 개발자용이다. 이번 승인에서는 두 구독 엔진 모두 선택 자료에 전송 정책을 적용하고, 해당 공식 CLI와 같은 실행에서 비공개 파일 읽기·셸 실행·외부 도구 호출을 차단하는지 확인한다. 여기서 Claude는 저장소를 검토하는 개발 에이전트이고, 앱의 Claude Code 구독 엔진은 별도의 제품 기능이다.

## 검토 시작점

1. 저장소 루트에서 `git status --short --branch`, `git log -5 --oneline`으로 검토할 커밋을 기록한다. 제품은 `schedule_helper/`, Windows 배포와 시험은 `windows_python/`에 있다. 기존 C# 샘플은 이번 작업 범위에서 제외됐다. [개발 지침](../AGENTS.md)
2. **검토서 Q47~Q65 → 원본 명세의 [확정] → 목업 → 명세의 [설계안]** 순서로 판단한다. §4.1의 빠른 입력, §9의 엔진·인증, §11의 응답 계약, §12의 실행·전송 정책을 읽고 목업 3쪽의 접수→검토 화면과 비교한다. Q50은 PoC 실패 후의 별도 결정, Q57은 전송 정책 기본값, Q65는 응답 계약 오류 시 AI 중단·수동 복귀에 적용한다. [명세](design/ScheduleHelper_Design_v2.0.md) · [검토서](design/ScheduleHelper_Design_Review_v2.0.md) · [목업](design/ScheduleHelper_Mockup.pdf)
3. 인수표 상단은 현재 판정이고 뒤쪽에는 변경 전 감사 기록이 남아 있다. RC15에서 F 업무 데이터 초기화는 Windows 회귀 426건과 패키지 실기를 통과했다. O 구형 DOC/HWP 복합표는 실무 표본 검증이 남았고, 실제 Claude 구독의 두 페이지 등록도 별도 현장 시험이다. 이번 변경의 초점은 G다. [승인 계획](../IMPLEMENTATION_PLAN.md) · [인수표](../PLAN_ACCEPTANCE.md) · [RC15 근거](qa/RC15-RESULTS.md) · [G1 사전 시나리오](qa/F-G-O-REGISTRATION.md)

## 커밋별 재현 범위

최초 인수 문서가 들어간 `454b4f0`에는 합성 등록·재생 파일이 아직 준비되지 않았다. 독립 검토가 참조한 `689965c`와 재시험 기준 `42bb4d6`에서는 아래처럼 파일 상태가 달랐다. 특정 시험 패턴의 `Ran 0 tests`는 해당 커밋에 실행할 시험이 없음을 뜻한다.

| 경로 | `689965c`에서 확인 | 최초 포함 | `42bb4d6`에서 확인 |
|---|---|---|---|
| `schedule_helper/codex_registration.py`, `tests/test_codex_registration.py`, `tests/test_qt_codex_registration.py` | 파일 없음 | `a9c60d0` | 파일 있음 |
| `schedule_helper/sample_replay.py`, `tests/test_sample_replay.py` | 파일 없음 | `e144c63` | 파일 있음 |
| `windows_python/codex_metadata_smoke.py` | 파일 있음 | `42f9cef` | 파일 있음 |
| `windows_python/test_suite.py` | 파일 있음 | `1712365` | 파일 있음 |

두 커밋의 보관 사본에서 아래 세 합성 등록·재생 시험을 각각 실행했다. `689965c`에서는 세 명령 모두 실행 0건과 종료 코드 5를 기록했다. `42bb4d6`에서는 Linux Python 3.12에서 순서대로 14건, 5건, 2건을 통과했다.

합성 표본에서 정답 대조가 가능한 분모는 텍스트 공문의 문서번호 17/20건, 이미지 기한 3/5건, 이미지 문서번호 4/5건이다. 이 수는 고정 표본의 평가 범위를 나타낸다. 실제 구독 모델의 정확도는 각 항목의 관찰값을 따로 기록한다. [합성 재생 코드](../schedule_helper/sample_replay.py) · [표본 채점 코드](../schedule_helper/subscription_probe.py)

## Claude CLI 버전과 인증 진단

프로브의 `protocol_baseline`은 2.1.332이고 `cli_version`은 검증한 실행 파일에서 읽은 설치 버전이다. Windows는 고정 해시 또는 승인된 발행자 서명을 검증한다. 기준보다 오래된 2.1.311도 숫자만으로 차단하지 않는다. 설치 버전이 확인되면 로그아웃으로 끝나도 두 필드가 남는다. 실행 파일 검증이 실패하면 그 파일을 실행해 버전을 수집하지 않는다.

공식 Linux 2.1.311의 해시를 배포 목록과 대조하고 격리된 임시 홈에서 버전, 인증 상태, 구독 로그인 도움말을 확인했다. 설치 버전 2.1.311, 로그아웃, `--claudeai` 지원이었다. Linux 제품 프로브는 고정 해시 정책 때문에 이 버전을 `unsupported_cli`로 종료했고 자료 시도는 0건이었다. Linux CLI 2.1.337의 무자료 확인도 로그아웃이었다. 두 버전의 Windows 서명 경로와 로그인한 구독의 응답은 이번 작업트리에서 미측정이다. [재현·증거 구분](qa/CLAUDE-DEFECT-RESULTS.md)

## Codex에서 따라갈 두 경로

| 경로 | 읽을 코드와 확인할 동작 |
|---|---|
| 실제 앱 | 설정에서 Codex 연결 확인·사용 선택 → 빠른 입력 → 전송 가능 여부. 설치·ChatGPT 구독 확인과 자료 전송 승인은 별개다. 연결 확인이나 설정 왕복에서 원문 전송과 자동 Claude 전환은 모두 0회여야 한다. 실행 파일의 서명, 선택 변경 이력, 전송 직전의 자료 버전·설정을 함께 본다. [공식 실행파일 탐지](../schedule_helper/codex.py) · [엔진 선택](../schedule_helper/ai_selection.py) · [빠른 입력](../schedule_helper/qt_input.py) · [전송 정책](../schedule_helper/transmission.py) |
| 합성 분석 | 테스트가 로컬 수신기에 텍스트·이미지를 보내고 고정 응답을 돌려준다. 요청과 다른 턴의 응답, 도구 호출, 잘린 출력, 취소 후 응답을 시험한다. 유효한 결과는 제품 등록 계약을 거쳐 미리보기로 가야 한다. 승인 전후 건수, 원본 연결과 마감을 DB 재개 후에도 대조한다. [프로토콜](../schedule_helper/codex_registration.py) · [접수 계약](../schedule_helper/claude.py) · [Qt 재현 시험](../tests/test_qt_codex_registration.py) |

Claude와 Codex는 선택한 공식 CLI 버전에서 비공개 파일 읽기·셸 실행·외부 도구 호출 차단을 검증하고 같은 실행에 적용해야 한다. 전체 도구 수는 선택적 진단이다. 확인할 수 없는 제한은 엔진·버전과 함께 안내한다. 일반 사용자는 합성 시험을 선행할 필요 없이 선택 자료에 정책·가림을 적용해 등록할 수 있다. Windows EXE에서 실제 구독으로 합성 텍스트를 분석·저장하고 재시작한 달력에서 확인한 경우에만 실구독 등록이 검증된 것으로 기록한다. 20건·이미지 5유형 품질 측정은 별도다. [승인 기준](../PLAN_ACCEPTANCE.md#g-codex-분석-합격-기준) · [인수 시험](qa/AGENT-CAPABILITIES.md)

## 저장소 루트에서 재현

Windows PowerShell에서 별도로 설치한 x64 CPython 3.12의 `python.exe`를 직접 호출한다. 같은 인터프리터에 의존성을 설치한다. `sys.prefix == sys.base_prefix`를 확인해 가상환경 리다이렉터를 피한다. 아래 단위·Qt 시험에는 실제 계정이나 기관 자료가 필요하지 않다.

```powershell
$python = py -3.12 -c "import sys; assert sys.prefix == sys.base_prefix; print(sys.executable)"
if ($LASTEXITCODE) { throw '별도로 설치한 Windows Python 3.12를 확인하세요.' }
& $python -m pip install -r windows_python/requirements.txt
& $python -I -c "import pypdf, olefile, xlrd, PySide6"
& $python -m unittest discover -s tests -p test_documents.py -v
& $python -m unittest discover -s tests -p test_windows_cli_cleanup.py -v
& $python -m unittest discover -s tests -p test_codex_registration.py -v
& $python -m unittest discover -s tests -p test_qt_codex_registration.py -v
& $python -m unittest discover -s tests -p test_sample_replay.py -v
& $python -m schedule_helper.sample_replay --synthetic --output synthetic-report.json
& $python -m windows_python.test_suite
```

Windows Job은 활성 프로세스를 1개로 제한한다. Windows 가상환경의 `Scripts\python.exe`가 설치된 Python을 자식으로 시작하는 구성에서는 이 제한에 걸릴 수 있다. Windows 가상환경에서 시험 모음을 시작하면 별도로 설치한 Python 3.12를 쓰라는 경고가 표준 오류에 표시된다. 소스 문서 작업자는 `sys.executable -I`로 실행하며 해당 인터프리터의 site-packages에서 문서 판독 의존성을 불러온다. Linux Python 3.12 대조에서 가상환경에 설치한 `olefile`을 기본 인터프리터의 `-I` 실행이 찾지 못해 같은 합성 DOC가 `unprocessed`가 됐다. 가상환경 인터프리터는 본문을 읽었다. 표준 라이브러리만 쓰는 가짜 CLI의 `-I -S` 시험은 두 실행 파일 모두 통과했다. 문서 작업자를 `sys._base_executable`로 일괄 바꾸면 의존성을 잃을 수 있다. [시험 모음](../windows_python/test_suite.py) · [문서 작업자](../schedule_helper/documents.py) · [Windows Job 시험](../tests/test_windows_cli_cleanup.py)

배포 EXE는 같은 EXE의 `--local-document-worker`로 내장 의존성을 사용한다. RC16은 별도 Windows Python 3.12의 소스 회귀와 설치형·포터블 PDF 작업자 검증을 통과했다. 현재 검토 환경에서 Windows 가상환경을 직접 실행한 결과는 아직 없다. [RC16 Windows 실행](https://github.com/cuuura/schedule-helper/actions/runs/47624858105)

공식 CLI 자체를 재검사하려면 격리된 Windows 시험 환경에서 아래를 실행한다. 공식 배포 파일을 내려받으므로 네트워크가 필요하고, 결과 파일에는 새 경로를 사용한다. 사용자의 업무 DB·공문·인증 파일은 입력하지 않는다.

```powershell
& $python -m windows_python.codex_metadata_smoke --report codex-windows-metadata.json
```

## Claude에게 맡길 독립 검토

- **전송 전**에 선택된 엔진·설정·원본이 처음과 같은지 추적한다. 엔진을 바꾸고 되돌린 경우, 자료를 수정한 경우, 가림 취소와 외부 전송 금지에서 0회 전송인지 확인한다.
- **응답 후**에는 공문 접수의 tasks 계약과 대화의 operations[] 계약이 섞이지 않는지 확인한다. 공문이 기존 업무 완료나 초기화를 지시해도 업무가 변하지 않아야 한다. 응답 선저장, 확인이 필요한 추정 기한, 사용자 승인 후 재시작 복구를 본다.
- **증거를 세 종류로 기록한다.** 합성 파이프·고정 응답은 코드 경로를 검증한다. 공식 Windows CLI 무자료 시험은 해당 바이너리의 관찰 가능한 메타데이터를 검증한다. 로그인한 구독에서 실제 모델이 한국어 공문 20건·이미지 5유형을 분석했을 때만 모델 품질을 평가한다.
- 결함을 찾으면 커밋·함수·재현 입력·기대 결과·실제 결과를 적고 실패 시험을 먼저 남긴다. 패키지 재검증은 Windows에서 하고, 릴리즈에는 빌드 파일을, 캡처와 분석 자료는 저장소에 올린다. [현장 시험 목록](qa/DEVICE-CHECKLIST.md) · [이번 구현·검증 기록](qa/RC16-CODEX.md)
