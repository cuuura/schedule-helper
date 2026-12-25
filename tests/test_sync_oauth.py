"""AI 앱 승인 연결(OAuth 2.1, docs/qa/SYNC-PHASE2.md 'AI 연결 OAuth' O1~O9)."""
import base64
import hashlib
import re
import sqlite3
import time
import unittest
from contextlib import closing
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from test_sync_accounts import HAVE_FASTAPI, PASSWORD, SETUP, Base, auth

if HAVE_FASTAPI:
    from fastapi.testclient import TestClient

PUBLIC = "https://sh.example.com"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
VERIFIER = "v" * 50
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()
TOOLS = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}


def query(response):
    return {key: values[0] for key, values in parse_qs(urlsplit(response.headers["location"]).query).items()}


class OAuthBase(Base):
    public = PUBLIC

    def start(self):
        from server.app import create_app

        client = TestClient(create_app(self.data, SETUP, self.public), base_url=PUBLIC, follow_redirects=False)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client

    def setUp(self):
        super().setUp()
        self.pc = self.signup().json()["token"]

    def register(self, uris=(CALLBACK,), method="none", name="Claude", **extra):
        return self.http.post("/oauth/register", json={"client_name": name, "redirect_uris": list(uris),
                                                       "token_endpoint_auth_method": method, **extra})

    def client_id(self, **options):
        response = self.register(**options)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["client_id"]

    def params(self, client_id, **changes):
        values = dict(response_type="code", client_id=client_id, redirect_uri=CALLBACK, state="xyz 1&2",
                      code_challenge=CHALLENGE, code_challenge_method="S256", resource=PUBLIC + "/mcp", scope="mcp")
        values.update(changes)
        return {key: value for key, value in values.items() if value is not None}

    def submit(self, params, username="hong", password=PASSWORD, decision="approve", csrf=None):
        page = self.http.get("/oauth/authorize", params=params)
        self.assertEqual(page.status_code, 200, page.text)
        token = re.search(r'name="csrf" value="([0-9a-f]+)"', page.text).group(1)
        return self.http.post("/oauth/authorize", data=dict(params, csrf=token if csrf is None else csrf, username=username,
                                                            password=password, decision=decision))

    def code(self, client_id, **changes):
        response = self.submit(self.params(client_id, **changes))
        self.assertEqual(response.status_code, 303, response.text)
        return query(response)["code"]

    def exchange(self, client_id, code, **changes):
        data = dict(grant_type="authorization_code", client_id=client_id, code=code, redirect_uri=CALLBACK,
                    code_verifier=VERIFIER, resource=PUBLIC + "/mcp")
        data.update(changes)
        return self.http.post("/oauth/token", data=data)

    def refresh(self, client_id, token):
        return self.http.post("/oauth/token", data=dict(grant_type="refresh_token", client_id=client_id, refresh_token=token))

    def grant(self, **options):
        client_id = self.client_id(**options)
        response = self.exchange(client_id, self.code(client_id))
        self.assertEqual(response.status_code, 200, response.text)
        return client_id, response.json()

    def mcp(self, token=None, **headers):
        return self.http.post("/mcp", json=TOOLS, headers={**(auth(token) if token else {}), **headers})

    def ai_devices(self):
        devices = self.http.get("/v1/devices", headers=auth(self.pc)).json()["devices"]
        return [item for item in devices if item["kind"] == "mcp"]

    def assert_oauth_error(self, response, error, status=400):
        self.assertEqual((response.status_code, response.json()["error"]), (status, error), response.text)


