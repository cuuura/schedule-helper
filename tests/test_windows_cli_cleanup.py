"""Measure the production Windows Job boundary and cleanup with a synthetic CLI."""
import os
import sys
import tempfile
import unittest
from threading import Event
from time import monotonic

from schedule_helper._claude_process import CliProcess, Deadline, ProcessInterrupted


FIXTURE = """
import subprocess, sys, time
try:
    child = subprocess.Popen([sys.executable, '-I', '-S', '-c', 'pass'])
except OSError:
    print('child-blocked', flush=True)
else:
    child.wait()
    print('child-started', flush=True)
time.sleep(60)
"""


@unittest.skipUnless(os.name == "nt", "Windows Job handle semantics")
class WindowsCliCleanupTests(unittest.TestCase):
    def test_no_child_or_surviving_cli_after_cancel_or_timeout(self):
        import _winapi

        for reason in ("cancelled", "timeout"):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as folder:
                cancel = Event()
                deadline = Deadline(15, cancel)
                with self.assertRaises(ProcessInterrupted) as raised:
                    with CliProcess([sys.executable, "-I", "-S", "-c", FIXTURE],
                                    sys.executable, folder, os.environ.copy(), deadline) as cli:
                        self.assertEqual(cli.read().strip(), b"child-blocked")
                        handle = cli.process._handle
                        self.assertEqual(_winapi.WaitForSingleObject(handle, 0), _winapi.WAIT_TIMEOUT)
                        if reason == "cancelled":
                            cancel.set()
                        else:
                            deadline.end = monotonic() + 0.1
                        cli.read()
                self.assertEqual(raised.exception.code, reason)
                self.assertEqual(_winapi.WaitForSingleObject(handle, 0), _winapi.WAIT_OBJECT_0)
