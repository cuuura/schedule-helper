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

    def test_release_probe_runs_synthetic_account_routing_on_the_same_binary(self):
        from windows_python import codex_preflight_auth_smoke

        evidence = {"routing_notifications": 1, "source_sends": 0, "model_turns": 0}
        with (TemporaryDirectory() as folder, patch.object(smoke, 'inspect_restricted_session'),
              patch.object(codex_preflight_auth_smoke, 'run', return_value=evidence) as routing):
            binary = Path(folder) / 'codex.exe'
            result = smoke.inspect_registration(binary, Path(folder), synthetic_routing=True)
            routing.assert_called_once_with(binary)
            self.assertEqual(result['synthetic_account_routing'], evidence)
            self.assertFalse(result['live_registration_verified'])
            routing.side_effect = RuntimeError('routing rejected')
            with self.assertRaisesRegex(RuntimeError, 'routing rejected'):
                smoke.inspect_registration(binary, Path(folder), synthetic_routing=True)

    def test_release_uses_same_signed_binary_for_optional_loopback_turns(self):
        from contextlib import nullcontext
        from windows_python import codex_turn_contract_smoke

        with TemporaryDirectory() as folder:
            path = Path(folder)
            binary = path / 'codex.exe'
            with (patch.object(smoke.sys, 'platform', 'win32'), patch.object(smoke, '_download', return_value=binary),
                  patch.object(smoke, '_profile', return_value=(path, {})),
                  patch.object(smoke, 'open_executable', return_value=nullcontext()),
                  patch.object(smoke, 'verify_publisher', return_value=True),
                  patch.object(smoke, '_run_cli', side_effect=[(0, [f'codex-cli {smoke.VERSION}']), (1, ['Not logged in'])]),
                  patch.object(smoke, 'inspect_registration', return_value={}),
                  patch.object(codex_turn_contract_smoke, 'run', side_effect=RuntimeError('turn rejected')) as turns):
                with self.assertRaisesRegex(RuntimeError, 'turn rejected'):
                    smoke.run(path / 'report.json', registration=True, synthetic_turns=True)
                turns.assert_called_once_with(binary)

    def test_success_is_source_free_and_distinct_from_actual_registration(self):
        with TemporaryDirectory() as folder, patch.object(smoke, 'inspect_restricted_session') as check:
            result = smoke.inspect_registration(Path(folder) / 'codex.exe', Path(folder))
            check.assert_called_once()
        self.assertEqual(result['outcome'], 'signed_out_capability_check')
        self.assertEqual((result['source_payloads_sent'], result['model_turns_requested']), (0, 0))
        self.assertFalse(result['live_registration_verified'])
