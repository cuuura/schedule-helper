# ScheduleHelper 동기화 서버

본인의 Linux + Docker에서 운영하는 중계 서버입니다. PC 앱과 휴대폰의 변경을 모으고, 업무 DB 사본을 갖고 있으며(`/data/workspaces/`), 원격 AI 클라이언트가 `/mcp`로 업무를 읽고 고칠 수 있게 합니다.
서버는 업무 내용을 읽을 수 있습니다(종단간 암호화 아님). 그래서 HTTPS와 서버 디스크 보호가 필수입니다.

## 설치 3단계

1. 저장소를 받고 설치 토큰을 정합니다. 설치 토큰은 관리자만 쓰는 긴 무작위 문자열입니다(초대 코드 만들기).

   ```sh
   git clone <저장소 주소> schedule-helper && cd schedule-helper
   echo "SH_SETUP_TOKEN=$(openssl rand -hex 32)" > .env
   chmod 600 .env
   ```

   `SH_SETUP_TOKEN`이 없거나 8자 미만이면 서버가 시작하지 않습니다.

2. 시작합니다.

   ```sh
   docker compose up -d --build
   curl http://127.0.0.1:8080/v1/health
   ```

   `{"status":"ok",...}`가 나오면 됩니다. 데이터는 도커 볼륨 `schedulehelper-data`(컨테이너의 `/data`)에 저장됩니다. 이 볼륨을 백업하세요(`server.sqlite3`와 `workspaces/`).

3. 리버스 프록시로 HTTPS를 붙입니다(아래). 그다음 초대 코드를 만들고(아래 "계정과 로그인"), PC 앱 설정 › 서버·휴대폰 연결에서 서버 주소(`https://...`)를 입력한 뒤 [새 계정 만들기]로 초대 코드·아이디·비밀번호를 넣습니다.

## Komodo 스택으로 올리기 (태그 릴리즈 → 자동 배포)

서버 버전은 앱과 따로 `server/VERSION`에 둡니다(0.1.0부터). 릴리즈 흐름:

1. `server/VERSION`을 올리고 main에 푸시
2. 태그 `server-v<버전>` 푸시 (예: `git tag server-v0.1.0 && git push origin server-v0.1.0`)
3. GitHub Actions(`.github/workflows/server-deploy.yml`)가 서버 시험 → 이미지 빌드 →
   `ghcr.io/cuuura/schedule-helper-server:<버전>`과 `:latest`로 GHCR에 올림 → Komodo에 배포 요청
4. Komodo가 새 이미지를 받아 컨테이너를 다시 띄움

태그와 `server/VERSION`이 다르면 워크플로가 멈춥니다. 배포된 버전은 `/v1/health`의 `server_version`으로 확인합니다.

**GitHub 저장소 Secrets (Settings › Secrets and variables › Actions)**

| 이름 | 값 |
| --- | --- |
| `KOMODO_DEPLOY_URL` | Komodo Stack › Config › Webhooks의 **Deploy** 주소 (`https://<komodo>/listener/github/stack/<스택 ID>/deploy`). GitHub Actions에서 닿는 외부 주소여야 함 |
| `KOMODO_WEBHOOK_SECRET` | Komodo 쪽 웹훅 비밀값과 같은 값 |

저장소 Settings › Webhooks에 Komodo 웹훅을 따로 만들지 않습니다(만들면 main 푸시마다 배포됨).

**Komodo Stack**

| 항목 | 값 |
| --- | --- |
| Server | 컨테이너를 돌릴 호스트(Periphery) |
| 원본 | Git Repo, Repo `cuuura/schedule-helper`, 브랜치 `main` (공개 저장소라 계정 불필요) |
| Run Directory | 비움(저장소 최상위) |
| File Paths | `docker-compose.ghcr.yml` |
| Run Build | 끔 (이미지는 GitHub Actions가 만듦) |
| Pre Pull Images | 켬 |
| Webhook Secret | `KOMODO_WEBHOOK_SECRET`과 같은 값 (비우면 Core의 `KOMODO_WEBHOOK_SECRET` 사용) |
| Webhook Force Deploy | 켬. 끄면 웹훅이 compose 파일이 바뀐 때만 배포해서, 이미지만 바뀐 릴리즈는 200 응답 후 건너뜀 |
| Environment | 아래 |

