"""The retail 2.12 level check: a level that loaded without its ground is named once per match.

Synthetic: invented guest memory and paths, zero-filled guard spans; no game file is used.
"""
import json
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
COMMIT = 'c0' * 20
DISC = f'/dev_bdvd/PS3_GAME/{LEVELS}mag_synthetic_final.psarc'


class ProfileTests(unittest.TestCase):
    def test_profile_is_exact_and_rejects_changes(self):
        profile = profile_tool.load_profile()
        self.assertEqual(profile['elf_sha256'], '705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3')
        self.assertEqual(profile['manager']['ea'] + profile['manager']['block_pointer_offset'], 0x1784f38)
        self.assertEqual(profile['block'], dict(status_offset=92, loaded_mask=1, pending_mask=8))
        self.assertEqual(profile['grid']['pointer_ea'], 0x178319c)
        self.assertEqual({key: profile['manager']['ea'] + offset for key, offset in profile['request'].items()},
                         dict(accepted_offset=0x1784f44, count_offset=0x1784f40, budget_used_offset=0x1784f50,
                              budget_limit_offset=0x1784f5c))
        # The local character is found as the native controls find it.
        layout = (ROOT / 'src/game_controls/mag_game_controls_layout_v212.h').read_text(encoding='utf-8')
        for needle in ('ObjectManager = 0x01784290, ActorPoolPointer = 0x01680370', 'ObjectManagerLocalActor = 0x44',
                       'ActorPoolSlots = 0x28', 'ActorVtables[] = {0x01539278, 0x01560CB0}'):
            self.assertIn(needle, layout)
        self.assertEqual(profile['actor']['handle_ea'], 0x1784290 + 0x44)
        self.assertEqual((profile['actor']['table_ea'], profile['actor']['table_entries_offset']), (0x1680370, 0x28))
        self.assertEqual(profile['actor']['vtables'], [0x01539278, 0x01560cb0])
        self.assertFalse(profile['semantics']['guest_writes'])
        for record in ({}, dict(profile, target='retail-v1.0'), dict(profile, extra=True),
                       dict(profile, block=dict(profile['block'], loaded_mask=2)), dict(profile, guard_spans=[]),
                       dict(profile, grid=dict(profile['grid'], cell_stride=20))):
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
        for needle in ('src/v212_level_check.cpp)\n        set_property', 'MAG_V212_LEVEL_CHECK=1', 'mag_client_identity('):
            self.assertEqual(cmake.count(needle), 1, needle)
        engine = cmake[cmake.index('string(JSON MAG_V212_ENGINE_ELF'):]
        engine = engine[:engine.index('\n    endif()\n')]
        self.assertIn('MAG_V212_LEVEL_CHECK=1', engine)
        self.assertGreater(cmake.index('MAG_V212_LEVEL_CHECK=1'), cmake.index('if(MAG_RETAIL_V212)\n    target_compile_definitions'))
        main = (ROOT / 'src/main.cpp').read_text(encoding='utf-8')
        self.assertEqual(main.count('mag_v212_level_check_start();'), 1)
        self.assertIn('#ifdef MAG_V212_LEVEL_CHECK\n    /*', main)


