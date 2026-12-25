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
