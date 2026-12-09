# 상시 패널 카드 동작 재설계: 완료 체크박스

- 근거: 사용자 지시(2026-12-09) "완료... 대기... 왜 들어간건지 확인하고 별 의미 없는거면 대기 상세 버튼과 오른쪽에 체크박스 형태로 완료 처리". 관련 문서: PANEL-ALWAYS-VISIBLE.md, docs/ux/ui-review/README.md 기능 35.
- 점검 결과("…"의 이유):
  - "완료…": `Workspace.complete`가 "선택한 업무를 완료할까요?" 예/아니오 상자를 띄웠다. 새 업무는 모두 `‘제목’ 업무를 완료하셨나요?`라는 기본 완료 확인 문구를 `task_plan.completion_check`에 저장하므로(`desktop_store.completion_question`) 사실상 모든 업무가 같은 형식의 확인을 받았다. 완료 뒤 되돌리기는 메인 창 상태줄의 "변경 취소"뿐이라 패널만 쓸 때(메인 창이 숨김) 보이지 않았다. 의미 있는 확인이 아니어서 없앴다.
  - "대기…": 재확인 날짜·대기 방식을 고르는 대화(`Workspace.wait_task`)를 연다. 입력이 필요해서 대화는 유지하고 "…"만 뺐다.
- 결정:
  - 카드 제목 줄 오른쪽 끝에 22px 완료 체크박스(`completeCheck`, 접근성 이름 "<제목> 완료", 설명 "완료로 표시", UIA CheckBox). 제목 아래에는 [대기] [상세]만 둔다.
  - 체크하면 바로 완료한다. 확인 질문은 사용자가 직접 정한 완료 확인 문구(기본 문구와 다른 값)가 있을 때만 그 문구로 묻고, "아니오"면 체크를 푼다.
  - 완료 뒤 카드 목록 맨 위에 "<제목> · 완료함 [되돌리기]" 줄을 6초 동안 보인다. 되돌리기는 상태줄 "변경 취소"와 같은 `CommandService.restore_transaction`을 쓴다(`Workspace.undo_task_change`). 조작 모드를 끝내면(Esc) 줄은 사라진다(조작 모드 밖에서는 패널 클릭이 아래 창으로 통과하므로 누를 수 없다).
  - 알림 카드: "완료"(… 없음)는 바로 완료하고 카드가 "업무 완료함 [되돌리기] [확인]"으로 바뀐다(6초). 트레이 상자의 "완료"도 같은 방식으로 되돌리기가 있는 안내를 띄운다.
  - 메인 창(진행판·목록)에는 "완료…" 단추가 없어 바꿀 곳이 없었다.

| ID | 조작 | 합격 기준 | 검증 |
|---|---|---|---|
| CC-01 배치 | 조작 모드에서 카드 보기 | 체크박스가 카드 오른쪽·제목 줄에 세로 중앙, "…" 단추 없음, [대기] [상세]만 | Qt `test_card_has_a_right_hand_box...` |
| CC-02 즉시 완료 | 기본 문구뿐인 업무 체크 | 상자 없이 끝남, 완료함 줄 표시 | Qt |
| CC-03 지정 질문 | 지정 문구가 있는 업무 체크 | 그 문구로 묻고 아니오면 체크 해제·상태 그대로 | Qt |
| CC-04 되돌리기 | 완료함 줄의 되돌리기 | 업무가 미완료로 돌아오고 카드가 다시 보임 | Qt |
| CC-05 키보드 | 체크박스 포커스에서 Space | 완료됨 | Qt |
| CC-06 알림 카드 | 알림의 "완료" → 되돌리기 | 바로 완료, 되돌리기 가능 | Qt |
| CC-07 대기·상세 | 두 단추 | 각각 `wait_task`·`open_task` 호출 | Qt |

## 실행 기록 (2026-12-09, Windows 11, py312direct, 오프스크린)

- 캡처: `scratchpad/overlay_card/` 전후 `before_panel.png`·`after_panel.png`(352px), `before_narrow.png`·`after_narrow.png`(280px). 마감 초과·24시간 이내·일반(중요 표시)·재확인 대기·두 줄 제목 카드를 확인했고 잘림은 없다. 체크박스는 한 줄·두 줄 제목 모두 제목 줄에서 세로 중앙이다.
- `tests/test_panel_complete_check.py` 7건 통과.
- 전체 시험(`windows_python.test_suite`와 같은 모듈별 실행) 약 1,039건, 실패 0. 개편 직후 `test_qt_overlay_notifications`(카드 단추 3개 → 대기·상세 2개 + 체크박스 1개)와 `test_ui_identifier_guard`(글자로 단추 찾기 금지 → `role` 속성)를 고쳐 다시 통과시켰다. `windows_python.smoke`, `verify_workspace_reset <빈 폴더> seed` 통과.
- `placement_smoke`: 설치된 ScheduleHelper 패널이 화면에 있어 "passive body click 1/5 never reached the external process"에서 멈춘다(RC53과 같은 알려진 실패). 다른 실패는 보지 못했다.
- 기본 완료 확인 문구 `‘제목’ 업무를 완료하셨나요?`는 지정한 질문으로 보지 않는다(모든 새 업무에 자동 저장되므로). 사용자가 상세에서 바꾼 문구만 묻는다.
- 미검증: 패키지 UIA 실기(`packaged_ui_smoke.ps1`은 패널 카드를 조작하지 않는다), 실제 클릭 통과 상태의 패널.
