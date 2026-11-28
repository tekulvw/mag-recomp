"""Synthetic fixed-duration movie diagnostics; never run a native game."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import v212_boot_probe as boot
from tests import test_v212_boot_probe as fixtures


class FullIntroTests(unittest.TestCase):
    def fixture(self):
        fixture = fixtures.InputValidationTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.receipt.update(image_name='mage_g', movie_playback=True,
            elf_sha256=fixture.manifest['images']['mage_g']['elf_sha256'])
        fixture.binary.with_suffix('.receipt.json').write_text(json.dumps(fixture.receipt))
        return fixture

    def probe(self, fixture, **kwargs):
        return boot.probe(fixture.binary, fixture.root/'mage_g.elf', 'mage_g', fixture.disc,
            fixture.hdd, fixture.settings, fixture.root/'intro', **kwargs)

    def test_default_lifecycle_cap_stays_sixty_and_explicit_cap_is_bounded(self):
        with tempfile.TemporaryDirectory() as td:
            for index, kwargs in enumerate([dict(seconds=61), dict(seconds=True),
                    dict(seconds=120, max_seconds=True), dict(seconds=120, max_seconds=120.0),
                    dict(seconds=120, max_seconds=121), dict(seconds=1, max_seconds=0),
                    dict(seconds=121, max_seconds=120), dict(seconds=float('nan'), max_seconds=120)]):
                output = Path(td)/str(index)
                with self.subTest(kwargs=kwargs), patch.object(boot.subprocess, 'Popen') as spawn:
                    with self.assertRaises(ValueError):
                        boot.run_owned([sys.executable], {}, output, **kwargs)
                    spawn.assert_not_called()
                self.assertFalse(output.exists())

    def test_explicit_lifecycle_cap_accepts_fixed120_without_launching(self):
        with tempfile.TemporaryDirectory() as td:
            def fresh_output(output):
                output.mkdir()
                return output
            with patch.object(boot, 'fresh_output', side_effect=fresh_output), \
                    patch.object(boot.subprocess, 'Popen', side_effect=OSError('synthetic stop before spawn')) as spawn:
                result = boot.run_owned([sys.executable], {}, Path(td)/'output', 120, max_seconds=120)
            spawn.assert_called_once()
            self.assertEqual(result['deadline_seconds'], 120)
            self.assertTrue(result['headless']); self.assertEqual(result['input'], 'none')
            self.assertIn('synthetic stop before spawn', result['errors'][0])

    def test_contradictory_intro_arguments_reject_before_input_or_ports_or_process(self):
        root = Path('/unused-synthetic-full-intro')
        cases = [dict(full_intro=True), dict(full_intro=True, movies=True, seconds=60),
            dict(full_intro=True, movies=True, seconds=True), dict(full_intro=1, movies=True),
            dict(full_intro=True, movies=True, seconds=121), dict(seconds=61),
            dict(full_intro=True, movies=True, seconds=float('nan'))]
        with patch.object(boot, 'validate_inputs') as inputs, \
                patch.object(boot, 'ClosedLoopback') as ports, patch.object(boot, 'run_owned') as run:
            for kwargs in cases:
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    boot.probe(root/'binary', root/'image.elf', 'mage_g', root/'disc', root/'hdd',
                        root/'settings', root/'output', **kwargs)
            with self.assertRaises(ValueError):
                boot.probe(root/'binary', root/'image.elf', 'EBOOT', root/'disc', root/'hdd',
                    root/'settings', root/'output', full_intro=True, movies=True)
            inputs.assert_not_called(); ports.assert_not_called(); run.assert_not_called()

    def test_full_intro_requires_actual_source_capture_guard_before_reservations(self):
        fixture = self.fixture()
        with patch.object(boot, 'ClosedLoopback') as ports, patch.object(boot, 'run_owned') as run:
            with self.assertRaisesRegex(ValueError, 'movie picture capture'):
                self.probe(fixture, full_intro=True, movies=True)
            ports.assert_not_called(); run.assert_not_called()

    def test_full_intro_is_fixed120_headless_no_input_with_existing_offline_environment(self):
        fixture = self.fixture()
        calls = []

        def capture(command, env, output, seconds, identity, **kwargs):
            calls.append((env, seconds, identity, kwargs))
            output.mkdir()
            return dict(identity, exit_code=88, errors=[], reaped=True,
                group_cleanup_verified=True, deadline_seconds=seconds)

        # Source-bound capture/nonlocal checks use original-source-specific
        # tests; this fixture contains only synthetic input and executable text.
        with patch.object(boot, 'validate_v212_lift_extensions'), \
                patch('tools.provenance.validate_v212_lift_extensions'), \
                patch.object(boot, 'run_owned', side_effect=capture):
            result = self.probe(fixture, full_intro=True, movies=True)
        env, seconds, identity, options = calls[0]
        self.assertEqual(seconds, 120); self.assertEqual(options, dict(max_seconds=120))
        self.assertTrue(result['full_intro']); self.assertTrue(result['movies'])
        self.assertTrue(result['reservations_released'])
        self.assertEqual(result['input_changes_after_run'], [])
        self.assertEqual(env['PS3RECOMP_METAL_HEADLESS'], '1')
        self.assertEqual(env['PAD_NO_KEYBOARD'], '1')
        self.assertNotIn('PS3_NET_ONLINE', env)
        self.assertNotIn('PAD_SCRIPT', env)
        for name in ('SAIL_TIMED_THX', 'SAIL_ATRAC_AUDIO', 'GCM_CHECKED_REF'):
            self.assertEqual(env['PS3RECOMP_'+name], '1')

    def test_ordinary_movie_probe_keeps_existing_duration_and_does_not_raise_cap(self):
        fixture = self.fixture()

        def capture(command, env, output, seconds, identity, **kwargs):
            self.assertEqual(seconds, 15)
            self.assertEqual(kwargs, {})
            output.mkdir()
            return dict(identity, exit_code=88, errors=[])

        with patch.object(boot, 'validate_v212_lift_extensions'), \
                patch('tools.provenance.validate_v212_lift_extensions'), \
                patch.object(boot, 'run_owned', side_effect=capture):
            result = self.probe(fixture, movies=True)
        self.assertFalse(result['full_intro'])

    def test_cli_full_intro_requires_explicit_mode_and_passes_no_visible_input_options(self):
        arguments = ['--binary', 'binary', '--elf', 'mage_g.elf', '--image', 'mage_g',
            '--disc-root', 'disc', '--hdd-root', 'hdd', '--settings-receipt', 'settings',
            '--output', 'output', '--movies', '--full-intro']
        captured = dict(pid=1, owned_process_group=1, exit_code=0, timed_out=False,
            log_limit_reached=False, reaped=True, elapsed_seconds=0, errors=[])
        with patch.object(sys, 'argv', ['v212_boot_probe.py']+arguments), \
                patch.object(boot, 'probe', return_value=captured) as run, patch('builtins.print'):
            self.assertEqual(boot.main(), 0)
        self.assertEqual(run.call_args.kwargs, dict(full_intro=True))
        self.assertIsNone(run.call_args.args[7])
        self.assertTrue(run.call_args.args[10])


if __name__ == '__main__':
    unittest.main()
