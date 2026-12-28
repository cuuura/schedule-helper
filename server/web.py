"""웹 페이지: 회원 가입·로그인과 회원 전용 앱 내려받기(/, /download).

내려받을 파일은 서버 데이터 폴더의 downloads/에 둔다(.exe·.zip은 PC, .apk는 안드로이드). GitHub 릴리즈로는 연결하지
않는다(사용자 결정 2026-12-25: 서버에서만 배포). 로그인은 PC 앱과 같은 계정(아이디·비밀번호)이고, 가입은 같은 초대 코드로 한다.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import hashlib
import hmac
import html
import logging
import os
from pathlib import Path
import re
import secrets
import time
from urllib.parse import parse_qs

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from .version import SERVER_VERSION

TYPES = {".apk": "application/vnd.android.package-archive", ".exe": "application/vnd.microsoft.portable-executable",
         ".zip": "application/zip"}
SESSION_COOKIE, CSRF_COOKIE = "sh_web", "sh_web_csrf"
SESSION_DAYS = 30
_MAX_FORM = 16 * 1024
MAX_UPLOAD = 1024 * 1024 * 1024
_UPLOAD_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_HEADERS = {"Cache-Control": "no-store", "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"}
log = logging.getLogger("uvicorn.error")
LOCKED = "<span class=\"tag\">암호 필요</span>"
_STYLE = """body{margin:0;background:#f4f5f7;color:#1c2330;font:16px/1.6 system-ui,'Malgun Gothic',sans-serif;word-break:keep-all;overflow-wrap:anywhere}
main{max-width:40rem;margin:2rem auto;padding:1.5rem 2rem;background:#fff;border:1px solid #d9dde3;border-radius:12px}
main.narrow{max-width:24rem}
h1{font-size:1.4rem;margin:0 0 .3rem}h2{font-size:1.1rem;margin:1.6rem 0 .6rem}ul{list-style:none;padding:0;margin:0}
li{display:flex;justify-content:space-between;align-items:center;gap:1rem;padding:.7rem 0;border-top:1px solid #e6e9ee}
a.btn,button{flex:none;padding:.45rem 1rem;border-radius:8px;border:1px solid #2563a6;background:#2563a6;color:#fff;text-decoration:none;font:inherit;cursor:pointer}
button.plain{background:none;color:#2563a6;padding:.2rem .6rem}
label{display:block;margin:.9rem 0 .2rem}input{box-sizing:border-box;width:100%;padding:.5rem;border:1px solid #c5ccd6;border-radius:8px;font:inherit}
form.stack button{width:100%;margin-top:1.2rem}.top{display:flex;justify-content:space-between;align-items:center;gap:1rem}
.note{color:#5b6675;font-size:.9rem}.tag{font-size:.8rem;color:#8a4b00;margin-left:.4rem}.error{color:#b3261e}
@media (prefers-color-scheme: dark){:root{color-scheme:dark}body{background:#121a24;color:#e3eaf3}
main{background:#1a2533;border-color:#2c3a4c}li{border-color:#2c3a4c}a{color:#8cbcf0}a.btn,button{background:#336fb0;border-color:#336fb0;color:#fff}
button.plain{background:none;color:#8cbcf0}input{background:#121a24;color:#e3eaf3;border-color:#2c3a4c}
.note{color:#9aabbf}.tag{color:#ffcd7a}.error{color:#ff9e9e}}"""


def files(folder):
    """downloads 폴더의 내려받을 수 있는 파일(PC 먼저, 표준판 먼저). 폴더가 없으면 빈 목록."""
    try:
        found = [p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in TYPES]
    except OSError:
        return []
    return sorted(found, key=lambda p: (is_android(p), "setup" not in p.name.lower(), "chorong" in p.name.lower(), p.name))


def is_android(path):
    """안드로이드 파일: .apk, 또는 이름에 android가 든 zip(프록시가 APK를 막아 zip으로 감싸 올린다)."""
    return path.suffix.lower() == ".apk" or "android" in path.name.lower()


def download_href(path):
    """회원 내려받기 주소. 주소 끝이 .exe·.apk면 막는 프록시가 있어 확장자를 경로 마디로 뺀다(/download/<이름>/<확장자>).
    받는 파일 이름은 Content-Disposition으로 그대로 간다."""
    return f"/download/{html.escape(path.stem)}/{html.escape(path.suffix[1:])}"


def _label(path):
    name, suffix = path.name.lower(), path.suffix.lower()
    edition = "업무 비서 초롱" if "chorong" in name else "업무 비서"
    if is_android(path):
        return edition + (" (zip 안에 APK)" if suffix == ".zip" else "")
    if suffix == ".exe":
        return edition + " 설치 파일"
    return edition + (" 설치 파일(zip)" if "setup" in name else " 포터블(zip)")


def _meta(path):
    stat = path.stat()
    day = datetime.fromtimestamp(stat.st_mtime, timezone.utc).astimezone().strftime("%Y-%m-%d")
    return f"{html.escape(path.name)} · {stat.st_size / 1024 / 1024:.1f}MB · {day}"


def _html(body, narrow=False, status=200):
    return HTMLResponse(
        "<!doctype html><html lang=\"ko\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>업무 비서</title><style>{_STYLE}</style></head><body><main{' class=\"narrow\"' if narrow else ''}>{body}</main></body></html>",
        status_code=status, headers=_HEADERS)


def _row(label, meta, href):
    return f"<li><span>{label} <span class=\"note\">{meta}</span></span><a class=\"btn\" href=\"{href}\">내려받기</a></li>"


def download_page(folder, username, csrf):
    found = files(folder)
    pc_files = [p for p in found if not is_android(p)]
    apks = [p for p in found if is_android(p)]
    if pc_files:
        pcs = "<ul>" + "".join(_row(_label(p) + (LOCKED if "chorong" in p.name.lower() else ""), _meta(p),
                                    download_href(p)) for p in pc_files) + "</ul>"
    else:
        pcs = "<p class=\"note\">아직 올려 둔 PC 설치 파일이 없습니다. 관리자에게 문의해 주세요.</p>"
    if apks:
        android = "<ul>" + "".join(_row(_label(p), _meta(p), download_href(p)) for p in apks) + "</ul>"
    else:
        android = "<p class=\"note\">아직 올려 둔 안드로이드 설치 파일이 없습니다. 관리자에게 문의해 주세요.</p>"
    body = (
        f"<div class=\"top\"><h1>업무 비서 내려받기</h1>"
        f"<form method=\"post\" action=\"/logout\"><input type=\"hidden\" name=\"csrf\" value=\"{csrf}\">"
        f"<span class=\"note\">{html.escape(username or '')}</span> <button class=\"plain\">로그아웃</button></form></div>"
        f"<p class=\"note\">PC에서 일정을 관리하고 휴대폰으로 확인하는 업무 비서입니다. 서버 버전 {html.escape(SERVER_VERSION)}</p>"
        f"<h2>PC (Windows 10·11)</h2>{pcs}"
        "<p class=\"note\">설치 파일(zip)은 압축을 풀고 안의 EXE를 실행하세요. 코드 서명이 없어 Windows가 경고하면 [추가 정보] › [실행]을 누르세요. "
        "초롱 판은 관리자에게 받은 암호가 있어야 설치·압축 해제됩니다.</p>"
        f"<h2>안드로이드 (Android 10 이상)</h2>{android}"
        "<p class=\"note\">zip으로 받았다면 휴대폰의 파일 앱에서 압축을 풀고 APK를 눌러 설치하세요. Play 스토어 밖에서 받은 앱이라 설치할 때 '출처를 알 수 없는 앱 설치'를 허용해야 합니다. "
        "PC 앱에서 이 계정으로 로그인한 뒤 설정 › 서버·휴대폰 연결의 QR 코드로 휴대폰을 연결하세요.</p>")
    return _html(body)


def login_page(csrf, message="", username="", status=200):
    error = f"<p class=\"error\">{html.escape(message)}</p>" if message else ""
    return _html(
        "<h1>업무 비서 로그인</h1><p class=\"note\">회원만 앱을 내려받을 수 있습니다. PC 앱과 같은 아이디·비밀번호입니다.</p>"
        f"{error}<form class=\"stack\" method=\"post\" action=\"/login\"><input type=\"hidden\" name=\"csrf\" value=\"{csrf}\">"
        f"<label for=\"username\">아이디</label><input id=\"username\" name=\"username\" autocomplete=\"username\" required value=\"{html.escape(username)}\">"
        "<label for=\"password\">비밀번호</label><input id=\"password\" name=\"password\" type=\"password\" autocomplete=\"current-password\" required>"
        "<button>로그인</button></form>"
        "<p class=\"note\">계정이 없으면 관리자에게 초대 코드를 받아 <a href=\"/signup\">회원 가입</a>하세요.</p>", narrow=True, status=status)


def signup_page(csrf, message="", invite="", username="", status=200):
    error = f"<p class=\"error\">{html.escape(message)}</p>" if message else ""
    return _html(
        "<h1>회원 가입</h1><p class=\"note\">관리자에게 받은 초대 코드가 필요합니다. 만든 아이디로 PC 앱에도 로그인할 수 있습니다.</p>"
        f"{error}<form class=\"stack\" method=\"post\" action=\"/signup\"><input type=\"hidden\" name=\"csrf\" value=\"{csrf}\">"
        f"<label for=\"invite\">초대 코드</label><input id=\"invite\" name=\"invite\" autocomplete=\"off\" required value=\"{html.escape(invite)}\">"
        f"<label for=\"username\">아이디</label><input id=\"username\" name=\"username\" autocomplete=\"username\" required value=\"{html.escape(username)}\">"
        "<p class=\"note\">3~32자의 영문, 숫자, 점(.), 밑줄(_), 붙임표(-)</p>"
        "<label for=\"password\">비밀번호</label><input id=\"password\" name=\"password\" type=\"password\" autocomplete=\"new-password\" required>"
        "<label for=\"password2\">비밀번호 확인</label><input id=\"password2\" name=\"password2\" type=\"password\" autocomplete=\"new-password\" required>"
        "<button>가입하기</button></form>"
        "<p class=\"note\">이미 계정이 있으면 <a href=\"/login\">로그인</a>하세요.</p>", narrow=True, status=status)


def _session_key(data_dir):
    """쿠키 서명 키. 데이터 폴더에 한 번 만들어 두고 쓴다(지우면 모두 로그아웃)."""
    path = Path(data_dir) / "web_session.key"
    try:
        key = path.read_bytes()
        if len(key) >= 32:
            return key
    except OSError:
        pass
    key = secrets.token_bytes(32)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(key)
    return key


async def _form(request):
    raw = await request.body()
    if len(raw) > _MAX_FORM:
        return None
    try:
        parsed = parse_qs(raw.decode("utf-8"), keep_blank_values=True, max_num_fields=20)
    except (UnicodeDecodeError, ValueError):
        return None
    return {name: values[0] for name, values in parsed.items() if len(values) == 1}


def install(app, store, data_dir, public_url, check_login, do_signup, setup_token):
    """``check_login(request, username, password)`` → account_id, ``do_signup(request, invite, username, password, None)``
    → (account_id, ...). 둘 다 실패하면 HTTPException(사용자에게 보일 한국어 detail)을 낸다."""
    folder = Path(data_dir) / "downloads"
    key = _session_key(data_dir)
    secure = bool(public_url and public_url.startswith("https://"))

    def sign(account_id, expires):
        fingerprint = hashlib.sha256((store.password_hash(account_id) or "").encode("utf-8")).hexdigest()
        return hmac.new(key, f"{account_id}.{expires}.{fingerprint}".encode("utf-8"), hashlib.sha256).hexdigest()

    def session(request):
        """로그인한 회원의 account_id, 아니면 None. 비밀번호를 바꾸면 그 전 쿠키는 무효."""
        account_id, _, rest = request.cookies.get(SESSION_COOKIE, "").partition(".")
        expires, _, signature = rest.partition(".")
        if not re.fullmatch(r"[0-9a-f]{32}", account_id) or not expires.isdigit() or int(expires) < time.time():
            return None
        if store.password_hash(account_id) is None:
            return None
        return account_id if hmac.compare_digest(signature, sign(account_id, expires)) else None

    def csrf_of(request):
        value = request.cookies.get(CSRF_COOKIE, "")
        return value if re.fullmatch(r"[0-9a-f]{64}", value) else secrets.token_hex(32)

    def with_csrf(response, csrf):
        response.set_cookie(CSRF_COOKIE, csrf, max_age=86400, path="/", httponly=True, samesite="strict", secure=secure)
        return response

    async def checked_form(request):
        form = await _form(request)
        cookie = request.cookies.get(CSRF_COOKIE, "")
        if form is None or not cookie or not hmac.compare_digest(cookie.encode("utf-8"), form.get("csrf", "").encode("utf-8")):
            return None
        return form

    def signed_in(request, account_id):
        """로그인 성공: 리디렉션 없이 바로 내려받기 화면을 보이며 로그인 쿠키를 심는다.
        (사용자 서버 앞 프록시를 지나며 303 응답의 Set-Cookie·Location이 이어지지 않는 일이 있었다, 2026-12-28)"""
        expires = str(int(time.time()) + SESSION_DAYS * 86400)
        csrf = csrf_of(request)
        response = with_csrf(download_page(folder, store.account_username(account_id), csrf), csrf)
        response.set_cookie(SESSION_COOKIE, f"{account_id}.{expires}.{sign(account_id, expires)}", max_age=SESSION_DAYS * 86400,
                            path="/", httponly=True, samesite="lax", secure=secure)
        return response

    def home(request: Request):
        csrf = csrf_of(request)
        account_id = session(request)
        if account_id is None:
            message = ""
            if request.query_params.get("login") == "1":  # 방금 로그인했는데 로그인 상태가 이어지지 않았다
                if SESSION_COOKIE not in request.cookies:
                    message = ("아이디와 비밀번호는 맞았지만 브라우저에 로그인 상태가 저장되지 않았습니다. "
                               "브라우저의 쿠키 차단이나, 서버 앞 프록시가 로그인 쿠키(Set-Cookie)를 지우는지 확인해 주세요.")
                    reason = "no cookie came back"
                else:
                    message = "로그인 상태를 확인하지 못했습니다. 다시 로그인해 주세요. 계속되면 관리자에게 알려 주세요."
                    reason = "cookie came back but did not verify"
                log.warning("web login: password ok but session missing after redirect (%s)", reason)
            return with_csrf(login_page(csrf, message, status=200), csrf)
        return with_csrf(download_page(folder, store.account_username(account_id), csrf), csrf)

    def login_form(request: Request):
        if session(request):
            return RedirectResponse("/", status_code=303)
        csrf = csrf_of(request)
        return with_csrf(login_page(csrf), csrf)

    async def login_submit(request: Request):
        csrf = csrf_of(request)
        form = await checked_form(request)
        if form is None:
            return with_csrf(login_page(csrf, "화면이 만료되었거나 쿠키가 꺼져 있습니다. 다시 시도해 주세요.", status=400), csrf)
        username = form.get("username", "").strip()
        try:
            account_id = await check_login(request, username, form.get("password", ""))
        except HTTPException as failure:
            return with_csrf(login_page(csrf, str(failure.detail), username, failure.status_code), csrf)
        return signed_in(request, account_id)

    def signup_form(request: Request):
        csrf = csrf_of(request)
        return with_csrf(signup_page(csrf), csrf)

    async def signup_submit(request: Request):
        csrf = csrf_of(request)
        form = await checked_form(request)
        if form is None:
            return with_csrf(signup_page(csrf, "화면이 만료되었거나 쿠키가 꺼져 있습니다. 다시 시도해 주세요.", status=400), csrf)
        invite, username, password = form.get("invite", "").strip(), form.get("username", "").strip(), form.get("password", "")
        if password != form.get("password2", ""):
            return with_csrf(signup_page(csrf, "비밀번호 확인이 다릅니다.", invite, username, 422), csrf)
        try:
            account_id = (await do_signup(request, invite, username, password, None))[0]
        except HTTPException as failure:
            return with_csrf(signup_page(csrf, str(failure.detail), invite, username, failure.status_code), csrf)
        return signed_in(request, account_id)

    async def logout(request: Request):
        await checked_form(request)  # 실패해도 로그아웃은 해 준다(해가 없다)
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(SESSION_COOKIE, path="/", secure=secure, httponly=True, samesite="lax")
        return response

    def download_by_parts(request: Request, stem: str, ext: str):
        return download_file(request, f"{stem}.{ext}")

    def download_file(request: Request, name: str):
        if session(request) is None:
            return RedirectResponse("/login", status_code=303)
        match = next((p for p in files(folder) if p.name == name), None)
        if match is None:
            raise HTTPException(404, "파일이 없습니다.")
        return FileResponse(match, media_type=TYPES[match.suffix.lower()], filename=match.name,
                            headers={"Cache-Control": "private, no-cache"})

    upload_guard = asyncio.Lock()  # 나눠 보내기 조각이 동시에 오지 않게

    def admin(request):
        header = request.headers.get("authorization", "")
        given = header[7:].strip() if header.lower().startswith("bearer ") else ""
        if not given or not hmac.compare_digest(given.encode("utf-8"), setup_token.encode("utf-8")):
            raise HTTPException(401, "설치 토큰이 맞지 않습니다.", headers={"WWW-Authenticate": "Bearer"})

    def upload_name(name):
        if not _UPLOAD_NAME.fullmatch(name) or Path(name).suffix.lower() not in TYPES:
            raise HTTPException(422, "파일 이름은 영문·숫자·.-_만 쓰고 .exe·.zip·.apk로 끝나야 합니다.")
        return folder / name

    async def upload(request: Request, name: str, offset: int | None = None, total: int | None = None):
        """관리자(설치 토큰)가 내려받을 파일을 올린다. 같은 이름은 바꿔 쓴다. 본문은 파일 바이트 그대로.

        리버스 프록시의 본문 크기 한도(흔히 수 MB)를 넘지 않게 ``?offset=<이미 보낸 바이트>&total=<전체 크기>``로
        나눠 보낼 수 있다(헤더 X-Upload-Offset·X-Upload-Total도 같음). offset 0이 새로 시작하고, 받은 크기가 total이 되면 파일이 바뀐다."""
        admin(request)
        target = upload_name(name)
        name = target.name
        folder.mkdir(exist_ok=True)
        try:  # 쿼리 대신 헤더로도 받는다(쿼리 붙은 주소를 막는 방화벽 규칙이 있다)
            if offset is None and "x-upload-offset" in request.headers:
                offset = int(request.headers["x-upload-offset"])
            if total is None and "x-upload-total" in request.headers:
                total = int(request.headers["x-upload-total"])
        except ValueError:
            raise HTTPException(422, "X-Upload-Offset·X-Upload-Total은 정수여야 합니다.")
        if offset is None and total is None:
            partial = folder / f".{name}.{secrets.token_hex(4)}.part"
            size = 0
            try:
                with open(partial, "wb") as handle:
                    async for chunk in request.stream():
                        size += len(chunk)
                        if size > MAX_UPLOAD:
                            raise HTTPException(413, "파일이 너무 큽니다.")
                        handle.write(chunk)
                if size == 0:
                    raise HTTPException(422, "빈 파일입니다.")
                os.replace(partial, target)
            finally:
                partial.unlink(missing_ok=True)
            return {"name": name, "bytes": size, "complete": True}
        if offset is None or total is None or not 0 <= offset < total <= MAX_UPLOAD:
            raise HTTPException(422, "offset과 total을 함께, 0 <= offset < total로 보내야 합니다.")
        partial = folder / f".{name}.upload"
        async with upload_guard:
            have = partial.stat().st_size if offset and partial.is_file() else 0
            if offset != have:
                raise HTTPException(409, f"서버가 받은 크기는 {have}바이트입니다. offset을 맞춰 다시 보내세요.")
            size = offset
            with open(partial, "ab" if offset else "wb") as handle:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > total:
                        handle.truncate(offset)
                        raise HTTPException(413, "total보다 많이 보냈습니다.")
                    handle.write(chunk)
            if size == offset:
                raise HTTPException(422, "빈 조각입니다.")
            if size == total:
                os.replace(partial, target)
        return {"name": name, "bytes": size, "complete": size == total}

    def remove(request: Request, name: str):
        admin(request)
        target = upload_name(name)
        if not target.is_file():
            raise HTTPException(404, "파일이 없습니다.")
        target.unlink()
        return {"name": name, "removed": True}

    def listing(request: Request):
        admin(request)
        return {"files": [{"name": p.name, "bytes": p.stat().st_size} for p in files(folder)]}

    app.add_api_route("/v1/admin/downloads", listing, methods=["GET"], include_in_schema=False)
    app.add_api_route("/v1/admin/downloads/{name}", upload, methods=["PUT"], include_in_schema=False)

    async def upload_by_header(request: Request):
        """주소 끝이 .exe면 막는 프록시 규칙을 피하려고 파일 이름을 헤더 X-Upload-Name으로 받는다."""
        return await upload(request, request.headers.get("x-upload-name", ""))

    app.add_api_route("/v1/admin/downloads/", upload_by_header, methods=["PUT"], include_in_schema=False)
    app.add_api_route("/v1/admin/downloads/{name}", remove, methods=["DELETE"], include_in_schema=False)
    for path in ("/", "/download", "/download/"):  # 프록시가 /download를 /download/로 보내도 고리가 생기지 않게
        app.add_api_route(path, home, methods=["GET"], response_model=None, include_in_schema=False)
    app.add_api_route("/login", login_form, methods=["GET"], response_model=None, include_in_schema=False)
    app.add_api_route("/login", login_submit, methods=["POST"], response_model=None, include_in_schema=False)
    app.add_api_route("/signup", signup_form, methods=["GET"], response_model=None, include_in_schema=False)
    app.add_api_route("/signup", signup_submit, methods=["POST"], response_model=None, include_in_schema=False)
    app.add_api_route("/logout", logout, methods=["POST"], response_model=None, include_in_schema=False)
    app.add_api_route("/download/{name}", download_file, methods=["GET", "HEAD"], response_model=None, include_in_schema=False)
    app.add_api_route("/download/{stem}/{ext}", download_by_parts, methods=["GET", "HEAD"], response_model=None, include_in_schema=False)
