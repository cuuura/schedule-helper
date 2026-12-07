"""Run the official Codex turn protocol against a loopback synthetic responder."""

import argparse
from base64 import b64decode
from hashlib import file_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import zlib

from schedule_helper import codex_registration as adapter
from schedule_helper._claude_process import CliProcess, Deadline
from schedule_helper._windows_signer import verify_publisher
from schedule_helper.codex import _installed_version
from schedule_helper.codex_capabilities import SUPPORTED_VERSION, _Metadata, _cli_overrides, _environment, _requested_config

_SHA256 = {
    "linux": "3ad531ae35b6619a9a6545d8d337aefb6efe9a63c7595da813a2c1e837944c1f",
    "win32": "943ad74573ce3d54e8d052600ce1a43e2aeeba8b9622743915ec4505c94409c4",
}
_MODEL = "gpt-6.2-sol"
_SOURCE = "1학기 예비수강신청 안내 2027년 1월 28일부터 1월 29일까지임 등록해줘"
_SCHEDULE = {"period_start": "2027-01-28", "period_end": "2027-01-29",
             "period_evidence": "2027년 1월 28일부터 1월 29일까지"}
_METADATA_FIXTURES = {
    "moderation": ("turn/moderationMetadata", {"openai_chatgpt_moderation_metadata": {"presentation": "inline"}}),
    "moderation_clear": ("turn/moderationMetadata", {"openai_chatgpt_moderation_metadata": {
        "final_answer_moderation": {"item_id": "msg_fixture", "moderated": False}}}),
    "moderation_blocked": ("turn/moderationMetadata", {"openai_chatgpt_moderation_metadata": {
        "final_answer_moderation": {"item_id": "msg_fixture", "moderated": True}}}),
    "verification": ("model/verification", {"openai_verification_recommendation": ["trusted_access_for_cyber"]}),
    "buffering": ("model/safetyBuffering/updated", {"type": "safety_buffering", "use_cases": ["fixture"],
                                                   "reasons": ["fixture"]}),
}


def _png():
    def chunk(kind, data):
        return struct.pack("!I", len(data)) + kind + data + struct.pack("!I", zlib.crc32(kind + data))

    width, height = 160, 90
    header = struct.pack("!2I5B", width, height, 8, 2, 0, 0, 0)
    raster = (b"\x00" + b"\xff\xff\xff" * width) * height
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raster)) + chunk(b"IEND", b"")


def _answer_stream(name):
    receipt = adapter._fixture_wire_receipt(json.dumps({"tasks": [{
        "title": "1학기 예비수강신청", "due_date": None, "date_status": "none", "date_evidence": None,
        "schedule": _SCHEDULE,
    }]}, ensure_ascii=False))
    item = {"type": "message", "role": "assistant", "id": "msg_fixture", "phase": "final_answer"}
    metadata = _METADATA_FIXTURES.get(name)
    events = (
        {"type": "response.created", "response": {"id": "resp_fixture"}},
        *([{"type": "response.metadata", "response_id": "resp_fixture", "sequence_number": 1,
            "metadata": metadata[1]}] if metadata else []),
        {"type": "response.output_item.added", "item": dict(item, content=[])},
        {"type": "response.output_text.delta", "item_id": item["id"], "output_index": 0, "content_index": 0,
         "delta": receipt},
        {"type": "response.output_item.done", "item": dict(item, content=[{"type": "output_text", "text": receipt}])},
        {"type": "response.completed", "response": {"id": "resp_fixture", "usage": {
            "input_tokens": 500, "input_tokens_details": None, "output_tokens": 100,
            "output_tokens_details": None, "total_tokens": 600,
        }}},
    )
    return "".join(f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
                   for event in events).encode()


class _Responder(BaseHTTPRequestHandler):
    def log_message(self, *unused):
        pass

    def _reply(self, code, content_type, data):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._reply(200, "application/json", b'{"object":"list","data":[]}')

    def do_POST(self):
        length = self.headers.get("Content-Length", "")
        if (self.path != "/v1/responses" or "Authorization" in self.headers or "Content-Encoding" in self.headers
                or not length.isdecimal() or not 0 < int(length) <= 1024 * 1024):
            self.send_error(400)
            return
        payload = json.loads(self.rfile.read(int(length)))
        self.server.payloads.append(payload)
        if self.server.reconnect and len(self.server.payloads) == 1:
            self._reply(503, "application/json", b'{"error":{"message":"fixture 503","type":"server_error"}}')
            return
        self._reply(200, "text/event-stream", _answer_stream(self.server.scenario))


def _thread(process, project, config):
    metadata = _Metadata(process)
    metadata.request("initialize", {"clientInfo": {"name": "schedule-helper-turn-smoke", "version": "1"},
                                    "capabilities": {"experimentalApi": True}})
    metadata.send({"method": "initialized"})
    assert metadata.request("account/read", {"refreshToken": False})["account"] is None
    flags = metadata.request("experimentalFeature/list", {})
    assert any(feature["name"] == "code_mode_host" and feature["enabled"] is False for feature in flags["data"])
    process.verified_code_mode_host_disabled = True
    response = metadata.request("thread/start", {
        "cwd": str(project), "modelProvider": "fixture", "model": _MODEL, "ephemeral": True,
        "approvalPolicy": "never", "permissions": config["default_permissions"], "runtimeWorkspaceRoots": [],
        "environments": [], "dynamicTools": [], "selectedCapabilityRoots": [],
        "baseInstructions": adapter._REGISTRATION_INSTRUCTIONS,
    })
    assert response["thread"]["ephemeral"] and response["thread"]["turns"] == []
    assert response["runtimeWorkspaceRoots"] == [] and response["instructionSources"] == []
    assert response["approvalPolicy"] == "never"
    thread = response["thread"]["id"]
    metadata.notifications.clear()
    metadata.request("thread/settings/update", {"threadId": thread, "environments": [], "summary": "detailed"})
    snapshot = next((event for event in metadata.notifications if event["method"] == "thread/settings/updated"), None)
    if snapshot is None:
        snapshot = metadata.read(check="protocol_snapshot")
    assert snapshot["method"] == "thread/settings/updated" and snapshot["params"]["threadId"] == thread
    assert snapshot["params"]["threadSettings"]["environments"] == []
    return thread, metadata.serial + 1


