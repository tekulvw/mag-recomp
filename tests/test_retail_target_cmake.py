from pathlib import Path
import re
import shutil
import subprocess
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
        for switch in ('MAG_RENDER_FRONTEND_RUST', 'MAG_RENDER_ADAPTER'):
            with self.subTest(switch=switch):
                result = self.configure_guard('retail-v2.12', experimental=True, extra=[f'-D{switch}=ON'])
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('not ported', result.stderr)

    def test_v212_render_adapter_lab_admits_the_observer_adapter_only(self):
        lab = ['-DMAG_V212_RENDER_ADAPTER_LAB=ON']
        adapter = ['-DMAG_RENDER_FRONTEND_RUST=ON', '-DMAG_RENDER_FRONTEND_NATIVE=ON', '-DMAG_RENDER_ADAPTER=ON',
                   '-DMAG_RENDER_ADAPTER_SHADOW_VIEW=ON', '-DMAG_RENDER_ADAPTER_COHORT=ON']
        result = self.configure_guard('retail-v2.12', experimental=True, extra=lab + adapter)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.configure_guard('retail-v2.12', experimental=True,
                                      extra=lab + adapter + ['-DMAG_RENDER_ADAPTER_UI_HANDOFF=ON'])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('MAG_RENDER_ADAPTER_UI_HANDOFF is not ported', result.stderr)

    def test_the_main_submission_hook_is_a_v212_lab_option_only(self):
        lab = ['-DMAG_V212_RENDER_ADAPTER_LAB=ON']
        for switch in ('MAG_RENDER_ADAPTER_MAIN_SUBMISSION', 'MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN',
                       'MAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET'):
            with self.subTest(switch=switch):
                result = self.configure_guard('retail-v2.12', experimental=True, extra=lab + [f'-D{switch}=ON'])
                self.assertEqual(result.returncode, 0, result.stderr)
                result = self.configure_guard('retail-v2.12', experimental=True, extra=[f'-D{switch}=ON'])
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f'{switch} applies only to retail-v2.12 with MAG_V212_RENDER_ADAPTER_LAB=ON',
                              ' '.join(result.stderr.split()))
                for target in (None, 'retail-v1.0'):
                    result = self.configure_guard(target, extra=[f'-D{switch}=ON'])
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('applies only to retail-v2.12', result.stderr)

    def test_v212_render_adapter_lab_is_not_a_v1_option(self):
        for target in (None, 'retail-v1.0'):
            with self.subTest(target=target):
                result = self.configure_guard(target, extra=['-DMAG_V212_RENDER_ADAPTER_LAB=ON'])
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('applies only to MAG_RETAIL_TARGET=retail-v2.12', result.stderr)

    def test_v212_accepts_the_input_engine_and_qualified_controls(self):
        # Every host, macOS included: its desktop capture comes with MAG Settings.
        for extra in (['-DMAG_INPUT_RUST=ON'], ['-DMAG_INPUT_RUST=ON', '-DMAG_GAME_CONTROLS=ON']):
            with self.subTest(extra=extra):
                result = self.configure_guard('retail-v2.12', experimental=True, extra=extra)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_v212_accepts_the_qualified_native_edge_geometry(self):
        # Its 2.12 module identity is in edgegeom_runtime.cpp; MagNativeEdgeGeom.cmake still
        # requires the payload-override lift step in the prepared SPU directory.
        result = self.configure_guard('retail-v2.12', experimental=True, extra=['-DMAG_NATIVE_EDGEGEOM=ON'])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('selected=retail-v2.12', result.stdout)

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


# A full configure needs the lifted sources (game-derived, never in CI), so CI cannot configure
# either retail target end to end. This reads CMakeLists.txt instead: every MAG-owned command
# (mag_*) reachable on a target must come from a module that target includes earlier. Branches
# on MAG_RETAIL_V212 select the target; any other condition counts as reachable on both.
TARGETS = ('retail-v1.0', 'retail-v2.12')
MODULE_INCLUDE = re.compile(r'include\("\$\{CMAKE_CURRENT_(?:SOURCE_DIR\}/cmake|LIST_DIR\}|FUNCTION_LIST_DIR\})/(\w+\.cmake)"\)')


