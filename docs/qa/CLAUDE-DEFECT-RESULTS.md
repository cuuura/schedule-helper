# Claude 검토에서 보고한 다섯 결함

기준은 `689965c`, 작업 시작 시 원격 main은 `42bb4d64f79512f62ca3acdcfd3cb886b1deb0b9`였다. 수정 결과는 해당 main 위의 미커밋 작업트리에서 측정했다. [설계·선행 시험 시나리오](CLAUDE-DEFECT-TESTS.md)

| 항목 | 수정 전 확인한 현상 | 수정과 검증 경로 |
|---|---|---|
| P0-1 | 두 기준 커밋 모두 같은 합성 메일에서 ‘완료 처리해 주세요.’로 끝나면 risk·auto 각각 1건 적용, ‘감사합니다.’를 붙이면 각각 0건이었다. | Qt 문서의 붙여넣은 범위, 직접 입력·자료 분리 저장, 응답 재생 시점의 권한 판정을 함께 검증한다. [Qt 입력](../../schedule_helper/qt_chat_input.py) · [명령 저장소 시험](../../tests/test_command_operations.py) · [Qt 경로 시험](../../tests/test_qt_chat_provenance.py) |
| P0-2 | KO-08 단일 조건 1/2, 배열·별도 키·중복 제안 거부, 슬래시 결합은 근거 0/2였다. 합성 응답이 마감 문장까지 포함해 두 구절을 모두 맞춘 것으로 집계했다. | 채점과 합성 응답을 교정했다. 조건 배열은 설계 단계다. [다섯 형태, 분모, DB·화면 영향 및 대안](CLAUDE-CONDITION-COVERAGE.md) |
| P1-1 | main에서 대체 로그인 폴더를 쓰는 경우와 기본 폴더에서 로그아웃한 경우의 결과가 같았다. 인증 실패 보고서에는 설치 버전도 없었다. | 인증 실패 시 부모 설정 유무만 확인하고 기본 구성에서의 로그인 방법과 판독한 버전을 표시한다. 폴더 전달을 허용하려면 사용자 프로필에 있는 훅·MCP·플러그인·설정의 격리를 Windows에서 다시 검증해야 한다. [구독 진단](../../schedule_helper/claude.py) · [보고서](../../schedule_helper/subscription_probe.py) · [설정](../../schedule_helper/qt_ai_settings.py) |
| P2-1 | main의 시험 실행기에는 가상환경 경고가 없었다. Linux에서 기본 인터프리터로 DOC 작업자를 바꾸면 가상환경에 설치한 olefile을 찾지 못해 같은 합성 본문 판독이 실패했다. | Windows 가상환경 시작 경고를 독립 Python과 대조했다. Job의 활성 프로세스 한도는 1이다. [시험 실행기](../../windows_python/test_suite.py) · [인터프리터별 검증 절차](../CLAUDE_HANDOFF.md) |
| P2-2 | 689965c에는 인수인계서의 Codex 등록 모듈과 인용된 세 시험이 없었다. 두 기준 커밋에서 같은 세 시험 패턴을 실행해 각각 0건과 21건을 확인했다. | 파일 최초 포함 시점과 비교 분모를 문서에 기록했다. 공문번호 17, 이미지 기한 3, 이미지 번호 4를 각각 해당 보고서 항목의 분모와 비교한다. [커밋별 표](CLAUDE-CONDITION-COVERAGE.md) · [인수인계서](../CLAUDE_HANDOFF.md) |

## 재현 명령과 데이터 보전

- 두 커밋을 각각 `git archive`로 꺼내 같은 Linux 독립 Python 3.12.14에 `windows_python/requirements.txt`를 직접 설치했다. `sys.prefix == sys.base_prefix`를 확인하고 `QT_QPA_PLATFORM=offscreen python -m windows_python.test_suite`를 실행했다.
- `689965c`는 427건 실행·실패 0·건너뜀 3, `42bb4d6`는 451건 실행·실패 0·건너뜀 3이었다. 사용자가 전달한 Windows `689965c` 기록은 415건 실행·실패 0·건너뜀 2이며 별도 환경의 기록이다.
- `git archive python-v0.8.5`의 `DesktopStore.add_manual`로 빈 임시 DB에 합성 업무와 설정을 만들었다. 수정본으로 그 DB를 열어 메일만 담은 완료 요청과 고정 영수증을 저장했다. 다시 열어 `CommandService.resume()`을 실행한 후 업무 ID 1, ‘할 일’, 기한 2028-02-17 및 합성 설정값 보존과 `PRAGMA integrity_check`의 `ok`를 확인했다.
- `python -m unittest discover -s tests -p test_subscription_probe.py -v`, `python -m schedule_helper.subscription_probe --offline`로 측정하는 수치는 합성 응답의 계약·채점 결과다. 로그인한 모델의 추출률은 측정하지 않았다.

