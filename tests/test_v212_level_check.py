"""The retail 2.12 level check: a level that loaded without its ground is named once per match.

Synthetic: invented guest memory and paths, zero-filled guard spans; no game file is used.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import v212_level_check_profile as profile_tool

LEVELS = 'USRDIR/run/mag/ps3/levels/'
ADDON = f'/dev_hdd0/game/BCUS98110/{LEVELS}mag_3fsabotage_valor_final.psarc'
UPDATE = f'/dev_hdd0/game/BCUS98110/{LEVELS}mag_synthetic_final.psarc'
DISC = f'/dev_bdvd/PS3_GAME/{LEVELS}mag_synthetic_final.psarc'


class ProfileTests(unittest.TestCase):
    def test_profile_is_exact_and_rejects_changes(self):
        profile = profile_tool.load_profile()
        self.assertEqual(profile['elf_sha256'], '705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3')
        self.assertEqual(profile['manager']['ea'] + profile['manager']['block_pointer_offset'], 0x1784f38)
        self.assertEqual(profile['block'], dict(status_offset=92, loaded_mask=1, pending_mask=8))
        self.assertFalse(profile['semantics']['guest_writes'])
        for record in ({}, dict(profile, target='retail-v1.0'), dict(profile, extra=True),
                       dict(profile, block=dict(profile['block'], loaded_mask=2)), dict(profile, guard_spans=[])):
            with self.subTest(record=list(record)[:2]), self.assertRaises(ValueError):
                profile_tool.validate_profile(record)

    def test_another_image_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / 'wrong.elf'
            image.write_bytes(b'synthetic, not an engine image')
            with self.assertRaisesRegex(ValueError, 'ELF identity'):
                profile_tool.verify_engine(image)

    def test_only_the_212_engine_builds_the_check(self):
        """v1.0 stays inert: neither the source nor the call is in its build."""
        cmake = (ROOT / 'CMakeLists.txt').read_text(encoding='utf-8')
        for needle in ('src/v212_level_check.cpp)\n        set_property', 'MAG_V212_LEVEL_CHECK=1'):
            self.assertEqual(cmake.count(needle), 1, needle)
        engine = cmake[cmake.index('string(JSON MAG_V212_ENGINE_ELF'):]
        engine = engine[:engine.index('\n    endif()\n')]
        self.assertIn('MAG_V212_LEVEL_CHECK=1', engine)
        self.assertGreater(cmake.index('MAG_V212_LEVEL_CHECK=1'), cmake.index('if(MAG_RETAIL_V212)\n    target_compile_definitions'))
        main = (ROOT / 'src/main.cpp').read_text(encoding='utf-8')
        self.assertEqual(main.count('mag_v212_level_check_start();'), 1)
        self.assertIn('#ifdef MAG_V212_LEVEL_CHECK\n    /*', main)


@unittest.skipIf(os.name == 'nt' or not shutil.which('c++'), 'POSIX fixture with a C++ compiler')
class LevelCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        out = Path(cls.tmp.name)
        # The fixture's guest memory is zero at every guard span.
        profile = profile_tool.load_profile()
        header = profile_tool.guard_header(profile)
        for span in profile['guard_spans']:
            header = header.replace(span['fnv64'], f"{profile_tool.fnv64(bytes(span['length'])):016x}")
        (out / 'mag_v212_level_check_profile.h').write_text(header)
        cls.binary = out / 'fixture'
        subprocess.run(['c++', '-std=c++20', '-Wall', '-Wextra', '-Werror', '-pthread', '-I', str(out), '-I', str(ROOT / 'src'),
                        str(ROOT / 'src/v212_level_check.cpp'), str(ROOT / 'tests/v212_level_check_fixture.cpp'),
                        '-o', str(cls.binary)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_mode(self, mode):
        """(engine log lines, recorded problems, the player's message or None)."""
        with tempfile.TemporaryDirectory() as owned:
            result = subprocess.run([str(self.binary), mode], capture_output=True, text=True, timeout=60,
                                    env={**os.environ, 'MAG_PLAYER_OVERLAY_ROOT': owned})
            self.assertEqual(result.returncode, 0, result.stderr)
            note = Path(owned) / 'game-notice.txt'
            message = note.read_text() if note.exists() else None
            self.assertEqual([p.name for p in Path(owned).iterdir()], ['game-notice.txt'] if message else [])
            return result.stderr.splitlines(), result.stdout.splitlines(), message

    def test_a_loaded_level_is_one_short_line_per_match(self):
        lines, problems, message = self.run_mode('loaded')
        self.assertEqual(lines, ['[mag-2.12] level mag_synthetic_final: ground and collision loaded',
                                 '[mag-2.12] level mag_3fsabotage_valor_final: ground and collision loaded'])
        self.assertEqual((problems, message), ([], None))

    def test_a_block_never_found_names_the_add_on(self):
        lines, problems, message = self.run_mode('null')
        self.assertEqual(lines, ['-- nine seconds',
            '[mag-2.12] LEVEL PROBLEM in mag_3fsabotage_valor_final: its ground and collision data '
            '(resource_blocks/physics.zrb) was not found in the level, so the player cannot move or land. '
            f'Level archive: {ADDON} (from the Escalation add-on). The file is probably damaged, incomplete or a '
            'different version. Reinstall the Escalation add-on with the MAG installer, from a good copy of its PKG.'])
        self.assertEqual(problems, [f'mag_3fsabotage_valor_final|{ADDON}|not_found'])
        self.assertEqual(message, "This map's files are damaged or incomplete, so your character could not move "
                         '(mag_3fsabotage_valor_final). Reinstall the Escalation add-on with the MAG installer, from a '
                         'good copy of its PKG.\n')

    def test_a_failed_disc_level_says_to_reinstall_mag(self):
        lines, problems, message = self.run_mode('failed')
        self.assertEqual(len(lines), 2, lines)
        self.assertEqual(lines[0], '-- nine seconds')
        for part in ('failed to load, so', f'Level archive: {DISC} (from the game disc)',
                     'Reinstall MAG with the MAG installer, from a good copy of the game disc.'):
            self.assertIn(part, lines[1])
        self.assertEqual(problems, [f'mag_synthetic_final|{DISC}|load_failed'])
        self.assertIn('Reinstall MAG', message)

    def test_a_load_still_pending_is_reported_only_after_a_minute(self):
        lines, problems, _ = self.run_mode('pending')
        self.assertEqual(len(lines), 2, lines)
        self.assertEqual(lines[0], '-- fifty-nine seconds')
        self.assertIn('is still loading a minute after the player spawned', lines[1])
        self.assertIn(f'{UPDATE} (from the 2.12 game data)', lines[1])
        self.assertEqual(problems, [f'mag_synthetic_final|{UPDATE}|still_loading'])

    def test_a_slow_load_that_finishes_is_no_problem(self):
        self.assertEqual(self.run_mode('slow-load'),
                         (['[mag-2.12] level mag_synthetic_final: ground and collision loaded'], [], None))

    def test_nothing_is_claimed_off_foot_or_from_unreadable_memory(self):
        for mode in ('off-foot', 'unreadable'):
            with self.subTest(mode=mode):
                self.assertEqual(self.run_mode(mode), ([], [], None))

    def test_an_unreported_archive_is_still_a_problem(self):
        lines, problems, message = self.run_mode('unknown-file')
        self.assertIn('LEVEL PROBLEM in unknown level', lines[0])
        self.assertIn('Level archive: unknown. The file', lines[0])
        self.assertEqual(problems, ['||not_found'])
        self.assertIn('could not move. Reinstall MAG', message)

    def test_another_image_installs_nothing(self):
        for mode in ('wrong-image', 'no-memory'):
            with self.subTest(mode=mode):
                self.assertEqual(self.run_mode(mode), (
                    ['[mag-2.12] level check off: the loaded image is not the profiled 2.12 engine'], [], None))


if __name__ == '__main__':
    unittest.main()