@unittest.skipUnless(shutil.which('cmake') and shutil.which('git'), 'CMake and Git')
class ClientIdentityTests(unittest.TestCase):
    def identity(self, tree, *arguments):
        (tree / 'CMakeLists.txt').write_text(
            'cmake_minimum_required(VERSION 3.20)\nproject(identity LANGUAGES NONE)\n'
            f'include("{(ROOT / "cmake/MagRetailTarget.cmake").as_posix()}")\n'
            'mag_client_identity(version commit)\nmessage(STATUS "identity ${version} ${commit}")\n')
        with tempfile.TemporaryDirectory() as build:
            run = subprocess.run(['cmake', '-S', str(tree), '-B', build, *arguments], capture_output=True, text=True, timeout=120)
        return run.returncode, next((line.split('identity ')[1] for line in run.stdout.splitlines() if 'identity ' in line), None)

    def test_the_build_names_its_version_and_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp)
            self.assertEqual(self.identity(tree), (0, 'unknown unknown'))
            (tree / '.release-please-manifest.json').write_text('{".": "1.2.3"}')
            self.assertEqual(self.identity(tree, '-DMAG_SOURCE_REVISION=' + COMMIT), (0, '1.2.3 ' + COMMIT))
            self.assertNotEqual(self.identity(tree, '-DMAG_SOURCE_REVISION=not-a-commit')[0], 0)
            git = ['git', '-C', str(tree), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid']
            subprocess.run([*git, 'init', '-q'], check=True)
            subprocess.run([*git, 'commit', '-q', '--allow-empty', '--no-gpg-sign', '-m', 'fixture'], check=True)
            head = subprocess.run([*git, 'rev-parse', 'HEAD'], check=True, capture_output=True, text=True).stdout.strip()
            self.assertEqual(self.identity(tree), (0, '1.2.3 ' + head))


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
                        '-DMAG_CLIENT_VERSION="9.8.7"', f'-DMAG_CLIENT_COMMIT="{COMMIT}"', str(ROOT / 'src/v212_level_check.cpp'), str(ROOT / 'tests/v212_level_check_fixture.cpp'),
                        '-o', str(cls.binary)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_mode(self, mode, sizes=None):
        """(engine log lines, recorded problems, the player's message or None). `sizes`: guest path to
        the size of the file on the disc and hard disk stand-ins."""
        with tempfile.TemporaryDirectory() as tmp:
            owned, disc, hdd = (Path(tmp) / name for name in ('owned', 'disc', 'hdd'))
            for folder in (owned, disc, hdd):
                folder.mkdir()
            for guest, size in (sizes or {}).items():
                _, drive, rest = guest.split('/', 2)
                file = {'dev_bdvd': disc, 'dev_hdd0': hdd}[drive] / rest
                file.parent.mkdir(parents=True)
                with file.open('wb') as synthetic:
                    synthetic.truncate(size)  # an empty file of that size (sparse)
            result = subprocess.run([str(self.binary), mode], capture_output=True, text=True, timeout=60,
                                    env={**os.environ, 'MAG_PLAYER_OVERLAY_ROOT': str(owned), 'PS3_VFS_ROOT': str(disc),
                                         'PS3_HDD0_ROOT': str(hdd)})
            self.assertEqual(result.returncode, 0, result.stderr)
            note = owned / 'game-notice.txt'
            message = note.read_text() if note.exists() else None
            self.assertEqual([p.name for p in owned.iterdir()], ['game-notice.txt'] if message else [])
            self.assertNotIn(tmp, result.stderr + result.stdout + (message or ''))
            return result.stderr.splitlines(), result.stdout.splitlines(), message

    @staticmethod
    def facts(line):
        """A status or problem line's evidence, as {key: value}."""
        line = line.split(' Evidence: ')[-1]
        return dict(word.split('=', 1) for word in line.split() if '=' in word)

    def test_a_ready_level_is_one_line_with_the_evidence_per_match(self):
        lines, problems, message = self.run_mode('ready', {DISC: 77})
        self.assertEqual(len(lines), 2, lines)
        self.assertEqual(lines[0], '[mag-2.12] level mag_synthetic_final: ground=ready block_null=false block_status=0x00000001 '
                         'request_accepted=1 request_count=1 budget_used=1000 budget_limit=5000 grid=0x01701000 first_look_s=41 '
                         'first_camera=-20.0,130.5 first_camera_nan=false first_grid_started=1 spawn_camera=-20.0,130.5 '
                         f'spawn_camera_nan=false spawn_grid_started=1 camera_nan_looks=0 cell=64 cell_active=1 archive={DISC} '
                         f'archive_bytes=77 level_open_s=41 on_foot_s=1 first_level=true level_loads=1 source_commit={COMMIT} '
                         'version=9.8.7')
        second = self.facts(lines[1])
        self.assertEqual((second['ground'], second['block_status'], second['grid'], second['first_level']),
                         ('ready', '0x00000009', '0x00000000', 'false'))
        self.assertEqual((problems, message), ([], None))

    def test_a_block_never_found_is_told_with_neutral_advice(self):
        good = self.known_size(ADDON)
        lines, problems, message = self.run_mode('null', {ADDON: good})
        self.assertEqual(len(lines), 3, lines)
        self.assertEqual(lines[0], '-- ten seconds')
        self.assertTrue(lines[1].startswith('[mag-2.12] level mag_3fsabotage_valor_final: ground=not_found block_null=true '), lines[1])
        advice = ('Leave the match and join again; restarting MAG may help. If it keeps happening on this map, '
                  'reinstall the Escalation add-on.')
        self.assertTrue(lines[2].startswith(
            '[mag-2.12] LEVEL PROBLEM in mag_3fsabotage_valor_final: its ground and collision data (resource_blocks/physics.zrb) '
            f'was not found. The player is on foot and has not moved for 10 s. {advice} Evidence: problem=not_found block_null=true '
            'request_accepted=0 request_count=1 '), lines[2])
        self.assertIn(f' archive={ADDON} archive_bytes={good} archive_expected_bytes={good} level_open_s=51 on_foot_s=11 ', lines[2])
        # The report already names the client's version, so only the commit is recorded.
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith('mag_3fsabotage_valor_final|not_found|block_null=true|request_accepted=0|'))
        self.assertTrue(problems[0].endswith(f"|source_commit='{COMMIT}"), problems[0])
        self.assertIn("|first_camera='-20.0,130.5|first_camera_nan=false|", problems[0])
        self.assertEqual(message, "MAG couldn't load the ground for this map (mag_3fsabotage_valor_final), so your "
                         f"character couldn't move. {advice}\n")

    @staticmethod
    def known_size(guest):
        """The size the installer's DLC profile gives an add-on map (src/v212_addon_packs.h has the same)."""
        profile = json.loads((ROOT / 'profiles/retail-v2.12-dlc.json').read_text(encoding='utf-8'))
        return next(row['size'] for pack in profile['packs'].values() for row in pack['files']
                    if row['path'].endswith('/' + guest.rsplit('/', 1)[1]))

    def test_an_add_on_map_of_the_wrong_size_is_called_damaged(self):
        """Whatever kept the ground from loading, a file of the wrong size comes first."""
        good = self.known_size(ADDON)
        damaged = ("This map's files are damaged or incomplete: reinstall the Escalation add-on from a good copy of its PKG.")
        for mode, size in (('null', 321), ('refused', good - 1), ('refused', good + 1)):
            with self.subTest(mode=mode, size=size):
                lines, problems, message = self.run_mode(mode, {ADDON: size})
                self.assertIn(f'has not moved for 10 s. {damaged} Evidence: problem=', lines[2])
                self.assertNotIn('Leave the match', lines[2] + message)
                self.assertIn(f'archive_bytes={size} archive_expected_bytes={good} file_damaged=true ', lines[2])
                self.assertIn(f'|archive_bytes={size}|archive_expected_bytes={good}|file_damaged=true|', problems[0])
                self.assertEqual(message, "MAG couldn't load the ground for this map (mag_3fsabotage_valor_final), so your "
                                 f"character couldn't move. {damaged}\n")

    def test_only_a_known_wrong_size_with_missing_ground_is_called_damaged(self):
        """The right size, an unreadable size, unlisted maps and a loaded ground all stay neutral."""
        cases = (('refused', {ADDON: self.known_size(ADDON)}), ('null', {}), ('failed', {DISC: 1}), ('pending', {UPDATE: 1}),
                 ('cell-addon', {ADDON: 1}))
        for mode, sizes in cases:
            with self.subTest(mode=mode):
                lines, problems, message = self.run_mode(mode, sizes)
                problem = next(line for line in lines if 'LEVEL PROBLEM' in line)
                for text in (problem, problems[0], message):
                    self.assertNotIn('damaged', text)
                self.assertIn('Leave the match and join again', problem)
                self.assertIn('Leave the match and join again', message)
                self.assertEqual('archive_expected_bytes' in problem, mode not in ('failed', 'pending'))

    def test_a_refused_request_does_not_blame_the_file(self):
        lines, problems, message = self.run_mode('refused')
        self.assertEqual((len(lines), lines[0]), (3, '-- ten seconds'), lines)
        self.assertIn('the game refused to load its ground and collision data', lines[2])
        facts = self.facts(lines[2])
        self.assertEqual((facts['problem'], facts['request_accepted'], facts['budget_used'], facts['budget_limit'], facts['block_status']),
                         ('request_refused', '0', '4900', '5000', '0x00000000'))
        self.assertTrue(problems[0].startswith('mag_3fsabotage_valor_final|request_refused|'))
        self.assertEqual(message, "MAG couldn't load the ground for this map (mag_3fsabotage_valor_final), so your character "
                         "couldn't move. Leave the match and join again, or restart MAG.\n")

    def test_an_accepted_request_that_failed_names_the_raw_status(self):
        lines, _, message = self.run_mode('failed')
        facts = self.facts(lines[1])
        self.assertEqual((facts['problem'], facts['request_accepted'], facts['block_status'], facts['level_loads']),
                         ('load_failed', '1', '0x00000004', '2'))
        self.assertNotIn('archive_bytes', facts)  # the file is not on the stand-in disc
        self.assertIn('reinstall MAG.', message)

    def test_a_read_still_in_flight_and_a_stale_count_have_their_own_names(self):
        lines, _, message = self.run_mode('pending')
        self.assertIn('is still loading.', lines[1])
        self.assertEqual(self.facts(lines[1])['problem'], 'still_loading')
        self.assertIn('reinstall MAG.', message)  # a 2.12 file no add-on pack lists
        lines, _, message = self.run_mode('skipped')
        facts = self.facts(lines[1])
        self.assertEqual((facts['problem'], facts['request_count']), ('request_skipped', '2'))
        self.assertNotIn('reinstall', message)

    def test_a_slow_load_that_finishes_is_no_problem(self):
        lines, problems, message = self.run_mode('slow-load')
        self.assertEqual((len(lines), problems, message), (1, [], None))
        facts = self.facts(lines[0])
        self.assertEqual((facts['ground'], facts['on_foot_s']), ('ready', '9'))

    def test_ground_that_arrives_after_all_is_told_from_a_failed_load(self):
        lines, problems, message = self.run_mode('late')
        self.assertEqual(lines[2:], ['-- ground', '[mag-2.12] level mag_synthetic_final: ground=ready LATE on_foot_s=31 level_open_s=71'])
        self.assertEqual((len(problems), problems[1]), (2, 'late'))
        self.assertIsNone(message)  # the player could move in the end

    def test_a_player_who_moves_has_no_problem(self):
        lines, problems, message = self.run_mode('moving')
        self.assertEqual((len(lines), problems, message), (3, [], None), lines)
        self.assertIn('ground=load_failed', lines[0])
        self.assertEqual(lines[1], '-- ground')
        self.assertIn('ground=ready LATE', lines[2])

    def test_an_inactive_cell_under_the_player_is_a_problem_of_its_own(self):
        lines, problems, message = self.run_mode('cell')
        self.assertIn('its ground is loaded, but the collision grid cell under the player is not active', lines[1])
        self.assertIn('Leave the match and join again, or restart MAG.', lines[1])
        self.assertNotIn('reinstall', lines[1])
        facts = self.facts(lines[1])
        self.assertEqual((facts['problem'], facts['cell'], facts['cell_active'], facts['spawn_grid_started'], facts['spawn_camera']),
                         ('cell_inactive', '64', '0', '0', '0.0,0.0'))
        self.assertEqual((lines[2], len(lines), problems[1], message), ('-- next cell', 4, 'late', None))

    def test_a_nan_camera_is_named(self):
        lines, problems, message = self.run_mode('nan-camera')
        self.assertIn('stopped following the camera (NaN camera)', lines[1])
        facts = self.facts(lines[1])
        self.assertEqual((facts['problem'], facts['first_camera'], facts['first_camera_nan'], facts['spawn_camera'], facts['spawn_camera_nan']),
                         ('nan_camera', 'nan,nan', 'true', 'nan,nan', 'true'))
        self.assertEqual((facts['first_look_s'], facts['camera_nan_looks']), ('61', '14'))
        self.assertIn("|first_camera='nan,nan|first_camera_nan=true|", problems[0])
        self.assertNotIn('reinstall', message)

    def test_a_nan_camera_that_recovers_before_the_spawn_is_still_seen(self):
        lines, problems, message = self.run_mode('nan-recovers')
        self.assertEqual((len(lines), problems, message), (1, [], None))
        facts = self.facts(lines[0])
        self.assertEqual((facts['ground'], facts['first_camera_nan'], facts['spawn_camera_nan'], facts['spawn_camera'], facts['camera_nan_looks']),
                         ('ready', 'true', 'false', '-20.0,130.5', '3'))

    def test_the_last_levels_grid_is_not_taken_for_the_new_one(self):
        lines, _, _ = self.run_mode('old-grid')
        facts = self.facts(lines[1])
        self.assertEqual((facts['first_camera'], facts['first_grid_started'], facts['camera_nan_looks'], facts['spawn_grid_started']),
                         ('0.0,0.0', '0', '0', '1'))

    def test_a_player_outside_the_grid_is_on_its_edge(self):
        lines, problems, message = self.run_mode('cell-edge')
        self.assertEqual((self.facts(lines[0])['ground'], self.facts(lines[0])['cell'], problems, message), ('ready', '9', [], None))

    def test_anything_implausible_is_said_once_and_never_a_problem(self):
        lines, problems, message = self.run_mode('implausible')
        self.assertEqual((problems, message), ([], None))
        spoils = ('handle', 'vtable', 'own', 'table', 'body', 'position', 'size', 'side', 'cells', 'odd-cells', 'grid', 'block',
                  'block-high')
        self.assertEqual(lines[0::2], ['-- ' + name for name in spoils])
        for name, line in zip(spoils, lines[1::2]):
            with self.subTest(name=name):
                facts = self.facts(line)
                self.assertEqual(facts['ground'], 'unreadable')
                self.assertEqual(facts.get('block') == 'unreadable', name.startswith('block'))
                self.assertEqual(facts['grid'] == 'unreadable', name == 'grid')
                self.assertEqual(facts.get('position') == 'unreadable', name in spoils[:6])

    def test_nothing_is_claimed_off_foot(self):
        self.assertEqual(self.run_mode('off-foot'), ([], [], None))

    def test_an_unreported_archive_is_still_a_problem(self):
        lines, problems, message = self.run_mode('unknown-file')
        self.assertIn('LEVEL PROBLEM in unknown level', lines[1])
        self.assertIn(f' archive=unknown source_commit={COMMIT} version=9.8.7', lines[1])
        self.assertTrue(problems[0].startswith('|not_found|'))
        self.assertIn("for this map, so your character couldn't move.", message)

    def test_another_image_installs_nothing(self):
        for mode in ('wrong-image', 'no-memory'):
            with self.subTest(mode=mode):
                self.assertEqual(self.run_mode(mode), (
                    ['[mag-2.12] level check off: the loaded image is not the profiled 2.12 engine'], [], None))


if __name__ == '__main__':
    unittest.main()
