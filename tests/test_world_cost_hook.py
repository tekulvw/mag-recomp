"""Standalone 2.12 producer fixture, using only SDK headers."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SDK = Path(os.environ.get('MAG_TEST_SDK', ROOT / 'local/ps3recomp-runtime-v212'))


@unittest.skipUnless(shutil.which('clang++') and (SDK / 'libs/video/rsx_pass_cost.h').exists(),
                     'requires clang++ and the lab runtime headers')
class WorldCostHook(unittest.TestCase):
    def test_producer(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / ('fixture.exe' if os.name == 'nt' else 'fixture')
            includes = (ROOT / 'src', SDK, SDK / 'include', SDK / 'runtime', SDK / 'runtime/spu')
            subprocess.run(['clang++', '-std=c++20', '-Wall', '-Wextra', '-Werror',
                            *('-I' + str(p) for p in includes), ROOT / 'src/mag_extension.cpp',
                            ROOT / 'src/mag_world_cost.cpp', ROOT / 'tests/fixtures/world_cost_fixture.cpp',
                            '-o', binary], check=True)
            for enabled, pm, mode in [('0', '1', 'off'), ('1', '0', 'off'), ('1', '1', 'on')]:
                env = dict(os.environ, MAG_WORLD_COST=enabled, MAG_WORLD_SKIP="0", PS3RECOMP_SPURS_NATIVE_PM=pm)
                subprocess.run([binary, mode], env=env, check=True, timeout=10)


@unittest.skipUnless(shutil.which('cmake'), 'requires cmake')
class WorldCostConfigure(unittest.TestCase):
    def test_optional_sdk_and_receipt(self):
        # Configure the engine's actual opt-in block without a game lift or SDK.
        source = (ROOT / 'CMakeLists.txt').read_text()
        begin = source.index('if(', source.index('# Retail 2.12 lab capture:'))
        block = source[begin:source.index('# The prepared-image handoff', begin)]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'src').mkdir()
            (root/'tools').mkdir()
            (root/'libs/video').mkdir(parents=True)
            for path in ['src/mag_jobio_wws.cpp', 'src/mag_world_cost.cpp',
                         'tools/retained_pass_cost.py', 'tools/retained_world_cost.py']:
                (root/path).touch()
            (root/'CMakeLists.txt').write_text('''
cmake_minimum_required(VERSION 3.20)
project(test NONE)
set(PS3RECOMP_DIR "${CMAKE_CURRENT_SOURCE_DIR}")
set(MAG_IMAGE mage_g)
add_custom_target(test)
''' + block + '''
get_property(sources TARGET test PROPERTY SOURCES)
message(STATUS "sources=${sources}")
foreach(item IN LISTS MAG_RECEIPT_EXTRA)
    message(STATUS "input=${item}")
endforeach()
''')
            for header, retail in [(False, True), (True, True), (True, False)]:
                if header:
                    for ext in ['h', 'inc']:
                        (root/f'libs/video/rsx_pass_cost.{ext}').touch()
                out = subprocess.check_output(['cmake', '-S', root, '-B', root/'build',
                                               '-DMAG_RETAIL_V212='+('ON' if retail else 'OFF')],
                                              text=True)
                self.assertEqual('diagnostics omitted' in out, retail and not header)
                self.assertEqual('mag_world_cost.cpp' in out, header and retail)
                inputs = [line.split('input=', 1)[1] for line in out.splitlines() if 'input=' in line]
                self.assertEqual(len(inputs), 5 if header and retail else 0)
                for item in inputs:
                    name, path = item.split('=', 1)
                    self.assertTrue(name.startswith('v212-world-cost-') and Path(path).is_file())
