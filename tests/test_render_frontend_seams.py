"""Per-target guest identities of the configuration and Shadow view observers (synthetic, no game files)."""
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

    def selected(self, *definitions):
        source = self.tmp / 'print.cpp'
        source.write_text('#include "mag_render_frontend_seams.h"\n#include <cstdio>\nint main() {\n'
                          '    const auto& s = mag_render_frontend_seams;\n'
                          + ''.join(f'    std::printf("%lld\\n", (long long)s.{field});\n' for field in FIELDS)
                          + '}\n')
        binary = self.tmp / 'print'
        subprocess.run(['c++', '-std=c++17', f'-I{BRIDGES}', *definitions, str(source), '-o', str(binary)], check=True)
        return tuple(int(line) for line in subprocess.run([str(binary)], capture_output=True, text=True,
                                                          check=True).stdout.split())

    def test_each_target_selects_its_own_table(self):
        self.assertEqual(self.selected(), V1)
        self.assertEqual(self.selected('-DMAG_RETAIL_V212=0'), V1)
        self.assertEqual(self.selected('-DMAG_RETAIL_V212=1'), V212)

    def test_no_build_specific_identity_is_shared_between_targets(self):
        for index in (FIELDS.index('engine_toc'), FIELDS.index('helper_return'), FIELDS.index('config_state_slot')):
            self.assertNotEqual(V1[index], V212[index])

    def test_the_bridge_compiles_for_both_targets(self):
        for target in ([], ['-DMAG_RETAIL_V212=1']):
            for stage in ([], ['-DMAG_RENDER_ADAPTER_SHADOW_VIEW=1']):
                with self.subTest(target=target, stage=stage):
                    subprocess.run(['c++', '-std=c++20', '-fsyntax-only', f'-I{self.tmp}', f'-I{BRIDGES}',
                                    f'-I{ROOT / "src"}', *target, *stage,
                                    str(BRIDGES / 'mag_render_frontend_bridge.cpp')], check=True)


if __name__ == '__main__':
    unittest.main()
