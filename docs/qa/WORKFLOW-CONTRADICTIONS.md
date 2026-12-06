# 사용자 흐름과 인수표의 불일치 감사

기준은 RC20 직후 `86032d6` 및 검토 중인 작업본이다. 원 설계 §1~15와 AT-01~32를 [현재 인수표](../../PLAN_ACCEPTANCE.md)와 대조했다. 소스·로컬 Qt·SQLite로 확인한 결과와 실제 Windows PC·로그인 계정에서 확인해야 할 결과를 구분한다. 설계 초안보다 [후속 사용자 승인](AGENT-CAPABILITIES.md)이 우선한다.

## 우선순위별 관찰

| 우선순위 | 경로와 재현 | 관찰한 결과와 사용자 영향 |
|---|---|---|
| 수정 확인 · 기간 등록·달력 | `task_recommendations._verified_period`에 업무 ‘1학기 예비수강신청’, 근거 ‘2027년 1월 28일부터 1월 29일까지’, 예상 시작·종료 2027-01-28/29를 전달했다. 같은 자료를 `DesktopStore.create_source → save_receipt → replay_receipt → approve`로도 처리했다. [기간 검증](../../schedule_helper/task_recommendations.py) | 기준 커밋에서 끝 연도를 생략하면 기간이 버려졌다. 양쪽에 2027년을 반복하면 두 날짜가 보존됐다. 기한 없는 제안을 그대로 승인하면 수동 마감 확인을 요구했다. 수정 후 독립 재시험에서 등록 → 승인 → DB 재개 → 1월 28·29일 달력 표시가 통과했다. 잘못된 종료 날짜 및 무관한 기간을 거절하는 반례를 포함해 기간 시험 6/6 통과. |
| 높음 · 이전 설치판 복구 | 업데이트 전 버전의 포터블을 별도로 보관하지 않은 RC5 사용자로 README 복구 절차 2번을 따른다. [복구 안내](../../README.md#업데이트-또는-업무-db-열기에-실패한-경우) | RC5 링크는 소스 태그를 연다. 감사 시 공개 릴리즈 목록에는 RC20과 0.8.5가 있었다. 같은 RC 포터블이 없는 사용자는 안내대로 EXE를 구할 수 없다. 0.8.5에서의 업그레이드 시험은 별도 경로다. 기존 DB·백업 문제와 배포 파일 부재를 구분한다. |
| 높음 · 서로 다른 이미지 공문 | `python -m schedule_helper.sample_replay --synthetic --output <새 JSON 파일>` 실행 후 `mixed-images`의 묶음 수를 비교한다. [재생 경로](../../schedule_helper/sample_replay.py) · [회귀 기대값](../../tests/test_sample_replay.py) | 별개 공문 이미지에서 두 업무와 기한은 저장되지만, 기준 빌드에서 예상 묶음 2개가 실제 1개였다. 같은 요청으로 묶인 두 공문에 대해 AT-02 합격을 주장할 수 없다. 텍스트 혼합 케이스는 분리됐다. 실제 구독 모델 정확도는 별도다. |
| 높음 · 백업 성공처럼 보이는 안내 | 설정에서 자동 백업을 끈 새 작업공간으로 ‘오늘 자동 백업’을 실행하고 백업 폴더를 확인한다. [설정 버튼](../../schedule_helper/qt_backup_settings.py) · [daily_backup](../../schedule_helper/planning.py) | Linux Qt에서 ‘오늘 자동 백업을 확인했습니다’가 표시됐지만 파일은 0개였다. 복구 가능한 사본을 만들었다고 오인할 수 있다. |
| 중간 · 자동 백업 시각 | 자동 백업을 끄고 업무 데이터 초기화용 안전 사본만 한 개 만든 뒤 설정의 최근 백업 시각을 확인한다. [latest_backup_at](../../schedule_helper/planning.py) | Linux Qt에서 초기화 사본의 생성 시각이 자동 백업 범주의 최근 시각으로 나타났다. 정기 백업이 실제로 작동하는지 이 값으로 판단할 수 없다. |
| 중간 · 기록·검색 | 빈 DB에 `add_manual(f'자료검토{i}')`로 605개 업무를 만든 뒤 ‘자료검토’를 검색했다. [조회](../../schedule_helper/planning.py) · [목록 표시](../../schedule_helper/planning_ui.py) | DB의 일치 이력은 605개, `PlanningStore.history` 반환은 600개, 업무·기록을 함께 찾는 `search` 반환은 500개였다. `_refresh_records`는 잘린 목록만 표시한다. 상한·다음 페이지 표시가 없어 조회 누락을 데이터 유실로 오인할 수 있다. 저장 데이터는 남는다. |
| 중간 · 조건부 공문 | KO-08에서 단일 업무의 적용 조건과 회신 면제 두 구절을 넣어 조건 정답 수를 확인한다. [재현과 설계 결정](CLAUDE-CONDITION-COVERAGE.md) | 기존 단일 조건 문자열 계약은 정확한 한 구절만 담아 1/2다. 전체 합성 자료는 8/13이다. 안내문을 읽고 실제로 회신할 대상 판단에 영향을 준다. 조건 배열은 별도 설계로 보류됐다. |
| 인수 증거 필요 · 로그인·실등록 | Windows EXE에서 선택한 엔진으로 합성 텍스트를 직접 분석·승인하고 종료·재실행해 달력에서 확인한다. [상세 절차](AGENT-CAPABILITIES.md) | 인증 성공, 무자료 능력 진단, 고정 응답 재생은 각각 다른 관찰값이다. 이들 중 하나가 성공했다는 화면으로 실제 구독 분석·저장·달력 재조회 성공을 판정하지 않는다. 일반 사용자에게 별도 품질 시험을 요구하지 않는다. |

## 설계와 AT별 점검 범위

아래 모듈은 현재 저장소의 재현 진입점이다. 예를 들어 `python -m unittest discover -s tests -p test_desktop_timing.py -v`로 알림의 저장 상태와 중복 처리를 확인한다. 전체 로컬 실행은 `QT_QPA_PLATFORM=offscreen python -m windows_python.test_suite`로 모듈마다 프로세스를 분리한다.

| 설계·AT | 정상 경로와 로컬 증거 | 남은 현장 확인 또는 제한 |
|---|---|---|
| §1·2·4·8 · 01~04 | 빠른 입력 → 원본 접수 → 제안 검토 → 독립 업무·대상·첨부 보관. `test_registration_usability`, `test_grouping_modes`, `test_documents`, `test_sample_replay`. | 혼합 이미지 묶음과 복수 조건은 위에서 재현했다. 구형 기관 문서·실제 반출 승인 표본 판독은 미측정. |
| §2·3·4·10 · 05~06 | `test_task_recommendations`, `test_quick_input_document_matches`, `test_deadline_changes_and_stages`로 권장일/실제 기한 및 정정 전후·승인 이력 확인. | 연도 생략 기간은 위 기준 반례. 실제 모호한 정정 공문의 식별 품질은 별도. |
| §2·3·6·14 · 07~11 | `test_desktop_timing`, `test_waiting_auto_return`, `test_waiting_recheck_time`, `test_qt_overlay_notifications`로 상태·연기·다건 중복·재시작 원장 확인. `ReminderRuntime.refresh`가 도래/전달을 처리한다. | 화면을 닫는 것과 업무 완료를 구별한다. 잠금·실제 절전·재부팅 및 기관 PC에서 팝업이 사용자에게 도달했는지는 합성 시계로 판정할 수 없다. |
| §4·6·7·9 · 12~15 | `test_overlay_placement`, `test_workspace_window_movement`, `test_qt_navigation`, `test_qt_voice`로 패널 상태·화면 이동·합성 받아쓰기 확인. | 실제 모니터 구성별 DPI, 한글 IME, 마이크·권한 및 한국어 인식률은 장비 실측 대상. |
| §4·9·10·11·12 · 16~17 | `test_claude`, `test_codex`, `test_quick_input_cancel`, `test_desktop_store`, `test_poc6_product_recovery`로 인증 오류·초안·응답 재생·재시작 후 중복 방지 확인. | 현재 버전의 실구독은 엔진별로 별도 확인. 직전 진단 결과만으로 자료 전송 허용 여부를 표시하면 오인 가능. |
| §3·5·7 · 18~22 | `test_annual_intake`, `test_recurrence_schedule`, `test_academic_impact`, `test_task_recommendations`, `test_korean_holiday_range`로 연간 예상→실제 접수, 회차 유지, 휴일 보정과 달력 표시 확인. | 학교별 휴무·다음 학년도 계획·모호한 실제 연결은 기관 자료 필요. |
| §2·4·8·10·11·12 · 23~26 | `test_workspace_metadata_commands`, `test_command_operations`, `test_qt_chat_provenance`, `test_attachment_objects`, `test_search_filters`로 규칙 승인, 원문 속 명령, 이동한 원본, 검색 필터 확인. | 큰 이력·검색 결과의 표시 한계를 위에서 재현했다. |
| §9·10·13·14 · 27~29 | `test_qt_backup_jobs`, `test_working_database`, `test_workspace_reset_backup`, `test_profile_migration`로 사본 백업·복원 선택·이관을 검사. `BackupSettings._restore_db`에서 정상 사용자 복원에 진입한다. | 실제 외장 경로·기관 설치 정책·이전 RC의 다운로드 가능 여부는 별개다. 외부 장치 실패 시 기존 DB 유지와 올바른 복구 EXE 확보를 함께 검증해야 한다. |
| §3·6·7·12·15 · 30~32 | `test_transmission_policy`, `test_capture_ocr`, `test_reference_notices`, `test_qt_dashboard_board`, `test_desktop_timing`로 전송 차단·가림, 참고 일정과 확정 업무, 브리핑을 대조한다. | 최종 Windows EXE·실구독·현장 알림 결과까지 확보한 기능만 최종 실기 합격으로 기록한다. |

## 실행 결과와 판정 한계

독립 Linux CPython 3.12와 Qt 오프스크린에서 별도의 깨끗한 RC20 소스와 최종 변경본에 동일한 명령 `QT_QPA_PLATFORM=offscreen python -m windows_python.test_suite`를 실행했다.

| 소스 | 실행 | 통과 | 실패 | 건너뜀 |
|---|---:|---:|---:|---:|
| RC20 기준 커밋 `86032d6` | 708 | 701 | 4 | 3 |
| 변경본 | 747 | 740 | 4 | 3 |

두 실행에서 실패한 시험 이름이 동일했다. 좁은 설정 화면 시험은 680×760 창에서 알림 설정 펼침 버튼의 중심이 뷰포트 밖에 있었다. 시작프로그램 관련 3건은 Linux에서 Windows 전용 체크박스가 비활성인 상태로 레지스트리 설정을 시험해 실패했다. 실제 Windows 레지스트리에서의 결함으로 판정할 수 없다. 한국어 OCR과 Windows 전용 시험 두 건은 건너뛰었다. [화면 시험](../../tests/test_qt_general_preferences.py) · [시작프로그램 시험](../../tests/test_settings_apply.py)

독립 검토에서는 엔진 권한·로그인·등록·Qt 등 집중 시험 73건이 모두 통과했다. 개발자용 [실구독 시험 도구](../../windows_python/live_registration_acceptance.py)는 DB를 닫고 다시 열어 Qt 달력 셀을 확인한다. 로그인된 Windows 계정에서 배포 EXE로 등록하고 앱 프로세스를 완전히 종료·재실행하는 단계는 이번 실행에 포함되지 않았다. [EXE 실기 절차](WINDOWS-LIVE-REGISTRATION.md)

## 구현 후 재확인

- 전용 프로필에서 로그인이 성공한 뒤 권한 검사가 실패하면, 구독 확인과 실패 단계를 따로 기록하도록 수정했다. 공식 로그인 창은 사용자가 취소할 수 있고 대기 시간은 5분이다. 설정에서 연결 확인만 해도 실제 일정이 등록됐다고 표시하는 경로는 허용하지 않는다. [전용 프로필 진단](../../schedule_helper/codex.py) · [로그인 취소 시험](../../tests/test_codex_login.py) · [설정 화면 시험](../../tests/test_qt_ai_engine_panels.py)
- 공식 Linux Codex CLI 0.174.0과 최종 제품 함수 `inspect_restricted_session`으로 빈 전용 프로필 및 합성 지시 파일 한 개가 들어 있는 프로필을 따로 검사했다. 빈 프로필은 통과했고, 지시 파일을 넣은 프로필은 자료 전송 전에 `profile` 단계에서 차단됐다. 두 실행 모두 로그인하지 않고 모델 턴과 업무 자료 전송은 0회였다. [권한 검사](../../schedule_helper/codex_capabilities.py)
- Codex 빠른 입력의 자료 등록과 업무 대화는 별도 경로다. 선택한 자료에서 일정 후보를 얻는 기능은 이번 구현 범위다. Codex가 기존 업무를 검색하고 상태를 변경하는 외부 모델 대화는 현재 사용할 수 없다. [엔진 선택](../../schedule_helper/ai_selection.py) · [업무 대화](../../schedule_helper/qt_chat.py)
