# 실제 공문 추출 품질 검사

사용자가 비식별화한 실제 공문 50건 이상의 정답과 같은 자료에 대해 이미 기록한 CLI 응답을 비교합니다. 채점은 선택한 로컬 파일 두 개만 읽습니다.

```text
python -m schedule_helper.field_quality --annotations answers.json --receipts receipts.json --output aggregate.json
```

입력은 UTF-8 JSON입니다. 동일한 공문의 두 파일에는 원본 이름과 무관한 같은 ID를 지정합니다. 엔진별 응답이 일부만 있어도 확인할 수 있으며, 응답 본문이 기록된 고유 공문이 50건 미만인 그룹에는 `meets_minimum: false`가 표시됩니다. 잘못된 응답도 실패로 집계합니다. 원본의 실제 여부, 비식별화, 엔진 버전이 기록과 일치하는지는 자료를 준비한 사람이 확인합니다. 저장소의 합성 자료는 채점기 시험에 사용합니다.

## 정답 파일

각 공문의 `outcome`은 `tasks`, `reference_only`, `unreadable` 중 하나입니다. 업무가 있는 공문에는 해당 업무를 모두 나열합니다. 나머지 판정의 `tasks`는 빈 배열입니다. `document`에 판독한 공문번호, 발신처, 시행일을 입력하며 확인할 수 없는 필드는 `null`로 둡니다. 판독 가능한 문서 식별 값이 하나도 없으면 `document` 자체를 `null`로 둡니다.

다음은 한 공문의 형식 예시입니다. 채점하려면 실제 비식별 자료에 해당하는 서로 다른 정답 50건 이상이 필요합니다.

```json
{
  "schema_version": 1,
  "provenance": "real_redacted",
  "notices": [
    {
      "id": "N001",
      "expected": {
        "outcome": "tasks",
        "tasks": [
          {
            "title": "기초반 자료 제출",
            "aliases": ["기초반 자료 제출 요청"],
            "date_status": "explicit",
            "due_date": "2028-04-12",
            "due_time": "15:30"
          }
        ],
        "document": {"number": "기관-A-001", "sender": "기관 A", "issued": "2028-04-03"}
      }
    }
  ]
}
```

`date_status`는 `explicit`, `inferred`, `none`, `unreadable`을 지원합니다. 명시·추정 기한에는 날짜를 넣고, 기한이 없거나 판독할 수 없는 경우 날짜는 `null`입니다. 시각이 명시된 경우에만 `due_time`을 입력합니다. `due_time`과 `aliases`는 생략할 수 있습니다. 같은 공문 안의 다른 업무에 동일한 제목이나 별칭을 붙일 수 없습니다. 날짜와 응답을 확인하기 전에 정답 제목과 허용 별칭을 정합니다.

## 기록된 응답 파일

같은 공문의 응답 ID를 맞추고 실제 CLI 버전을 입력합니다. `response`에는 제품의 응답 파서가 받는 내부 JSON을 **문자열**로 입력합니다. 기록은 있으나 응답 본문을 받지 못했다면 `null`로 표시하고, 기록 자체가 없는 경우에는 그 ID를 생략합니다.

```json
{
  "schema_version": 1,
  "runs": [
    {
      "engine": "claude-code",
      "version": "2.1.332",
      "source": "recorded_cli",
      "receipts": [
        {"id": "N001", "response": "{\"tasks\":[{\"title\":\"기초반 자료 제출\",\"due_date\":\"2028-04-12\",\"date_status\":\"explicit\",\"date_evidence\":\"4월 12일까지 제출\"}]}"}
      ]
    }
  ]
}
```

보고서는 엔진·버전과 집계 수를 새 파일에 저장합니다. 업무는 제목 또는 정답 별칭으로 대응시키므로 서로 다른 업무의 마감일을 바꿔 붙이면 오류로 나옵니다. 날짜 일치와 날짜·판독 상태·시각의 일치를 따로 세며, 판독 불가 사례의 날짜 주장도 구분합니다. 공문번호·발신처·시행일과 업무·공문 판정의 누락 및 잘못된 추가를 각각 집계합니다.

## 고정 합성 공문으로 Codex 경로 검증

저장소의 한글 공문 20건과 이미지 5개 사례를 Codex 어댑터의 메모리 전송 경로에서 시험하려면 아래 명령을 실행합니다. 준비된 응답으로 테스트하며 네이티브 CLI와 구독 계정은 사용하지 않습니다. 각 응답을 임시 SQLite에 저장한 뒤 다시 열어 파서와 확인 경로를 실행합니다. 표본 정답으로 확인 가능한 날짜만 확정하며, 추정일은 실제 마감과 분리합니다.

```text
python -m schedule_helper.sample_replay --synthetic --output synthetic-report.json
```

같은 표본에 대해 이미 보관한 내부 응답 JSON은 위의 기록 파일 형식으로 재생할 수 있습니다. `KO-01`부터 `KO-20`, `table`, `multi-page`, `cropped`, `low-resolution`, `unreadable`을 응답 ID로 사용합니다. 기존 표본에서 만든 `mixed-text`와 `mixed-images`는 각각 서로 다른 공문을 섞은 추가 사례입니다. 기본 합성 실행은 두 혼합 사례도 포함합니다. 이미지 단독 입력에서 묶음 두 개의 제목을 본문 근거로 뒷받침할 수 없을 때는 실제 등록 묶음 수와 예상 수의 차이를 보고합니다.

```text
python -m schedule_helper.sample_replay --receipts recorded-receipts.json --output replay-report.json
```

보고서의 `fixture_transport`는 시험 전송과 유효한 응답의 건수를 보여 줍니다. `cases`에는 응답의 스키마 검증, 날짜 확인 대기, 묶음 수, 새 업무·원본 연결의 재열기, 반복 적용 방지 및 기존 업무 불변 여부가 표시됩니다. 엔진 호출은 항상 0회이며, 보관된 응답의 출처나 버전은 이 명령으로 독립 검증하지 않습니다. 실제 모델의 해석 정확도와 공식 CLI 도구 격리는 별도 확인 항목입니다. [Codex 인수 시나리오](docs/qa/F-G-O-REGISTRATION.md)
