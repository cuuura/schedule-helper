# 업무 링크 칸과 업무 상세 2단 화면

- 근거: 사용자 지시(2026-12-10) "업무 상세에 링크 추가해서 메모가 아닌 링크 인풋으로 따로 관리"(메모에 `출처: https://plus.cnu.ac.kr/_prog/academic_calendar/?menu_dvs_cd=…`가 들어 있던 화면)와 "상세 팝업 디자인 고도화 — 현재 난잡함, 2단 다단으로 확장". 관련: docs/design/AGENT-MCP.md §3, docs/qa/MCP-SERVER.md MCP-28, docs/qa/TASK-CONTEXT-MENU.md.
- 변경 경로: `schedule_helper/task_links.py`(검증·저장), `operations.py`(`save_details`의 `links`), `command_store.py`(변경 기록·되돌리기), `desktop_store.py`(`tasks()`의 `links`, 등록 인자), `qt_details.py`(상세 화면 재구성), `qt_common.py`(빠른 입력 링크), `qt_task_menu.py`(링크 열기), `qt_board.py`·`qt_day_popup.py`·`qt_overlay.py`·`desktop.py`(🔗 표시), `mcp_server.py`(`links`).

## 데이터

- `task_links(task_id PRIMARY KEY → tasks ON DELETE CASCADE, links TEXT)`: 업무당 한 행, `links`는 `[{"url","label"}]` JSON(순서 유지). 메모(`task_memo`)와 같은 "업무당 한 행·처음 쓸 때 만드는 표"라서 변경 기록 스냅샷·되돌리기·복구가 기존 업무 표 공통 코드(`_TASK_TABLES`, `_OPTIONAL_TASK_TABLES`)로 그대로 처리된다. 행 하나로 두었으므로 `(task_id, position, url, label)` 정규화 표는 쓰지 않았다(스냅샷 코드가 업무당 한 행을 전제).
- 기존 DB 이관: 표가 없는 DB는 그대로 열리고(`links = []`) 처음 링크를 저장할 때 `CREATE TABLE IF NOT EXISTS`로 만든다. 다시 열어도 변화 없음(멱등). 이관이 아니라 추가이므로 이관 전 스냅샷 대상이 아니다. `_desktop_schema.COLUMNS`에 열 검사 항목을 넣어 이름이 같은 다른 표를 거른다.
- 변경 기록: 상세 화면·MCP·등록이 만든 변경은 `링크 추가/변경/삭제` 줄로 기록·내역에 나오고 변경 취소(Ctrl+Z)·`undo_last`로 되돌린다.
- 백업·복구는 DB 파일 전체이므로 포함. 업무 데이터 초기화(`workspace_reset._CLEAR`)와 영구 삭제(`task_deletion.remove`)는 표를 비운다. 보관·취소는 행을 남긴다(기록에서 복원 가능).
- 검증: http/https만(`file:`·`javascript:` 등은 열면 로컬 프로그램이 실행될 수 있어 받지 않는다. 원본 파일은 기존 원본 첨부 경로가 확장자 허용 목록으로 연다), 업무당 10개, 주소 2,000자(공백·제어문자 불가), 이름 100자, 같은 주소는 한 번.

## 시나리오

