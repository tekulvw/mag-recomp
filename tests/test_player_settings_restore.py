"""Go back uses saved graphics and controls choices, even when the window has unsaved changes."""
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
        puts(mag_settings_restore_warning("0.22.1", off, 0));
        for (int degrees = 55; degrees <= 75; ++degrees)
            puts(mag_settings_restore_warning("0.22.1", off, degrees));
    }
    // These versions read the new keys, so nothing has to be reset.
    for (const char *version : {"0.23.0", "0.100.2", "1.0.0"})
        puts(mag_settings_restore_warning(version, 1, 75));
    for (const char *version : {"0.22.0", "0.23.0", "1.0.0"})
        for (int marker = 0; marker <= 1; ++marker)
            for (int available = 0; available <= 1; ++available) {
                const char *warning = mag_controls_restore_warning(version, marker, available);
                puts(warning ? warning : "");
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
                lines, controls = lines[:-12], lines[-12:]
                self.assertEqual(controls[:2] + controls[4:], [''] * 10)
                for warning in controls[2:4]:
                    self.assertIn('The game may not start with these controls.', warning)
                    self.assertIn('Cancel', warning)
                    self.assertLessEqual(len(textwrap.wrap(warning, width=59)), 3)
                self.assertIn('Remove gun_aim_marker from controls.json', controls[2])
                self.assertIn('Mounted gun aiming to Direct', controls[3])
                self.assertIn('Apply controls', controls[3])
                # A missing key is zero on macOS and 55 in the portable store.
                cases = [(off, angle) for off in (False, True) for angle in [0, *range(55, 76)]]
                lines, newer = lines[:-3], lines[-3:]
                self.assertEqual(newer, [lines[0]] * 3)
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
        # Only macOS needs a graphics warning, but the controls reader is strict everywhere.
        for host, form in (('win32.cpp', 's->form->'), ('sdl.cpp', 'form_.')):
            source = ' '.join((SRC / ('player_settings_' + host)).read_text().split())
            self.assertIn(f'mag_controls_restore_warning(version.c_str(), {form}saved_gun_marker_key, '
                          f'{form}gun_marker_available && {form}saved_profile.mouse.gun_aim_marker)', source)
            self.assertIn('warning ? warning : MAG_UPDATE_RESTORE_WARNING, MAG_UPDATE_RESTORE_CONFIRM', source)
            self.assertNotIn('mag_settings_restore_warning', source)
        pane = (SRC / 'player_controls_macos.mm').read_text()
        self.assertIn('mag_controls_settings_load(&_savedGunMarkerKey)', pane)
        self.assertIn('_savedGunMarkerKey=_saved.mouse.gun_aim_marker', pane)
        self.assertIn('mag_controls_restore_warning(version.UTF8String,_savedGunMarkerKey, '
                      '_gunAiming.enabled && _saved.mouse.gun_aim_marker)', ' '.join(pane.split()))
        mac = (SRC / 'player_settings_macos.m').read_text()
        self.assertIn('[_controlsPane controlsRestoreWarning:version]', mac)
        self.assertIn(r'@"%@\n\n%@",general,controls', mac)
        self.assertIn('mag_settings_restore_warning(version.UTF8String,[_settings[@"edge_smoothing"] isEqual:@"off"], '
                      '[_settings[@"vertical_fov_degrees"] intValue])', ' '.join(mac.split()))
