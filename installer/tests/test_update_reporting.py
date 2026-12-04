"""Metadata-only update diagnostics; synthetic paths, errors and events."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mag_installer import player_build
from mag_installer.model import InstallerError
from mag_installer.safety import Cancelled


class UpdateReportingTests(unittest.TestCase):
    def test_failed_normal_update_records_only_allowlisted_metadata(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / 'MAG'
            output.mkdir()
            logs = root / 'MAG-build/logs'
            logs.mkdir(parents=True)
            def fail(*args, **kwargs):
                kwargs['events']({'event': 'update-start', 'from_version': '0.8.0', 'to_version': '0.9.0',
                                  'message': '/private/player/token'})
                kwargs['events']({'event': 'stage-start', 'stage': 'build', 'logs': '/private/secret'})
                (logs.parent / 'build.json').write_text(json.dumps({'swap': {'phase': 'rolled-back',
                    'error': 'Bearer secret', 'to_version': '0.9.0'}}))
                raise OSError('private filename /private/player/key')
            with patch.object(player_build, '_update', side_effect=fail):
                with self.assertRaises(OSError):
                    player_build.update(root, output, root / 'cache')
            text = (logs / 'update-failure.json').read_text()
            data = json.loads(text)
            self.assertEqual(data['from_version'], '0.8.0')
            self.assertEqual(data['to_version'], '0.9.0')
            self.assertEqual(data['phase'], 'rolled-back')
            self.assertTrue(data['rollback'])
            self.assertEqual(data['error_class'], 'io')
            self.assertEqual(set(data['stage_durations_ms']), {'build'})
            for private in ('private', 'filename', 'Bearer', 'secret', 'message', 'logs'):
                self.assertNotIn(private, text)
            self.assertLessEqual(len(text), 4096)
            if os.name != 'nt':
                self.assertEqual((logs / 'update-failure.json').stat().st_mode & 0o777, 0o600)

    def test_cancellation_and_preflight_do_not_create_diagnostics(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.object(player_build, '_update', side_effect=Cancelled('/private/path')):
                with self.assertRaises(Cancelled):
                    player_build.update(root, root / 'MAG', root / 'cache')
            self.assertEqual(list(root.iterdir()), [])
            with patch.object(player_build, '_update', side_effect=OSError('/private/path')):
                with self.assertRaises(OSError):
                    player_build.update(root, root / 'MAG', root / 'cache')
            self.assertEqual(list(root.iterdir()), [])

    def test_unknown_files_and_symlinked_directories_are_preserved(self):
        from mag_installer.update_reporting import FailureRecorder
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / 'MAG'
            output.mkdir()
            logs = root / 'MAG-build/logs'
            logs.mkdir(parents=True)
            target = logs / 'update-failure.json'
            target.write_text('unknown owner')
            recorder = FailureRecorder(output)
            recorder.event({'event': 'stage-start', 'stage': 'build'})
            recorder.failed(ValueError('/private/token'))
            self.assertEqual(target.read_text(), 'unknown owner')
            target.unlink()
            logs.rmdir()
            outside = root / 'outside'
            outside.mkdir()
            logs.symlink_to(outside, target_is_directory=True)
            recorder.failed(ValueError('/private/token'))
            self.assertEqual(list(outside.iterdir()), [])

    def test_hostile_metadata_is_dropped_and_durations_are_bounded(self):
        from mag_installer.update_reporting import FailureRecorder
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / 'MAG'
            output.mkdir()
            logs = root / 'MAG-build/logs'
            logs.mkdir(parents=True)
            recorder = FailureRecorder(output)
            recorder.event({'event': 'update-start', 'from_version': '/private/path', 'to_version': 'mgd_secret'})
            recorder.event({'event': 'stage-start', 'stage': '/private/token'})
            recorder.event({'event': 'stage-start', 'stage': 'build'})
            recorder.failed(RuntimeError('Bearer private'))
            data = json.loads((logs / 'update-failure.json').read_text())
            self.assertEqual(data['from_version'], 'unknown')
            self.assertEqual(data['to_version'], 'unknown')
            self.assertEqual(set(data['stage_durations_ms']), {'build'})

    def test_recovery_failures_are_recorded_after_owned_recovery_starts(self):
        from mag_installer.update_reporting import FailureRecorder
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / 'MAG'
            output.mkdir()
            logs = root / 'MAG-build/logs'
            logs.mkdir(parents=True)
            recorder = FailureRecorder(output)
            recorder.event({'event': 'update-recovering', 'phase': 'swapping', 'message': 'secret'})
            recorder.failed(PermissionError('private filename'))
            data = json.loads((logs / 'update-failure.json').read_text())
            self.assertEqual(data['error_class'], 'acl')
            self.assertEqual(data['phase'], 'swapping')
            self.assertEqual(set(data['stage_durations_ms']), {'update-swap'})

    def test_restore_consent_arguments_are_never_ignored_or_partial(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for arguments in (
                {'expected_previous_version': '0.8.0'},
                {'restore_previous': True, 'expected_previous_version': '0.8.0'},
                {'restore_previous': True, 'expected_previous_receipt_sha256': 'a' * 64},
                {'expected_previous_version': '0.8.0', 'expected_previous_receipt_sha256': 'a' * 64},
            ):
                with self.subTest(arguments=arguments):
                    with self.assertRaisesRegex(InstallerError, 'previous-version consent'):
                        player_build.update(root, root / 'MAG', root / 'cache', **arguments)
                    self.assertEqual(list(root.iterdir()), [])

    def test_durations_are_capped_even_with_a_large_clock_jump(self):
        from mag_installer.update_reporting import FailureRecorder
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / 'MAG'
            output.mkdir()
            logs = root / 'MAG-build/logs'
            logs.mkdir(parents=True)
            with patch('mag_installer.update_reporting.time.monotonic', side_effect=[0, 0, 1e12]):
                recorder = FailureRecorder(output)
                recorder.event({'event': 'stage-start', 'stage': 'build'})
                recorder.failed(OSError('secret'))
            data = json.loads((logs / 'update-failure.json').read_text())
            self.assertEqual(data['stage_durations_ms'], {'build': 86400000})

if __name__ == '__main__':
    unittest.main()