```
SH_SETUP_TOKEN=<openssl rand -hex 32 결과>
# claude.ai·ChatGPT를 연결할 때:
# SH_PUBLIC_URL=https://sync.example.com
# 데이터를 호스트 폴더에 둘 때만(아래 "데이터 위치"):
# SH_DATA_PATH=/srv/schedulehelper
# 리버스 프록시가 다른 VM·호스트에 있을 때만:
# SH_BIND=<이 호스트의 사설 IP>
# SH_PORT=8080
# 특정 버전에 고정할 때만(비우면 latest):
# SH_IMAGE_TAG=0.1.0
```

- GHCR 패키지는 처음 올라갈 때 비공개입니다. 첫 릴리즈 뒤 GitHub 프로필 › Packages › `schedule-helper-server` › Package settings › Change visibility › **Public**으로 바꾸거나, Komodo Settings › Providers에 ghcr.io 계정(읽기 권한 토큰)을 넣으세요.
- 되돌리기: Environment에 `SH_IMAGE_TAG=<이전 버전>`을 넣고 Deploy.
- 호스트에서 직접 빌드하려면 File Paths를 `docker-compose.yml`로, Run Build를 켜면 됩니다(환경 변수는 같음).
- Komodo는 Environment를 실행 폴더의 `.env`로 써서 compose에 넘깁니다. 설치 토큰은 Komodo Variables의 비밀값(`[[SH_SETUP_TOKEN]]`)으로 둬도 됩니다.
- `SH_DATA_PATH`를 비워 두면 볼륨 이름은 `<스택 이름>_schedulehelper-data`가 됩니다(compose 프로젝트 이름 = 스택 이름). 이것을 백업하세요.
- `SH_DATA_PATH`에 상대 경로를 쓰지 마세요. Komodo가 저장소를 다시 받을 때 그 폴더가 지워질 수 있습니다.
- 상태: 컨테이너에 헬스체크가 있어 Komodo에 healthy/unhealthy로 보입니다.

## 환경 변수

| 이름 | 필수 | 기본값 | 설명 |
| --- | --- | --- | --- |
| `SH_SETUP_TOKEN` | 필수 | 없음 | 초대 코드 만들기에 쓰는 설치 토큰. 없거나 8자 미만이면 시작하지 않습니다 |
| `SH_PUBLIC_URL` | AI 앱 연결에 필수 | 없음(요청에서 추정) | 밖에서 접속하는 https 주소(경로 없이, 예 `https://sync.example.com`). claude.ai·ChatGPT 승인 연결(OAuth)이 이 주소를 알립니다 |
| `SH_DATA_PATH` | 선택 | 도커 볼륨 `schedulehelper-data` | 데이터를 둘 호스트 폴더의 절대 경로 |
| `SH_BIND` | 선택 | `127.0.0.1` | 호스트에서 포트를 열 주소 |
| `SH_PORT` | 선택 | `8080` | 호스트에서 열 포트(컨테이너 안은 항상 8080) |
| `SH_UID`·`SH_GID` | 선택 | `10001` | 컨테이너를 돌릴 사용자·그룹 번호. 데이터 폴더 소유자와 같아야 합니다. TrueNAS는 `568`(apps) 권장 |

`SH_DATA_PATH`·`SH_BIND`·`SH_PORT`·`SH_UID`·`SH_GID`는 compose가 읽는 값입니다. 컨테이너 안의 `SH_DATA_DIR`(`/data`)은 이미지에 고정되어 있으니 바꾸지 마세요.

## 데이터 위치(호스트 폴더)

기본은 도커 볼륨입니다. 호스트 폴더에 두려면 폴더를 먼저 만들고 컨테이너 사용자(UID 10001)에게 넘긴 뒤 `SH_DATA_PATH`를 지정합니다.

```sh
sudo mkdir -p /srv/schedulehelper
sudo chown 10001:10001 /srv/schedulehelper
```

소유자를 바꾸지 않으면 도커가 root 소유로 폴더를 만들어 서버가 `PermissionError: '/data/workspaces'`로 계속 재시작합니다. 이미 볼륨에 데이터가 있다면 스택을 멈추고 볼륨 내용(`server.sqlite3`, `workspaces/`)을 그 폴더로 복사한 다음(`chown -R 10001:10001`) 다시 올리세요.

