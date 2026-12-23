"""Retail 2.12 add-on packs: the launch log names the entitlements the game will be granted.

Synthetic: the folders hold empty stand-in files with the packs' names; no game file is used.
"""
from pathlib import Path
import json
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HEADER = ROOT / 'src/v212_addon_packs.h'
USRDIR = 'game/BCUS98110/USRDIR'

PROGRAM = r'''#include "v212_addon_packs.h"
#include <cstdio>
int main(int argc, char** argv) {
    for (const auto& line : mag::v212_addon_report(mag::v212_addon_status(argv[1]))) std::printf("%s\n", line.c_str());
}
'''


def header_packs():
    """The (name, content ID, licence, {map: size}) rows the header lists."""
    text = HEADER.read_text(encoding='utf-8')
    rows = re.findall(r'\{"(\w+)", "([\w-]+)", "([\w.]+)",\s*\{([^}]*)\},\s*\{([\d, ]+)\}\}', text)
    return [(name, content_id, licence, dict(zip(re.findall(r'"([\w.]+)"', maps), map(int, sizes.split(',')))))
            for name, content_id, licence, maps, sizes in rows]


class V212AddonPackTableTests(unittest.TestCase):
    def test_table_matches_the_installer_dlc_profile(self):
        """Each pack's licence and maps are the ones the installer copies for it."""
        profile = json.loads((ROOT / 'profiles/retail-v2.12-dlc.json').read_text(encoding='utf-8'))
        rows = header_packs()
        self.assertEqual({row[1] for row in rows}, {pack['content_id'] for pack in profile['packs'].values()})
        for name, content_id, licence, maps in rows:
            pack = next(p for p in profile['packs'].values() if p['content_id'] == content_id)
            files = {row['path']: row['size'] for row in pack['files']}
            self.assertEqual({p for p in files if p.startswith('USRDIR/edat/')}, {'USRDIR/edat/' + licence}, name)
            self.assertEqual({p.rsplit('/', 1)[1]: size for p, size in files.items()
                              if p.startswith('USRDIR/run/mag/ps3/levels/')}, maps, name)