첫 수정 작업트리에서 동일 명령을 다시 실행했다. **80개 모듈, 472건 실행, 469건 통과, 실패 0, 건너뜀 3건**이었다. `git diff --check`도 통과했다.

## 변경 전후 시험 대조

| 시험 | 수정 전 | 수정 후 관찰값 |
|---|---|---|
| 동일한 메일을 기본 risk·auto에서 완료 영수증과 함께 재생 | 모드마다 1건 적용 | 두 모드 모두 0건 적용·0건 승인 대기, 업무는 ‘할 일’ |
| Qt MIME 붙여넣기, 직접 타이핑, 붙여넣기 뒤의 직접 지시 | 자료와 사용자 문장을 같은 질문 필드로 전달 | 붙여넣기만 하면 권한 없음, 직접 입력한 완료 지시만 정상 모드의 기준에 따라 처리 |
| Qt 초안 복구·실패 재시도·실행 취소, 확인 요청에 자료로 응답 | 복구 후 원래 입력 출처를 구별하지 못함 | 재시도에서도 출처 유지. 자료 속 질의는 로컬 명령이나 이전 업무의 후속 지시가 되지 않음 |
| 0.8.x 및 출처 없는 이전 승인·영수증 | 기존 승인 경로에 입력 출처 검사 없음 | 기존 업무와 설정 보전. 구형 승인·저장된 파괴적 영수증은 재시작 후에도 변경 0건 |
| 합성 조건 정확 인용, 긴 인용, 개별 분모 | KO-08의 마감 문장이 섞인 한 인용을 2/2로 채점 | 동일한 긴 인용은 0/2. 단일 정확 인용은 1/2. 전체 8/13, 누락 5구절 |
| 가짜 CLI 인증 오류와 Qt 진단 | 판독한 설치 버전·대체 폴더 진단 유실 | 설치 버전·기준 버전과 환경변수 설정 여부 표시. 경로·계정·토큰 노출 0건 |
| 시험 실행기의 venv 경고 | 첫 자식 프로세스 전 stderr가 비어 있음 | venv에서 독립 Python 3.12 안내, 독립 설치에서는 경고 없음 |

시험 목록과 명령은 [명령과 재생](../../tests/test_command_operations.py), [Qt 원문 구분](../../tests/test_qt_chat_provenance.py), [조건 채점](../../tests/test_subscription_probe.py), [CLI 인증](../../tests/test_claude.py), [GUI 진단](../../tests/test_qt_subscription_probe.py), [시험 시작 환경](../../tests/test_windows_test_suite.py)에 있다.

## 실행 환경과 증거의 범위

고정 응답은 임시 DB, 저장소 공문 표본, Qt 오프스크린 위젯과 가짜 CLI에만 사용했다. 공식 Linux CLI 2.1.337은 배포 해시 대조 후 임시 홈에서 `--version`과 `--restricted --safe-mode --setting-sources '' auth status --json`만 호출했다. 버전 조회는 종료 0, 인증은 종료 1·로그아웃이었다. 자료 전송과 모델 호출은 0건이다.

공식 Linux 2.1.311에서도 배포 해시 확인 후 버전·로그아웃·구독 로그인 도움말을 직접 확인했다. Linux 제품 프로브에서는 고정 바이너리 검증 단계에서 이 버전을 차단했다. 2.1.332는 Windows의 프로토콜 기준 버전이다. [플랫폼별 검증 범위](../CLAUDE_HANDOFF.md)

이 작업트리를 실행할 Windows 호스트가 없어 Windows 독립 Python 전체 회귀, venv 종료 코드 101, 패키지 동작은 미검증이다. Linux의 건너뜀은 한국어 OCR 데이터, Windows 파이프 신원, Windows Job 종료 동작 각 1건이다.

## 공문 붙여넣기 후 실행 취소 재시험

§4.1·4.3의 대화 입력에서 합성 공문을 Ctrl+V로 붙여넣고 한 글자 입력한 뒤 실행 취소했다. 수정 전에는 원문이 복원돼도 버튼이 ‘보내기’로 남았다. 수정 후에는 ‘일정 등록…’으로 돌아왔고, 클릭하면 원래 공문이 한 번 전달됐다. 같은 내용을 한글 입력기로 다시 입력한 대조군에서는 ‘보내기’가 유지됐다. [Qt 회귀 시험](../../tests/test_qt_chat.py)

독립 Linux Python 3.12.14에서 `QT_QPA_PLATFORM=offscreen python -m windows_python.test_suite`를 다시 실행했다. 80개 모듈, 473건 중 470건 통과, 실패 0건, 앞서 명시한 플랫폼·OCR 시험 3건 건너뜀이다. Windows 실행 파일은 이 재시험에 포함되지 않았다.

[실행 취소 후 ‘일정 등록…’이 복원된 Qt 대화창 캡처](registration-undo.png) · Linux 오프스크린, 합성 공문 사용.
