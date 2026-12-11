# PANEL-DPI-CHANGE: 실행 중 화면 배율·해상도 변경 시 상시 패널 재배치

관련: [PANEL-PLACEMENT](PANEL-PLACEMENT.md) PP-04·PP-05, [실기 체크리스트](DEVICE-CHECKLIST.md) 패널·셸, 결함 D1(RC73 설치판 실기 발견).

## 시나리오

- 시작 상태: 1920x1440 화면, 앱을 125%에서 시작, 상시 패널(헤더 "업무 비서 · 오버레이 헤더", 본문 "업무 비서 · 오버레이 본문")이 오른쪽 위 모서리에 표시.
- 조작: 앱을 켠 채 Windows 설정에서 배율을 125→150→125→100→150→100 순으로 바꾼다. 한 번은 첫 실행 마법사 같은 모달 대화상자를 연 채 바꾼다. 해상도 변경도 한 번 시험한다.
- 합격: 매 변경 뒤 몇 초 안에 헤더·본문 너비가 새 배율의 352 논리 px(100%=352, 125%=440, 150%=528 물리 px)이고, 헤더 아래 끝과 본문 위 끝 사이 틈·겹침 0, 작업 영역 밖 0px, 기억한 모서리·모니터 유지. 모달이 닫힌 뒤에도 숨은 채로 남지 않는다.

## 결함 측정값(수정 전, RC73)과 기대값

| 변경 | 수정 전 (물리 px) | 기대 |
|---|---|---|
| 125→150 | 너비 440 (125% 크기), 헤더·본문 사이 12px 틈 | 528 |
| 150→125 | 440, 정상 | 440 |
| 125→100 | 헤더 1552..1992, 너비 440·높이 60, 오른쪽 화면 밖 72px, 헤더·본문 12px 겹침 | 352 x 48, 화면 안 |
| 100→150 | 528, 정상 | 528 |
| 150→100 | 헤더 1552..2080, 본문 너비 528, 화면 밖 160px, 24px 겹침, 20초 뒤에도 유지 (헤더를 끌거나 재시작해야 고쳐짐) | 352, 화면 안, 겹침 0 |

수정 후 기대값은 위 "기대" 열이며, 실기 확인 전이므로 **미검증**이다.

## 원인

`schedule_helper/qt_overlay.py`의 재배치 트리거는 (1) screenAdded·screenRemoved·primaryScreenChanged(원본 820~822행)와 (2) 90ms 폴링 `_poll_pointer`가 `_layout_changed`(원본 1155행 부근, 현재 1236행)로 `ScreenInfo`(배율 포함)가 바뀐 것을 한 번 감지해 `_place`를 호출하는 경로뿐이었다. 배율 변경은 QScreen이 먼저 갱신되고 각 최상위 창의 네이티브 DPI(WM_DPICHANGED)는 나중에 반영되는데, 폴링이 그 사이에 `setGeometry`로 한 번 배치하면 `_screen_key`가 새 값으로 갱신되어 이후 재배치 조건이 사라진다. 창이 뒤늦게 이전 배율 기준 물리 크기로 맞춰져도(`_place_floating`의 `setFixedWidth`·`setGeometry`, 현재 1486행) 아무도 다시 배치하지 않았다. 그래서 한 단계 늦은 크기가 남았고 헤더를 끌어 `_place`를 부르거나 재시작해야 풀렸다. QScreen DPI·geometry·availableGeometry 신호와 QWindow.screenChanged는 연결되어 있지 않았다. (원인은 코드와 측정값으로 추정했으며 실기 로그로 확정하지 않았다.)

## 수정

- 모든 QScreen(나중에 추가된 것 포함)의 logical/physicalDotsPerInchChanged, geometryChanged, availableGeometryChanged와 두 창의 windowHandle().screenChanged, 창의 DevicePixelRatioChange·ScreenChangeInternal 이벤트가 `request_replace()`를 부른다.
- `request_replace()`는 0·150·600ms 세 번에 걸쳐 `_place`를 다시 실행한다(마지막 요청만 유효). Qt가 창의 devicePixelRatio를 갱신한 뒤에 한 번 더 적용하기 위해서다.
- 드래그·직접 조정·크기 조절·메뉴 중에는 미루고 `_replace_pending`으로 남겨 폴링에서 끝난 뒤 실행한다. 모달 대화상자는 지오메트리 배치만 하므로 막지 않는다.
- 폴링이 헤더·본문 지오메트리가 마지막 배치 값과 어긋났는지(`_placement_drifted`) 검사해 어긋나면 다시 배치한다(최대 4회). AppBar 모드의 작업 영역 신호는 무한 예약 방지를 위해 무시한다.

## 시험

| 구분 | 내용 |
|---|---|
| 자동(오프스크린) `tests/test_panel_dpi_change.py` 11건 | DPI·geometry·available 신호 → 배치 큐잉과 크기 재적용(352x48, 틈·겹침 0, 작업 영역 안), 나중에 추가된 화면·windowHandle.screenChanged 감시, 신호 폭주 시 한 묶음, 해상도 변경 시 모서리 유지, 신호 없는 어긋남을 폴링이 교정, 교정 횟수 상한, 드래그·메뉴 중 보류 후 실행, 모달 중에도 배치·표시 유지, 숨김 상태 무시, AppBar 작업 영역 신호 무시 |
| 자동으로 못 하는 것 (미검증, 실기 확인 필요) | 실제 125/150/100% 전환 시 Qt·Windows의 이벤트 순서와 물리 px 값(위 표), 모달 대화상자를 연 채 변경했을 때 두 창이 숨는 현상의 해소, 멀티 모니터에서 배율이 다른 화면 사이 이동, AppBar 모드의 배율 변경 |