def _case(binary, path, name):
    profile, project = path / "profile", path / "project"
    profile.mkdir(parents=True)
    project.mkdir()
    image = _png() if name == "image" else None
    images = (("image/png", image),) if image else ()
    with ThreadingHTTPServer(("127.0.0.1", 0), _Responder) as server:
        server.payloads = []
        server.scenario = name
        server.reconnect = name == "reconnect"
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            env = _environment(path, profile)
            env.update(HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1",
                       ALL_PROXY="http://127.0.0.1:1", NO_PROXY="127.0.0.1")
            config = _requested_config()
            config["model_provider"] = "fixture"
            config["model_providers"] = {"fixture": {
                "name": "Loopback fixture", "base_url": f"http://127.0.0.1:{server.server_port}/v1",
                "wire_api": "responses", "requires_openai_auth": False, "request_max_retries": 0,
                "stream_max_retries": int(server.reconnect), "supports_websockets": False,
            }}
            command = [str(binary), "app-server", "--listen", "stdio://", "--strict-config",
                       *_cli_overrides(config)]
            deadline = Deadline(30, None)
            source_attempts = []
            observed = []
            disabled_host_notices = []
            outcome = "receipt_parsed"
            with CliProcess(command, str(binary), str(project), env, deadline) as process:
                thread, identifier = _thread(process, project, config)
                metadata = _METADATA_FIXTURES.get(name)
                read = process.read

                def capture():
                    raw = read()
                    if raw is not None:
                        frame = json.loads(raw)
                        method = frame.get("method")
                        if metadata is not None and method == metadata[0]:
                            observed.append(name)
                        if method == "warning" and frame.get("params") == {
                            "threadId": thread, "message": adapter._DISABLED_CODE_MODE_WARNING,
                        }:
                            disabled_host_notices.append(1)
                    return raw

                process.read = capture
                try:
                    raw = adapter._read_source_receipt(
                        adapter._JsonLines(process, deadline), thread, identifier, adapter._input_parts(_SOURCE, images),
                        lambda: None, lambda: source_attempts.append(1),
                    )
                except adapter.CodexRegistrationError as failure:
                    if name != "moderation_blocked" or failure.isolation_check != "response_moderation":
                        raise
                    outcome = "moderation_blocked"
                else:
                    assert name != "moderation_blocked", "A moderated answer was accepted"
                    assert adapter.parse_saved_receipt(raw)["tasks"][0]["schedule"] == _SCHEDULE
            assert source_attempts == [1]
            assert disabled_host_notices == [1], "Expected the verified native Code Mode disabled notice"
            if name in _METADATA_FIXTURES:
                assert observed == [name], "Expected native display-only notification"
            assert len(server.payloads) == (2 if server.reconnect else 1)
            for payload in server.payloads:
                assert payload.get("tools", []) == []
                output_format = payload["text"]["format"]
                assert output_format["strict"] is True and output_format["schema"] == adapter._receipt_schema()
                content = [part for item in payload["input"] if item.get("role") == "user"
                           for part in item.get("content", [])]
                assert sum(part.get("text") == _SOURCE for part in content) == 1
                image_parts = [part for part in content if part["type"] == "input_image"]
                assert len(image_parts) == len(images)
                if image:
                    mime, encoded = image_parts[0]["image_url"].split(",", 1)
                    assert mime == "data:image/png;base64" and b64decode(encoded, validate=True) == image
            return {"scenario": name, "turn_starts": len(source_attempts), "loopback_requests": len(server.payloads),
                    "tool_declarations": 0, "disabled_host_notices": len(disabled_host_notices), "routine": outcome}
        finally:
            server.shutdown()
            worker.join()


def run(binary, scenarios=None):
    with binary.open("rb") as data:
        assert file_digest(data, "sha256").hexdigest() == _SHA256.get(sys.platform), "Unexpected CLI release or platform"
    with TemporaryDirectory(prefix="codex-local-turn-") as temporary:
        root = Path(temporary)
        profile = root / "signed-out"
        profile.mkdir()
        env = _environment(root, profile)
        if os.name == "nt":
            assert verify_publisher(binary, "OpenAI OpCo, LLC", root, env, Deadline(120, None))
        assert _installed_version(binary, root, env, Deadline(15, None)) == SUPPORTED_VERSION
        cases = [_case(binary, root / name, name) for name in (scenarios or ("text", "image", "reconnect", *_METADATA_FIXTURES))]
    print(json.dumps({"cli_version": SUPPORTED_VERSION, "provider": "loopback_synthetic", "cases": cases}))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--binary", required=True, type=lambda value: Path(value).resolve(strict=True))
    cli.add_argument("--scenario", action="append", choices=("text", "image", "reconnect", *_METADATA_FIXTURES))
    options = cli.parse_args()
    run(options.binary, options.scenario)
