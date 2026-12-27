"""Mounted gun aiming in the mouse controls, without opening a window."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest

SRC = Path(__file__).resolve().parents[1] / 'src'


class MountedGunUiTests(unittest.TestCase):
    def test_controls_form_and_wording(self):
        # Exercise the portable form with an in-memory controls service. Include a v1.0
        # build with a picture provider so losing the retail check alone is observable.
        compiler = shutil.which('c++') or shutil.which('clang++')
        if not compiler:
            self.skipTest('C++ compiler required')
        source = r"""
#include "player_settings_form.h"
#include "player_settings_text.h"
#include "player_controls_settings.h"
namespace mag {
ControlsProfile saved;
bool backend;
bool mag_controls_settings_available() { return true; }
bool mag_controls_gun_marker_available() { return backend; }
ControlsSettingsRegistration mag_controls_settings_registration() { return {}; }
ControlsProfile mag_controls_settings_load(bool* key) {
    if (key) *key = saved.mouse.gun_aim_marker;
    return saved;
}
void mag_controls_settings_save(const ControlsProfile& p) { saved = p; }
ActionId mag_controls_settings_edit(ControlsProfile&, ControlBinding, unsigned, bool, bool) { return {}; }
void mag_controls_settings_reset(ControlsProfile&, bool) {}
std::string mag_controls_settings_control_name(PhysicalControl) { return {}; }
bool load_portable_settings(const std::filesystem::path&, PortableSettings&, bool&, std::string&) { return true; }
bool save_portable_settings(const std::filesystem::path&, const PortableSettings&, std::string&) { return false; }
bool check_server_address(std::string&, std::string&) { return true; }
bool check_player_name(const std::string&, std::string&) { return true; }
bool check_voice_input(const std::string&, std::string&) { return true; }
}
int main() {
    using namespace mag;
    puts(MAG_CONTROLS_GUN_AIMING);
    for (auto label : mag_controls_gun_aiming_labels) puts(label);
    for (bool ready : {false, true}) {
        backend = ready;
        SettingsForm f;
        std::string error;
        if (!settings_form_load({}, f, error) || f.profile.mouse.gun_aim_marker) return 1;
        puts(f.gun_marker_available ? MAG_CONTROLS_GUN_AIMING_HINT : MAG_CONTROLS_GUN_AIMING_UNAVAILABLE);
        settings_form_set_gun_marker(f, true);
        if (f.controls_dirty != f.gun_marker_available || f.profile.mouse.gun_aim_marker != f.gun_marker_available) return 2;
        if (!settings_form_apply_controls(f, error) || f.controls_dirty || saved.mouse.gun_aim_marker != f.gun_marker_available) return 3;
        settings_form_set_gun_marker(f, false);
        settings_form_discard(f);
        if (f.profile.mouse.gun_aim_marker != f.gun_marker_available || f.saved_gun_marker_key != f.gun_marker_available) return 4;
        settings_form_set_gun_marker(f, false);
        if (!settings_form_apply_controls(f, error) || saved.mouse.gun_aim_marker || f.saved_gun_marker_key) return 5;
    }
    // A copied profile retains its choice on a host with no backend when editing Invert Y.
    backend = false;
    saved.mouse.gun_aim_marker = true;
    SettingsForm f;
    std::string error;
    if (!settings_form_load({}, f, error) || f.gun_marker_available || !f.saved_gun_marker_key) return 6;
    settings_form_set_gun_marker(f, false);
    settings_form_set_invert_y(f, true);
    if (!settings_form_apply_controls(f, error) || !saved.mouse.gun_aim_marker || !saved.mouse.invert_y) return 7;
}
"""
        hint = ('In Marker mode, a ring follows your mouse. The gun turns until it points at the ring. '
                'Controller aiming stays the same.')
        # SDL uses eight pixels per glyph and has 572 pixels between the margins.
        self.assertLessEqual(len(textwrap.wrap(hint, width=572 // 8)), 2)
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / 'form'
            for retail, provider in ((False, True), (True, False), (True, True)):
                with self.subTest(retail_212=retail, provider=provider):
                    flags = ['-DMAG_PLAYER_SETTINGS_CONTROLS=1']
                    if retail:
                        flags.append('-DMAG_RETAIL_V212=1')
                    if provider:
                        flags.append('-DMAG_GUN_MARKER_PROVIDER=1')
                    subprocess.run([compiler, '-std=c++20', *flags, '-I' + str(SRC), str(SRC / 'player_settings_form.cpp'),
                                    '-x', 'c++', '-', '-o', str(binary)], input=source, text=True, check=True, timeout=60)
                    lines = subprocess.check_output([str(binary)], text=True, timeout=10).splitlines()
                    unavailable = 'Not available with this picture backend' if retail else 'Not available for retail v1.0'
                    self.assertEqual(lines, ['Mounted gun aiming', 'Direct', 'Marker', unavailable,
                                             hint if retail and provider else unavailable])

    def test_mouse_rows(self):
        mac, win, sdl = [(SRC / file).read_text() for file in
                         ('player_controls_macos.mm', 'player_settings_win32.cpp', 'player_settings_sdl.cpp')]
        for panel in (mac, win, sdl):
            row = re.search(r'\bMAG_CONTROLS_GUN_AIMING\b', panel).start()
            self.assertLess(panel.index('MAG_CONTROLS_INVERT_Y'), row)
            self.assertLess(row, panel.index('MAG_CONTROLS_COLUMN_ACTION'))
            for text in ('mag_controls_gun_aiming_labels', 'MAG_CONTROLS_GUN_AIMING_HINT', 'MAG_CONTROLS_GUN_AIMING_UNAVAILABLE'):
                self.assertIn(text, panel)
        self.assertIn('_gunRow.hidden=_gunHint.hidden=_mouseRow.hidden', mac)
        self.assertIn('MAG_CONTROLS_GUN_MARKER_SUPPORTED && mag_controls_gun_marker_available()', mac)
        self.assertIn('_gunAiming.enabled=_loaded && available', mac)
        self.assertIn('selectItemAtIndex:_draft.mouse.gun_aim_marker?1:0', mac)
        self.assertIn('_draft.mouse.gun_aim_marker=_gunAiming.indexOfSelectedItem==1', mac)
        self.assertIn('s->invert, s->gun_aiming_label, s->gun_aiming, s->gun_aiming_hint', win)
        self.assertIn('EnableWindow(s->gun_aiming, usable && f.gun_marker_available)', win)
        self.assertIn('CB_SETCURSEL, f.profile.mouse.gun_aim_marker ? 1 : 0', win)
        self.assertIn('settings_form_set_gun_marker(*s->form, selection == 1)', win)
        self.assertIn('const bool available = form_.gun_marker_available', sdl)
        self.assertRegex(sdl, r'item\("choice:gun_aiming", Kind::Choice, .*usable && available\)')
        self.assertIn('"choice:gun_aiming") return form_.profile.mouse.gun_aim_marker ? 1 : 0', sdl)
        self.assertIn('"choice:gun_aiming") settings_form_set_gun_marker(form_, value == 1)', sdl)

    def test_appkit_setup_registers_the_engine_catalog_before_loading_the_pane(self):
        runtime = (SRC / 'player_settings_runtime.mm').read_text()
        setup = runtime[runtime.index('int mag_player_settings_prepare('):runtime.index('[controller setControlsPane:')]
        self.assertIn('#ifdef MAG_CONTROLS_SETUP', setup)
        # MAG_GAME_CONTROLS=0 must guard the registration itself, before the pane checks availability.
        guard = 'if(![environment("MAG_GAME_CONTROLS") isEqual:@"0"]){'
        self.assertIn(guard, setup)
        guarded = setup.split(guard, 1)[1].split('}', 1)[0]
        self.assertIn('mag_game_controls_settings(controlsPath.fileSystemRepresentation)', guarded)
        self.assertIn('mag::mag_controls_settings_register(', guarded)
        self.assertEqual(setup.count('mag::mag_controls_settings_register('), 1)
        engine = (SRC / 'game_controls/mag_game_controls_runtime.cpp').read_text()
        self.assertIn('mag_game_controls_settings(path)', engine)
        for source in (engine, setup):
            self.assertRegex(source, r'registration.gun_marker_available\s*=\s*mag_picture_marker_supported')

    def test_f10_forwards_backend_failure(self):
        session = (SRC / 'player_settings_session.cpp').read_text()
        self.assertIn('if (!mag::mag_controls_gun_marker_available()) arguments += " --no-gun-marker"', session)
        self.assertIn('if (option == "--no-gun-marker") no_marker = true', session)
        disable = session.index('if (no_marker) form.gun_marker_available = false')
        self.assertLess(session.index('mag::settings_form_load('), disable)
        self.assertLess(disable, session.index('mag::settings_window_run('))