## 회원 전용 앱 내려받기 페이지

서버 주소(`https://sync.example.com/` 또는 `/download`)를 열면 로그인 화면이 나오고, 로그인한 회원만 앱을 내려받습니다.

- **로그인**: PC 앱과 같은 아이디·비밀번호. 쿠키는 30일 유지되고, 비밀번호를 바꾸면 그 전 로그인은 풀립니다. 서명 키는 데이터 폴더의 `web_session.key`(지우면 모두 로그아웃).
- **회원 가입**(`/signup`): PC 앱과 같은 1회용 초대 코드(`python -m server.admin invite`)가 필요합니다. 웹으로 가입하면 기기 없이 계정만 생기고, 같은 아이디로 PC 앱에 로그인할 수 있습니다.
- **파일**: 데이터 폴더의 `downloads/`에 있는 `.exe`·`.zip`(PC)과 `.apk`(안드로이드)를 보여 줍니다. 이름에 `chorong`이 있으면 초롱 판으로 표시합니다. 내려받기 주소는 `/download/<이름>/<확장자>`(예 `/download/ScheduleHelper-Python-Setup/exe`)로, 주소 끝이 `.exe`·`.apk`면 막는 프록시를 피합니다. 받는 파일 이름은 그대로입니다. GitHub 릴리즈로는 연결하지 않습니다.

### 자동 업로드

빌드가 끝나면 GitHub Actions가 서버에 올립니다. 저장소 › Settings › Secrets and variables › Actions에 두 값을 넣어야 합니다.

| Secret | 값 |
| --- | --- |
| `SH_SERVER_URL` | 서버 주소, 예 `https://sync.example.com` |
| `SH_SETUP_TOKEN` | 서버의 설치 토큰 |

- **PC**: `python-v*` 태그 빌드(Python desktop for Windows)의 publish 단계가 설치 EXE·포터블 zip 4개를 올립니다.
- **안드로이드**: main에서 `mobile/`이 바뀌면 Android APK 워크플로가 두 판 APK를 빌드해 올립니다. Actions에서 수동 실행도 됩니다. 빌드 번호(versionCode)는 실행 번호라 휴대폰에서 업데이트로 설치됩니다.
- 서버 앞 프록시가 실행 파일 내용을 막아서, 업로드 스크립트가 `.exe`·`.apk`를 같은 이름의 `.zip`으로 감싸 올립니다(예 `ScheduleHelper-Android.zip`). 페이지는 이름에 `android`가 든 zip을 안드로이드 칸에 둡니다.
- Secret이 없으면 업로드만 건너뛰고(경고) 빌드는 성공합니다. 서버 앞에 해외 IP나 curl 차단 규칙이 있으면 `/v1/admin/downloads/` 경로를 GitHub Actions에서 받도록 예외를 두세요(User-Agent `ScheduleHelper-Upload/1`). 업로드는 4MB씩 나눠 보내므로 프록시 본문 한도가 그보다 크면 됩니다.

손으로 올릴 때(Windows): `.\server\upload-downloads.ps1 -Server https://sync.example.com -Path <파일들>`. API는 설치 토큰(Bearer)으로 `PUT /v1/admin/downloads/<이름>`(본문은 파일 바이트, 같은 이름은 바꿔 씀. 프록시 본문 한도를 피하려면 헤더 `X-Upload-Offset: <보낸 바이트>`·`X-Upload-Total: <전체 크기>`(또는 같은 이름의 쿼리)로 나눠 보냄, 자동 업로드는 4MB씩), 이름을 주소 대신 헤더 `X-Upload-Name`에 넣고 `PUT /v1/admin/downloads/`로 보내도 됨(주소 끝 `.exe`를 막는 프록시 대비, 자동 업로드가 쓰는 방식), `GET /v1/admin/downloads`(목록), `DELETE /v1/admin/downloads/<이름>`입니다.

## 리버스 프록시 HTTPS

컨테이너는 HTTP 8080만 듣고, compose는 기본으로 `127.0.0.1:8080`에만 엽니다. 인터넷에는 프록시의 443만 여세요. Caddy 예(인증서 자동 발급):

