"""Per-target guest identities of the render adapter observers (synthetic, no game files)."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIDGES = ROOT / 'src/render_adapter'
FIELDS = ('config_state_slot', 'config_manager_slot', 'engine_toc', 'helper_return', 'engine_manager_slot',
          'engine_state_slot', 'engine_half_slot', 'manager_parameters', 'manager_corners', 'view_pose',
          'view_scalar_a', 'view_scalar_b', 'state_initialized')
# The v1.0 observer's identities as they were before the table existed; they must not change.
V1 = (0x4448, 0x444c, 0x1b94d70, 0xd15794, -0x2858, -0x285c, -0x2490, 0x1504, 0x15b0, 0x10, 0x60, 0xa24, 2)
# Retail 2.12: one TOC, the helper's 2.12 return address; the corner block is not qualified (0).
V212 = (-0x2324, -0x2320, 0x15eca10, 0x1bbd30, -0x2320, -0x2324, 0x2140, 0x1504, 0, 0x10, 0x60, 0xa24, 2)
# The cohort observers' identities, as `name=value` lines from the table (flattened arrays).
COHORT_FIELDS = (
    ('regular[0].lr', 'regular[0].toc', 'regular[1].lr', 'regular[1].toc', 'minimap_lr[0]', 'minimap_lr[1]',
     'main_lr[0]', 'main_lr[1]', 'sort_lr', 'depth_sort_lr', 'root_lr', 'depth_root_lr', 'producer_lr',
     'join_lr[0]', 'join_lr[1]', 'join_type[0]', 'join_type[1]', 'join_dependency', 'join_own_list', 'regular_barrier_lr',
     'minimap_barrier_lr[0]', 'minimap_barrier_lr[1]', 'regular_barrier_identity', 'minimap_barrier_identity',
     'sort_submit_lr[0]', 'sort_submit_lr[1]', 'sort_submit_lr[2]', 'sort_submit_lr[3]', 'sort_selected_seam',
     'sort_type_slot', 'sort_types[0]', 'sort_types[1]', 'sort_types[2]', 'flush_submit_lr', 'flush_main_type',
     'flush_depth_type', 'flush_shadow_type', 'marker_slot', 'root_frame', 'reg_camera', 'reg_bucket', 'reg_pass', 'reg_marker', 'reg_submit_bucket',
     'producer_sources', 'renderer_arena', 'marker_block', 'marker_camera_stride'))
# The v1.0 cohort observer's identities as they were before the table existed; they must not change.
COHORT_V1 = (0x14200, 0x1b25b30, 0xd11834, 0x1b94d70, 0xded2c, 0, 0xd11714, 0, 0xd11268, 0xd0d0b8, 0xd11438,
             0xd0c3a8, 0xd0d1c0, 0xd11358, 0xd11368, 0x1f6c740, 0x1f6c560, 0x1e82ef0, 0x1e82ef0, 0xd0d044, 0xd09a08, 0,
             0x1e0eb14, 0x1e0eb24, 0xcfdbb0, 0xcfdcac, 0xcfdda8, 0xcfdea4, 1, -0x2ab4, 0, 0, 0, 0xcff5a4,
             0x1f6b930, 0x1f6ba00, 0, -0x2af8, 0x4d0, 14, 17, 19, 25, 24, 1, 0x31d0, 0x2bb0, 0x140)
# Retail 2.12: unqualified identities are 0 and unqualified registers -1, so their checks decline. The
# seam trace qualified the join dependency, the Regular barrier's identity and the sort and flush job
# types; the minimap barrier's identity and the camera, bucket and pass registers stay unqualified.
COHORT_V212 = (0x1956c, 0x15eca10, 0x1b7e04, 0x15eca10, 0xc2344, 0xc236c, 0x1b7e68, 0x1b7d74, 0x1b78a8, 0x1b3894,
               0x1b7a88, 0x1b2ddc, 0x1b3998, 0x1b79a0, 0x1b79b0, 0x176a610, 0x176a430, 0x1768cf0, 0x1768c00, 0x1b3820,
               0x1b0de0, 0x1b0d7c, 0x1768914, 0, 0x1abd74, 0x1abe74, 0x1abf74, 0x1ac074, 0, 0, 0x1769c10,
               0x1769ce0, 0x1769db0, 0x1ad8bc, 0x1769730, 0x1769800, 0x17698d0, 0x1b98, 0x7d0, -1, -1, -1, 25, -1,
               0, 0x31d0, 0x2bb0, 0x140)
PPU_STUB = '''#pragma once
#include <cstdint>
struct ppu_context { uint64_t gpr[32]; double fpr[32]; uint64_t lr, ctr, cr, xer; uint64_t thread_id; };
uint32_t vm_read32(uint64_t);
'''


@unittest.skipUnless(shutil.which('c++'), 'needs a C++ compiler')
class FrontendSeams(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / 'ppu_recomp.h').write_text(PPU_STUB)

    def selected(self, *definitions, header='mag_render_frontend_seams', fields=FIELDS):
        source = self.tmp / 'print.cpp'
        source.write_text(f'#include "{header}.h"\n#include <cstdio>\nint main() {{\n'
                          f'    const auto& s = {header};\n'
                          + ''.join(f'    std::printf("%lld\\n", (long long)s.{field});\n' for field in fields)
                          + '}\n')
        binary = self.tmp / 'print'
        subprocess.run(['c++', '-std=c++17', f'-I{BRIDGES}', *definitions, str(source), '-o', str(binary)], check=True)
        return tuple(int(line) for line in subprocess.run([str(binary)], capture_output=True, text=True,
                                                          check=True).stdout.split())

    def test_each_target_selects_its_own_table(self):
        self.assertEqual(self.selected(), V1)
        self.assertEqual(self.selected('-DMAG_RETAIL_V212=0'), V1)
        self.assertEqual(self.selected('-DMAG_RETAIL_V212=1'), V212)

    def test_each_target_selects_its_own_cohort_table(self):
        cohort = {'header': 'mag_render_cohort_seams', 'fields': COHORT_FIELDS}
        self.assertEqual(self.selected(**cohort), COHORT_V1)
        self.assertEqual(self.selected('-DMAG_RETAIL_V212=1', **cohort), COHORT_V212)

    def test_2_12_sort_and_flush_job_types_are_distinct(self):
        types = dict(zip(COHORT_FIELDS, COHORT_V212))
        sort = [types[f'sort_types[{i}]'] for i in range(3)]
        flush = [types['flush_main_type'], types['flush_depth_type'], types['flush_shadow_type']]
        joins = [types['join_type[0]'], types['join_type[1]']]
        self.assertEqual(len(set(sort + flush + joins)), len(sort + flush + joins))
        self.assertNotIn(0, sort + flush)

    def test_the_second_join_may_name_the_list_the_frame_end_hook_gives_it(self):
        # src/mag_frame_end_free.cpp changes that call's list before the join's scope reads it.
        hook = (ROOT / 'src/mag_frame_end_free.cpp').read_text()
        sites = [[int(value, 16) for value in site] for site in
                 re.findall(r'constexpr Site site = \{(\w+), (\w+), (\w+)\};', hook)]
        v212, v1 = (dict(zip(COHORT_FIELDS, table)) for table in (COHORT_V212, COHORT_V1))
        self.assertEqual(sites, [[v212['join_type[1]'], v212['join_dependency'], v212['join_own_list']]])
        # v1.0 has no such hook: its second join accepts only the one list, as its first does.
        self.assertEqual(v1['join_own_list'], v1['join_dependency'])

    def test_no_build_specific_identity_is_shared_between_targets(self):
        for index in (FIELDS.index('engine_toc'), FIELDS.index('helper_return'), FIELDS.index('config_state_slot')):
            self.assertNotEqual(V1[index], V212[index])

    def test_the_cohort_bridge_compiles_for_both_targets(self):
        # The last: a 2.12 packet build, where the Submit and Reset seams also feed the Main
        # submission's sort confirmation.
        for target in ([], ['-DMAG_RETAIL_V212=1'],
                       ['-DMAG_RETAIL_V212=1', '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION=1',
                        '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=1', '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET=1']):
            with self.subTest(target=target):
                subprocess.run(['c++', '-std=c++20', '-fsyntax-only', f'-I{self.tmp}', f'-I{BRIDGES}',
                                f'-I{ROOT / "src"}', '-DMAG_RENDER_ADAPTER_COHORT=1', *target,
                                str(BRIDGES / 'mag_render_cohort_bridge.cpp')], check=True)

    def test_the_seam_trace_counts_only_while_armed(self):
        # The program prints the trace state at each step; between steps it creates or removes the
        # arm file and waits past the 250 ms re-check interval.
        source = self.tmp / 'arm.cpp'
        source.write_text('#include "mag_render_seam_trace.h"\n#include <chrono>\n#include <cstdio>\n#include <thread>\n'
                          'int main(int argc, char** argv) {\n'
                          '    auto step = [] { std::this_thread::sleep_for(std::chrono::milliseconds(300)); };\n'
                          '    std::printf("%d", mag_render_seam_trace_active());\n'
                          '    if (argc > 1) { std::fclose(std::fopen(argv[1], "wb")); step(); }\n'
                          '    std::printf("%d", mag_render_seam_trace_active());\n'
                          '    if (argc > 1) { std::remove(argv[1]); step(); }\n'
                          '    std::printf("%d", mag_render_seam_trace_active());\n}\n')
        binary = self.tmp / 'arm'
        subprocess.run(['c++', '-std=c++17', f'-I{BRIDGES}', str(source), '-o', str(binary)], check=True)
        arm = self.tmp / 'armed'

        def run(**env):
            environment = {k: v for k, v in os.environ.items() if not k.startswith('MAG_RENDER_ADAPTER_SEAM_TRACE')}
            return subprocess.run([str(binary), str(arm)], env={**environment, **env}, capture_output=True,
                                  text=True, check=True).stdout

        self.assertEqual(run(), '000')
        self.assertEqual(run(MAG_RENDER_ADAPTER_SEAM_TRACE='1'), '111')
        self.assertEqual(run(MAG_RENDER_ADAPTER_SEAM_TRACE='1', MAG_RENDER_ADAPTER_SEAM_TRACE_ARM=str(arm)), '010')
        self.assertEqual(run(MAG_RENDER_ADAPTER_SEAM_TRACE_ARM=str(arm)), '000')

    def test_the_update_loop_bridge_compiles_for_both_targets(self):
        for target in ([], ['-DMAG_RETAIL_V212=1']):
            with self.subTest(target=target):
                subprocess.run(['c++', '-std=c++20', '-fsyntax-only', f'-I{self.tmp}', f'-I{BRIDGES}',
                                f'-I{ROOT / "src"}', *target, str(BRIDGES / 'mag_render_update_loop.cpp')], check=True)

    def test_the_bridge_compiles_for_both_targets(self):
        for target in ([], ['-DMAG_RETAIL_V212=1']):
            for stage in ([], ['-DMAG_RENDER_ADAPTER_SHADOW_VIEW=1']):
                with self.subTest(target=target, stage=stage):
                    subprocess.run(['c++', '-std=c++20', '-fsyntax-only', f'-I{self.tmp}', f'-I{BRIDGES}',
                                    f'-I{ROOT / "src"}', *target, *stage,
                                    str(BRIDGES / 'mag_render_frontend_bridge.cpp')], check=True)


if __name__ == '__main__':
    unittest.main()
