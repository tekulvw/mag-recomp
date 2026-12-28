"""The camera hook on synthetic PPU calls, without an SDK, a display or game inputs."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from tools import provenance, v212_fov_hooks as fov
from tools.prepare_inputs import sha256_file
from tools.render_hooks.controls import call

ROOT = Path(__file__).resolve().parents[1]
HEADER = """#pragma once
#include <stdint.h>
struct ppu_context { uint64_t lr, gpr[32]; double fpr[32]; };
uint32_t vm_read32(uint32_t);
"""


def synthetic_calls():
    body = 'void camera_calls(ppu_context* ctx, double angle) {\n'
    for lr in ('001DC0E0', '001DC0E4', '001DC0E8'):
        body += '        ctx->fpr[1] = angle;\n' + call(lr, '001E60C4') + '\n'
    return body + '}\n'


class CameraLift(unittest.TestCase):
    def test_one_exact_call(self):
        original = synthetic_calls()
        hooked = fov.instrument_source(original, fov.ELF)
        self.assertEqual(hooked.count(fov.BEFORE), 1)
        self.assertEqual(hooked.replace(fov.BEFORE, ''), original)
        self.assertEqual(fov.instrument_source(hooked, fov.ELF), hooked)
        for wrong in (original * 2, original.replace('001E60C4', '00000000'),
                      original + fov.BEFORE, hooked.replace('fpr[1]', 'fpr[0]')):
            with self.assertRaises(ValueError):
                fov.instrument_source(wrong, fov.ELF)
        with self.assertRaises(ValueError):
            fov.instrument_source(original, '0' * 64)
        with self.assertRaises(ValueError):
            fov.review_record(fov.ELF, '0' * 40)

    def test_provenance(self):
        raw = synthetic_calls()
        hooked = fov.instrument_source(raw, fov.ELF)
        review = fov.review_record(fov.ELF, fov.LIFTER)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            def validate(source, marker=review, duplicate=False):
                files = {}
                for i in range(2 if duplicate else 1):
                    unit = root / f'ppu_recomp_{i:03}.cpp'
                    unit.write_text(source)
                    files[unit.name] = sha256_file(unit)
                record = dict(status='complete', exit_code=0, audit_exit=0, target='retail-v2.12',
                              elf_sha256=fov.ELF, lifter_role='lifter-ppu-v212',
                              sdk_revision=fov.LIFTER, outputs=files)
                if marker:
                    record[fov.KEY] = marker
                (root / 'provenance.json').write_text(json.dumps(record))
                provenance.validate_lift(root, fov.ELF, 'retail-v2.12')

            validate(raw, None)  # old lift, no option
            validate(hooked)
            for source, marker in ((raw, review), (hooked, None), (hooked, dict(review, callee='0'))):
                with self.assertRaises(ValueError):
                    validate(source, marker)
            with self.assertRaises(ValueError):
                validate(hooked, duplicate=True)

    def test_engine_only(self):
        cmake = (ROOT / 'CMakeLists.txt').read_text()
        block = cmake[cmake.index('if(MAG_IMAGE STREQUAL "mage_g" AND MAG_RETAIL_V212)\n'
                                  '    target_sources(${PROJECT_NAME} PRIVATE src/mag_frame_end_free.cpp)'):]
        self.assertIn('src/v212_field_of_view.cpp', block.split('\nendif()', 1)[0])
        self.assertIn('src/main.cpp APPEND PROPERTY COMPILE_DEFINITIONS MAG_V212_ENGINE=1', cmake)
        main = (ROOT / 'src/main.cpp').read_text()
        boot = main[main.index('uint32_t entry = ppu_load_elf'):main.index('if (auto start = mag_extension()->start)')]
        self.assertEqual(boot.count('#ifdef MAG_V212_ENGINE'), 1)
        guarded = boot.split('#ifdef MAG_V212_ENGINE\n')[1].split('#ifdef MAG_V212_WIDE_VIEW')[0]
        self.assertIn('mag::install_v212_fov(getenv("MAG_VERTICAL_FOV_DEGREES"));', guarded)
        self.assertIn('mag::apply_edge_smoothing(getenv("MAG_EDGE_SMOOTHING"), render_scale, vm_base, ppu_vm_size);', guarded)
        self.assertEqual(main.count('mag::install_v212_fov('), 1)
        for name in ('mag_field_of_view.h', 'mag_edge_smoothing.h', 'v212_field_of_view.h', 'v212_field_of_view.cpp'):
            self.assertIn('=${CMAKE_CURRENT_SOURCE_DIR}/src/' + name + '"', block.split('\nendif()', 1)[0])


class CameraRuntime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / 'ppu_recomp.h').write_text(HEADER)
        fixture = root / 'camera.cpp'
        fixture.write_text((ROOT / 'tests/v212_field_of_view.cpp').read_text() +
                           fov.instrument_source(synthetic_calls(), fov.ELF))
        cls.engines = {}
        for site in (True, False):
            binary = root / (str(site) + ('.exe' if os.name == 'nt' else ''))
            subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            '-DMAG_RETAIL_V212=1', *(['-DMAG_V212_FOV_SITE=1'] if site else []),
                            '-I' + str(root), '-I' + str(ROOT / 'src'), str(fixture),
                            str(ROOT / 'src/v212_field_of_view.cpp'), '-o', str(binary)], check=True, timeout=60)
            cls.engines[site] = binary

    def test_mapping(self):
        subprocess.run([self.engines[True]], check=True, timeout=10)

    def run_camera(self, value, expected=55, bounds='last', site=True):
        result = subprocess.run([self.engines[site], value, str(expected), bounds],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        status = '' if value in ('absent', '', '55') else str(expected) if expected != 55 else 'unavailable'
        self.assertEqual(result.stderr, f'[mag] Vertical field of view: {status}\n' if status else '')

    def test_default_and_invalid_settings_install_nothing(self):
        for value in ('absent', '', '55', '54', '76', '065', '70.0', ' 60', '6a', '-1'):
            with self.subTest(value=value):
                self.run_camera(value)

    def test_calls_and_readiness(self):
        for setting in range(56, 76):
            self.run_camera(str(setting), setting)
        self.run_camera('75', 75, 'full')

    def test_unavailable(self):
        for bounds in ('short', 'null'):
            self.run_camera('75', bounds=bounds)
        self.run_camera('75', site=False)
