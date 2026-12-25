"""원격 AI 앱(claude.ai, ChatGPT 등)이 아이디·비밀번호 승인으로 ``/mcp``에 붙기 위한 OAuth 2.1 인가 서버.

공개 클라이언트 + PKCE S256, 동적 클라이언트 등록(RFC 7591)만 지원한다. 토큰은 무작위 문자열이고 저장은 store.py가 한다.
"""
from __future__ import annotations

import base64
import binascii
import hmac
import html
import json
import re
import secrets
import time
import unicodedata
from urllib.parse import parse_qsl, unquote_plus, urlencode, urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from .store import ACCESS_SECONDS, hash_secret

SCOPE = "mcp"
AUTH_METHODS = ("none", "client_secret_post", "client_secret_basic")
REGISTER_LIMIT = 20  # 접속 주소별 10분 안의 등록 수
CLIENT_CAP = 500  # 보관하는 클라이언트 총수. 차면 연결이 없는 오래된 것부터 지운다
_MAX_BODY = 64 * 1024
_CSRF_COOKIE = "sh_oauth_csrf"
_LOOPBACK = ("localhost", "127.0.0.1")
_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")
_PARAMS = ("response_type", "client_id", "redirect_uri", "state", "code_challenge", "code_challenge_method", "resource", "scope")
_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
_PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
    # form-action은 두지 않는다: 브라우저가 승인 뒤의 이동(AI 앱 주소와 그다음 이동)까지 막는다
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


def normalize_public_url(value):
    """``SH_PUBLIC_URL``을 ``scheme://host[:port]`` 꼴로. 비어 있으면 None, 경로 등이 붙으면 시작을 거부한다."""
    value = (value or "").strip().rstrip("/")
    if not value:
        return None
    parts = urlsplit(value)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc or parts.path or parts.query or parts.fragment \
            or "@" in parts.netloc or '"' in value:
        raise RuntimeError("SH_PUBLIC_URL은 https://sync.example.com 처럼 경로 없는 주소여야 합니다.")
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


def check_redirect_uri(uri):
    """등록할 수 있는 redirect_uri인가: https, 또는 localhost·127.0.0.1의 http."""
    if not isinstance(uri, str) or not 0 < len(uri) <= 2000 or any(not "!" <= ch <= "~" for ch in uri) \
            or any(ch in uri for ch in '#\\"<>'):
        return False
    try:
        parts = urlsplit(uri)
        parts.port  # 잘못된 포트면 ValueError
    except ValueError:
        return False
    if not parts.hostname or "@" in parts.netloc:
        return False
    return parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in _LOOPBACK)


def redirect_matches(registered, given):
    """글자 그대로 같아야 한다. loopback http만 포트를 무시한다(RFC 8252, Claude Code)."""
    if given in registered:
        return True
    if not check_redirect_uri(given):
        return False
    wanted = urlsplit(given)
    if wanted.scheme != "http":
        return False
    return any((item.scheme, item.hostname, item.path, item.query) == ("http", wanted.hostname, wanted.path, wanted.query)
               for item in map(urlsplit, registered))


def _clean_name(value):
    text = "".join(ch for ch in str(value or "") if not unicodedata.category(ch).startswith("C"))
    return " ".join(text.split())[:80] or "AI 앱"


def _single(pairs):
    """같은 이름이 두 번 오면 None."""
    values = dict(pairs)
    return values if len(values) == len(pairs) else None


async def _form(request):
    raw = await request.body()
    if len(raw) > _MAX_BODY or not request.headers.get("content-type", "").lower().startswith("application/x-www-form-urlencoded"):
        return None
    try:
        return _single(parse_qsl(raw.decode("utf-8"), keep_blank_values=True, max_num_fields=50))
    except (ValueError, UnicodeDecodeError):
        return None


def _oauth_error(error, description, status=400, headers=None):
    return JSONResponse({"error": error, "error_description": description}, status_code=status,
                        headers={**_NO_STORE, **(headers or {})})


def _with_query(uri, values):
    return uri + ("&" if "?" in uri else "?") + urlencode(values)


