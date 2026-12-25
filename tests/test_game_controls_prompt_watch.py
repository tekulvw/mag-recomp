"""When the picture prompts read their labels again (docs/native-controls.md, section 12.5); synthetic inputs only."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONTROLS = ROOT / 'src/game_controls'


class GameControlsPromptWatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = shutil.which('clang++') or shutil.which('g++')
        if not compiler:
            raise unittest.SkipTest('C++20 compiler required')
        cls.tmp = tempfile.TemporaryDirectory(prefix='mag-prompt-watch-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.binaries = {}
        sources = [ROOT / 'tests/game_controls_prompt_watch.cpp',
                   *(CONTROLS / f'mag_game_controls_{name}.cpp' for name in ('icons', 'shapes', 'shape_identities', 'prompts', 'catalog')),
                   *(ROOT / f'src/{name}.cpp' for name in ('player_prompt_art', 'player_prompt_lettering', 'player_prompt_image',
                                                           'player_prompt_labels', 'player_prompt_labels_none', 'player_controls',
                                                           'player_sha256'))]
        for image, defines in (('v1.0', []), ('v2.12', ['-DMAG_RETAIL_V212=1'])):
            cls.binaries[image] = Path(cls.tmp.name) / f'watch-{image}'
            subprocess.run([compiler, '-std=c++20', '-O2', '-Wall', '-Wextra', '-Werror', *defines, f'-I{ROOT / "src"}',
                            f'-I{CONTROLS}', *map(str, sources), '-o', str(cls.binaries[image])], check=True)

    def run_case(self, name):
        for image, binary in self.binaries.items():
            with self.subTest(image=image):
                result = subprocess.run([str(binary), name], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_every_change_is_read_once(self):
        self.run_case('timing')

    def test_no_label_is_out_of_date_while_none_is_read(self):
        self.run_case('stale')

    def test_the_labels_are_not_read_at_every_call(self):
        self.run_case('cost')


if __name__ == '__main__':
    unittest.main()
