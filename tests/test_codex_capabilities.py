import copy
from collections import deque
from contextlib import nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from schedule_helper import codex_capabilities as capability
from schedule_helper._claude_process import Deadline, ProcessInterrupted


class MetadataFixture:
    def __init__(self, profile, project, *, subscribed=False, update_after_reply=True, validation=None):
        self.profile, self.project = str(profile), str(project)
        self.subscribed = subscribed
        self.update_after_reply = update_after_reply
        self.validation = validation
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
            "account/read": {"account": account},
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
        if method == "thread/settings/update":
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
            for mutation, check in (("managed", "config"), ("shell_enabled", "features")):
                evidence = copy.deepcopy(config)
                if mutation == "managed":
                    evidence["layers"][2]["config"] = {"hooks": {"fixture-private": True}}
                else:
                    evidence["config"]["features"]["shell_tool"] = True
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
