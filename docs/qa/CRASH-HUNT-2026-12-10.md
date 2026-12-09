# 강제 종료 원인 조사 (2026-12-10, RC64 기준)

사용자 보고: "프로그램 만지던 중 갑자기 꺼짐"(특정 동작 없음).

| ID | 패턴 | 위치 | 재현 | 수정 | 시험 |
|---|---|---|---|---|---|
| CH-01 | 메뉴·모달 대화상자·카드 끌기가 자체 이벤트 루프를 도는 동안 30초 시계나 AI 앱 refresh 알림이 `refresh()`로 그 밑의 목록(진행판 카드, 일자 목록, 패널 줄)을 지우고 다시 만듦 → 대화상자를 닫고 원래 목록의 마우스 처리로 돌아갈 때 이미 지워진 C++ 객체 접근(access violation). RC61부터 카드·칩 한 번 클릭이 상세 대화상자를 바로 열어 빈도가 크게 늘어남 | `desktop.py` `refresh`, `qt_board.py` `BoardRows.startDrag`·`BoardLane.dropEvent` | `tests/test_crash_hunt.py` 수정 전: 카드 클릭으로 상세가 열린 채 refresh → `Windows fatal exception: access violation`(종료 코드 139) | 모달·팝업·끌기 중에는 refresh를 250ms 뒤로 미룸, refresh 중첩 금지(끝난 뒤 한 번 더), 끌기 진행 표시, 놓기 처리 타이머에 문맥 객체 | 5건(수정 후 통과) |
| CH-02 | 패널 되돌리기 줄 만료 타이머가 줄에서 띄운 확인 창·메뉴가 열린 동안 줄을 다시 그림 | `qt_overlay.py` `_expire_done` | 코드 정독 | 모달·팝업 중에는 만료를 미룸 | CH-01 시험군 |

남은 일: 무작위 장시간 조작(monkey) 시험은 이번에 돌리지 못함. 비정상 종료 기록 장치(`claude/crash-log`)가 들어가면 실제 사용자 PC의 다음 종료 원인을 받을 수 있음.