```
sync.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

nginx를 쓰면 `proxy_pass http://127.0.0.1:8080;`과 `client_max_body_size 8m;`를 두고 인증서는 직접 설정합니다. 프록시가 다른 호스트에 있으면 `SH_BIND`(와 필요하면 `SH_PORT`)를 그 호스트가 닿는 주소로 정하되, HTTPS 없이 인터넷에 직접 열지 마세요. PC 앱은 사설망·localhost가 아닌 `http://` 주소에 경고를 띄웁니다.

## 계정과 로그인

계정은 아이디와 비밀번호로 씁니다. 새 계정은 관리자가 만든 1회용 초대 코드(10자, 기본 7일)가 있어야 만들 수 있습니다.

| 하는 일 | PC 앱에서 |
| --- | --- |
| 처음 계정 만들기 | [새 계정 만들기]: 초대 코드, 아이디, 비밀번호 |
| 다른 PC, 다시 설치한 PC | [로그인]: 아이디, 비밀번호 |
| 설치 토큰으로 이미 연결해 쓰던 PC | 연결 상태 아래 [로그인 정보 만들기]. 계정과 업무는 그대로입니다 |

- 아이디: 3~32자의 영문, 숫자, `.` `_` `-`. 대소문자를 가리지 않습니다.
- 비밀번호: 8자 이상. 서버에는 scrypt 해시만 저장합니다. PC 앱은 비밀번호를 저장하지 않습니다.
- 로그인할 때마다 PC 기기가 하나 새로 등록됩니다. 쓰지 않는 기기는 PC 앱의 '연결된 기기'에서 해제하세요.
- 로그인 실패는 10분에 아이디별 10번, 접속 주소별 30번까지입니다. 넘으면 429이며 서버를 다시 시작하면 초기화됩니다. 리버스 프록시 뒤에서는 모든 접속이 한 주소로 보일 수 있습니다.

### 관리 명령

컨테이너 안에서 실행합니다(`SH_DATA_DIR`의 데이터를 읽고 씁니다).

```sh
docker compose exec schedulehelper python -m server.admin invite --days 7 --note "홍길동"
docker compose exec schedulehelper python -m server.admin users
docker compose exec schedulehelper python -m server.admin reset-password <아이디>
```

Komodo 등으로 올려 compose 파일이 없는 곳에서는 `docker ps`로 컨테이너 이름을 확인하고 `docker exec -it <컨테이너> python -m server.admin invite`처럼 씁니다.
비밀번호를 새로 정해도 이미 연결된 기기는 그대로 연결되어 있습니다.

초대 코드는 API로도 만들 수 있습니다.

```sh
curl -X POST https://sync.example.com/v1/invites -H "Authorization: Bearer $SH_SETUP_TOKEN" \
  -H "Content-Type: application/json" -d '{"note":"홍길동","days":7}'
```

### 예전 방식(사용 중단 예정)

`POST /v1/accounts`(설치 토큰으로 바로 계정 만들기)는 예전 PC 앱을 위해 남겨 둡니다. 부를 때마다 **새 계정**이 생기므로 새로 설치할 때는 쓰지 마세요. 앱에서는 '설치 토큰으로 연결(예전 방식)' 링크에 있습니다.

## 토큰

| 토큰 | 만드는 곳 | 용도 |
| --- | --- | --- |
| 설치 토큰 (`SH_SETUP_TOKEN`) | 관리자가 `.env`에 지정 | 초대 코드 만들기(`POST /v1/invites`), 예전 방식 계정 만들기(`POST /v1/accounts`, 사용 중단 예정) |
| PC 기기 토큰 | 계정 만들기·로그인 때 발급 | 동기화, 기기 관리, 연결 코드·AI 토큰 발급 |
| 휴대폰 기기 토큰 | 연결 코드(10분, 1회)로 발급 | 동기화(`/v1/changes`, `/v1/snapshot`, `/v1/devices` 조회) |
| AI 연결용 토큰 (`mcp`) | PC 설정에서 만들기 | `<서버 주소>/mcp` 전용. 동기화 API에는 쓸 수 없음 |
| AI 앱 승인 토큰(OAuth) | 승인 화면에서 아이디·비밀번호로 승인 | `<서버 주소>/mcp` 전용(아래 "원격 AI 클라이언트 연결") |