class MetadataTests(OAuthBase):
    def test_o1_mcp_challenge(self):
        expected = f'Bearer resource_metadata="{PUBLIC}/.well-known/oauth-protected-resource", scope="mcp"'
        missing = self.mcp()
        self.assertEqual((missing.status_code, missing.headers["www-authenticate"]), (401, expected))
        wrong = self.mcp("nope")
        self.assertEqual((wrong.status_code, wrong.headers["www-authenticate"]), (401, expected + ', error="invalid_token"'))
        self.assertEqual(self.mcp(self.pc).status_code, 403)

    def test_o1_static_token_still_works(self):
        token = self.http.post("/v1/devices", json={"name": "AI", "kind": "mcp"}, headers=auth(self.pc)).json()["token"]
        self.assertIn("tools", self.mcp(token).json()["result"])

    def test_o2_metadata(self):
        for path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
            body = self.http.get(path).json()
            self.assertEqual((body["resource"], body["authorization_servers"]), (PUBLIC + "/mcp", [PUBLIC]))
            self.assertEqual((body["bearer_methods_supported"], body["scopes_supported"]), (["header"], ["mcp"]))
        for path in ("/.well-known/oauth-authorization-server", "/.well-known/openid-configuration"):
            body = self.http.get(path).json()
            self.assertEqual(body["issuer"], PUBLIC)
            self.assertEqual(body["authorization_endpoint"], PUBLIC + "/oauth/authorize")
            self.assertEqual(body["token_endpoint"], PUBLIC + "/oauth/token")
            self.assertEqual(body["registration_endpoint"], PUBLIC + "/oauth/register")
            self.assertEqual(body["code_challenge_methods_supported"], ["S256"])
            self.assertEqual(body["grant_types_supported"], ["authorization_code", "refresh_token"])
            self.assertIn("none", body["token_endpoint_auth_methods_supported"])
            self.assertNotIn("client_id_metadata_document_supported", body)

    def test_public_url_from_request_and_validation(self):
        from server.app import create_app

        client = TestClient(create_app(self.data, SETUP), base_url="http://192.168.0.5:8080")
        body = client.get("/.well-known/oauth-protected-resource").json()
        self.assertEqual(body["resource"], "http://192.168.0.5:8080/mcp")
        for bad in ("sh.example.com", "https://sh.example.com/path", "ftp://x"):
            with self.assertRaises(RuntimeError):
                create_app(self.data, SETUP, bad)


class RegistrationTests(OAuthBase):
    def test_o3_accepted_redirects(self):
        for uri in (CALLBACK, "https://claude.com/api/mcp/auth_callback", "https://chatgpt.com/connector/oauth/abc",
                    "http://localhost:3118/callback", "http://127.0.0.1/callback"):
            self.assertEqual(self.register([uri]).status_code, 201, uri)

    def test_o3_rejected_metadata(self):
        for uri in ("http://example.com/cb", "http://localhost.evil.com/cb", "cursor://callback", "https://a.com/cb#x",
                    "https://user@a.com/cb", "https://", "https://a.com:99999/", "javascript:alert(1)", "https://a.com/a b"):
            self.assert_oauth_error(self.register([uri]), "invalid_redirect_uri")
        self.assert_oauth_error(self.register([]), "invalid_redirect_uri")
        self.assert_oauth_error(self.register(method="private_key_jwt"), "invalid_client_metadata")
        self.assert_oauth_error(self.register(grant_types=["client_credentials"]), "invalid_client_metadata")
        self.assert_oauth_error(self.http.post("/oauth/register", content=b"x"), "invalid_client_metadata")

    def test_o3_rate_limit_and_cap(self):
        with mock.patch("server.oauth.REGISTER_LIMIT", 3):
            self.assertEqual([self.register().status_code for _ in range(4)], [201, 201, 201, 429])
        with mock.patch("server.oauth.CLIENT_CAP", 3), mock.patch("server.oauth.REGISTER_LIMIT", 100):
            self.assertEqual(self.register().status_code, 429)  # 모두 방금 만든 것
            later = time.time() + 7200
            with mock.patch("server.store.time.time", return_value=later):
                self.assertEqual(self.register().status_code, 201)
        with closing(sqlite3.connect(self.data / "server.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM oauth_clients").fetchone()[0], 3)

    def test_confidential_client(self):
        for method in ("client_secret_post", "client_secret_basic"):
            body = self.register(method=method).json()
            client_id, secret = body["client_id"], body["client_secret"]
            self.assert_oauth_error(self.exchange(client_id, self.code(client_id)), "invalid_client", 401)
            code = self.code(client_id)
            data = dict(grant_type="authorization_code", code=code, redirect_uri=CALLBACK, code_verifier=VERIFIER)
            if method == "client_secret_post":
                response = self.http.post("/oauth/token", data=dict(data, client_id=client_id, client_secret=secret))
            else:
                response = self.http.post("/oauth/token", data=data, auth=(client_id, secret))
            self.assertEqual(response.status_code, 200, response.text)


