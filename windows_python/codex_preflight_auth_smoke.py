"""Replay Codex's authenticated startup notification with synthetic loopback data."""

import argparse
from base64 import urlsafe_b64encode
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import file_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from schedule_helper import codex_capabilities as capability
from schedule_helper._claude_process import Deadline
from schedule_helper._windows_signer import verify_publisher
from .codex_turn_contract_smoke import _SHA256

_ACCOUNT = "synthetic-account"
_TOKEN = "synthetic-invalid-bearer"


def _seed_profile(profile):
    def encode(value):
        return urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")

    header = encode({"alg": "none", "typ": "JWT"})
    claims = encode({"email": "fixture@example.invalid", "https://api.openai.com/auth": {
        "chatgpt_plan_type": "plus", "chatgpt_user_id": "fixture-user", "chatgpt_account_id": _ACCOUNT,
    }})
    (profile / "auth.json").write_text(json.dumps({
        "auth_mode": "chatgpt", "OPENAI_API_KEY": None, "last_refresh": datetime.now(timezone.utc).isoformat(),
        "tokens": {"id_token": f"{header}.{claims}.Zml4dHVyZQ", "account_id": _ACCOUNT,
                   "access_token": _TOKEN, "refresh_token": "synthetic-invalid-refresh"},
    }), encoding="utf-8")


class _RoutingResponder(BaseHTTPRequestHandler):
    def log_message(self, *unused):
        pass

    def do_GET(self):
        if not self.path.endswith("/accounts/check") or self.headers.get("Authorization") != f"Bearer {_TOKEN}":
            self.send_error(404)
            return
        self.server.routing_requests += 1
        data = json.dumps({"accounts": [{"id": _ACCOUNT, "workspace_backend_origin": "https://chatgpt.com",
                                        "account_routing_override": "NO_CONSTRAINT"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        self.server.unexpected_posts += 1
        self.send_error(405)


def run(binary):
    with binary.open("rb") as blob:
        assert file_digest(blob, "sha256").hexdigest() == _SHA256.get(sys.platform), "Unexpected CLI release or platform"
    with TemporaryDirectory(prefix="codex-routing-smoke-") as temporary, \
            ThreadingHTTPServer(("127.0.0.1", 0), _RoutingResponder) as backend:
        root = Path(temporary)
        profile = root / "disposable-profile"
        profile.mkdir()
        _seed_profile(profile)
        backend.routing_requests = backend.unexpected_posts = 0
        worker = Thread(target=backend.serve_forever, daemon=True)
        worker.start()

        original_config = capability._requested_config
        original_environment = capability._environment
        original_pipe = capability.CliProcess
        methods, notices = [], []

        def config():
            settings = original_config()
            settings.update(cli_auth_credentials_store="file",
                            chatgpt_base_url=f"http://127.0.0.1:{backend.server_port}/backend-api")
            return settings

        def environment(work, home):
            env = original_environment(work, home)
            env.update(HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1",
                       ALL_PROXY="http://127.0.0.1:1", NO_PROXY="127.0.0.1")
            return env

        @contextmanager
        def pipe(*args, **kwargs):
            with original_pipe(*args, **kwargs) as child:
                send, read = child.send, child.read

                def send_checked(raw):
                    if raw is not None:
                        method = json.loads(raw).get("method")
                        assert method != "turn/start"
                        methods.append(method)
                    return send(raw)

                def read_checked():
                    raw = read()
                    if raw is not None and json.loads(raw).get("method") == "account/updated":
                        notices.append("account/updated")
                    return raw

                child.send, child.read = send_checked, read_checked
                yield child

        try:
            if sys.platform == "win32":
                signer_home = root / "signer-home"
                signer_home.mkdir()
                assert verify_publisher(binary, "OpenAI OpCo, LLC", signer_home,
                                        environment(signer_home, profile), Deadline(30, None))
            with (patch.object(capability, "_requested_config", config),
                  patch.object(capability, "_environment", environment),
                  patch.object(capability, "CliProcess", pipe)):
                capability.inspect_restricted_session(binary, profile, root, Deadline(45, None),
                                                      require_subscription=True)
            assert "account/read" in methods and "thread/settings/update" in methods and notices
            assert backend.routing_requests and backend.unexpected_posts == 0
            print(json.dumps({"cli_version": capability.SUPPORTED_VERSION, "synthetic_preflight_verified": True,
                              "routing_notifications": len(notices), "model_turns": 0, "source_sends": 0}))
        finally:
            backend.shutdown()
            worker.join()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--binary", required=True, type=lambda value: Path(value).resolve(strict=True))
    run(cli.parse_args().binary)
