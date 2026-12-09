"""Retail v1.0 and 2.12 packages keep their player state apart (synthetic: supervisor sources only).

Each desktop supervisor is one source compiled per target, with MAG_TARGET_V212 defined only for a
2.12 package. These tests keep what each target compiles to: the system-cache mount (PS3_HDD1_ROOT)
only for 2.12, and a 2.12 settings folder (with its own account link and controls) beside, never in
place of, the v1.0 player's, filled once from the v1.0 player's at the first 2.12 launch.
"""
import json
import re
import unittest

from mag_installer import native_package, native_package_linux, native_package_windows
from mag_installer.native_package_target import DEFAULT_TARGET, UPDATE_TARGET, PackageInputs, supervisor_definitions


SOURCES = {
    'macos': native_package._LAUNCHER,
    'linux': native_package_linux._SUPERVISOR,
    'windows': native_package_windows._SUPERVISOR,
}


def compiled(source, defined=()):
    """The lines a C preprocessor keeps with these macros defined. The supervisors use only #ifdef,
    #ifndef, #else and #endif; anything else fails here rather than being guessed."""
    kept, stack = [], []
    for line in source.splitlines():
        directive = line.strip()
        if match := re.match(r'#\s*(ifdef|ifndef)\s+(\w+)', directive):
            stack.append((match.group(2) in defined) == (match.group(1) == 'ifdef'))
        elif re.match(r'#\s*else\b', directive):
            stack[-1] = not stack[-1]
        elif re.match(r'#\s*endif\b', directive):
            stack.pop()
        elif re.match(r'#\s*(if|elif)\b', directive):
            raise AssertionError('unsupported conditional: ' + directive)
        elif all(stack):
            kept.append(line)
    if stack:
        raise AssertionError('unbalanced conditionals')
    return '\n'.join(kept)


def v1(platform):
    return compiled(SOURCES[platform])


def v212(platform):
    return compiled(SOURCES[platform], {'MAG_TARGET_V212'})


def target(name):
    return PackageInputs(name, {'images': {'EBOOT': {'source_sha256': '0' * 64}}},
                         key_address=0x445500, key_sha256='1' * 64)


class SystemCacheTests(unittest.TestCase):
    def test_v1_packages_leave_the_system_cache_to_the_runtime(self):
        # v1.0 keeps the runtime's default /dev_hdd1 (the cache folder under PS3_VFS_ROOT), as before
        # 2.12 support: no PS3_HDD1_ROOT and no home/hdd1 folder.
        for platform in SOURCES:
            with self.subTest(platform=platform):
                self.assertNotIn('PS3_HDD1_ROOT', v1(platform))
                self.assertNotIn('hdd1', v1(platform))

    def test_212_packages_mount_the_system_cache_in_the_mag_folder(self):
        expected = {'macos': 'env[@"PS3_HDD1_ROOT"]=hdd1;',
                    'linux': 'env["PS3_HDD1_ROOT"]=(root/"home/hdd1").string();',
                    'windows': 'set_env(L"PS3_HDD1_ROOT", hdd1);'}
        for platform, line in expected.items():
            with self.subTest(platform=platform):
                self.assertIn(line, v212(platform))
                self.assertIn('hdd1', v212(platform).split(line)[0])  # the folder is made first

    def test_windows_clears_an_inherited_cache_mount(self):
        # A v1.0 launch never passes on a caller's PS3_HDD1_ROOT either: inherited PS3_ variables
        # are dropped before the supervisor sets its own (macOS and Linux build the environment anew).
        main = v1('windows')[v1('windows').index('int WINAPI wWinMain('):]
        self.assertIn('L"PS3_"', native_package_windows._SUPERVISOR)
        self.assertIn('clear_inherited();', main)


