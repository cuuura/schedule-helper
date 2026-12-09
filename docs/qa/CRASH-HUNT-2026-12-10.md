# 강제 종료 원인 조사 (2026-12-10, RC64 기준)

사용자 보고: "프로그램 만지던 중 갑자기 꺼짐"(특정 동작 없음).

| ID | 패턴 | 위치 | 재현 | 수정 | 시험 |
|---|---|---|---|---|---|
| CH-01 | 메뉴·모달 대화상자·카드 끌기가 자체 이벤트 루프를 도는 동안 30초 시계나 AI 앱 refresh 알림이 `refresh()`로 그 밑의 목록(진행판 카드, 일자 목록, 패널 줄)을 지우고 다시 만듦 → 대화상자를 닫고 원래 목록의 마우스 처리로 돌아갈 때 이미 지워진 C++ 객체 접근(access violation). RC61부터 카드·칩 한 번 클릭이 상세 대화상자를 바로 열어 빈도가 크게 늘어남 | `desktop.py` `refresh`, `qt_board.py` `BoardRows.startDrag`·`BoardLane.dropEvent` | `tests/test_crash_hunt.py` 수정 전: 카드 클릭으로 상세가 열린 채 refresh → `Windows fatal exception: access violation`(종료 코드 139) | 모달·팝업·끌기 중에는 refresh를 250ms 뒤로 미룸, refresh 중첩 금지(끝난 뒤 한 번 더), 끌기 진행 표시, 놓기 처리 타이머에 문맥 객체 | 5건(수정 후 통과) |
| CH-02 | 패널 되돌리기 줄 만료 타이머가 줄에서 띄운 확인 창·메뉴가 열린 동안 줄을 다시 그림 | `qt_overlay.py` `_expire_done` | 코드 정독 | 모달·팝업 중에는 만료를 미룸 | CH-01 시험군 |
| CH-03 | 파이썬 순환 가비지 수집기(GC)가 Qt 작업 한가운데에서 돌아 닫힌 대화상자·부모 없는 위젯 트리(클로저·시그널 람다로 순환 참조)를 삭제함. 앱 전체 파이썬 이벤트 필터(패널 `OverlayController`, 변경 취소 Ctrl+Z 필터)는 모든 이벤트마다 파이썬 코드를 돌려 메모리를 할당하므로 `setStyleSheet`·위젯 생성처럼 위젯 목록의 복사본을 도는 Qt 루프 안에서 GC가 시작될 수 있고, 삭제된 위젯을 가리키는 포인터가 남아 힙 손상(0xc0000374)·access violation. 손상은 한참 뒤 엉뚱한 곳(`QScrollArea()` 생성)에서 드러남. RC66은 순환 객체와 `setStyleSheet`(카드 깨우기 창)가 늘어 RC65보다 자주 걸림 | `qt_gc.py`(신규), `desktop.py`, `qt_overlay.py` | 순서 의존: `test_deferred_batch2` -k di06/di07/di08 3/3 크래시(RC66). 결정적 재현: GC를 임계값 1,1,1로 돌리면 RC65(origin/main)도 같은 모듈 2번째 시험 `setStyleSheet`에서 access violation → 기존 결함이며 RC66에서 드러난 것. 앱 필터에서 `gc.collect()`를 부르면 같은 경로로 재현 | 자동 GC를 끄고(`gc.disable()`) 이벤트 루프 타이머(1.5초)로만 수집(`qt_gc.install`, `apply_theme`·`Workspace`·`OverlayController`에서 호출). 시험 쪽은 닫은 창을 `deleteLater`로 지워 `test_rc63_ui_rest`의 `setStyleSheet` 재스타일 누적(시험당 10초, 모듈 101초 → 8초)을 없앰 | `tests/test_qt_gc.py` 4건. 수정 전후: 임계값 1,1,1 + `test_deferred_batch2` 크래시 → 통과 |

남은 일: 무작위 장시간 조작(monkey) 시험은 이번에 돌리지 못함. 비정상 종료 기록 장치(`claude/crash-log`)가 들어가면 실제 사용자 PC의 다음 종료 원인을 받을 수 있음.
