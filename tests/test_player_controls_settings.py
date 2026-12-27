"""Portable editor/store service and synthetic native controls panel."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
ROOT = Path(__file__).resolve().parents[1]

@unittest.skipIf(os.name == 'nt', 'C++ linker fixture; Rust editor tests run on Windows')
class ControlsSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.compiler = shutil.which('clang++') or shutil.which('g++')
        if not cls.compiler or not shutil.which('cargo'):
            raise unittest.SkipTest('C++20 and pinned Rust toolchain required')
        cls.tmp = tempfile.TemporaryDirectory(prefix='mag-controls-settings-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        env = {**os.environ, 'CARGO_TARGET_DIR': str(cls.root/'cargo')}
        subprocess.run(['cargo', 'build', '--manifest-path', str(ROOT/'crates/mag-input/Cargo.toml'), '--release', '--locked', '--offline'], cwd=ROOT, env=env, check=True)
        cls.common = [str(ROOT/p) for p in ['src/player_controls_settings.cpp', 'src/player_controls_store.cpp', 'src/player_controls_rust.cpp', 'src/player_preferences_file.cpp']]
        cls.library = cls.root/'cargo/release/libmag_input.a'
        cls.link = ['-framework', 'Security', '-framework', 'SystemConfiguration', '-liconv', '-lresolv'] if sys.platform == 'darwin' else ['-ldl', '-lm']

    def test_conflict_replace_clear_reset_save_and_failed_validation(self):
        binary = self.root/'service'
        subprocess.run([self.compiler, '-std=c++20', '-Wall', '-Wextra', '-Werror', '-pthread', '-I'+str(ROOT/'src'), str(ROOT/'tests/player_controls_settings.cpp'), *self.common, str(self.library), *self.link, '-o', str(binary)], check=True)
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run([str(binary), folder], check=True, timeout=60)  # each save fsyncs; shared CI disks can stall for seconds

    def test_game_start_and_settings_load_the_same_file(self):
        src = ROOT / 'src'
        binary = self.root / 'start'
        # No guest memory or SDK. The callback must configure input before any guest events.
        (self.root / 'ppu_recomp.h').write_text(
            'struct ppu_context { uint64_t gpr[32], lr, thread_id; double fpr[32]; };\n')
        (self.root / 'memory').mkdir()
        (self.root / 'memory/vm.h').write_text(
            '#include <cstdlib>\nconstexpr bool VM_READY = false; constexpr uint64_t ppu_vm_size = 0;\n'
            'inline void* vm_to_host(uint32_t) { std::abort(); }\n')
        sources = [src / 'game_controls' / f'mag_game_controls_{name}.cpp' for name in
                   ('runtime', 'adapter', 'catalog', 'hooks', 'guest', 'mouse_aim', 'desktop_none')]
        subprocess.run([self.compiler, '-std=c++20', '-Wall', '-Wextra', '-Werror', '-pthread',
                        f'-I{src}', f'-I{src / "game_controls"}', f'-I{self.root}',
                        ROOT / 'tests/game_controls_start.cpp', src / 'mag_extension.cpp',
                        src / 'player_input_capture.cpp', *sources, *self.common, self.library,
                        *self.link, '-o', binary], check=True)
        path = self.root / 'controls.json'
        env = dict(os.environ, MAG_GAME_CONTROLS='1', MAG_GAME_CONTROLS_PATH=str(path),
                   MAG_GAME_CONTROLS_MODE='', MAG_GAME_CONTROLS_TRACE='0')

        def start(scenario):
            result = subprocess.run([binary, scenario], env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            warnings = [line for line in result.stderr.splitlines() if 'using default controls' in line]
            self.assertEqual(len(warnings), int(scenario == 'damaged'), result.stderr)
            if warnings:
                self.assertIn('controls.json', warnings[0])

        start('missing')
        defaults = json.loads(path.read_bytes())
        custom = dict(defaults, mode='kbm', bindings=[], future=True)
        custom['mouse']['gun_aim_marker'] = True
        custom['controller']['rumble'] = False
        for case, data in {
            'custom': json.dumps(custom),
            'truncated': '{"mouse":',
            'schema': json.dumps(dict(custom, schema_version=99)),
            'catalog': json.dumps(dict(custom, catalog_revision=999)),
            'binding': json.dumps(dict(custom, bindings=[dict(defaults['bindings'][0], modifier='shift')])),
            'unsupported': json.dumps(dict(custom, controller=dict(custom['controller'], response='linear'))),
        }.items():
            with self.subTest(case=case):
                path.write_bytes(data.encode())
                start('custom' if case == 'custom' else 'damaged')
                self.assertEqual(path.read_bytes(), data.encode())
        path.unlink()
        path.mkdir()  # An actual read error, even when the test has elevated permissions.
        start('damaged')
        self.assertTrue(path.is_dir())

    @unittest.skipUnless(sys.platform == 'darwin', 'native AppKit panel')
    def test_controls_apply_cancel_and_explicit_unbind_preserve_general_settings(self):
        objects = []
        for source in ['player_settings_macos', 'player_settings_store']:
            obj = self.root/(source+'.o')
            subprocess.run(['xcrun', 'clang', '-fobjc-arc', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-I'+str(ROOT/'src'), '-c', str(ROOT/'src'/f'{source}.m'), '-o', str(obj)], check=True)
            objects.append(str(obj))
        binary = self.root/'panel'
        subprocess.run([self.compiler, '-std=c++20', '-fobjc-arc', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-pthread', '-I'+str(ROOT/'src'), str(ROOT/'tests/player_controls_panel.mm'), str(ROOT/'src/player_controls_macos.mm'), *self.common, str(ROOT/'src/player_settings_debug.cpp'), *objects, str(self.library), *self.link, '-framework', 'AppKit', '-framework', 'QuartzCore', '-framework', 'GameController', '-o', str(binary)], check=True)
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run([str(binary), folder], capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
            self.assertIn('preserve general settings passed', result.stdout)
