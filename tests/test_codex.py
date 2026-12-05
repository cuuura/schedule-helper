import os
from pathlib import Path
import unittest
from unittest.mock import patch

from schedule_helper import codex
from schedule_helper._claude_process import Deadline


class CodexStatusTests(unittest.TestCase):
    def test_subscription_probe_uses_only_fixed_metadata_commands(self):
        binary = Path("codex.exe")
        with patch.object(codex, "_run", side_effect=[
            (0, ["codex-cli 0.172.0"]),
            (0, ["Logged in using ChatGPT"]),
        ]) as proc:
            result = codex._read_status(binary, "sample", Deadline(2, None))
        self.assertTrue(result.subscription)
        self.assertFalse(result.analysis_available)
        self.assertEqual(result.version, "0.172.0")
        self.assertEqual([call.args[1] for call in proc.call_args_list], [["--version"], ["login", "status"]])

    def test_key_based_authorization_does_not_count_as_subscription(self):
        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "synthetic", "CODEX_API_KEY": "synthetic"}),
            patch.object(codex, "_run", side_effect=[
                (0, ["codex-cli 0.172.0"]),
                (0, ["Logged in using an API key: synthetic"]),
            ]) as proc,
        ):
            result = codex._read_status(Path("codex.exe"), "sample", Deadline(2, None))
        self.assertFalse(result.subscription)
        self.assertFalse(result.analysis_available)
        self.assertNotIn("synthetic", result.message)
        self.assertNotIn("OPENAI_API_KEY", proc.call_args.args[3])
        self.assertNotIn("CODEX_API_KEY", proc.call_args.args[3])


if __name__ == "__main__":
    unittest.main()
