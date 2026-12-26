#!/usr/bin/env bash
# 회원 전용 내려받기 페이지(서버 /download)에 파일을 올린다: PUT /v1/admin/downloads/<이름>, 설치 토큰 인증.
# 리버스 프록시의 본문 한도에 걸리지 않게 4MB씩 나눠 보낸다(헤더 X-Upload-Offset·X-Upload-Total).
# 주소 끝이 .exe면 막는 프록시 규칙이 있어 이름도 헤더 X-Upload-Name으로 보낸다.
# 환경 변수 SERVER(https://주소), TOKEN(SH_SETUP_TOKEN). 둘 중 하나가 없으면 경고만 하고 건너뛴다.
set -euo pipefail
CHUNK=$((4 * 1024 * 1024))
AGENT="ScheduleHelper-Upload/1"
if [ -z "${SERVER:-}" ] || [ -z "${TOKEN:-}" ]; then
  echo "::warning::저장소 Secret SH_SERVER_URL과 SH_SETUP_TOKEN이 없어 서버에 올리지 않았습니다."
  exit 0
fi
parts="$(mktemp -d)"
trap 'rm -rf "$parts"' EXIT
for file in "$@"; do
  name="$(basename "$file")"
  case "$name" in
    *.exe|*.apk)  # 프록시가 실행 파일 내용을 막아 zip으로 감싸 올린다(사용자 결정 2026-12-26)
      mkdir -p "$parts/zip"
      zipped="$parts/zip/${name%.*}.zip"
      rm -f "$zipped"
      (cd "$(dirname "$file")" && zip -q -j -X "$zipped" "$name")
      file="$zipped"; name="$(basename "$zipped")" ;;
  esac
  total="$(stat -c %s "$file")"
  echo "올리는 중: $name ($total bytes)"
  rm -f "$parts"/p* "$parts/reply"
  split -b "$CHUNK" -d -a 4 "$file" "$parts/p"
  offset=0
  for part in "$parts"/p*; do
    curl --fail-with-body --silent --show-error --retry 3 --retry-all-errors -X PUT \
      -A "$AGENT" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/octet-stream" \
      -H "X-Upload-Name: $name" -H "X-Upload-Offset: $offset" -H "X-Upload-Total: $total" \
      --data-binary "@$part" "${SERVER%/}/v1/admin/downloads/" > "$parts/reply" \
      || { echo "응답: $(head -c 500 "$parts/reply")"; curl -s -A "$AGENT" "${SERVER%/}/v1/health" | head -c 300; echo; exit 1; }
    offset=$((offset + $(stat -c %s "$part")))
  done
  cat "$parts/reply"; echo
  grep -q '"complete":true' "$parts/reply" || { echo "::error::$name 업로드가 끝나지 않았습니다."; exit 1; }
done