def branch_target(condition):
    """The target an if() condition restricts to (only when AND-joined), or None."""
    if re.search(r'\bOR\b', condition):
        return None
    if re.search(r'\bNOT\s+MAG_RETAIL_V212\b', condition):
        return 'retail-v1.0'
    if re.search(r'\bMAG_RETAIL_V212\b', condition):
        return 'retail-v2.12'
    return None


def module_commands(name, seen=None):
    """mag_* functions and macros a cmake/ module defines, with the modules it includes."""
    seen = set() if seen is None else seen
    if name in seen:
        return set()
    seen.add(name)
    text = (ROOT / 'cmake' / name).read_text()
    found = set(re.findall(r'^\s*(?:function|macro)\((mag_\w+)', text, re.M))
    for child in MODULE_INCLUDE.findall(text):
        found |= module_commands(child, seen)
    return found


def unresolved_commands(lists):
    """(target, line, command) for every mag_* call no earlier reachable include defines."""
    defined = {target: set(re.findall(r'^\s*(?:function|macro)\((mag_\w+)', lists, re.M)) for target in TARGETS}
    stack, missing = [], []
    for number, raw in enumerate(lists.splitlines(), 1):
        line = raw.split('#', 1)[0].strip() if not raw.lstrip().startswith('#') else ''
        if not line:
            continue
        reach = [t for t in TARGETS if all(frame[0] in (None, t) for frame in stack)]
        opened = re.match(r'if\s*\((.*)\)\s*$', line) or re.match(r'if\s*\((.*)$', line)
        if opened:
            condition = opened.group(1).strip()
            # else() flips only a bare MAG_RETAIL_V212 test; the else of a compound one is unknown.
            stack.append((branch_target(condition), condition in ('MAG_RETAIL_V212', 'NOT MAG_RETAIL_V212')))
            continue
        if re.match(r'elseif\s*\(', line):
            stack[-1] = (None, False)
            continue
        if re.match(r'else\s*\(', line):
            target, bare = stack[-1]
            stack[-1] = ((TARGETS[1] if target == TARGETS[0] else TARGETS[0]) if bare and target else None, False)
            continue
        if re.match(r'endif\s*\(', line):
            stack.pop()
            continue
        for module in MODULE_INCLUDE.findall(line):
            for target in reach:
                defined[target] |= module_commands(module)
        call = re.match(r'(mag_\w+)\s*\(', line)
        if call:
            for target in reach:
                if call.group(1) not in defined[target]:
                    missing.append((target, number, call.group(1)))
    return missing


class RetailTargetCommandsTests(unittest.TestCase):
    def test_every_mag_command_is_included_for_each_target_that_calls_it(self):
        # #459 called mag_enable_native_edgegeom on both targets but included its module for
        # retail-v1.0 only: every 2.12 configure failed with "Unknown CMake command".
        lists = (ROOT / 'CMakeLists.txt').read_text()
        self.assertEqual(unresolved_commands(lists), [])

    def test_the_check_sees_a_module_missing_from_one_target(self):
        lists = ('if(NOT MAG_RETAIL_V212)\n    include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagNativeEdgeGeom.cmake")\n'
                 'else()\n    include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagVoice.cmake")\nendif()\n'
                 'mag_enable_voice(x)\n# mag_enable_native_edgegeom(x) in a comment\n'
                 'if(MAG_IMAGE STREQUAL "EBOOT" AND NOT MAG_RETAIL_V212)\n    mag_enable_native_edgegeom(x)\nendif()\n'
                 'mag_enable_native_edgegeom(x)\n')
        self.assertEqual(unresolved_commands(lists),
                         [('retail-v1.0', 6, 'mag_enable_voice'), ('retail-v2.12', 11, 'mag_enable_native_edgegeom')])


if __name__ == '__main__':
    unittest.main()
