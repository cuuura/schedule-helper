#!/usr/bin/env bash
# 회원 전용 내려받기 페이지(서버 /download)에 파일을 올린다: PUT /v1/admin/downloads/<이름>, 설치 토큰 인증.
# 환경 변수 SERVER(https://주소), TOKEN(SH_SETUP_TOKEN). 둘 중 하나가 없으면 경고만 하고 건너뛴다.
set -euo pipefail
if [ -z "${SERVER:-}" ] || [ -z "${TOKEN:-}" ]; then
  echo "::warning::저장소 Secret SH_SERVER_URL과 SH_SETUP_TOKEN이 없어 서버에 올리지 않았습니다."
  exit 0
fi
for file in "$@"; do
  name="$(basename "$file")"
  echo "올리는 중: $name"
  curl --fail-with-body --silent --show-error --retry 3 --retry-all-errors -X PUT \
    -A "ScheduleHelper-Upload/1" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/octet-stream" \
    --data-binary "@$file" "${SERVER%/}/v1/admin/downloads/$name"
  echo
done