_STYLE = """body{margin:0;background:#f4f5f7;color:#1c2330;font:16px/1.6 system-ui,'Malgun Gothic',sans-serif;word-break:keep-all;overflow-wrap:anywhere}
main{max-width:26rem;margin:2rem auto;padding:1.5rem;background:#fff;border:1px solid #d9dde3;border-radius:12px}
h1{font-size:1.15rem;margin:0 0 1rem}label{display:block;margin:.8rem 0 .2rem}
input[type=text],input[type=password]{box-sizing:border-box;width:100%;padding:.6rem;font-size:1rem;border:1px solid #b8bec8;border-radius:8px}
.buttons{display:flex;gap:.6rem;margin-top:1.2rem}button{flex:1;padding:.7rem;font-size:1rem;border-radius:8px;border:1px solid #2b5cd9;cursor:pointer}
.ok{background:#2b5cd9;color:#fff}.no{background:#fff;color:#2b5cd9}.note{color:#5a6372;font-size:.9rem}
.error{color:#b3261e}.warn{color:#8a4b00;font-size:.9rem}code{word-break:break-all}
@media (prefers-color-scheme: dark){:root{color-scheme:dark}body{background:#121a24;color:#e3eaf3}
main{background:#1a2533;border-color:#2c3a4c}input[type=text],input[type=password]{background:#121a24;color:#e3eaf3;border-color:#2c3a4c}
button{border-color:#336fb0}.ok{background:#336fb0;color:#fff}.no{background:#1a2533;color:#e3eaf3}.note{color:#9aabbf}
.error{color:#ff9e9e}.warn{color:#ffcd7a}}"""


def _page(body, status=200):
    return HTMLResponse(
        f"<!doctype html><html lang=\"ko\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>업무 비서 연결</title><style>{_STYLE}</style></head><body><main>{body}</main></body></html>",
        status_code=status, headers=_PAGE_HEADERS)


def _error_page(message, status=400):
    return _page(f"<h1>연결할 수 없습니다</h1><p class=\"error\">{html.escape(message)}</p>"
                 "<p class=\"note\">AI 앱에서 연결을 다시 시작해 주세요.</p>", status)