class AuthorizeTests(OAuthBase):
    def test_o4_page(self):
        page = self.http.get("/oauth/authorize", params=self.params(self.client_id(name="<b>Claude</b>")))
        self.assertIn("&lt;b&gt;Claude&lt;/b&gt;이(가) 업무 비서 계정에 연결하려고 합니다", page.text)
        for text in ("읽고 고칠 수", "아이디", "비밀번호", "승인", "거부", "claude.ai"):
            self.assertIn(text, page.text)
        self.assertEqual(page.headers["x-frame-options"], "DENY")
        self.assertIn("frame-ancestors 'none'", page.headers["content-security-policy"])
        self.assertIn("HttpOnly", page.headers["set-cookie"])
        self.assertIn("Secure", page.headers["set-cookie"])

    def test_o4_unknown_client_or_redirect_never_redirects(self):
        client_id = self.client_id()
        for params in (self.params("nobody"), self.params(client_id, redirect_uri="https://evil.example/cb"),
                       self.params(client_id, redirect_uri=CALLBACK + "/x"), self.params(client_id, redirect_uri=None)):
            response = self.http.get("/oauth/authorize", params=params)
            self.assertEqual(response.status_code, 400)
            self.assertNotIn("location", response.headers)

    def test_o4_bad_parameters_return_to_app(self):
        client_id = self.client_id()
        for changes, error in ((dict(code_challenge=None), "invalid_request"),
                               (dict(code_challenge_method="plain"), "invalid_request"),
                               (dict(response_type="token"), "unsupported_response_type"),
                               (dict(resource="https://other.example/mcp"), "invalid_target")):
            response = self.http.get("/oauth/authorize", params=self.params(client_id, **changes))
            self.assertEqual(response.status_code, 303, changes)
            self.assertEqual((query(response)["error"], query(response)["state"], query(response)["iss"]),
                             (error, "xyz 1&2", PUBLIC))

    def test_o4_loopback_any_port(self):
        client_id = self.client_id(uris=["http://localhost/callback", "http://127.0.0.1/callback"])
        for uri in ("http://localhost:51000/callback", "http://127.0.0.1:3118/callback"):
            response = self.exchange(client_id, self.code(client_id, redirect_uri=uri), redirect_uri=uri)
            self.assertEqual(response.status_code, 200, response.text)
        bad = self.http.get("/oauth/authorize", params=self.params(client_id, redirect_uri="http://localhost:1/other"))
        self.assertEqual(bad.status_code, 400)

    def test_o4_csrf(self):
        client_id = self.client_id()
        self.assertEqual(self.submit(self.params(client_id), csrf="0" * 64).status_code, 400)
        self.http.cookies.clear()
        response = self.http.post("/oauth/authorize", data=dict(self.params(client_id), csrf="", username="hong",
                                                                password=PASSWORD, decision="approve"))
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("location", response.headers)

    def test_o4_wrong_password_and_rate_limit(self):
        params = self.params(self.client_id())
        for _ in range(10):
            response = self.submit(params, password="wrong-password")
            self.assertEqual(response.status_code, 401)
            self.assertIn("맞지 않습니다", response.text)
            self.assertNotIn("wrong-password", response.text)
        blocked = self.submit(params)
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("시도가 너무 많습니다", blocked.text)
        self.assertEqual(self.login().status_code, 429)  # 로그인과 같은 한도

    def test_o4_deny(self):
        response = self.submit(self.params(self.client_id()), username="", password="", decision="deny")
        self.assertTrue(response.headers["location"].startswith(CALLBACK + "?"))
        self.assertEqual((query(response)["error"], query(response)["state"]), ("access_denied", "xyz 1&2"))
        self.assertNotIn("code", query(response))


