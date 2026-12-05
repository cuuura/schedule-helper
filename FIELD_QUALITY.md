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
