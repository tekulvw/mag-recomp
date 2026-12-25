"""Movie button shapes drawn as keys (docs/native-controls.md, section 12.7); synthetic inputs only."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONTROLS = ROOT / 'src/game_controls'


class GameControlsShapesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = shutil.which('clang++') or shutil.which('g++')
        if not compiler:
            raise unittest.SkipTest('C++20 compiler required')
        cls.tmp = tempfile.TemporaryDirectory(prefix='mag-shapes-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.binaries = {}
        sources = [ROOT / 'tests/game_controls_shapes.cpp',
                   *(CONTROLS / f'mag_game_controls_{name}.cpp' for name in ('shapes', 'shape_identities', 'prompts', 'catalog')),
                   *(ROOT / f'src/{name}.cpp' for name in ('player_prompt_art', 'player_prompt_lettering', 'player_prompt_labels',
                                                           'player_prompt_labels_none', 'player_controls', 'player_sha256'))]
        for image, defines in (('v1.0', []), ('v2.12', ['-DMAG_RETAIL_V212=1'])):
            cls.binaries[image] = Path(cls.tmp.name) / f'shapes-{image}'
            subprocess.run([compiler, '-std=c++20', '-O1', '-Wall', '-Wextra', '-Werror', *defines, f'-I{ROOT / "src"}',
                            f'-I{CONTROLS}', f'-I{ROOT / "tests"}', *map(str, sources), '-o', str(cls.binaries[image])], check=True)

    def run_case(self, name):
        for image, binary in self.binaries.items():
            with self.subTest(image=image):
                result = subprocess.run([str(binary), name], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_each_images_table_is_well_formed_and_covers_the_buttons(self):
        self.run_case('table')

    def test_only_a_listed_outline_is_recognised(self):
        self.run_case('recognise')

    def test_a_key_takes_the_shapes_place_size_and_colour(self):
        self.run_case('drawing')

    def test_any_failure_leaves_the_shape_to_the_game(self):
        self.run_case('failures')

    def test_keys_are_kept_in_the_renderers_cache_within_their_share(self):
        self.run_case('cache')

    def test_labels_are_the_keys_that_work_in_each_context(self):
        self.run_case('labels')

    def test_pictures_follow_the_device_the_context_and_rebinding(self):
        self.run_case('live')

    def test_key_mouse_and_pad_art(self):
        self.run_case('art')

    def test_letters_do_not_depend_on_the_host_language(self):
        output = subprocess.run([str(self.binaries['v2.12']), 'locale'], capture_output=True, text=True)
        self.assertEqual(output.returncode, 0, output.stderr)
        if 'no decimal comma' in output.stdout:
            self.skipTest('no installed locale has a decimal comma')

    def test_the_cost_case_draws(self):
        self.run_case('cost')


if __name__ == '__main__':
    unittest.main()
