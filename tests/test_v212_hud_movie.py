"""Exercise the prepared lift using only manufactured functions."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from tools import v212_hud_movie as hud

HEADER = """
#include <cstdint>
#include <cstdio>
struct ppu_context { uint64_t lr; };
#define DRAIN_TRAMPOLINE(ctx) ((void)0)
inline void func_0018D174(ppu_context*) {}
"""
MOVIE = hud.common.signature(hud.MOVIE) + '\n    std::putchar(\'m\');\n}\n'
WRAPPER = (hud.common.signature('0034CE58') + '\n    draw(ctx); DRAIN_TRAMPOLINE(ctx);\n}\n')
SOURCE = ('#include "ppu_recomp.h"\n' + MOVIE
          + 'static void (*volatile draw)(ppu_context*) = &func_008C1C80;\n'
          + WRAPPER + hud.common.signature(hud.UPDATE)
          + '\n' + hud.UpdateLoop.ACCEPTED + '\n}\n')
DRIVER = r"""
#include <cassert>
#include <cstdlib>
int main() {
    ppu_context ctx{};
    const char* path = std::getenv("MAG_HUD_MOVIE_ARM");
    for (int i = 0; i < 8; ++i) {
        if (path && (i == 1 || i == 6)) {
            auto file = std::fopen(path, "w");
            assert(file);
            std::fclose(file);
        }
        if (path && i == 5) assert(!std::remove(path));
        func_000190D4(&ctx);
        std::putchar('+');
        func_0034CE58(&ctx);
        func_0034CE58(&ctx);
    }
}
"""


def fixture(base, source=SOURCE, target=hud.TARGET):
    base.mkdir()
    (base / 'ppu_recomp.h').write_text(HEADER)
    (base / 'ppu_recomp_001.cpp').write_text(source + DRIVER)
    record = dict(target=target, elf_sha256=hud.ELF_SHA256, sdk_revision=hud.LIFTER_REVISION,
                  lifter_role='lifter-ppu-v212', status='complete', exit_code=0, audit_exit=0,
                  outputs={p.name: hud.sha256_file(p) for p in base.iterdir()})
    (base / 'provenance.json').write_text(json.dumps(record))


class HudMovie(unittest.TestCase):
    def test_picture_cadence_and_arming(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base, out = root / 'base', root / 'out'
            fixture(base)
            hud.prepare(base, out)
            self.assertEqual((base / 'ppu_recomp_001.cpp').read_text(), SOURCE + DRIVER)
            with self.assertRaises(ValueError):
                hud.prepare(out, root / 'again')
            binary = root / 'hud'
            subprocess.run(['c++', '-std=c++17', '-O1', *map(str, out.glob('*.cpp')),
                            '-o', str(binary)], check=True)
            clean = {k: v for k, v in os.environ.items() if not k.startswith('MAG_HUD_MOVIE_')}
            for n, arm, pattern, totals in [
                    (None, False, '11111111', None), ('0', True, '11111111', None),
                    ('1', False, '11111111', None), ('2', False, '11111111', None),
                    ('1', True, '10000100', 'drawn=0 skipped=6'),
                    ('3', True, '11101111', 'drawn=5 skipped=1'),
                    ('2', True, '11010110', 'drawn=3 skipped=3')]:
                with self.subTest(n=n, arm=arm):
                    env = clean.copy()
                    if n is not None:
                        env['MAG_HUD_MOVIE_SKIP'] = n
                    if arm:
                        env['MAG_HUD_MOVIE_ARM'] = str(root / ('arm' + n))
                    run = subprocess.run([str(binary)], env=env, check=True, capture_output=True, text=True)
                    self.assertEqual(run.stdout, ''.join('+mm' if x == '1' else '+' for x in pattern))
                    if totals:
                        self.assertIn(totals, run.stderr.splitlines()[-1])
                        self.assertEqual(len(run.stderr.splitlines()), 6)
                    else:
                        self.assertEqual(run.stderr, '')

    def test_only_entry_and_update_are_instrumented(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, out = Path(tmp) / 'base', Path(tmp) / 'out'
            fixture(base)
            hud.prepare(base, out)
            self.assertIn(WRAPPER, (out / 'ppu_recomp_001.cpp').read_text())
            record = json.loads((out / 'provenance.json').read_text())
            self.assertEqual(set(record[hud.KEY]['input_functions']), {hud.MOVIE, hud.UPDATE})

    def test_refuse_changed_seams_or_target(self):
        seam = hud.UpdateLoop.ACCEPTED
        for code, target in [(SOURCE.replace(MOVIE, ''), hud.TARGET),
                             (SOURCE + MOVIE, hud.TARGET),
                             (SOURCE.replace(MOVIE, MOVIE.replace('ctx', 'other')), hud.TARGET),
                             (SOURCE.replace(seam, ''), hud.TARGET),
                             (SOURCE.replace(seam, seam * 2), hud.TARGET),
                             (SOURCE, 'retail-v1.0')]:
            with tempfile.TemporaryDirectory() as tmp:
                base, out = Path(tmp) / 'base', Path(tmp) / 'out'
                fixture(base, code, target)
                with self.assertRaises(ValueError):
                    hud.prepare(base, out)
                self.assertFalse(out.exists())