class OAuth:
    """``check_login(request, username, password)``는 실패 횟수를 세며 account_id를 돌려주거나 HTTPException을 낸다."""

    def __init__(self, store, public_url, attempts, check_login, address):
        self.store, self.public_url, self.attempts = store, public_url, attempts
        self.check_login, self.address = check_login, address

    # -- 주소와 토큰 확인 -----------------------------------------------------------------------------------------
    def base(self, request: Request):
        """공개 주소. 설정이 없으면 요청에서 얻는다(프록시 헤더 해석은 uvicorn 설정을 따른다)."""
        if self.public_url:
            return self.public_url
        netloc = request.url.netloc.lower()
        if not re.fullmatch(r"[a-z0-9.\-_\[\]:]+", netloc):
            raise HTTPException(400, "Host 헤더가 올바르지 않습니다.")
        return f"{request.url.scheme}://{netloc}"

    def resource_matches(self, request, value):
        return value is None or value.rstrip("/").lower() == f"{self.base(request)}/mcp".lower()

    def mcp_device(self, request: Request):
        """``/mcp``의 인증: 고정 AI 토큰 또는 OAuth 접근 토큰."""
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        token = token.strip() if scheme.lower() == "bearer" else ""
        device = (self.store.authenticate(token) or self.store.authenticate_access(token)) if token else None
        if device is None:
            challenge = f'Bearer resource_metadata="{self.base(request)}/.well-known/oauth-protected-resource", scope="{SCOPE}"'
            if request.headers.get("authorization"):
                challenge += ', error="invalid_token"'
            raise HTTPException(401, "인증이 필요합니다.", headers={"WWW-Authenticate": challenge})
        if device["kind"] != "mcp":
            raise HTTPException(403, "/mcp에는 AI 연결용 토큰이 필요합니다.")
        return device

    # -- 메타데이터 -----------------------------------------------------------------------------------------------
    def resource_metadata(self, request: Request):
        base = self.base(request)
        return {"resource": f"{base}/mcp", "authorization_servers": [base], "bearer_methods_supported": ["header"],
                "scopes_supported": [SCOPE], "resource_name": "업무 비서"}

    def server_metadata(self, request: Request):
        base = self.base(request)
        return {"issuer": base, "authorization_endpoint": f"{base}/oauth/authorize", "token_endpoint": f"{base}/oauth/token",
                "registration_endpoint": f"{base}/oauth/register", "revocation_endpoint": f"{base}/oauth/revoke",
                "scopes_supported": [SCOPE], "response_types_supported": ["code"], "response_modes_supported": ["query"],
                "grant_types_supported": ["authorization_code", "refresh_token"], "code_challenge_methods_supported": ["S256"],
                "token_endpoint_auth_methods_supported": list(AUTH_METHODS),
                "revocation_endpoint_auth_methods_supported": list(AUTH_METHODS),
                "authorization_response_iss_parameter_supported": True}

    # -- 클라이언트 등록 ------------------------------------------------------------------------------------------
    async def register(self, request: Request):
        try:
            self.attempts.reserve([(("register", self.address(request)), REGISTER_LIMIT)])
        except HTTPException as error:
            return _oauth_error("temporarily_unavailable", str(error.detail), 429)
        raw = await request.body()
        try:
            body = json.loads(raw.decode("utf-8")) if len(raw) <= _MAX_BODY else None
        except (ValueError, UnicodeDecodeError, RecursionError):
            body = None
        if not isinstance(body, dict):
            return _oauth_error("invalid_client_metadata", "JSON 객체가 필요합니다.")
        uris = body.get("redirect_uris")
        if not isinstance(uris, list) or not 1 <= len(uris) <= 10 or not all(check_redirect_uri(uri) for uri in uris):
            return _oauth_error("invalid_redirect_uri", "redirect_uris는 https 또는 http://localhost, http://127.0.0.1 주소여야 합니다.")
        method = body.get("token_endpoint_auth_method", "client_secret_basic")  # RFC 7591 기본값
        grants = body.get("grant_types", ["authorization_code"])
        responses = body.get("response_types", ["code"])
        if method not in AUTH_METHODS or not isinstance(grants, list) or "authorization_code" not in grants \
                or not isinstance(responses, list) or "code" not in responses:
            return _oauth_error("invalid_client_metadata", "지원하지 않는 인증 방식 또는 grant입니다.")
        name = _clean_name(body.get("client_name"))
        secret = None if method == "none" else secrets.token_hex(32)
        client_id = secrets.token_hex(16)
        if not await run_in_threadpool(self.store.add_client, client_id, secret, method, name, uris, CLIENT_CAP):
            return _oauth_error("temporarily_unavailable", "등록된 클라이언트가 너무 많습니다.", 429)
        result = {"client_id": client_id, "client_id_issued_at": int(time.time()), "client_name": name, "redirect_uris": uris,
                  "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
                  "token_endpoint_auth_method": method, "scope": SCOPE}
        if secret:
            result.update(client_secret=secret, client_secret_expires_at=0)
        return JSONResponse(result, status_code=201, headers=_NO_STORE)

    # -- 인가 화면 ------------------------------------------------------------------------------------------------
    def check_request(self, request, params):
        """``(client, 오류 응답)``. client_id나 redirect_uri가 틀리면 어디로도 보내지 않고 화면에 알린다."""
        client = self.store.client(params.get("client_id", ""))
        if client is None:
            return None, _error_page("등록되지 않은 앱입니다.")
        uri = params.get("redirect_uri", "")
        if not redirect_matches(client["redirect_uris"], uri):
            return None, _error_page("돌아갈 주소(redirect_uri)가 등록된 것과 다릅니다.")
        error = None
        if params.get("response_type") != "code":
            error = "unsupported_response_type"
        elif params.get("code_challenge_method") != "S256" or not _CHALLENGE.fullmatch(params.get("code_challenge", "")):
            error = "invalid_request"
        elif not self.resource_matches(request, params.get("resource")):
            error = "invalid_target"
        if error:
            return None, self.send_back(request, params, error=error)
        return client, None

    def send_back(self, request, params, **values):
        if "state" in params:
            values["state"] = params["state"]
        values["iss"] = self.base(request)
        return RedirectResponse(_with_query(params["redirect_uri"], values), status_code=303,
                                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

    def consent_page(self, request, client, params, message="", username="", status=200):
        csrf = request.cookies.get(_CSRF_COOKIE, "")
        if not re.fullmatch(r"[0-9a-f]{64}", csrf):
            csrf = secrets.token_hex(32)
        esc = lambda value: html.escape(str(value), quote=True)
        hidden = "".join(f'<input type="hidden" name="{name}" value="{esc(params[name])}">' for name in _PARAMS if name in params)
        host = urlsplit(params["redirect_uri"]).hostname
        warning = ("<p class=\"warn\">이 컴퓨터에서 실행 중인 프로그램으로 돌아갑니다. 직접 연결을 시작한 것이 아니면 거부하세요.</p>"
                   if host in _LOOPBACK else
                   "<p class=\"warn\">직접 연결을 시작한 것이 아니거나 위 주소가 낯설면 거부하세요.</p>")
        response = _page(
            f"<h1>{esc(client['name'])}이(가) 업무 비서 계정에 연결하려고 합니다</h1>"
            "<p>승인하면 이 AI 앱이 업무를 <strong>읽고 고칠 수 있습니다</strong>.</p>"
            f"<p class=\"note\">승인 뒤 돌아갈 곳: <code>{esc(host)}</code></p>{warning}"
            + (f"<p class=\"error\" role=\"alert\">{esc(message)}</p>" if message else "")
            + f'<form method="post" action="/oauth/authorize">{hidden}<input type="hidden" name="csrf" value="{csrf}">'
            '<label for="username">아이디</label><input type="text" id="username" name="username" autocomplete="username" '
            f'autocapitalize="none" spellcheck="false" maxlength="64" required value="{esc(username)}">'
            '<label for="password">비밀번호</label><input type="password" id="password" name="password" '
            'autocomplete="current-password" maxlength="256" required>'
            '<div class="buttons"><button class="ok" type="submit" name="decision" value="approve">승인</button>'
            '<button class="no" type="submit" name="decision" value="deny" formnovalidate>거부</button></div></form>'
            '<p class="note">아이디가 없으면 PC 앱의 설정 › 서버·휴대폰 연결에서 로그인 정보를 먼저 만드세요. '
            "연결은 PC 앱에서 언제든 해제할 수 있습니다.</p>", status)
        response.set_cookie(_CSRF_COOKIE, csrf, max_age=3600, path="/oauth", httponly=True, samesite="lax",
                            secure=self.base(request).startswith("https://"))
        return response

    def authorize_form(self, request: Request):
        params = _single(request.query_params.multi_items())
        if params is None:
            return _error_page("요청에 같은 값이 두 번 들어 있습니다.")
        client, error = self.check_request(request, params)
        return error or self.consent_page(request, client, params)

    async def authorize_submit(self, request: Request):
        form = await _form(request)
        if form is None:
            return _error_page("잘못된 요청입니다.")
        cookie, given = request.cookies.get(_CSRF_COOKIE, ""), form.get("csrf", "")
        if not cookie or not hmac.compare_digest(cookie.encode("utf-8"), given.encode("utf-8")):
            return _error_page("화면이 만료되었거나 쿠키가 꺼져 있습니다.")
        params = {name: form[name] for name in _PARAMS if name in form}
        client, error = await run_in_threadpool(self.check_request, request, params)
        if error:
            return error
        if form.get("decision") == "deny":
            return self.send_back(request, params, error="access_denied")
        if form.get("decision") != "approve":
            return _error_page("잘못된 요청입니다.")
        username = form.get("username", "")
        try:
            account_id = await self.check_login(request, username, form.get("password", ""))
        except HTTPException as failure:
            return self.consent_page(request, client, params, str(failure.detail), username, failure.status_code)
        code = await run_in_threadpool(self.store.add_code, client["client_id"], account_id, params["redirect_uri"],
                                       params["code_challenge"])
        return self.send_back(request, params, code=code)

    # -- 토큰 -----------------------------------------------------------------------------------------------------
    def authenticate_client(self, request, form):
        """``(client, 오류 응답)``. 공개 클라이언트는 client_id만, 비밀이 있는 클라이언트는 Basic 또는 본문의 비밀."""
        client_id, secret = form.get("client_id"), form.get("client_secret")
        header = request.headers.get("authorization", "")
        basic = header.lower().startswith("basic ")
        failed = _oauth_error("invalid_client", "클라이언트 인증에 실패했습니다.", 401,
                              {"WWW-Authenticate": "Basic"} if basic else None)
        if basic:
            try:
                name, _, value = base64.b64decode(header[6:].strip(), validate=True).decode("utf-8").partition(":")
            except (binascii.Error, ValueError):
                return None, failed
            name, secret = unquote_plus(name), unquote_plus(value)
            if client_id not in (None, name):
                return None, failed
            client_id = name
        client = self.store.client(client_id or "")
        if client is None:
            return None, failed
        if client["secret_hash"] is not None and not (
                secret and hmac.compare_digest(hash_secret(secret), client["secret_hash"])):
            return None, failed
        return client, None

    async def token(self, request: Request):
        form = await _form(request)
        if form is None:
            return _oauth_error("invalid_request", "application/x-www-form-urlencoded 본문이 필요합니다.")
        return await run_in_threadpool(self._token, request, form)

    def _token(self, request, form):
        client, error = self.authenticate_client(request, form)
        if error:
            return error
        grant_type = form.get("grant_type")
        if grant_type not in ("authorization_code", "refresh_token"):
            return _oauth_error("unsupported_grant_type", "지원하지 않는 grant_type입니다.")
        if not self.resource_matches(request, form.get("resource")):
            return _oauth_error("invalid_target", "resource가 이 서버의 /mcp가 아닙니다.")
        if grant_type == "authorization_code":
            code, uri, verifier = form.get("code"), form.get("redirect_uri"), form.get("code_verifier")
            if not (code and uri and verifier):
                return _oauth_error("invalid_request", "code, redirect_uri, code_verifier가 필요합니다.")
            tokens = self.store.exchange_code(code, client, uri, verifier)
        else:
            if not form.get("refresh_token"):
                return _oauth_error("invalid_request", "refresh_token이 필요합니다.")
            tokens = self.store.rotate_refresh(form["refresh_token"], client["client_id"])
        if tokens is None:
            return _oauth_error("invalid_grant", "코드 또는 갱신 토큰을 쓸 수 없습니다.")
        access, refresh = tokens
        return JSONResponse({"access_token": access, "token_type": "Bearer", "expires_in": ACCESS_SECONDS,
                             "refresh_token": refresh, "scope": SCOPE}, headers=_NO_STORE)

    async def revoke(self, request: Request):
        form = await _form(request)
        if form is None:
            return _oauth_error("invalid_request", "application/x-www-form-urlencoded 본문이 필요합니다.")

        def run():
            client, error = self.authenticate_client(request, form)
            if error:
                return error
            self.store.revoke_token(form.get("token", ""), client["client_id"])
            return Response(status_code=200, headers=_NO_STORE)

        return await run_in_threadpool(run)

    def install(self, app):
        for path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
            app.add_api_route(path, self.resource_metadata, methods=["GET"])
        for path in ("/.well-known/oauth-authorization-server", "/.well-known/openid-configuration"):
            app.add_api_route(path, self.server_metadata, methods=["GET"])
        app.add_api_route("/oauth/register", self.register, methods=["POST"])
        app.add_api_route("/oauth/authorize", self.authorize_form, methods=["GET"], response_model=None)
        app.add_api_route("/oauth/authorize", self.authorize_submit, methods=["POST"], response_model=None)
        app.add_api_route("/oauth/token", self.token, methods=["POST"], response_model=None)
        app.add_api_route("/oauth/revoke", self.revoke, methods=["POST"], response_model=None)