class TokenTests(OAuthBase):
    def test_o5_exchange_and_o7_use(self):
        client_id = self.client_id()
        response = self.submit(self.params(client_id))
        self.assertEqual((query(response)["state"], query(response)["iss"]), ("xyz 1&2", PUBLIC))
        token = self.exchange(client_id, query(response)["code"])
        self.assertEqual(token.headers["cache-control"], "no-store")
        body = token.json()
        self.assertEqual((body["token_type"], body["expires_in"], body["scope"]), ("Bearer", 3600, "mcp"))
        self.assertIn("tools", self.mcp(body["access_token"]).json()["result"])
        self.assertEqual(self.http.get("/v1/changes", headers=auth(body["access_token"])).status_code, 401)
        self.assertEqual(self.mcp(body["refresh_token"]).status_code, 401)
        stored = (self.data / "server.sqlite3").read_bytes()
        wal = self.data / "server.sqlite3-wal"
        stored += wal.read_bytes() if wal.exists() else b""
        for secret in (body["access_token"], body["refresh_token"], query(response)["code"]):
            self.assertNotIn(secret.encode(), stored)

    def test_o5_wrong_verifier_redirect_client_and_resource(self):
        client_id, other = self.client_id(), self.client_id()
        for changes in (dict(code_verifier="w" * 50), dict(redirect_uri="https://claude.com/api/mcp/auth_callback")):
            code = self.code(client_id)
            self.assert_oauth_error(self.exchange(client_id, code, **changes), "invalid_grant")
            self.assert_oauth_error(self.exchange(client_id, code), "invalid_grant")  # 실패한 코드도 다시 못 쓴다
        code = self.code(client_id)
        self.assert_oauth_error(self.exchange(other, code), "invalid_grant")
        self.assert_oauth_error(self.exchange(client_id, code, resource="https://x.example/mcp"), "invalid_target")
        self.assert_oauth_error(self.exchange("nobody", code), "invalid_client", 401)
        self.assert_oauth_error(self.exchange(client_id, code, grant_type="client_credentials"), "unsupported_grant_type")
        self.assert_oauth_error(self.exchange(client_id, code, code_verifier=""), "invalid_request")
        self.assert_oauth_error(self.http.post("/oauth/token", json={"grant_type": "authorization_code"}), "invalid_request")
        self.assertEqual(self.ai_devices(), [])

    def test_o5_expired_code(self):
        client_id = self.client_id()
        code = self.code(client_id)
        with mock.patch("server.store.time.time", return_value=time.time() + 301):
            self.assert_oauth_error(self.exchange(client_id, code), "invalid_grant")

    def test_o5_code_reuse_revokes(self):
        client_id = self.client_id()
        code = self.code(client_id)
        access = self.exchange(client_id, code).json()["access_token"]
        self.assert_oauth_error(self.exchange(client_id, code), "invalid_grant")
        self.assertEqual(self.mcp(access).status_code, 401)
        self.assertEqual(self.ai_devices(), [])

    def test_o6_rotation_and_reuse(self):
        client_id, first = self.grant()
        second = self.refresh(client_id, first["refresh_token"]).json()
        self.assertNotEqual(second["refresh_token"], first["refresh_token"])
        self.assertEqual(self.mcp(second["access_token"]).status_code, 200)
        self.assert_oauth_error(self.refresh(self.client_id(), second["refresh_token"]), "invalid_grant")
        self.assertEqual(len(self.ai_devices()), 1)
        self.assert_oauth_error(self.refresh(client_id, first["refresh_token"]), "invalid_grant")  # 옛 토큰 재사용
        self.assert_oauth_error(self.refresh(client_id, second["refresh_token"]), "invalid_grant")
        self.assertEqual(self.mcp(second["access_token"]).status_code, 401)
        self.assertEqual(self.ai_devices(), [])

    def test_o6_expiry(self):
        client_id, tokens = self.grant()
        with mock.patch("server.store.time.time", return_value=time.time() + 3601):
            expired = self.mcp(tokens["access_token"])
            self.assertEqual(expired.status_code, 401)
            self.assertIn('error="invalid_token"', expired.headers["www-authenticate"])
            self.assertEqual(len(self.ai_devices()), 1)  # 갱신할 수 있으므로 남는다
        with mock.patch("server.store.time.time", return_value=time.time() + 31 * 86400):
            self.assert_oauth_error(self.refresh(client_id, tokens["refresh_token"]), "invalid_grant")
            self.assertEqual(self.ai_devices(), [])

    def test_o8_listed_and_revoked_by_pc(self):
        client_id, tokens = self.grant(name="ChatGPT")
        [device] = self.ai_devices()
        self.assertEqual(device["name"], "ChatGPT")
        self.assertEqual(self.http.delete(f"/v1/devices/{device['id']}", headers=auth(self.pc)).status_code, 200)
        self.assertEqual(self.mcp(tokens["access_token"]).status_code, 401)
        self.assert_oauth_error(self.refresh(client_id, tokens["refresh_token"]), "invalid_grant")
        with closing(sqlite3.connect(self.data / "server.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM oauth_grants").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM oauth_tokens").fetchone()[0], 0)

    def test_revocation_endpoint(self):
        client_id, tokens = self.grant()
        response = self.http.post("/oauth/revoke", data={"client_id": client_id, "token": tokens["refresh_token"]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.mcp(tokens["access_token"]).status_code, 401)
        self.assertEqual(self.ai_devices(), [])

    def test_o9_old_database_gains_tables(self):
        with closing(sqlite3.connect(self.data / "server.sqlite3")) as db:
            for table in ("oauth_tokens", "oauth_grants", "oauth_codes", "oauth_clients"):
                db.execute(f"DROP TABLE {table}")
        self.http = self.start()
        self.assertEqual(self.http.get("/v1/devices", headers=auth(self.pc)).status_code, 200)
        self.grant()


if __name__ == "__main__":
    unittest.main()
