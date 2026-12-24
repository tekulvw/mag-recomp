"""Picture prompts drawn from textures (docs/native-controls.md, section 12.5); synthetic inputs only."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONTROLS = ROOT / 'src/game_controls'


class GameControlsIconsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = shutil.which('clang++') or shutil.which('g++')
        if not compiler:
            raise unittest.SkipTest('C++20 compiler required')
        cls.tmp = tempfile.TemporaryDirectory(prefix='mag-icons-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.binaries = {}
        sources = [ROOT / 'tests/game_controls_icons.cpp',
                   *(CONTROLS / f'mag_game_controls_{name}.cpp' for name in ('icons', 'prompts', 'catalog')),
                   *(ROOT / f'src/{name}.cpp' for name in ('player_prompt_art', 'player_prompt_lettering', 'player_prompt_image',
                                                           'player_prompt_labels', 'player_prompt_labels_none', 'player_controls',
                                                           'player_sha256'))]
        for image, defines in (('v1.0', []), ('v2.12', ['-DMAG_RETAIL_V212=1'])):
            cls.binaries[image] = Path(cls.tmp.name) / f'icons-{image}'
            subprocess.run([compiler, '-std=c++20', '-O1', '-Wall', '-Wextra', '-Werror', *defines, f'-I{ROOT / "src"}',
                            f'-I{CONTROLS}', f'-I{ROOT / "tests"}', *map(str, sources), '-o', str(cls.binaries[image])], check=True)

    def run_case(self, name):
        for image, binary in self.binaries.items():
            with self.subTest(image=image):
                result = subprocess.run([str(binary), name], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_icons_are_recognised_by_layout_and_identity_only(self):
        self.run_case('identity')

    def test_art_becomes_the_texture_the_game_expects(self):
        self.run_case('image')

    def test_keys_show_for_keyboard_in_each_size_and_switch_back(self):
        self.run_case('pictures')

    def test_each_picture_names_the_key_that_works_under_any_layout(self):
        self.run_case('keys')


if __name__ == '__main__':
    unittest.main()
