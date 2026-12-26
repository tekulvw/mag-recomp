"""Go back uses the saved graphics choices, even when the window has unsaved changes."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest

SRC = Path(__file__).resolve().parents[1] / 'src'


class RestoreWarningTests(unittest.TestCase):
    def test_reset_only_the_saved_non_defaults(self):
        compiler = shutil.which('c++') or shutil.which('clang++')
        if not compiler:
            self.skipTest('C++ compiler required')
        source = """
#include "player_settings_text.h"
int main() {
    for (int off = 0; off <= 1; ++off) {
        puts(mag_settings_restore_warning(off, 0));
        for (int degrees = 55; degrees <= 75; ++degrees)
            puts(mag_settings_restore_warning(off, degrees));
    }
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / 'warning'
            for supported in (False, True):
                flags = ['-DMAG_RETAIL_V212=1'] if supported else []
                subprocess.run([compiler, '-std=c++17', *flags, '-I' + str(SRC), '-x', 'c++', '-', '-o', str(binary)],
                               input=source, text=True, check=True, timeout=30)
                lines = subprocess.check_output([str(binary)], encoding='utf-8', timeout=10).splitlines()
                # A missing key is zero on macOS and 55 in the portable store.
                cases = [(off, angle) for off in (False, True) for angle in [0, *range(55, 76)]]
                self.assertEqual(len(lines), len(cases))
                for (off, angle), line in zip(cases, lines):
                    wider = angle > 55
                    with self.subTest(supported=supported, off=off, angle=angle):
                        self.assertEqual('Edge smoothing to On' in line, supported and off)
                        self.assertEqual('Field of view to 86°' in line, supported and wider)
                        self.assertEqual('edge_smoothing' in line, not supported and off)
                        self.assertEqual('vertical_fov_degrees' in line, not supported and wider)
                        self.assertEqual('Cancel' in line, off or wider)
                        self.assertEqual('Apply' in line, supported and (off or wider))
                        if not off and not wider:
                            self.assertEqual(line, lines[0])
                        # SDL's 500px dialog has 14px margins and an 8px monospace font.
                        self.assertLessEqual(len(textwrap.wrap(line, width=59)), 3)

    def test_each_confirmation_reads_the_saved_values(self):
        # Check the wiring without opening any of the native dialogs.
        for host, saved in [('win32.cpp', 's->form->saved'), ('sdl.cpp', 'form_.saved')]:
            source = (SRC / ('player_settings_' + host)).read_text()
            self.assertIn(f'mag_settings_restore_warning({saved}.edge_smoothing == "off", {saved}.vertical_fov_degrees)',
                          ' '.join(source.split()))
        mac = (SRC / 'player_settings_macos.m').read_text()
        self.assertIn('mag_settings_restore_warning([_settings[@"edge_smoothing"] isEqual:@"off"], '
                      '[_settings[@"vertical_fov_degrees"] intValue])', ' '.join(mac.split()))
