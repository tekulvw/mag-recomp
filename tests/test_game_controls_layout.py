"""The game controls adapter's guest layout tables (src/game_controls/mag_game_controls_layout*.h)."""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTROLS = ROOT / 'src/game_controls'
# A guest code or data address of an engine image: the adapter's fixed objects, vtables,
# descriptors and entries all lie in 0x00010000..0x02FFFFFF.
GUEST_ADDRESS = re.compile(r'\b0x0[0-2][0-9A-Fa-f]{6}\b')
TABLES = ('mag_game_controls_layout_v1.h', 'mag_game_controls_layout_v212.h')


class GameControlsLayout(unittest.TestCase):
    def test_guest_addresses_live_only_in_the_layout_tables(self):
        found = {}
        for path in sorted(CONTROLS.iterdir()):
            if path.suffix not in ('.h', '.cpp') or path.name in TABLES:
                continue
            hits = GUEST_ADDRESS.findall(path.read_text())
            if hits:
                found[path.name] = hits
        self.assertEqual(found, {})
        for table in TABLES:
            self.assertGreater(len(GUEST_ADDRESS.findall((CONTROLS / table).read_text())), 25, table)

    def test_documented_fixed_objects_match_the_tables(self):
        spec = (ROOT / 'docs/native-controls.md').read_text()
        for table, objects in (
                ('mag_game_controls_layout_v1.h', (('ObjectManager', '0x01FB3D90'), ('ActorPoolPointer', '0x01D39078'),
                                                   ('InputManager', '0x01FB8E60'), ('UiManager', '0x01FB82C0'),
                                                   ('PauseState', '0x01DC8100'), ('ProcessingState', '0x01DB3B18'))),
                ('mag_game_controls_layout_v212.h', (('ObjectManager', '0x01784290'), ('ActorPoolPointer', '0x01680370'),
                                                     ('InputManager', '0x01789360'), ('PauseState', '0x0171F110'),
                                                     ('ProcessingState', '0x01705F20'),
                                                     ('AppStatePointer', '0x0171CA80'),
                                                     ('AppStateMachineVtable', '0x01557828')))):
            text = (CONTROLS / table).read_text()
            for name, address in objects:
                with self.subTest(table=table, name=name):
                    self.assertIn(f'{name} = {address}', text)
                    self.assertIn(f'`{address}`', spec)

    def test_the_two_tables_share_no_image_address(self):
        v1, v212 = (set(GUEST_ADDRESS.findall((CONTROLS / table).read_text())) for table in TABLES)
        self.assertFalse(v1 & v212)

    @unittest.skipUnless(shutil.which('c++'), 'C++ compiler required')
    def test_the_selector_picks_the_table_of_the_image_being_built(self):
        with tempfile.TemporaryDirectory() as tmp:
            unit = Path(tmp) / 'unit.cpp'
            unit.write_text('#include "mag_game_controls_guest.h"\n'
                            'static_assert(mag_guest::InputManager == EXPECTED);\nint main() {}\n')
            base = ['c++', '-std=c++20', '-fsyntax-only', f'-I{ROOT / "src"}', f'-I{CONTROLS}', str(unit)]
            v1 = subprocess.run(base + ['-DEXPECTED=0x01FB8E60'], capture_output=True, text=True)
            self.assertEqual(v1.returncode, 0, v1.stderr)
            v212 = subprocess.run(base + ['-DMAG_RETAIL_V212=1', '-DEXPECTED=0x01789360'], capture_output=True, text=True)
            self.assertEqual(v212.returncode, 0, v212.stderr)

    @unittest.skipUnless(shutil.which('c++'), 'C++ compiler required')
    def test_v212_guest_readers_on_a_synthetic_guest(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / 'guest_v212'
            sources = [ROOT / 'tests/game_controls_guest_v212.cpp', CONTROLS / 'mag_game_controls_guest.cpp',
                       CONTROLS / 'mag_game_controls_catalog.cpp']
            subprocess.run(['c++', '-std=c++20', '-Wall', '-Wextra', '-Werror', '-DMAG_RETAIL_V212=1',
                            f'-I{ROOT / "src"}', f'-I{CONTROLS}', *map(str, sources), '-o', str(binary)], check=True)
            result = subprocess.run([str(binary)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
