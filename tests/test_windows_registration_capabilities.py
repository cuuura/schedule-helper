"""Release QA uses the same native preflight as registration, in a disposable profile."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from windows_python import codex_metadata_smoke as smoke


class WindowsRegistrationCapabilitiesTests(TestCase):
    def test_inspects_only_a_new_profile_and_propagates_rejection(self):
        with TemporaryDirectory() as folder:
            binary = Path(folder) / 'codex.exe'

            def inspect(path, profile, work, deadline):
                self.assertEqual(path, binary)
                self.assertTrue(profile.is_dir())
                self.assertTrue(work.is_dir())
                self.assertEqual(list(profile.iterdir()), [])
                raise ValueError('capability profile rejected')

            with patch.object(smoke, 'inspect_restricted_session', side_effect=inspect):
                with self.assertRaisesRegex(ValueError, 'capability profile rejected'):
                    smoke.inspect_registration(binary, Path(folder))

    def test_success_is_source_free_and_distinct_from_actual_registration(self):
        with TemporaryDirectory() as folder, patch.object(smoke, 'inspect_restricted_session') as check:
            result = smoke.inspect_registration(Path(folder) / 'codex.exe', Path(folder))
            check.assert_called_once()
        self.assertEqual(result['outcome'], 'signed_out_capability_check')
        self.assertEqual((result['source_payloads_sent'], result['model_turns_requested']), (0, 0))
        self.assertFalse(result['live_registration_verified'])
