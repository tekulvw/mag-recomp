"""The retail 2.12 WWS job I/O capture (src/mag_jobio_wws.cpp) against a stand-in native job
manager and recorder: inert by default, selection by resident module, counts, skip and arm file,
the service log, and a halted job. Manufactured data only."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'tests/fixtures'


def compiler():
    return shutil.which('clang++')


def runtime_checkout():
    for candidate in (os.environ.get('MAG_TEST_SDK'), ROOT / 'local/ps3recomp-runtime-v212', ROOT / 'local/ps3recomp-runtime'):
        if candidate and (Path(candidate) / 'runtime/spu/spurs_native_pm.h').is_file():
            return Path(candidate)
    return None


@unittest.skipUnless(compiler() and runtime_checkout(), 'clang++ and a ps3recomp runtime with native policy modules required')
class JobIoWws(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        sdk = runtime_checkout()
        cls.binary = Path(cls.tmp.name) / ('fixture.exe' if sys.platform == 'win32' else 'fixture')
        flags = ['-std=c++20', '-O1', '-Wall', '-Wextra', '-Werror']
        if sys.platform == 'win32':
            flags += ['-D_CRT_SECURE_NO_WARNINGS']
        subprocess.run([compiler(), *flags, '-I' + str(ROOT / 'src'), '-I' + str(sdk / 'runtime/spu'),
                        '-I' + str(sdk / 'runtime'), '-I' + str(sdk), '-I' + str(sdk / 'include'),
                        str(ROOT / 'src/mag_extension.cpp'), str(ROOT / 'src/mag_jobio_wws.cpp'),
                        str(FIXTURES / 'jobio_wws_fixture.cpp'), '-o', str(cls.binary)],
                       check=True, capture_output=True, text=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_fixture(self, mode, **env):
        base = {k: v for k, v in os.environ.items() if not k.startswith('MAG_JOB_IO') and k != 'PS3RECOMP_SPURS_NATIVE_PM'}
        run = subprocess.run([str(self.binary), mode], capture_output=True, text=True, env=dict(base, **env), timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn(f'PASS jobio-wws {mode}', run.stdout)
        return run.stderr

    def test_inert_without_both_variables(self):
        with tempfile.TemporaryDirectory() as out:
            for env in ({}, {'PS3RECOMP_SPURS_NATIVE_PM': '1'}, {'PS3RECOMP_SPURS_NATIVE_PM': '1', 'MAG_JOB_IO_DIR': out},
                        {'PS3RECOMP_SPURS_NATIVE_PM': '1', 'MAG_JOB_IO_MODULES': '0x01000000'}):
                err = self.run_fixture('inert', **env)
                self.assertNotIn('jobio-wws', err)
            self.assertEqual(os.listdir(out), [])

    def test_needs_native_policy_modules(self):
        with tempfile.TemporaryDirectory() as out:
            for npm in ('0', ''):
                err = self.run_fixture('lifted', MAG_JOB_IO_DIR=out, MAG_JOB_IO_MODULES='0x01000000',
                                       PS3RECOMP_SPURS_NATIVE_PM=npm)
                self.assertIn('needs the native SPURS policy modules', err)
            self.assertEqual(os.listdir(out), [])

    def test_records_listed_modules(self):
        with tempfile.TemporaryDirectory() as out:
            err = self.run_fixture('record', MAG_JOB_IO_DIR=out, MAG_JOB_IO_MODULES='0x01000000, 0x02000000',
                                   MAG_JOB_IO_COUNT='2', MAG_JOB_IO_SKIP='1', PS3RECOMP_SPURS_NATIVE_PM='1')
            self.assertIn('recording 2 job(s) of each of 2 module(s)', err)
            self.assertIn('done: 2 recordings of each listed module', err)
            self.assertEqual(sorted(os.listdir(out)),
                             [f'job-{i:04d}.{kind}' for i in range(4) for kind in ('jobio', 'services.json')])

    def test_arm_file(self):
        with tempfile.TemporaryDirectory() as out:
            self.run_fixture('arm', MAG_JOB_IO_DIR=out, MAG_JOB_IO_MODULES='0x01000000',
                             MAG_JOB_IO_ARM=os.path.join(out, 'armed'), PS3RECOMP_SPURS_NATIVE_PM='1')

    def test_halted_job_is_recorded_and_halts(self):
        with tempfile.TemporaryDirectory() as out:
            self.run_fixture('halt', MAG_JOB_IO_DIR=out, MAG_JOB_IO_MODULES='0x01000000', PS3RECOMP_SPURS_NATIVE_PM='1')

    def test_bad_module_list_turns_it_off(self):
        with tempfile.TemporaryDirectory() as out:
            err = self.run_fixture('lifted', MAG_JOB_IO_DIR=out, MAG_JOB_IO_MODULES='0x01000000,banana',
                                   PS3RECOMP_SPURS_NATIVE_PM='1')
            self.assertIn('entry not understood', err)
            self.assertEqual(os.listdir(out), [])


if __name__ == '__main__':
    unittest.main()
