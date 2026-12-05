# 스케쥴 헬퍼

합성 업무 데이터로 수동 등록·조회·완료 흐름을 확인하는 내부 검증용 오프라인 CLI 프로토타입입니다. 업무는 로컬 SQLite에 저장됩니다. Python 3.10 이상에서 별도 패키지 설치나 로그인 없이 사용할 수 있습니다.

## 사용법

저장소 루트에서 아래 명령을 실행합니다. 예시의 `--db demo.sqlite3`을 빼면 `~/.schedule-helper/tasks.sqlite3`을 사용합니다.

```sh
python -m schedule_helper --db demo.sqlite3 add "보고서 제출" --reminder-at 2026-12-07T17:00:00+09:00
python -m schedule_helper --db demo.sqlite3 list
python -m schedule_helper --db demo.sqlite3 reminders --now 2026-12-07T17:00:00+09:00
python -m schedule_helper --db demo.sqlite3 complete 1
python -m schedule_helper --db demo.sqlite3 list --all
```

- `add`에서 알림 시각은 생략할 수 있습니다. 시각을 지정할 때는 `+09:00`처럼 시간대 오프셋을 포함합니다. 출력 시각은 UTC입니다.
- `list`는 미완료 업무를 표시합니다. `list --all`은 완료 업무도 표시합니다. `complete`에는 목록에 표시된 업무 번호를 사용합니다. 예시의 `1`은 새 데이터베이스에서 처음 등록한 업무 번호입니다.
- `reminders`는 명령을 실행할 때 기준 시각에 도달한 미완료 업무의 알림을 보여 줍니다. `--now`를 생략하면 현재 시각을 사용합니다. 같은 업무의 알림은 완료 처리하기 전까지 다시 조회할 수 있습니다.

## 착수 검증

`python recovery_probe.py`로 합성 입력을 사용한 SQLite 트랜잭션 및 백업 복구 실험을 별도로 실행할 수 있습니다. 임시 데이터베이스에서 백업 도중의 쓰기, 손상된 복원 후보의 거부, 정상 백업에서의 복원을 확인합니다.

대상 Windows PC 반입과 실행은 검증 대기 중입니다. 오버레이, 음성, 외부 AI 연결, OS 알림도 후속 검증 범위입니다. [착수 문서](ScheduleHelper_Kickoff.md)
