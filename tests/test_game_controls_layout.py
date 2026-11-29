"""The game controls adapter's guest layout table (src/game_controls/mag_game_controls_layout*.h)."""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTROLS = ROOT / 'src/game_controls'
# A guest code or data address of the v1.0 engine image: the adapter's fixed objects, vtables,
# descriptors and entries all lie in 0x00010000..0x02FFFFFF.
GUEST_ADDRESS = re.compile(r'\b0x0[0-2][0-9A-Fa-f]{6}\b')


class GameControlsLayout(unittest.TestCase):
    def test_v1_addresses_live_only_in_the_v1_table(self):
        found = {}
        for path in sorted(CONTROLS.iterdir()):
            if path.suffix not in ('.h', '.cpp') or path.name == 'mag_game_controls_layout_v1.h':
                continue
            hits = GUEST_ADDRESS.findall(path.read_text())
            if hits:
                found[path.name] = hits
        self.assertEqual(found, {})
        self.assertGreater(len(GUEST_ADDRESS.findall((CONTROLS / 'mag_game_controls_layout_v1.h').read_text())), 40)

    def test_documented_fixed_objects_match_the_table(self):
        table = (CONTROLS / 'mag_game_controls_layout_v1.h').read_text()
        spec = (ROOT / 'docs/native-controls.md').read_text()
        for name, address in (('ObjectManager', '0x01FB3D90'), ('ActorPoolPointer', '0x01D39078'),
                              ('InputManager', '0x01FB8E60'), ('UiManager', '0x01FB82C0'),
                              ('PauseState', '0x01DC8100'), ('ProcessingState', '0x01DB3B18')):
            with self.subTest(name=name):
                self.assertIn(f'{name} = {address}', table)
                self.assertIn(f'`{address}`', spec)

    @unittest.skipUnless(shutil.which('c++'), 'C++ compiler required')
    def test_selector_refuses_an_image_without_a_qualified_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            unit = Path(tmp) / 'unit.cpp'
            unit.write_text('#include "mag_game_controls_guest.h"\nint main() { return int(mag_guest::InputManager != 0); }\n')
            base = ['c++', '-std=c++20', '-fsyntax-only', f'-I{ROOT / "src"}', f'-I{CONTROLS}', str(unit)]
            self.assertEqual(subprocess.run(base, capture_output=True).returncode, 0)
            refused = subprocess.run(base + ['-DMAG_RETAIL_V212=1'], capture_output=True, text=True)
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn('no qualified retail 2.12 guest layout', refused.stderr)


if __name__ == '__main__':
    unittest.main()
