import copy
from collections import deque
from contextlib import nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from schedule_helper import codex_capabilities as capability
from schedule_helper._claude_process import Deadline, ProcessInterrupted


class MetadataFixture:
    def __init__(self, profile, project, *, subscribed=False, update_after_reply=True, validation=None,
                 routing_event=None, routing_after_reply=False):
        self.profile, self.project = str(profile), str(project)
        self.subscribed = subscribed
        self.update_after_reply = update_after_reply
        self.validation = validation
        self.routing_event = routing_event
        self.routing_after_reply = routing_after_reply
        self.frames, self.closed = [], False
        self.output = deque()

    def send(self, data):
        if data is None:
            self.closed = True
            return
        frame = json.loads(data)
        method = frame["method"]
        self.frames.append(method)
        if method == "initialized":
            return
        settings = capability._requested_config()
        profile = {"id": settings["default_permissions"], "extends": None}
        sandbox = {"type": "readOnly", "networkAccess": False}
        policy = {"cwd": self.project, "modelProvider": "openai", "approvalPolicy": "never",
                  "activePermissionProfile": profile, "disabledPluginIds": []}
        account = {"type": "chatgpt", "planType": "plus", "email": "fixture-private"} if self.subscribed else None
        results = {
            "initialize": {"codexHome": self.profile},
            "account/read": {"account": account, "requiresOpenaiAuth": True},
            "configRequirements/read": {"requirements": None},
            "config/read": {"config": settings, "layers": [
                {"name": {"type": "sessionFlags"}, "config": settings},
                {"name": {"type": "user", "file": str(Path(self.profile) / "config.toml")}, "config": {}},
            ]},
            "experimentalFeature/list": {"data": [{"name": key, "enabled": False} for key in settings["features"]],
                                         "nextCursor": None},
            "thread/start": dict(policy, thread={"id": "thread-one", "ephemeral": True, "turns": []},
                                 runtimeWorkspaceRoots=[], instructionSources=[], sandbox=sandbox),
            "mcpServerStatus/list": {"data": [], "nextCursor": None},
            "hooks/list": {"data": [{"cwd": self.project, "hooks": [], "errors": [], "warnings": []}]},
            "plugin/installed": {"marketplaces": [], "marketplaceLoadErrors": []},
            "thread/settings/update": {},
        }
        result = {"id": frame["id"], "result": results[method]}
        if method == "account/read" and self.routing_event is not None:
            self.output.extend((result, self.routing_event) if self.routing_after_reply else (self.routing_event, result))
        elif method == "thread/settings/update":
            snapshot = dict(policy, sandboxPolicy=sandbox, environments=[], summary="detailed")
            thread = "thread-one" if self.validation != "wrong_thread" else "thread-other"
            event = {"method": "thread/settings/updated", "params": {"threadId": thread, "threadSettings": snapshot}}
            self.output.extend((result, event) if self.update_after_reply else (event, result))
        else:
            self.output.append(result)

    def read(self):
        return json.dumps(self.output.popleft()).encode() if self.output else None

    def wait(self):
        return 0


