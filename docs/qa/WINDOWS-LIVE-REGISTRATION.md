# Windows 구독 등록 인수 시험

§3.1·4.1·4.4·9·11·12, Q50·57·65, 목업 3쪽, AT-01·02·24. 저장소에 고정된 합성 자료만 사용한다. 공식 CLI의 개인 구독에 사용자가 미리 로그인한 Windows 세션에서 실행한다. Codex는 앱 전용 구독 로그인이 필요하다. 한 번에 한 엔진을 지정하며 각 엔진의 구독 사용량을 사용한다. [인수 시나리오](AGENT-CAPABILITIES.md)

## 개발자 실행

독립 Python 3.12 및 `windows_python/requirements.txt` 의존성을 설치한 Windows에서 저장소 루트의 PowerShell을 연다. 각 명령은 이름이 새 JSON 파일 하나를 요구한다.

```powershell
py -3.12 -m windows_python.live_registration_acceptance --engine claude-code --suite period --allow-synthetic-transmission --report claude-period.json
py -3.12 -m windows_python.live_registration_acceptance --engine codex --suite period --allow-synthetic-transmission --report codex-period.json
```

`period`는 위험도 기반 승인 모드에서 2027-01-28부터 2027-01-29까지의 합성 예비수강신청을 요청한다. 응답을 저장한 뒤 DB를 닫았다 열고, 제품이 빠른 입력에서 사용하는 자동 등록 정책을 적용한다. 통과 시 다시 연 DB에 새 업무 한 건, 연결된 원본과 기간 근거가 남고 달력에 1월 28일 ‘기간 시작’과 29일 ‘기간 끝’이 나온다. 실제 외부 마감은 비어 있어야 한다. 보고서에서 `review_mode`는 `risk`, `auto_registered`는 `1`이어야 한다. 정책이 수동 검토에 남기면 `review_required`로 기록하고 시험을 실패 처리한다.

`--suite corpus`는 KO-01과 단일·두 페이지·별개 공문 혼합 캡처를 각각 검사한다. 혼합 캡처는 12월 11일과 18일의 업무 각 한 건, 두 공문 묶음을 요구한다. 날짜 판독을 모델이 이미 정확히 제안하면 시험기가 합성 PNG의 정답을 대조하고 제품의 확인 절차를 거친다. 정답으로 빠진 날짜를 채우거나 틀린 날짜를 고치지 않는다.

종료 코드 `0`은 해당 실행 자료 전부에서 검증 성공, `1`은 일부 응답·저장·달력·묶음 불일치, `2`는 Windows·명시적 동의·연결·격리 등 선행조건 미충족이다. Codex는 원본을 전달할 세션의 구독과 격리를 확인한 뒤에만 자료를 전송한다. 보고서의 `source_attempted`는 앱이 자료를 로컬 CLI에 보내려 한 횟수이며, `live_receipts`는 공식 어댑터가 받은 응답 수다. 보고서는 합성 사례 식별자와 날짜·상태만 남기며 임시 DB는 종료할 때 정리된다.

## 동일 릴리스의 설치형 또는 포터블 EXE 확인

설치형과 포터블을 별도로 확인한다. 아래 `--db`는 현재 사용 DB와 별개이며 엔진별로 다른 파일을 쓴다.

```powershell
$case = Join-Path $env:TEMP ('ScheduleHelper-registration-' + [guid]::NewGuid())
New-Item -ItemType Directory -Path $case
& '.\ScheduleHelper.exe' --db (Join-Path $case 'qa.sqlite3') --dashboard
```

1. 설정에서 사용할 엔진을 직접 선택하고 연결을 확인한다. 일반 설정에서 ‘AI가 바꿀 때’가 ‘중요한 것만 확인’인지 확인한다. 외부 전송 동의와 기관 정책을 확인한 뒤 허용된 구독으로 진행한다.
2. 빠른 입력의 ‘직접 입력할 원문’에 다음 문장을 입력하고 등록 버튼을 한 번 누른다. ‘자동 등록 1건’을 확인한다. 별도 제안 승인이나 날짜 확인이 필요하면 실패 단계와 이유를 기록한다.

   ```text
   1학기 예비수강신청 안내 2027년 1월 28일부터 1월 29일까지임 등록해줘
   ```

3. 앱을 완전히 종료한 뒤 동일 실행 파일과 동일 `--db`로 다시 연다. 달력에서 2027년 1월로 이동해 28일과 29일의 사건을 각각 클릭한다. 업무 상세에서 실제 마감이 비어 있고 원본이 연결되며 업무가 한 건인지 확인한다. 빌드 버전과 사건 종류ㆍ날짜를 기록한다.
4. 두 번째 엔진은 새 시험 DB로 같은 절차를 반복한다. 전송 전 격리에서 중단되면 코드와 전송 시도 수를 진단 정보에서 확인하고 원본과 수동 업무 등록이 유지되는지 확인한다.

개발자 명령의 합격과 EXE 직접 조작의 합격은 별도 증거다. Linux에서 수행한 자동 회귀는 로컬 가짜 응답과 실제 SQLite/Qt 달력으로 검증했다. 실제 로그인한 Windows에서의 호출, EXE 조작과 구독 정확도는 관측된 결과가 있을 때만 인수 대조표에 기록한다.