- 토큰은 32바이트 무작위이고 서버에는 SHA-256만 저장합니다. 발급 응답에서 한 번만 보이므로 잃어버리면 다시 만들어야 합니다.
- 모든 요청은 `Authorization: Bearer <토큰>`.
- 기기를 연결 해제하면 그 토큰은 즉시 무효가 됩니다. AI 토큰이 새면 PC 설정에서 해당 기기를 해제하세요.
- 설치 토큰이 노출되면 `.env`를 바꾸고 `docker compose up -d`로 다시 시작하세요. 이미 발급된 기기 토큰은 그대로 유지됩니다.

## 원격 AI 클라이언트 연결

MCP 서버 주소는 `https://sync.example.com/mcp`입니다(Streamable HTTP, JSON 응답). 인터넷에서 닿는 HTTPS 주소여야 하고, `.env`에 `SH_PUBLIC_URL=https://sync.example.com`을 넣고 `docker compose up -d`로 다시 시작합니다. 승인에는 아이디·비밀번호 계정이 필요합니다(설치 토큰으로만 연결했다면 PC 앱에서 [로그인 정보 만들기]).

### claude.ai (웹·데스크톱·모바일)

1. claude.ai에서 설정 › 커넥터 › 사용자 지정 커넥터 추가. 팀 요금제는 관리자가 조직 설정에서 먼저 추가해야 할 수 있습니다.
2. 주소에 `https://sync.example.com/mcp`만 붙여 넣습니다. 클라이언트 ID·비밀은 비워 둡니다.
3. [연결]을 누르면 열리는 화면에서 업무 비서 아이디·비밀번호를 넣고 [승인].

웹에서 추가한 커넥터는 같은 계정의 데스크톱·모바일 앱에서도 쓸 수 있습니다.

### ChatGPT

1. ChatGPT 웹의 `chatgpt.com/plugins`에서 + › 사용자 지정 MCP 서버 추가. 메뉴 이름과 쓸 수 있는 요금제·권한은 ChatGPT 쪽에서 바뀔 수 있습니다.
2. 서버 주소에 `https://sync.example.com/mcp`, 인증은 OAuth(클라이언트 정보는 자동 등록).
3. 위험 안내를 확인하고 만든 뒤, 열리는 화면에서 아이디·비밀번호로 [승인].

### 요청 헤더를 직접 넣는 도구(Claude Code 등)

PC 앱에서 AI 연결용 토큰을 만들어 `Authorization: Bearer <토큰>`을 넣습니다. Claude Code는 토큰 없이 주소만 등록하고 `/mcp`에서 로그인해도 됩니다.

### 연결 관리와 보안

- 승인한 앱은 PC 앱의 '연결된 AI'와 '연결된 기기'에 앱 이름으로 보입니다. [해제]하면 바로 접근과 갱신이 끊깁니다.
- 접근 토큰은 1시간, 갱신 토큰은 30일(쓸 때마다 교체)입니다. 30일 넘게 쓰지 않으면 다시 승인해야 합니다. 이미 쓴 갱신 토큰이 다시 오면 그 연결을 해제합니다.
- 승인 화면의 비밀번호 실패는 로그인 실패 한도와 함께 셉니다. 앱 등록은 접속 주소별 10분에 20번, 총 500개까지입니다.
- 누구나 앱을 등록해 승인 링크를 만들 수 있으니, 직접 시작하지 않은 승인 화면에는 아이디·비밀번호를 넣지 마세요.
- `SH_PUBLIC_URL`이 없으면 서버는 요청의 Host로 주소를 만듭니다. `X-Forwarded-Proto` 같은 프록시 헤더는 uvicorn이 믿도록 설정한 프록시(`--forwarded-allow-ips`, 기본 127.0.0.1)에서 온 것만 반영되므로, 도커와 리버스 프록시 구성에서는 `http`로 알려 연결이 실패합니다. 반드시 `SH_PUBLIC_URL`을 설정하세요.

## 운영 메모

- 백업: 컨테이너를 멈추거나 `sqlite3 .backup`으로 `/data`를 복사합니다.
- 갱신: `git pull && docker compose up -d --build`.
- 로그: `docker compose logs -f`.
- 1인 사용 기준입니다. 계정은 여러 개 만들 수 있지만 사용자 간 격리 시험은 하지 않았습니다.
