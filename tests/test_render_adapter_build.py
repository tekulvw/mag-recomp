"""cmake/MagRenderAdapter.cmake: default-off options and the checks on a prepared lift."""
import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.render_hooks import prepare

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'tests/fixtures/cmake_render_adapter'
RENDER_FIXTURE = ROOT / 'tests/fixtures/cmake_rust_render'


@unittest.skipUnless(shutil.which('cmake') and shutil.which('ninja'), 'cmake and ninja required')
class RenderAdapterBuild(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='mag-render-adapter-'))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.recomp = self.tmp / 'recomp'
        self.recomp.mkdir()
        for name in ('ppu_recomp_000.cpp', 'ppu_recomp_001.cpp'):
            (self.recomp / name).write_text('// synthetic\n')
        self.sdk = self.tmp / 'sdk'
        (self.sdk / 'libs/video').mkdir(parents=True)

    def record(self, stages=('configuration',), tools=None, **overrides):
        hooks = dict(schema_version=1, stages=list(stages), changed_outputs=['ppu_recomp_001.cpp'],
                     tools=tools if tools is not None else
                     {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in prepare.tool_files()})
        hooks.update(overrides)
        (self.recomp / 'provenance.json').write_text(json.dumps({'status': 'complete', 'render_adapter_hooks': hooks}))

    def configure(self, *options, expected=0):
        shutil.rmtree(self.tmp / 'build', ignore_errors=True)
        command = ['cmake', '-S', str(FIXTURE), '-B', str(self.tmp / 'build'), '-G', 'Ninja', f'-DMAG_REPO={ROOT}',
                   '-DMAG_IMAGE=mage_g', f'-DRECOMP_DIR={self.recomp}', f'-DPS3RECOMP_DIR={self.sdk}', *options]
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def report(self):
        return dict(line.split('=', 1) for line in (self.tmp / 'build/adapter.txt').read_text().splitlines())

    def test_default_off_adds_nothing_and_reads_no_lift(self):
        # No provenance.json exists: the default must not read it.
        self.configure()
        report = self.report()
        self.assertEqual(report['receipt'], '')
        self.assertEqual(report['sources'], str(self.tmp / 'build/fixture.cpp'))
        self.assertNotIn('mag_render_main_owner', report['sources'])
        self.assertEqual(report['lifted'], 'ppu_recomp_000.cpp:NOTFOUND;ppu_recomp_001.cpp:NOTFOUND')

    def test_default_off_render_frontend_receipt_is_unchanged(self):
        directory = self.tmp / 'render'
        shutil.copytree(RENDER_FIXTURE, directory)
        (directory / 'cmake').mkdir()
        for name in ('MagRender.cmake', 'MagRenderAdapter.cmake'):
            shutil.copy2(ROOT / 'cmake' / name, directory / 'cmake')
        result = subprocess.run(['cmake', '-S', str(directory), '-B', str(directory / 'build'), '-G', 'Ninja'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((directory / 'build/receipt-extra.txt').read_text(), '')
        cache = (directory / 'build/CMakeCache.txt').read_text()
        for option in ('MAG_RENDER_ADAPTER', 'MAG_RENDER_ADAPTER_SHADOW_VIEW', 'MAG_RENDER_ADAPTER_COHORT',
                       'MAG_RENDER_ADAPTER_UI_HANDOFF', 'MAG_RENDER_ADAPTER_MAIN_SUBMISSION',
                       'MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN', 'MAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET'):
            self.assertIn(f'{option}:BOOL=OFF', cache)

    @unittest.skipUnless(shutil.which('rustc') and shutil.which('cargo'), 'Rust toolchain required')
    def test_archive_tracks_the_planner_sources_and_receipts(self):
        self.record_v212()
        self.configure('-DMAG_RENDER_ADAPTER=ON', '-DMAG_RETAIL_V212=ON',
                       '-DMAG_RENDER_FRONTEND_RUST=ON', '-DMAG_RENDER_FRONTEND_NATIVE=ON',
                       '-DTEST_RENDER_ARCHIVE=ON')
        build = self.tmp / 'build'
        receipt = (build / 'archive.txt').read_text()
        ninja = (build / 'build.ninja').read_text().replace(chr(92), '/')
        rule = next(line for line in ninja.splitlines() if 'CUSTOM_COMMAND' in line and 'v212_main_window.rs' in line)
        for part in ('adapter-scene', 'behavior', 'behavior-glue', 'programs'):
            self.assertIn(f'rust-render-{part}-sources=', receipt)
            self.assertIn(f'mag-render-{part}/src/lib.rs', rule)
        for source in ('mag-render-programs/build.rs', 'native/compiler.cpp', 'colour_snapshot.wgsl'):
            self.assertIn(source, rule)

    @unittest.skipUnless(shutil.which('rustc') and shutil.which('cargo'), 'Rust toolchain required')
    def test_only_the_v212_vulkan_packet_selects_the_program_compiler(self):
        self.record_v212(stages=('configuration', 'update-loop', 'cohort', 'main-submission'))
        self.located_sdk()
        (self.sdk / 'libs/video/rsx_native_handoff.h').write_text(
            'int cellGcm_native_handoff_ring_watch(void);\nint rsx_draw_engine_native_registers(void);\n'
            'int rsx_draw_engine_native_image(void);\n')
        (self.sdk / 'glslang-config.cmake').write_text(''.join(
            f'add_library(glslang::{name} INTERFACE IMPORTED)\n'
            for name in ('glslang', 'SPIRV', 'glslang-default-resource-limits')))
        for packet in ('OFF', 'ON'):
            self.configure('-DMAG_RENDER_ADAPTER=ON', '-DMAG_RETAIL_V212=ON', '-DTEST_VULKAN_RULE=ON',
                           '-DMAG_RENDER_FRONTEND_RUST=ON', '-DMAG_RENDER_FRONTEND_NATIVE=ON',
                           '-DTEST_RENDER_ARCHIVE=ON', '-DMAG_RENDER_ADAPTER_COHORT=ON',
                           '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION=ON', '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=ON',
                           f'-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET={packet}', f'-Dglslang_DIR={self.sdk}')
            build = self.tmp / 'build'
            rule = (build / 'build.ninja').read_text()
            self.assertEqual('vulkan,v212-vulkan' in rule, packet == 'ON')
            self.assertEqual('MAG_RENDER_GLSLANG_DIR=' in rule, packet == 'ON')
            # The receipt names the compiler recipe either way: the 2.12 lab recipe wants fixed names.
            self.assertIn('rust-render-program-compiler=', (build / 'archive.txt').read_text())

    def test_prepared_lift_adds_bridge_guards_and_receipts(self):
        self.record(stages=['configuration', 'shadow-view'])
        self.configure('-DMAG_RENDER_ADAPTER=ON', '-DMAG_RENDER_ADAPTER_SHADOW_VIEW=ON')
        report = self.report()
        bridges = ROOT / 'src/render_adapter'
        self.assertEqual(report['sources'].split(';'), [str(self.tmp / 'build/fixture.cpp')] + [
            str(bridges / name) for name in ('mag_render_frontend_bridge.cpp', 'mag_render_main_owner.cpp')])
        # Only the rewritten lifted file gets the stage guards.
        self.assertEqual(report['lifted'], 'ppu_recomp_000.cpp:NOTFOUND;ppu_recomp_001.cpp:'
                         'MAG_RENDER_ADAPTER_CONFIGURATION=1;MAG_RENDER_ADAPTER_SHADOW_VIEW=1')
        names = {entry.split('=', 1)[0] for entry in report['receipt'].split(';')}
        self.assertIn('render-adapter-bridges', names)
        self.assertEqual({name for name in names if name.startswith('render-adapter-hooks-')},
                         {'render-adapter-hooks-' + Path(tool).stem for tool in prepare.tool_files()})

    def test_unprepared_or_stale_lifts_are_refused(self):
        self.assertIn('prepared with the render hooks', self.configure('-DMAG_RENDER_ADAPTER=ON', expected=1).stderr)
        self.record(stages=['configuration'])
        self.assertIn('without the shadow-view render hook stage', self.configure(
            '-DMAG_RENDER_ADAPTER=ON', '-DMAG_RENDER_ADAPTER_SHADOW_VIEW=ON', expected=1).stderr)
        tools = {name: '0' * 64 for name in prepare.tool_files()}
        self.record(tools=tools)
        self.assertIn('prepared by a different', self.configure('-DMAG_RENDER_ADAPTER=ON', expected=1).stderr)
        tools = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in prepare.tool_files()[1:]}
        self.record(tools=tools)
        self.assertIn('different set of render hook tools', self.configure('-DMAG_RENDER_ADAPTER=ON', expected=1).stderr)
        self.record(schema_version=2)
        self.assertIn('unsupported schema', self.configure('-DMAG_RENDER_ADAPTER=ON', expected=1).stderr)

    def located_sdk(self):
        (self.sdk / 'libs/video/cellGcmSys.h').write_text('int cellGcmNativeReadLocatedRange(unsigned, unsigned);\n')

    def test_cohort_needs_the_sdk_located_range_and_its_stages(self):
        self.record(stages=['configuration', 'update-loop', 'cohort'])
        options = ('-DMAG_RENDER_ADAPTER=ON', '-DMAG_RENDER_ADAPTER_COHORT=ON')
        self.assertIn('needs cellGcmNativeReadLocatedRange', self.configure(*options, expected=1).stderr)
        self.located_sdk()
        self.configure(*options)
        report = self.report()
        bridges = ROOT / 'src/render_adapter'
        self.assertEqual(report['sources'].split(';')[1:], [str(bridges / name) for name in (
            'mag_render_frontend_bridge.cpp', 'mag_render_main_owner.cpp', 'mag_render_update_loop.cpp',
            'mag_render_cohort_bridge.cpp', 'mag_render_texture_bridge.cpp')])
        self.assertTrue(report['lifted'].endswith('ppu_recomp_001.cpp:MAG_RENDER_ADAPTER_CONFIGURATION=1;'
                                                  'MAG_RENDER_ADAPTER_UPDATE_LOOP=1;MAG_RENDER_ADAPTER_COHORT=1'))
        self.record(stages=['configuration', 'cohort'])
        self.assertIn('without the update-loop render hook stage', self.configure(*options, expected=1).stderr)

    def test_ui_handoff_needs_the_sdk_handoff_header_first(self):
        self.record(stages=['configuration', 'update-loop', 'cohort', 'ui-handoff'])
        self.located_sdk()
        options = ('-DMAG_RENDER_ADAPTER=ON', '-DMAG_RENDER_ADAPTER_COHORT=ON', '-DMAG_RENDER_ADAPTER_UI_HANDOFF=ON')
        self.assertIn('needs libs/video/rsx_native_handoff.h', self.configure(*options, expected=1).stderr)
        (self.sdk / 'libs/video/rsx_native_handoff.h').write_text('#pragma once\n')
        self.assertIn('its hook bridge is not in this repository',
                      self.configure(*options, expected=1).stderr)

    def record_v212(self, stages=('configuration',), tools=None, key='v212_render_adapter_hooks'):
        from tools import v212_render_hooks
        hooks = dict(schema_version=1, stages=list(stages), changed_outputs=['ppu_recomp_001.cpp'],
                     tools=tools if tools is not None else
                     {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in v212_render_hooks.tool_files()})
        (self.recomp / 'provenance.json').write_text(json.dumps({'status': 'complete', key: hooks}))

    def test_v212_reads_only_the_2_12_hook_record(self):
        v212 = ['-DMAG_RENDER_ADAPTER=ON', '-DMAG_RETAIL_V212=ON']
        self.record()
        self.assertIn('tools/v212_render_hooks.py', self.configure(*v212, expected=1).stderr)
        self.record_v212()
        report = self.report_after(*v212)
        self.assertIn('render-adapter-hooks-v212_render_hooks=', report['receipt'])
        self.assertIn('MAG_RENDER_ADAPTER_CONFIGURATION=1', report['lifted'])
        self.record_v212(tools={'tools/render_hooks/common.py': '0' * 64})
        self.assertIn('prepared by a different', self.configure(*v212, expected=1).stderr)
        self.record_v212(stages=('configuration',))
        self.assertIn('without the shadow-view', self.configure(*v212, '-DMAG_RENDER_ADAPTER_SHADOW_VIEW=ON', expected=1).stderr)

    def test_v212_main_submission_needs_the_ring_watch_and_its_stage(self):
        stages = ('configuration', 'update-loop', 'cohort', 'main-submission')
        options = ['-DMAG_RENDER_ADAPTER=ON', '-DMAG_RETAIL_V212=ON', '-DMAG_RENDER_ADAPTER_COHORT=ON',
                   '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION=ON']
        self.located_sdk()
        self.record_v212(stages=stages)
        handoff = self.sdk / 'libs/video/rsx_native_handoff.h'
        self.assertIn('needs cellGcm_native_handoff_ring_watch', self.configure(*options, expected=1).stderr)
        handoff.write_text('int cellGcm_native_handoff_ring_arm(void);\n')
        self.assertIn('needs cellGcm_native_handoff_ring_watch', self.configure(*options, expected=1).stderr)
        handoff.write_text('int cellGcm_native_handoff_ring_watch(const void*, unsigned long long*);\n')
        report = self.report_after(*options)
        bridges = ROOT / 'src/render_adapter'
        self.assertEqual(report['sources'].split(';')[-3:], [
            str(bridges / 'mag_render_main_submission.cpp'), str(bridges / 'mag_render_terminal_io.cpp'),
            str(bridges / 'mag_render_main_capture.cpp')])
        self.assertTrue(report['lifted'].endswith('MAG_RENDER_ADAPTER_COHORT=1;MAG_RENDER_ADAPTER_MAIN_SUBMISSION=1'))
        report = self.report_after(*options, '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=ON')
        self.assertTrue(report['lifted'].endswith('MAG_RENDER_ADAPTER_MAIN_SUBMISSION=1;'
                                                  'MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=1'))
        packet = ('-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=ON', '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET=ON')
        # The packet arm also needs the runtime's bounded register snapshot,
        self.assertIn('needs rsx_draw_engine_native_registers',
                      ' '.join(self.configure(*options, *packet, expected=1).stderr.split()))
        watch = 'int cellGcm_native_handoff_ring_watch(const void*, unsigned long long*);\n'
        registers = 'int rsx_draw_engine_native_registers(const unsigned*, unsigned*, unsigned);\n'
        # and its explicit image lookup, not just a function whose name starts the same way.
        handoff.write_text(watch + registers)
        self.assertIn('PACKET needs rsx_draw_engine_native_image',
                      ' '.join(self.configure(*options, *packet, expected=1).stderr.split()))
        handoff.write_text(watch + registers +
                           'int rsx_draw_engine_native_images_begin(unsigned long long, unsigned long long*);\n')
        self.assertIn('PACKET needs rsx_draw_engine_native_image',
                      ' '.join(self.configure(*options, *packet, expected=1).stderr.split()))
        handoff.write_text(watch + registers + 'int rsx_draw_engine_native_image(const void*, void*);\n')
        report = self.report_after(*options, *packet)
        self.assertTrue(report['lifted'].endswith('MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=1;'
                                                  'MAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET=1'))
        self.assertEqual(report['sources'].split(';')[-4:], [
            str(bridges / 'mag_render_main_submission.cpp'), str(bridges / 'mag_render_terminal_io.cpp'),
            str(bridges / 'mag_render_main_capture.cpp'), str(bridges / 'mag_render_main_targets.cpp')])
        self.assertIn('MAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET requires MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN',
                      ' '.join(self.configure(*options, '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=OFF',
                                              '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET=ON',
                                              expected=1).stderr.split()))
        # Without the hook stage in the lift, on retail v1.0, or without its options' prerequisites.
        self.record_v212(stages=stages[:-1])
        self.assertIn('without the main-submission render hook stage', self.configure(*options, expected=1).stderr)
        self.record_v212(stages=stages)
        self.assertIn('applies only to retail 2.12',
                      self.configure(*[o for o in options if 'V212' not in o], expected=1).stderr)
        self.assertIn('MAG_RENDER_ADAPTER_MAIN_SUBMISSION requires MAG_RENDER_ADAPTER_COHORT', ' '.join(
            self.configure(*[o for o in options if 'COHORT' not in o], expected=1).stderr.split()))
        self.assertIn('MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN requires MAG_RENDER_ADAPTER_MAIN_SUBMISSION', ' '.join(
            self.configure(*options[:3], '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=ON', expected=1).stderr.split()))
        # Off, the stage adds nothing even when the lift carries it.
        report = self.report_after(*options[:3])
        self.assertNotIn('mag_render_main_submission', report['sources'])
        self.assertNotIn('MAIN_SUBMISSION', report['lifted'])

    def report_after(self, *options):
        self.configure(*options)
        return self.report()

    def test_option_dependencies_are_checked(self):
        for options, message in ((['-DMAG_RENDER_ADAPTER_COHORT=ON'], 'requires MAG_RENDER_ADAPTER'),
                                 (['-DMAG_RENDER_ADAPTER=ON', '-DMAG_RENDER_ADAPTER_UI_HANDOFF=ON'],
                                  'requires MAG_RENDER_ADAPTER_COHORT'),
                                 (['-DMAG_RENDER_ADAPTER=ON', '-DMAG_IMAGE=EBOOT'], 'only to the mage_g')):
            self.record()
            self.assertIn(message, self.configure(*options, expected=1).stderr)


if __name__ == '__main__':
    unittest.main()