@unittest.skipUnless(shutil.which('clang++') or shutil.which('g++'), 'C++ compiler required')
class V212AddonPackReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.binary = Path(cls.tmp.name) / 'report'
        source = Path(cls.tmp.name) / 'report.cpp'
        source.write_text(PROGRAM)
        compiler = shutil.which('clang++') or shutil.which('g++')
        subprocess.run([compiler, '-std=c++17', '-I', str(ROOT / 'src'), str(source), '-o', str(cls.binary)],
                       check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def report(self, hdd):
        return subprocess.run([str(self.binary), str(hdd)], check=True, capture_output=True, text=True).stdout.splitlines()

    @staticmethod
    def install(hdd, name, licence=True, maps=None):
        _, _, edat, all_maps = next(row for row in header_packs() if row[0] == name)
        usrdir = hdd / USRDIR
        (usrdir / 'edat').mkdir(parents=True, exist_ok=True)
        (usrdir / 'run/mag/ps3/levels').mkdir(parents=True, exist_ok=True)
        if licence:
            (usrdir / 'edat' / edat).write_bytes(b'synthetic licence')
        for level in all_maps if maps is None else maps:
            with (usrdir / 'run/mag/ps3/levels' / level).open('wb') as synthetic:
                synthetic.truncate(all_maps[level])  # an empty file of the original's size (sparse)

    def test_no_packs_grant_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            hdd = Path(tmp)
            (hdd / USRDIR / 'edat').mkdir(parents=True)
            (hdd / USRDIR / 'edat/gear_pack_1.edat').write_bytes(b'base game licence, not an add-on pack')
            lines = self.report(hdd)
        self.assertEqual(lines, [
            'add-on Interdiction (UP9000-BCUS98110_00-MAGPOWERPACK0001): not installed; no entitlement, '
            'so the game locks its mode',
            'add-on Escalation (UP9000-BCUS98110_00-MAGPOWERPACK0002): not installed; no entitlement, '
            'so the game locks its mode',
            'add-on entitlements granted: none'])

    def test_each_installed_pack_is_granted_alone(self):
        for name, other in (('Interdiction', 'Escalation'), ('Escalation', 'Interdiction')):
            with self.subTest(pack=name), tempfile.TemporaryDirectory() as tmp:
                self.install(Path(tmp), name)
                lines = self.report(Path(tmp))
                granted = next(line for line in lines if line.startswith('add-on ' + name))
                self.assertIn('installed; entitlement granted (licence edat/power_pack_', granted)
                self.assertIn('not installed; no entitlement',
                              next(line for line in lines if line.startswith('add-on ' + other)))
                self.assertEqual(lines[-1], 'add-on entitlements granted: ' + name)

    def test_both_packs(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.install(Path(tmp), 'Interdiction')
            self.install(Path(tmp), 'Escalation')
            self.assertEqual(self.report(Path(tmp))[-1], 'add-on entitlements granted: Interdiction, Escalation')

    def test_licence_without_maps_is_reported_incomplete(self):
        """The failure a missing map causes after the game admits the player is named at launch."""
        with tempfile.TemporaryDirectory() as tmp:
            self.install(Path(tmp), 'Escalation', maps=['mag_3fsabotage_raven_final.psarc'])
            lines = self.report(Path(tmp))
        line = next(line for line in lines if line.startswith('add-on Escalation'))
        self.assertIn('INCOMPLETE', line)
        self.assertIn('mag_3f_sabotage_sver_final.psarc, mag_3fsabotage_valor_final.psarc', line)
        self.assertNotIn('mag_3fsabotage_raven_final.psarc', line)
        self.assertEqual(lines[-1], 'add-on entitlements granted: Escalation')

    def test_a_map_of_another_size_is_named_with_both_sizes(self):
        """A truncated or different map loads without its ground, so the launch log says so first."""
        with tempfile.TemporaryDirectory() as tmp:
            self.install(Path(tmp), 'Escalation')
            self.install(Path(tmp), 'Interdiction')
            level = Path(tmp) / USRDIR / 'run/mag/ps3/levels/mag_3fsabotage_valor_final.psarc'
            level.write_bytes(b'truncated')
            lines = self.report(Path(tmp))
        size = next(row for row in header_packs() if row[0] == 'Escalation')[3][level.name]
        self.assertEqual(lines[1], 'add-on Escalation (UP9000-BCUS98110_00-MAGPOWERPACK0002): WRONG MAP FILES; its entitlement '
                         f'is granted, but {level.name} is 9 bytes, expected {size}. The files are damaged, incomplete or a '
                         'different version, and the mode may load without working ground. Add the pack again with the MAG '
                         'installer, from a good copy of its PKG.')
        self.assertIn('installed; entitlement granted', lines[0])
        self.assertEqual(lines[-1], 'add-on entitlements granted: Interdiction, Escalation')

    def test_maps_without_licence_are_not_owned(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.install(Path(tmp), 'Interdiction', licence=False)
            lines = self.report(Path(tmp))
        line = next(line for line in lines if line.startswith('add-on Interdiction'))
        self.assertIn('not installed; no entitlement', line)
        self.assertIn('its maps are present, but its licence edat/power_pack_1.edat is not', line)
        self.assertEqual(lines[-1], 'add-on entitlements granted: none')

    def test_a_folder_named_like_the_licence_is_not_a_licence(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.install(Path(tmp), 'Escalation', licence=False)
            (Path(tmp) / USRDIR / 'edat/power_pack_2.edat').mkdir()
            self.assertEqual(self.report(Path(tmp))[-1], 'add-on entitlements granted: none')


if __name__ == '__main__':
    unittest.main()
