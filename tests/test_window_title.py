"""The engine's default window title (src/mag_window_title.h) names the retail version the build plays
and no platform, since every platform backend shares it."""
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
MAIN = ROOT / 'src' / 'main.cpp'
HEADER = ROOT / 'src' / 'mag_window_title.h'
COMPILER = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
EXPECTED = {False: 'MAG v1.0', True: 'MAG 2.12'}


class WindowTitleTest(unittest.TestCase):
    def test_main_uses_the_per_target_default(self):
        source = MAIN.read_text(encoding='utf-8')
        self.assertIn('#include "mag_window_title.h"', source)
        defaults = re.findall(r'if \(!title \|\| !\*title\) title = ([^;]*);', source)
        self.assertEqual(defaults, ['MAG_WINDOW_TITLE'])

    def test_titles_name_the_retail_version_and_no_platform(self):
        titles = re.findall(r'#define MAG_WINDOW_TITLE "([^"]*)"', HEADER.read_text(encoding='utf-8'))
        self.assertEqual(sorted(titles), sorted(EXPECTED.values()))
        for title in titles:
            for platform in ('macOS', 'Windows', 'Linux', 'Metal', 'Vulkan', 'D3D12'):
                self.assertNotIn(platform, title)

    @unittest.skipUnless(COMPILER, 'no C++ compiler')
    def test_each_target_compiles_its_own_title(self):
        with tempfile.TemporaryDirectory() as tmp:
            program = pathlib.Path(tmp) / 'title.cpp'
            program.write_text('#include "mag_window_title.h"\n#include <cstdio>\n'
                               'int main() { std::fputs(MAG_WINDOW_TITLE, stdout); }\n', encoding='utf-8')
            for v212, expected in EXPECTED.items():
                with self.subTest(v212=v212):
                    exe = pathlib.Path(tmp) / f'title-{int(v212)}{".exe" if os.name == "nt" else ""}'
                    flags = ['-DMAG_RETAIL_V212=1'] if v212 else []
                    subprocess.run([COMPILER, *flags, '-I', str(ROOT / 'src'), str(program), '-o', str(exe)],
                                   check=True)
                    shown = subprocess.run([str(exe)], check=True, capture_output=True, text=True).stdout
                    self.assertEqual(shown, expected)


if __name__ == '__main__':
    unittest.main()