class CodexCapabilityTests(TestCase):
    def test_native_workspace_routing_notice_does_not_replace_account_reply(self):
        event = {"method": "account/updated", "params": {"authMode": "chatgpt", "planType": "plus",
                                                       "reason": "workspaceRoutingReady"}}
        for after in (False, True):
            with self.subTest(after=after), TemporaryDirectory() as location:
                work = Path(location)
                profile = work / "profile"
                profile.mkdir()
                pipe = MetadataFixture(profile, work / "empty-project", subscribed=True, routing_event=event,
                                       routing_after_reply=after)
                with patch.object(capability, "CliProcess", return_value=nullcontext(pipe)):
                    capability.inspect_restricted_session(Path("codex.exe"), profile, work, Deadline(3, None),
                                                          require_subscription=True)
                self.assertTrue(pipe.closed)
                self.assertIn("thread/start", pipe.frames)
                self.assertNotIn("turn/start", pipe.frames)

    def test_unexpected_account_notification_cannot_hand_off_a_session(self):
        valid = {"authMode": "chatgpt", "planType": "plus", "reason": "workspaceRoutingReady"}
        for params in (dict(valid, authMode="apiKey"), dict(valid, reason=None), dict(valid, planType="pro")):
            with self.subTest(params=params), TemporaryDirectory() as location:
                work = Path(location)
                profile = work / "profile"
                profile.mkdir()
                pipe = MetadataFixture(profile, work / "empty-project", subscribed=True, routing_after_reply=True,
                                       routing_event={"method": "account/updated", "params": params})
                with patch.object(capability, "CliProcess", return_value=nullcontext(pipe)), \
                        self.assertRaises(ProcessInterrupted):
                    with capability.restricted_session(Path("codex.exe"), profile, work, Deadline(3, None),
                                                       require_subscription=True, handoff=True):
                        self.fail("An unexpected account update must stop the preflight")
                self.assertNotIn("thread/start", pipe.frames)
                self.assertNotIn("turn/start", pipe.frames)

    def test_preflight_rpc_failures_report_an_allowlisted_stage_without_reply_data(self):
        errors = (
            ("initialize", "protocol_initialize", b"not-json private-path\n"),
            ("account/read", "protocol_account", b'{"id":1,"error":{"message":"private-token"}}\n'),
            ("configRequirements/read", "protocol_requirements", b'{"id":4,"result":{}}\n'),
            ("config/read", "protocol_config", b'{"id":1,"result":[]}\n'),
            ("experimentalFeature/list", "protocol_features", b'{"id":1,"method":"private-hook"}\n'),
            ("thread/start", "protocol_thread", b'{"id":1,"error":{"data":"private-thread"}}\n'),
            ("mcpServerStatus/list", "protocol_mcp", b'{"id":true,"result":{}}\n'),
            ("hooks/list", "protocol_hooks", b'{"id":1,"result":null}\n'),
            ("plugin/installed", "protocol_plugins", b'{"id":1,"result":false}\n'),
            ("thread/settings/update", "protocol_snapshot", b'{"id":1,"result":"private-configuration"}\n'),
        )
        for method, check, reply in errors:
            with self.subTest(method=method):
                pipe = Mock()
                pipe.read.return_value = reply
                with self.assertRaises(ProcessInterrupted) as failure:
                    capability._Metadata(pipe).request(method)
                self.assertEqual(failure.exception.code, "isolation")
                self.assertEqual(failure.exception.isolation_check, check)
                self.assertNotIn("private", str(failure.exception))

    def test_registration_preflight_protocol_error_does_not_handoff_the_session(self):
        with TemporaryDirectory() as temporary:
            work = Path(temporary)
            profile = work / "profile"
            profile.mkdir()
            fixture = MetadataFixture(profile, work / "empty-project", subscribed=True)
            read = fixture.read

            def corrupt_thread_reply():
                if fixture.frames[-1] == "thread/start":
                    return b'{"id":6,"result":{"thread":"private-thread"}}\n'
                return read()

            with (patch.object(fixture, "read", side_effect=corrupt_thread_reply),
                  patch.object(capability, "CliProcess", return_value=nullcontext(fixture)),
                  self.assertRaises(ProcessInterrupted) as failure):
                with capability.restricted_session(Path("codex.exe"), profile, work, Deadline(3, None),
                                                   require_subscription=True, handoff=True):
                    self.fail("The malformed response handed off an unchecked session")
            self.assertEqual(failure.exception.isolation_check, "protocol_thread")
            self.assertTrue(failure.exception.subscription_verified)
            self.assertNotIn("turn/start", fixture.frames)

    def test_rejects_managed_layer_and_missing_enforced_shell_flag(self):
        with TemporaryDirectory() as temporary:
            profile = Path(temporary)
            settings = capability._requested_config()
            layers = [{"name": {"type": "sessionFlags"}, "config": settings},
                      {"name": {"type": "user", "file": str(profile / "config.toml")}, "config": {}},
                      {"name": {"type": "system"}, "config": {}}]
            config = {"config": copy.deepcopy(settings), "layers": copy.deepcopy(layers)}
            capability._verify_config(config, profile)
            bundled = copy.deepcopy(config)
            bundled["layers"][2]["config"] = {"plugins": {}, "marketplaces": {}}
            capability._verify_config(bundled, profile)
            for mutation, check in (("managed", "config"), ("shell_tool", "features"), ("code_mode_host", "features")):
                evidence = copy.deepcopy(config)
                if mutation == "managed":
                    evidence["layers"][2]["config"] = {"hooks": {"fixture-private": True}}
                else:
                    evidence["config"]["features"][mutation] = True
                with self.subTest(mutation=mutation), self.assertRaises(ProcessInterrupted) as failure:
                    capability._verify_config(evidence, profile)
                self.assertEqual(failure.exception.code, "isolation")
                self.assertEqual(failure.exception.isolation_check, check)

    def test_source_free_checks_close_after_same_thread_snapshot_in_either_order(self):
        for order in (True, False):
            with self.subTest(update_after_reply=order), TemporaryDirectory() as temporary:
                work = Path(temporary)
                profile = work / "profile"
                profile.mkdir()
                pipe = MetadataFixture(profile, work / "empty-project", update_after_reply=order)
                with patch.object(capability, "CliProcess", return_value=nullcontext(pipe)) as start:
                    capability.inspect_restricted_session(Path("codex.exe"), profile, work, Deadline(3, None))
                self.assertTrue(pipe.closed)
                self.assertEqual(pipe.frames[-1], "thread/settings/update")
                self.assertNotIn("turn/start", pipe.frames)
                self.assertIn('cli_auth_credentials_store="keyring"', start.call_args.args[0])

    def test_wrong_thread_snapshot_prevents_handoff_for_subscribed_profile(self):
        with TemporaryDirectory() as temporary:
            work = Path(temporary)
            profile = work / "profile"
            profile.mkdir()
            fixture = MetadataFixture(profile, work / "empty-project", subscribed=True, validation="wrong_thread")
            with patch.object(capability, "CliProcess", return_value=nullcontext(fixture)), \
                    self.assertRaises(ProcessInterrupted) as error:
                with capability.restricted_session(Path("codex.exe"), profile, work, Deadline(3, None),
                                                   require_subscription=True, handoff=True):
                    self.fail("A mismatched snapshot handed off an unchecked session")
            self.assertEqual(error.exception.code, "isolation")
            self.assertEqual(error.exception.isolation_check, "filesystem")
            self.assertIs(error.exception.subscription_verified, True)
            self.assertNotIn("turn/start", fixture.frames)
