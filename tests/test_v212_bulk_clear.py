"""Manufactured lift, VM and mark API for the 2.12 clear experiment."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from tools import v212_bulk_clear as clear
from tools.render_hooks.controls import call

HEADER = """
#include <cstdint>
#include <cstdio>
#include <cstring>
struct ppu_context { uint64_t gpr[32], lr; };
extern "C" uint8_t* vm_base;
extern unsigned original, stubs;
#define DRAIN_TRAMPOLINE(ctx) ((void)0)
"""
VM = """
struct MEMORY_BASIC_INFORMATION { void* BaseAddress; size_t RegionSize; int State, Protect; };
constexpr int MEM_COMMIT = 1, PAGE_READWRITE = 4;
int VirtualQuery(void*, MEMORY_BASIC_INFORMATION*, size_t);
"""
INNER = call('001A0D78', '00B7C534')
OUTER = call('001B2850', clear.CALLER)


def function(name, content):
    return clear.common.signature(name) + '\n' + content + '\n}\n'


SOURCE = ('#include "ppu_recomp.h"\n'
          + function(clear.ENTRY, '    ++original;')
          + function('00B7C534', '    ++stubs; func_00AFA928(ctx);')
          + function(clear.CALLER, INNER) + function(clear.END, OUTER))


def fixture(base, source=SOURCE, target=clear.TARGET):
    base.mkdir()
    (base / 'ppu_recomp.h').write_text(HEADER)
    (base / 'win32_compat.h').write_text(VM)
    (base / 'ppu_recomp_001.cpp').write_text(source)
    record = dict(target=target, elf_sha256=clear.ELF_SHA256, sdk_revision=clear.LIFTER_REVISION,
                  lifter_role='lifter-ppu-v212', status='complete', exit_code=0, audit_exit=0,
                  outputs={p.name: clear.sha256_file(p) for p in base.iterdir()})
    (base / 'provenance.json').write_text(json.dumps(record))


class BulkClear(unittest.TestCase):
    def test_call_and_reservations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base, out = root / 'base', root / 'out'
            fixture(base)
            clear.prepare(base, out)
            self.assertEqual((base / 'ppu_recomp_001.cpp').read_text(), SOURCE)
            with self.assertRaises(ValueError):
                clear.prepare(out, root / 'again')
            binary = root / 'clear'
            driver = Path(__file__).with_name('v212_bulk_clear_fixture.cpp')
            subprocess.run(['c++', '-std=c++17', '-O1', '-I', str(out), str(driver),
                            str(out / 'ppu_recomp_001.cpp'), '-o', str(binary)], check=True)
            for mode in (None, '0', '1', 'yes'):
                env = os.environ.copy()
                env.pop('MAG_BULK_CLEAR', None)
                if mode is not None:
                    env['MAG_BULK_CLEAR'] = mode
                run = subprocess.run([str(binary), str(int(mode == '1'))], env=env,
                                     check=True, capture_output=True, text=True)
                if mode != '1':
                    self.assertEqual(run.stderr, '')
                    continue
                self.assertIn('matches=1 marked=2 late=0 fallback=1', run.stderr)
                self.assertIn('matches=1 marked=0 late=2 fallback=0', run.stderr)
                self.assertIn('matches=0 marked=0 late=0 fallback=0', run.stderr)
                rows = [dict(field.split('=') for field in line.split()[1:])
                        for line in run.stderr.splitlines()]
                self.assertEqual(rows[0]['fallback'], '0')
                # The fifth call moves an otherwise eligible pool. Do not rebind it.
                moved = rows[4]
                self.assertEqual((moved['matches'], moved['fallback'], moved['map_ns']), ('1', '1', '0'))
                for row in rows:
                    checks, mapping, fill = (int(row[key]) for key in ('checks_ns', 'map_ns', 'fill_ns'))
                    self.assertGreaterEqual(checks, mapping)
                    self.assertGreaterEqual(int(row['ns']), checks + fill)
                    if row['fallback'] == '1' or row['matches'] == '0':
                        self.assertEqual(fill, 0)

    def test_refuse_wrong_or_missing_call(self):
        for code, target in [(SOURCE.replace(INNER, ''), clear.TARGET),
                             (SOURCE.replace(INNER, INNER + '\n' + INNER), clear.TARGET),
                             (SOURCE.replace('00B7C534', '00B7C538'), clear.TARGET),
                             (SOURCE.replace(OUTER, ''), clear.TARGET),
                             (SOURCE, 'retail-v1.0')]:
            with tempfile.TemporaryDirectory() as tmp:
                base, out = Path(tmp) / 'base', Path(tmp) / 'out'
                fixture(base, code, target)
                with self.assertRaises(ValueError):
                    clear.prepare(base, out)
                self.assertFalse(out.exists())
