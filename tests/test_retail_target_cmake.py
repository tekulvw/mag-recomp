from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('cmake'), 'CMake required')
class RetailTargetCmakeTests(unittest.TestCase):
    def configure_guard(self, target=None, experimental=False, extra=(), hdd_sdk=None):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / 'guard.cmake'
            script.write_text(f'include("{(ROOT / "cmake/MagRetailTarget.cmake").as_posix()}")\n'
                              'message(STATUS "selected=${MAG_RETAIL_TARGET}")\n'
                              + (f'mag_v212_require_hdd_overlay("{Path(hdd_sdk).as_posix()}")\n' if hdd_sdk else ''))
            args = ['cmake'] + ([f'-DMAG_RETAIL_TARGET={target}'] if target else [])
            return subprocess.run(args + (['-DMAG_V212_EXPERIMENTAL_BUILD=ON'] if experimental else []) + list(extra) + ['-P', str(script)], capture_output=True, text=True)

    def test_default_and_explicit_v1_build_contract(self):
        for target in (None, 'retail-v1.0'):
            with self.subTest(target=target):
                result = self.configure_guard(target)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('selected=retail-v1.0', result.stdout)

    def test_v212_native_build_is_visible_audit_only_failure(self):
        result = self.configure_guard('retail-v2.12')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('audit-only', result.stderr)
        self.assertIn('tools/lift.py', result.stderr)

    def test_v212_requires_explicit_experimental_gate(self):
        result = self.configure_guard('retail-v2.12', experimental=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('selected=retail-v2.12', result.stdout)

    def test_v212_rejects_unported_adapter_switches(self):
        for switch in ('MAG_RENDER_FRONTEND_RUST', 'MAG_RENDER_ADAPTER', 'MAG_NATIVE_EDGEGEOM'):
            with self.subTest(switch=switch):
                result = self.configure_guard('retail-v2.12', experimental=True, extra=[f'-D{switch}=ON'])
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('not ported', result.stderr)

    def test_v212_accepts_the_input_engine_and_qualified_controls(self):
        cases = [['-DMAG_INPUT_RUST=ON']]
        if sys.platform != 'darwin':
            cases.append(['-DMAG_INPUT_RUST=ON', '-DMAG_GAME_CONTROLS=ON'])
        for extra in cases:
            with self.subTest(extra=extra):
                result = self.configure_guard('retail-v2.12', experimental=True, extra=extra)
                self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS host check')
    def test_v212_controls_refuse_the_macos_capture(self):
        result = self.configure_guard('retail-v2.12', experimental=True, extra=['-DMAG_GAME_CONTROLS=ON'])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Windows or Linux desktop', result.stderr)

    def test_v212_accepts_image_agnostic_voice(self):
        result = self.configure_guard('retail-v2.12', experimental=True, extra=['-DMAG_VOICE=ON'])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('selected=retail-v2.12', result.stdout)

    def test_unknown_target_fails_before_runtime_configuration(self):
        result = self.configure_guard('guess')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('MAG_RETAIL_TARGET', result.stderr)

    def test_v212_portable_settings_require_the_sdk_hdd_overlay_capability(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdk = Path(tmp)
            result = self.configure_guard('retail-v2.12', experimental=True, hdd_sdk=sdk)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('HDD file overlay', result.stderr)
            header = sdk / 'include/ps3emu/vfs_overlay.h'
            header.parent.mkdir(parents=True)
            header.write_text('#define PS3RECOMP_HDD0_OVERLAY_VERSION 1\n')
            result = self.configure_guard('retail-v2.12', experimental=True, hdd_sdk=sdk)
            self.assertEqual(result.returncode, 0, result.stderr)
            header.write_text('#define PS3RECOMP_HDD0_OVERLAY_VERSION 2\n')
            result = self.configure_guard('retail-v2.12', experimental=True, hdd_sdk=sdk)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('HDD file overlay', result.stderr)
            self.assertEqual(self.configure_guard('retail-v1.0', hdd_sdk=sdk).returncode, 0)


if __name__ == '__main__':
    unittest.main()