class SettingsFolderTests(unittest.TestCase):
    def test_target_config_names_the_212_settings_folder(self):
        self.assertEqual(target(DEFAULT_TARGET).supervisor_config(), '')
        self.assertEqual(target(DEFAULT_TARGET).supervisor_config(native_package_windows._c_wide), '')
        narrow = target(UPDATE_TARGET).supervisor_config()
        self.assertIn('#define MAG_TARGET_SETTINGS_FOLDER "retail-v2.12"\n', narrow)
        wide = target(UPDATE_TARGET).supervisor_config(native_package_windows._c_wide)
        self.assertIn('#define MAG_TARGET_SETTINGS_FOLDER_WIDE L"retail-v2.12"\n', wide)
        self.assertEqual(json.loads(narrow.split('MAG_TARGET_SETTINGS_FOLDER ')[1].split('\n')[0]), UPDATE_TARGET)

    def test_v1_settings_path_is_unchanged(self):
        # The v1.0 player's settings (and the account link and controls beside them) stay where they were.
        self.assertIn('[NSHomeDirectory() stringByAppendingPathComponent:@"Library/Application Support/MAG"]',
                      v1('macos'))
        self.assertIn('return [folder stringByAppendingPathComponent:@"settings.json"];', v1('macos'))
        self.assertIn('settings=fs::path(config)/"MAG";', v1('linux'))
        self.assertIn('settings=fs::path(h)/".config/MAG";', v1('linux'))
        self.assertIn('settings/="settings.json";', v1('linux'))
        windows = v1('windows')
        helper = windows[windows.index('static int settings_file('):windows.index('int WINAPI wWinMain(')]
        self.assertIn('join(config, appdata, L"MAG");', helper)
        self.assertIn('join(settings, config, L"settings.json");', helper)
        for platform in SOURCES:
            with self.subTest(platform=platform):
                self.assertNotIn('MAG_TARGET_SETTINGS_FOLDER', v1(platform))

    def test_212_settings_live_in_their_own_folder(self):
        # 2.12 appends its own folder to the v1.0 one, after the v1.0 folder is found and before the
        # file name, so the account link (portal-link.json), controls.json and update-state.json,
        # which live beside settings.json, are 2.12's own too.
        mac = v212('macos')
        self.assertLess(mac.index('@"Library/Application Support/MAG"'),
                        mac.index('folder=[folder stringByAppendingPathComponent:@MAG_TARGET_SETTINGS_FOLDER];'))
        self.assertLess(mac.index('@MAG_TARGET_SETTINGS_FOLDER];'), mac.index('@"settings.json"];'))
        linux = v212('linux')
        self.assertLess(linux.index('settings=fs::path(h)/".config/MAG";'),
                        linux.index('settings/=MAG_TARGET_SETTINGS_FOLDER;private_directory(settings);'))
        self.assertLess(linux.index('settings/=MAG_TARGET_SETTINGS_FOLDER;'), linux.index('settings/="settings.json";'))
        self.assertLess(linux.index('settings/="settings.json";'),
                        linux.index('const fs::path link_file=mag::portal::link_path(settings);'))
        windows = v212('windows')
        helper = windows[windows.index('static int settings_file('):windows.index('int WINAPI wWinMain(')]
        self.assertLess(helper.index('join(config, appdata, L"MAG");'),
                        helper.index('join(config, config, MAG_TARGET_SETTINGS_FOLDER_WIDE);'))
        self.assertLess(helper.index('MAG_TARGET_SETTINGS_FOLDER_WIDE);'), helper.index('join(settings, config, L"settings.json");'))

    def test_windows_finds_settings_in_one_place(self):
        # Account commands, the report sender and a launch all use the same settings file, so none of
        # them can reach the other target's settings or account link. A 2.12 build names the v1.0
        # file only to seed from it (below).
        for build, files in ((v1('windows'), 1), (v212('windows'), 2)):
            self.assertEqual(build.count('GetEnvironmentVariableW(L"APPDATA"'), 1)
            self.assertEqual(build.count('L"settings.json"'), files)
            main = build[build.index('int WINAPI wWinMain('):]
            self.assertEqual(main.count('settings_file(settings, '), 3)

    def test_v1_never_seeds(self):
        for platform in SOURCES:
            with self.subTest(platform=platform):
                build = v1(platform)
                for name in ('#include "player_settings_seed.h"', 'seed_settings_from_v1', 'mag_settings_seed_from_v1', 'seedSettings'):
                    self.assertNotIn(name, build)

    def test_212_seeds_only_through_the_shared_helper(self):
        # The first 2.12 launch fills its own folder from the v1.0 one through
        # src/player_settings_seed.cpp, which only reads the v1.0 files and never replaces a 2.12 one
        # (tests/test_player_settings_seed.py). No supervisor copies a file itself.
        calls = {'macos': 'mag::seed_settings_from_v1(settingsFile().fileSystemRepresentation,v1.fileSystemRepresentation,'
                          'mag::portal::official_server);',
                 'linux': 'mag::seed_settings_from_v1(settings,v1_settings,mag::portal::official_server);',
                 'windows': 'mag_settings_seed_from_v1(settings, v1_settings);'}
        for platform, call in calls.items():
            with self.subTest(platform=platform):
                build = v212(platform)
                self.assertEqual(build.count(call), 1)
                self.assertIn('#include "player_settings_seed.h"', build)
                for copy in ('copy_file', 'CopyFileW', 'copyItemAtPath', 'update-state'):
                    self.assertNotIn(copy, build)
        # The v1.0 file is the one in the v1.0 folder, named before the 2.12 folder is appended.
        linux = v212('linux')
        self.assertLess(linux.index('const fs::path v1_settings=settings/"settings.json";'),
                        linux.index('settings/=MAG_TARGET_SETTINGS_FOLDER;'))
        self.assertLess(linux.index('settings/="settings.json";'), linux.index('seed_settings_from_v1('))
        self.assertLess(linux.index('seed_settings_from_v1('), linux.index('if(account=="--unlink")'))
        self.assertIn('if(account!="--send-reports"&&account!="--mag-verify-install"){', linux)
        windows = v212('windows')
        helper = windows[windows.index('static int settings_file('):windows.index('int WINAPI wWinMain(')]
        self.assertLess(helper.index('join(v1_settings, config, L"settings.json");'),
                        helper.index('join(config, config, MAG_TARGET_SETTINGS_FOLDER_WIDE);'))
        self.assertLess(helper.index('join(settings, config, L"settings.json");'),
                        helper.index('if (create) mag_settings_seed_from_v1('))
        mac = v212('macos')
        seed = mac[mac.index('static void seedSettings(void) {'):]
        self.assertLess(seed.index("if(chosen&&*chosen=='/')return;"), seed.index('seed_settings_from_v1('))
        main = mac[mac.index('int main('):]
        self.assertLess(main.index('seedSettings();'), main.index('env[@"MAG_PLAYER_SETTINGS_PATH"]=settingsFile();'))
        self.assertLess(main.index('if(verifying)'), main.index('seedSettings();'))

    def test_212_supervisor_sources_build_for_the_212_server(self):
        # Every source of a 2.12 supervisor builds with MAG_RETAIL_V212, as the 2.12 engine does, so
        # the shared settings, portal and report code name the 2.12 world's server (src/player_servers.h).
        self.assertEqual(supervisor_definitions(target(DEFAULT_TARGET).supervisor_config()), ())
        self.assertEqual(supervisor_definitions(target(UPDATE_TARGET).supervisor_config()), ('MAG_RETAIL_V212=1',))
        self.assertEqual(supervisor_definitions(target(UPDATE_TARGET).supervisor_config(native_package_windows._c_wide)),
                         ('MAG_RETAIL_V212=1',))


if __name__ == '__main__':
    unittest.main()