| ID | 조작 | 합격 기준 |
|---|---|---|
| DL-01 링크 추가 | 상세 › 내용 › 링크 주소·이름 입력 → [링크 추가] → [변경 저장] | 행(이름 또는 주소 + 열기·복사·삭제)이 생기고 저장 뒤 다시 열어도 보임. 업무 변경 취소로 되돌아감 |
| DL-02 잘못된 주소 | `example.com`, `file:///…` 입력 후 추가 | 필드 아래에 한국어 오류, 행 추가 없음. 같은 주소 두 번째는 "이미 붙인 링크입니다." |
| DL-03 입력만 하고 저장 | 주소를 쓰고 [링크 추가] 없이 [변경 저장] | 자동으로 추가해 저장(잘못된 주소면 저장하지 않고 오류) |
| DL-04 열기·복사·삭제 | 각 단추 | 기본 브라우저로 열기(`open_link`), 클립보드에 주소, 삭제는 목록에서만 빠지고 저장 때 반영 |
| DL-05 메모의 링크 | 메모에 URL이 있는 업무 | "메모에 링크 n개가 있습니다 · [링크로 옮기기]" 표시. 누르기 전에는 아무것도 안 바뀜. 누르면 URL이 든 줄·URL만 메모에서 빠지고(나머지 글 유지) 링크 목록에 들어가며(`출처:` 같은 짧은 머리말은 링크 이름) 저장 때 반영. 10개를 넘는 URL은 메모에 남김 |
| DL-06 2단 | 본문 폭 820px 이상 / 미만 | 일정·내용 두 카드가 나란히 / 위아래. 창 크기를 바꾸면 즉시 전환 |
| DL-07 머리줄 | 상세 열기 | 업무명(큰 입력)·상태·구분·중요도 칩·마감 요약(`12/21(월) · 11일 남음`)·[완료]가 본문 스크롤과 무관하게 고정. [완료]는 `Workspace.complete`(질문·변경 취소 포함), 저장 안 한 입력이 있으면 먼저 묻는다 |
| DL-08 푸터 | 910×512 | [이 업무 취소하기…](왼쪽 빨강) / [닫기] [변경 저장](기본)이 항상 보이고 본문만 스크롤 |
| DL-09 기다리는 중 | 상태를 기다리는 중으로 | 대기 재확인 날짜·시각·방식 줄이 나타나고 다른 상태에서는 숨김 |
| DL-10 더 보기 | [▸ 더 보기] | 내부 취합 마감·완료 확인 문구·마감 근거(읽기 전용)·기간 안내. 내부 취합 마감 오류는 접힌 곳을 펼쳐 필드 아래에 표시 |
| DL-11 빠른 입력 | 빠른 입력 › [링크 추가] | 접힌 칸(주소+이름), 잘못된 주소는 등록 거절(팝업 유지), 정상은 업무에 저장 |
| DL-12 표시 | 링크가 있는 업무 | 업무 진행판 카드·일자별 목록·일자 팝업·상시 패널 카드 제목 뒤에 🔗 |
| DL-13 우클릭 | 링크 1개/여러 개/없음 | "링크 열기" 한 줄 / 하위 메뉴 / 항목 없음 |
| DL-14 MCP | `links`로 add_task·add_tasks·update_task | MCP-28 참고. 출처 URL이 메모가 아니라 링크로 들어감(실제 Claude Code 확인) |
| DL-15 이관 | 표가 없는 예전 DB | 열림·링크 저장·재열기 정상 |

## 실행 기록 (2026-12-10, Windows 11, py312direct, 임시 LOCALAPPDATA)

- 자동 시험 `tests.test_detail_links`: 24개(저장·순서·유효성·변경 취소와 기록 문구·변경 없음·이관·등록 되돌리기·삭제 행, 메모 나누기, MCP 링크, 상세 화면 추가·오류·열기·복사·삭제·메모 옮기기·열 전환·완료·메뉴·빠른 입력·🔗 표시). 기존 상세·진행판·메뉴·레이아웃 시험(`test_task_management_fixes`, `test_rc62_views`, `test_layout_rc59`, `test_deferred_batch2`, `test_task_context_menu`, `test_qt_dashboard_board`, `test_detail_wait_mode`)은 그대로 통과.
- 캡처(작업 스크래치 `detail_links/`, `before_*`·`after_*`, 크기 default 1240×760 · narrow 700 · small 910×512, 업무 3종 plain·waiting·links): 이전은 한 열 폼(메모 URL이 그대로), 이후는 머리줄+2단 카드. 910×512에서도 머리줄과 푸터가 보이고 본문이 스크롤.
- 실제 Claude Code(`claude -p`, 구독 로그인, 임시 비 git 폴더·임시 DB, `--mcp-config … --strict-mcp-config`): "이 공문 등록해줘: … 출처 https://example.ac.kr/notice/1" → add_task 한 번. DB: 마감 2026-12-21 17:00, 메모 `제출 방법: 팩스`, links `[{url: https://example.ac.kr/notice/1, label: 공문 출처}]`(URL이 메모에 없음).
- `python -m windows_python.test_suite`: 102개 파일, 1,326개 시험 실패 0(번호 칩 추가 전 실행; 이후 상세·레이아웃·식별자 시험 6개 파일 재실행 통과). `windows_python.smoke`: PASS. `verify_workspace_reset <빈 폴더> seed`: 고정 자료 준비 성공(`task_links` 1행 포함, 초기화 뒤 비움은 `WORK_TABLES`에 등록). `tests/test_packaged_smoke_strings.py`: 12개 통과. placement_smoke는 지시대로 생략.
- 머리줄에 업무 번호(`#3`, 선택·복사 가능, 흐린 글씨)를 표시한다(업무 기록 표가 번호 열을 숨기고 AI 앱이 "#3"으로 부르기 때문). 시험 `test_header_shows_the_selectable_task_number`.
- 미검증: 실제 Windows 설치본에서 🔗 이모지 글리프·브라우저 열기·클립보드(오프스크린·Windows 플랫폼 grab으로만 확인).
