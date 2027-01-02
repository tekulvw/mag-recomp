"""The build's receipt step (cmake/MagProvenance.cmake): its arguments arrive whole from any folder."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.provenance import expand_arguments_file

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'tests/fixtures/cmake_provenance'
# The retail 2.12 engine records about 60 entries.
ENTRIES = 80
# cmd.exe's limit is 8191 characters. The step's own few paths must stay far below it.
COMMAND_LIMIT = 4000


def compiler():
    return shutil.which('clang') or (None if os.name == 'nt' else shutil.which('cc'))


@unittest.skipUnless(shutil.which('cmake') and shutil.which('ninja') and compiler(), 'cmake, ninja and a C compiler required')
class ReceiptStepTests(unittest.TestCase):
    def project(self, folder):
        tmp = Path(tempfile.mkdtemp(prefix='mag-receipt-')).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        source = tmp / folder / 'p'
        shutil.copytree(FIXTURE, source)
        return source

    def configure(self, source, entries=ENTRIES):
        result = subprocess.run(['cmake', '-S', str(source), '-B', str(source / 'b'), '-G', 'Ninja', f'-DMAG_REPO={ROOT.as_posix()}',
                                 f'-DCMAKE_C_COMPILER={Path(compiler()).as_posix()}', f'-DPython3_EXECUTABLE={Path(sys.executable).as_posix()}',
                                 f'-DENTRIES={entries}'], capture_output=True, text=True, errors='replace')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def build(self, source):
        return subprocess.run(['cmake', '--build', str(source / 'b'), '--target', 'MagRecomp'], capture_output=True, text=True,
                              errors='replace', env={**os.environ, 'MAG_REPO': str(ROOT), 'PYTHONUTF8': '1'})

    def receipt(self, source):
        return json.loads((source / 'b/MagRecomp.receipt.json').read_text(encoding='utf-8'))

    def assert_recorded(self, source, entries=ENTRIES):
        result = self.build(source)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        binary = (source / 'b' / ('MagRecomp.exe' if os.name == 'nt' else 'MagRecomp')).as_posix()
        here = source.as_posix()
        want = ['--binary', binary, '--sdk', f'{here}/sdk', '--recomp', f'{here}/lift']
        for i in range(1, entries + 1):
            want += ['--receipt-extra', f'fixture-entry-{i}={here}/src/fixture_entry_{i}.cpp']
        self.assertTrue((source / 'b/MagRecomp.receipt.json').is_file(), result.stdout + result.stderr)
        got = self.receipt(source)
        self.assertEqual([item.replace('\\', '/') for item in got], want)

    def test_folders_with_spaces_and_special_characters(self):
        # A default install folder under a Windows user name with a space, and a long one.
        folders = ['Users/Anna Maria Smith/MAG-build', 'Games and Emulators/A rather long folder name/MAG-build',
                   'plain_but_rather_long_folder_name_without_any_space/MAG-build',
                   "it's 100% (new)", 'J\u00f6rg \u6e38\u620f']
        if os.name != 'nt':
            # CMake's own generated commands cannot enter a folder with & or ^ on Windows.
            folders.append('R&D ^ $HOME')
        for folder in folders:
            with self.subTest(folder=folder):
                source = self.project(folder)
                self.configure(source)
                self.assert_recorded(source)

    def test_command_stays_short_however_many_entries_there_are(self):
        source = self.project('Users/Anna Maria Smith/MAG-build')
        lengths = []
        for entries in (1, 300):
            self.configure(source, entries)
            files = [source / 'b/build.ninja', *(source / 'b').rglob('*.bat')]
            commands = [line for path in files for line in path.read_text(encoding='utf-8', errors='replace').splitlines()
                        if 'record.py' in line]
            self.assertTrue(commands)
            lengths.append(max(map(len, commands)))
        self.assertEqual(lengths[0], lengths[1])
        self.assertLess(lengths[1], COMMAND_LIMIT)

    def test_a_changed_list_runs_the_step_again_and_an_unchanged_one_does_not(self):
        source = self.project('a b')
        runs = source / 'runs'
        self.configure(source, 3)
        self.assert_recorded(source, 3)
        self.configure(source, 3)
        self.assert_recorded(source, 3)
        self.assertEqual(runs.read_text(), 'x')
        self.configure(source, 4)
        self.assert_recorded(source, 4)
        self.assertEqual(runs.read_text(), 'xx')

    def test_a_failed_step_fails_the_build_with_its_message(self):
        source = self.project('Users/Anna Maria Smith/MAG-build')
        (source / 'fail').touch()
        self.configure(source)
        result = self.build(source)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('fixture receipt failure', result.stdout + result.stderr)
        # The step runs again on the next build, although the executable was linked.
        (source / 'fail').unlink()
        self.assert_recorded(source)


class ArgumentsFileTests(unittest.TestCase):
    def write(self, data):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / 'arguments file.txt'
        path.write_bytes(data)
        return str(path)

    def test_lines_are_literal_arguments_in_place(self):
        lines = ['--receipt-extra', 'a=C:/x y/@b "c" %d% \u00e9\u2028\u6e38', '--arguments-file', '']
        path = self.write(('\n'.join(lines) + '\n').encode())
        self.assertEqual(expand_arguments_file(['--binary', 'x', '--arguments-file', path, '--movie-playback']),
                         ['--binary', 'x', *lines, '--movie-playback'])

    def test_windows_line_ends_empty_files_and_plain_command_lines(self):
        self.assertEqual(expand_arguments_file(['--arguments-file', self.write(b'a\r\nb c\r\n')]), ['a', 'b c'])
        self.assertEqual(expand_arguments_file(['--arguments-file', self.write(b'')]), [])
        for argv in ([], ['--recomp', 'x'], ['--arguments-file']):
            self.assertEqual(expand_arguments_file(argv), argv)

    def test_the_tool_reads_the_file(self):
        path = self.write(b'--sdk\nsome sdk\n--recomp\nsome lift\n--receipt-extra\nno-separator\n')
        result = subprocess.run([sys.executable, str(ROOT / 'tools/provenance.py'), '--binary', 'x', '--arguments-file', path],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('--receipt-extra needs NAME=PATH', result.stderr)


class CMakeListsTests(unittest.TestCase):
    def test_the_build_passes_its_receipt_arguments_through_the_file(self):
        text = (ROOT / 'CMakeLists.txt').read_text(encoding='utf-8')
        self.assertEqual(text.count('mag_record_build('), 1)
        for command in re.findall(r'add_custom_command\(.*?VERBATIM\)', text, re.S):
            self.assertNotIn('provenance.py', command)


if __name__ == '__main__':
    unittest.main()
