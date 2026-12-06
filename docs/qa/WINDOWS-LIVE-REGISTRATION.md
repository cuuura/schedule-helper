# Windows 구독 등록 인수 시험

§4.1·9·11·12, Q50·57·65, 목업 3쪽, AT-01·02·24. 저장소에 고정된 합성 자료만 사용한다. 공식 CLI와 각 개인 구독에 사용자가 미리 로그인한 Windows 세션에서 실행한다. 한 번에 한 엔진을 지정하며 각 엔진의 구독 사용량을 사용한다. [인수 시나리오](AGENT-CAPABILITIES.md)

## 개발자 실행

독립 Python 3.12 및 `windows_python/requirements.txt` 의존성을 설치한 Windows에서 저장소 루트의 PowerShell을 연다. 각 명령은 이름이 새 JSON 파일 하나를 요구한다.

```powershell
py -3.12 -m windows_python.live_registration_acceptance --engine claude-code --suite period --allow-synthetic-transmission --report claude-period.json
py -3.12 -m windows_python.live_registration_acceptance --engine codex --suite period --allow-synthetic-transmission --report codex-period.json
```

`period`는 2027-01-28부터 2027-01-29까지의 합성 예비수강신청 한 건을 요청한다. 통과 시 다시 연 임시 DB에 업무와 원본이 각각 하나 남고 대시보드의 달력 셀에 1월 28일 ‘기간 시작’과 29일 ‘기간 끝’이 나온다. 실제 외부 마감은 비어 있어야 한다. `--suite corpus`는 KO-01과 단일·두 페이지·별개 공문 혼합 캡처를 각각 검사한다. 혼합 캡처는 12월 11일과 18일의 업무 각 한 건, 두 공문 묶음을 요구한다. 날짜 판독을 모델이 이미 정확히 제안하면 시험기가 합성 PNG의 정답을 대조하고 제품의 확인 절차를 거친다. 정답으로 빠진 날짜를 채우거나 틀린 날짜를 고치지 않는다.

종료 코드 `0`은 해당 실행 자료 전부에서 검증 성공, `1`은 일부 응답·저장·달력·묶음 불일치, `2`는 Windows·명시적 동의·연결·격리 등 선행조건 미충족이다. Codex 연결이 성공해도 제품의 공식 격리 검증이 열리기 전에는 원본 전송과 응답이 0건이어야 한다. 보고서의 `source_attempted`는 앱이 자료를 로컬 CLI에 보내려 한 횟수다. `live_receipts`는 공식 어댑터가 받은 응답 수이며 자체적으로 등록 성공을 뜻하지 않는다. 보고서는 합성 사례 식별자와 날짜·상태 등만 남기며 계정·경로·원문·응답 본문을 포함하지 않는다. 제품 DB를 열지 않으며 임시 DB는 종료할 때 정리된다.

## 동일 릴리스의 설치형 또는 포터블 EXE 확인

설치형과 포터블을 별도로 확인한다. 아래 `--db`는 현재 사용 DB와 별개이며 엔진별로 다른 파일을 쓴다.

```powershell
$case = Join-Path $env:TEMP ('ScheduleHelper-registration-' + [guid]::NewGuid())
New-Item -ItemType Directory -Path $case
& '.\ScheduleHelper.exe' --db (Join-Path $case 'qa.sqlite3') --dashboard
```

1. 설정에서 사용할 엔진을 직접 선택하고 연결을 확인한다. 외부 전송 동의와 기관 정책을 확인한 뒤 허용된 구독으로 진행한다.
2. 빠른 입력에 다음 두 줄을 붙여넣고 분석한다. 제안에서 업무명과 두 날짜를 확인하고 해당 제안만 승인한다. 기간 끝을 실제 마감으로 지정하지 않는다.

   ```text
   1학기 예비수강신청 안내
   1학기 예비수강신청 기간은 2027년 1월 28일부터 1월 29일까지입니다.
   ```

3. 앱을 완전히 종료한 뒤 동일 실행 파일과 동일 `--db`로 다시 연다. 달력에서 2027년 1월로 이동해 28일과 29일의 사건을 각각 클릭한다. 업무 상세에서 실제 마감이 비어 있고 원본이 연결되며 업무가 한 건인지 확인한다. 빌드 버전과 사건 종류ㆍ날짜를 기록한다.
4. 두 번째 엔진은 새 시험 DB로 같은 절차를 반복한다. 전송 전 격리에서 중단되면 코드와 전송 시도 수를 진단 정보에서 확인하고 원본과 수동 업무 등록이 유지되는지 확인한다.

개발자 명령의 합격과 EXE 직접 조작의 합격은 별도 증거다. Linux에서 수행한 자동 회귀는 로컬 가짜 응답과 실제 SQLite/Qt 달력으로 검증했다. 실제 로그인한 Windows에서의 호출, EXE 조작과 구독 정확도는 관측된 결과가 있을 때만 인수 대조표에 기록한다.
