import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from schedule_helper import claude


class ClaudeWorkDirectoryTests(unittest.TestCase):
    def inventory(self, cwd):
        return dict(cwd=str(cwd), tools=[], mcp_servers=[], skills=[], plugins=[],
                    apiKeySource="none", permissionMode="dontAsk")

    def test_cli_can_report_canonical_spelling_of_our_work_directory(self):
        # Windows can supply a short TEMP name while the native CLI reports its long name.
        with tempfile.TemporaryDirectory() as tmp:
            canonical = str(Path(tmp) / "Long directory" / "session")
            work = str(Path(tmp) / "LONGDI~1" / "session")
            with patch.object(claude.os.path, "realpath", return_value=canonical) as resolve:
                claude._check_inventory(self.inventory(canonical), work)
            resolve.assert_called_once_with(work, strict=True)

    def test_unrelated_reported_path_is_never_resolved(self):
        with tempfile.TemporaryDirectory() as work:
            with patch.object(claude.os.path, "realpath", return_value=work) as resolve:
                for reported in (str(Path(work).parent), r"\\\\untrusted.invalid\share\session", ""):
                    with self.subTest(reported=reported), self.assertRaises(claude.ClaudeError) as failure:
                        claude._check_inventory(self.inventory(reported), work)
                    self.assertEqual(failure.exception.code, "isolation")
            self.assertTrue(all(call.args == (work,) for call in resolve.call_args_list))
