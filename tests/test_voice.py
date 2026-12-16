"""The opt-in MAG voice service (src/voice, docs/voice-chat.md): synthetic checks of the core, the
guest glue against a stand-in runtime, and the build switch. No game data."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / 'src/voice'


def compiler():
    return shutil.which('clang++') or (None if os.name == 'nt' else shutil.which('c++'))


def runtime_checkout():
    for candidate in (os.environ.get('MAG_TEST_SDK'), ROOT / 'local/ps3recomp-runtime'):
        if candidate and (Path(candidate) / 'runtime/ppu/ppu_context.h').is_file():
            return Path(candidate)
    return None


def opus():
    """(include flags, link flags) for Opus, or None: MAG_TEST_OPUS_ROOT (an install prefix),
    pkg-config, or the system's default paths."""
    root = os.environ.get('MAG_TEST_OPUS_ROOT')
    if root:
        lib = Path(root) / 'lib'
        archive = next((p for p in (lib / 'libopus.a', lib / 'opus.lib') if p.is_file()), None)
        return (['-I' + str(Path(root) / 'include')], [str(archive)] if archive else ['-L' + str(lib), '-lopus'])
    if shutil.which('pkg-config'):
        run = subprocess.run(['pkg-config', '--cflags', '--libs', 'opus'], capture_output=True, text=True)
        if run.returncode == 0:
            flags = run.stdout.split()
            includes = [f[:-len('/opus')] if f.endswith('/opus') else f for f in flags if f.startswith('-I')]
            return (includes, [f for f in flags if not f.startswith('-I')])
    if Path('/usr/include/opus/opus.h').is_file():
        return ([], ['-lopus'])
    return None


def build(binary, sources, includes, extra=((), ())):
    flags = ['-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror']
    if sys.platform == 'win32':
        flags += ['-D_CRT_SECURE_NO_WARNINGS']
    else:
        flags += ['-pthread']
    result = subprocess.run([compiler(), *flags, *('-I' + str(i) for i in includes), *extra[0], *map(str, sources),
                             '-o', str(binary), *extra[1]],
                            capture_output=True, text=True, timeout=300)
    if result.returncode:
        raise AssertionError(result.stdout + result.stderr)


def clean_env(**extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith(('MAG_VOICE', 'MAG_GAME_CONTROLS', 'VOICE_TEST'))}
    env.update(extra)
    return env


@unittest.skipUnless(compiler(), 'clang++ required')
class VoiceCore(unittest.TestCase):
    def test_core_rules_and_trace(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / ('core.exe' if sys.platform == 'win32' else 'core')
            build(binary, [SOURCES / 'mag_voice_core.cpp', ROOT / 'tests/voice_core.cpp'], [SOURCES])
            trace = Path(tmp) / 'trace.jsonl'
            run = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60,
                                 env=clean_env(VOICE_TRACE_PATH=str(trace)))
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn('PASS voice core', run.stdout)
            events = [json.loads(line) for line in trace.read_text().splitlines()]
            self.assertTrue(any(e['event'] == 'summary' for e in events))
            for event in events:
                # Sizes, counts and times only: every value is a number or a short name.
                for key, value in event.items():
                    self.assertTrue(isinstance(value, (int, float)) or key == 'event', (key, value))


@unittest.skipUnless(compiler(), 'clang++ required')
class VoiceOutput(unittest.TestCase):
    def test_mute_keeps_voice_off_devices_and_the_clock_paces(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / ('output.exe' if sys.platform == 'win32' else 'output')
            build(binary, [SOURCES / 'mag_voice_output.cpp', ROOT / 'tests/voice_output_stub.cpp',
                           ROOT / 'tests/voice_output.cpp'], [SOURCES])
            run = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, env=clean_env())
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn('PASS voice output', run.stdout)


@unittest.skipUnless(compiler() and opus(), 'clang++ and Opus (MAG_TEST_OPUS_ROOT, pkg-config or libopus-dev) required')
class VoiceOpus(unittest.TestCase):
    def test_tone_survives_the_codec_and_two_services(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / ('opus.exe' if sys.platform == 'win32' else 'opus')
            build(binary, [SOURCES / 'mag_voice_core.cpp', SOURCES / 'mag_voice_opus.cpp', SOURCES / 'mag_voice_capture.cpp',
                           ROOT / 'tests/voice_opus.cpp'],
                  [SOURCES], opus())
            run = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, env=clean_env())
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn('PASS voice opus', run.stdout)


def build_glue(binary, push_to_talk=False):
    sdk = runtime_checkout()
    flags = opus()
    if push_to_talk:
        flags = (['-DMAG_VOICE_PUSH_TO_TALK=1', *flags[0]], flags[1])
    build(binary, [ROOT / 'src/mag_extension.cpp', SOURCES / 'mag_voice_core.cpp', SOURCES / 'mag_voice_opus.cpp',
                   SOURCES / 'mag_voice_capture.cpp', SOURCES / 'mag_voice_output.cpp', ROOT / 'tests/voice_output_stub.cpp',
                   SOURCES / 'mag_voice_hle.cpp', ROOT / 'tests/voice_hle.cpp'],
          [ROOT / 'src', ROOT / 'src/game_controls', SOURCES, sdk / 'runtime', sdk / 'include'], flags)


@unittest.skipUnless(compiler(), 'clang++ required')
class VoiceCapture(unittest.TestCase):
    def test_ring_resampler_gate_and_missing_microphone(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / ('capture.exe' if sys.platform == 'win32' else 'capture')
            build(binary, [SOURCES / 'mag_voice_core.cpp', SOURCES / 'mag_voice_capture.cpp', ROOT / 'tests/voice_capture.cpp'],
                  [SOURCES])
            run = subprocess.run([str(binary)], capture_output=True, text=True, timeout=120, env=clean_env())
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn('PASS voice capture', run.stdout)


def sdl_flags():
    for tool in (['pkg-config', '--cflags', 'sdl2'], ['sdl2-config', '--cflags']):
        if not shutil.which(tool[0]):
            continue
        run = subprocess.run(tool, capture_output=True, text=True)
        if run.returncode == 0:
            # SDL's own flags name include/SDL2; the sources include <SDL2/SDL.h> where it exists.
            return [f[:-len('/SDL2')] if f.endswith('/SDL2') else f for f in run.stdout.split()] + run.stdout.split()
    if Path('/usr/include/SDL2/SDL.h').is_file():
        return []
    return None


class VoiceBackends(unittest.TestCase):
    """The host capture backends compile (they need a device to run, so only the portable part is
    exercised above)."""

    def compile_only(self, cxx, source, extra=()):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I' + str(SOURCES), *extra, '-c',
                                     str(SOURCES / source), '-o', str(Path(tmp) / 'backend.o')],
                                    capture_output=True, text=True, timeout=300)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(compiler() and sdl_flags() is not None, 'clang++ and SDL2 (pkg-config) required')
    def test_sdl_capture_compiles(self):
        self.compile_only(compiler(), 'mag_voice_capture_sdl.cpp', sdl_flags())

    @unittest.skipUnless((sys.platform == 'win32' and compiler()) or shutil.which('x86_64-w64-mingw32-g++'),
                         'a Windows compiler (or MinGW) required')
    def test_wasapi_capture_compiles(self):
        cxx = compiler() if sys.platform == 'win32' else shutil.which('x86_64-w64-mingw32-g++')
        self.compile_only(cxx, 'mag_voice_capture_wasapi.cpp')


@unittest.skipUnless(compiler() and runtime_checkout() and opus(),
                     'clang++, a ps3recomp runtime checkout and Opus required')
class VoiceGuestGlue(unittest.TestCase):
    def test_off_unless_selected_and_big_endian_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / ('hle.exe' if sys.platform == 'win32' else 'hle')
            build_glue(binary)
            for env in (clean_env(), clean_env(MAG_VOICE_TEST_TONE='0'), clean_env(MAG_VOICE_MODE='off'),
                        clean_env(MAG_VOICE_MODE='open'), clean_env(MAG_VOICE_VOLUME='50'),
                        clean_env(MAG_VOICE_INPUT='USB Headset')):
                off = subprocess.run([str(binary), 'disabled'], capture_output=True, text=True, timeout=60, env=env)
                self.assertEqual(off.returncode, 0, off.stdout + off.stderr)
            trace = Path(tmp) / 'hle.jsonl'
            on = subprocess.run([str(binary), 'pattern'], capture_output=True, text=True, timeout=60,
                                env=clean_env(MAG_VOICE_TEST_TONE='pattern', MAG_VOICE_TRACE=str(trace)))
            self.assertEqual(on.returncode, 0, on.stdout + on.stderr)
            self.assertIn('PASS voice hle pattern', on.stdout)
            events = [json.loads(line) for line in trace.read_text().splitlines()]
            names = [e['event'] for e in events]
            for name in ('init', 'create_port', 'connect', 'port_info', 'start', 'read', 'write', 'end', 'summary'):
                self.assertIn(name, names)
            summary = [e for e in events if e['event'] == 'summary'][-1]
            self.assertGreater(summary['received_blocks'], 0)
            self.assertEqual(summary['received_blocks'], summary['pattern_ok'])
            tone = subprocess.run([str(binary), 'tone'], capture_output=True, text=True, timeout=60,
                                  env=clean_env(MAG_VOICE_TEST_TONE='tone', MAG_VOICE_VOLUME='80'))
            self.assertEqual(tone.returncode, 0, tone.stdout + tone.stderr)
            self.assertIn('PASS voice hle tone', tone.stdout)
            # Push to talk needs the controls adapter: without it the player mode only receives
            # and never opens the microphone.
            receive = subprocess.run([str(binary), 'receive'], capture_output=True, text=True, timeout=60,
                                     env=clean_env(MAG_VOICE_MODE='ptt'))
            self.assertEqual(receive.returncode, 0, receive.stdout + receive.stderr)
            self.assertIn('PASS voice hle receive', receive.stdout)
            self.assertIn('no push to talk: this build has no controls adapter', receive.stderr)

            # The game connects talkers to the headset output: the host stream plays them. Muted (and in
            # tests, where no device exists) a silent clock paces and counts them; nothing piles up.
            for mute in ('1', None):
                trace = Path(tmp) / f'secondary-{mute}.jsonl'
                env = clean_env(MAG_VOICE_TEST_TONE='tone', MAG_VOICE_TRACE=str(trace))
                env.pop('PS3_MUTE', None)
                if mute:
                    env['PS3_MUTE'] = mute
                headset = subprocess.run([str(binary), 'secondary'], capture_output=True, text=True, timeout=60, env=env)
                self.assertEqual(headset.returncode, 0, headset.stdout + headset.stderr)
                self.assertIn('PASS voice hle secondary', headset.stdout)
                self.assertIn('PS3_MUTE' if mute else 'no device in the test build', headset.stderr)
                events = [json.loads(line) for line in trace.read_text().splitlines()]
                output = [e for e in events if e['event'] == 'output']
                self.assertEqual(len(output), 1)
                self.assertEqual(output[0]['device'], 0)  # no device in tests, muted or not
                summary = [e for e in events if e['event'] == 'summary'][-1]
                self.assertGreater(summary['frames_decoded'], 0)
                self.assertGreater(summary['samples_played'], 0)
                self.assertEqual(summary['samples_dropped'], 0)

    def test_push_to_talk_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / ('ptt.exe' if sys.platform == 'win32' else 'ptt')
            build_glue(binary, push_to_talk=True)
            run = subprocess.run([str(binary), 'ptt'], capture_output=True, text=True, timeout=60,
                                 env=clean_env(MAG_VOICE_MODE='ptt', MAG_VOICE_INPUT='Stand-in'))
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn('PASS voice hle ptt', run.stdout)
            self.assertIn('push to talk mode', run.stderr)
            self.assertEqual(run.stderr.count('microphone open'), 1)
            self.assertNotIn('MAG_VOICE_AGC', run.stderr)  # the level control is on by default
            # MAG_VOICE_AGC=0 sends the microphone at its own level; anything else but 1 is named and ignored.
            for value, said in (('0', 'MAG_VOICE_AGC=0: the microphone is sent at its own level'),
                                ('loud', 'MAG_VOICE_AGC=loud is not 0 or 1; the microphone level control stays on')):
                agc = subprocess.run([str(binary), 'ptt'], capture_output=True, text=True, timeout=60,
                                     env=clean_env(MAG_VOICE_MODE='ptt', MAG_VOICE_INPUT='Stand-in', MAG_VOICE_AGC=value))
                self.assertEqual(agc.returncode, 0, agc.stdout + agc.stderr)
                self.assertIn('PASS voice hle ptt', agc.stdout)
                self.assertIn(said, agc.stderr)
            # A lab mode wins and never opens the microphone.
            lab = subprocess.run([str(binary), 'pattern'], capture_output=True, text=True, timeout=60,
                                 env=clean_env(MAG_VOICE_MODE='ptt', MAG_VOICE_TEST_TONE='pattern'))
            self.assertEqual(lab.returncode, 0, lab.stdout + lab.stderr)
            self.assertNotIn('microphone', lab.stderr)
            # No device: receive-only, said once, never fatal.
            missing = subprocess.run([str(binary), 'ptt'], capture_output=True, text=True, timeout=60,
                                     env=clean_env(MAG_VOICE_MODE='ptt', VOICE_TEST_MIC='none'))
            self.assertEqual(missing.returncode, 0, missing.stdout + missing.stderr)
            self.assertEqual(missing.stderr.count('no microphone (no capture device); voice is receive-only'), 1)
            # The controls adapter switched off at run time: receive-only, the microphone never opened.
            off = subprocess.run([str(binary), 'receive'], capture_output=True, text=True, timeout=60,
                                 env=clean_env(MAG_VOICE_MODE='ptt', MAG_GAME_CONTROLS='0'))
            self.assertEqual(off.returncode, 0, off.stdout + off.stderr)
            self.assertIn('the controls adapter is off (MAG_GAME_CONTROLS=0); voice is receive-only', off.stderr)


class VoiceBuildSwitch(unittest.TestCase):
    def test_off_by_default_and_engine_only(self):
        module = (ROOT / 'cmake/MagVoice.cmake').read_text()
        self.assertRegex(module, r'option\(MAG_VOICE "[^"]*" OFF\)')
        self.assertIn('if(NOT MAG_VOICE)\n        return()', module)
        # The launcher image gets only the settings windows' definition, never the service.
        launcher = module[module.index('if(NOT image STREQUAL "mage_g")'):]
        launcher = launcher[:launcher.index('endif()')]
        self.assertIn('return()', launcher)
        self.assertLess(module.index('MAG_PLAYER_VOICE_SUPPORTED=1'), module.index('if(NOT image STREQUAL "mage_g")'))
        self.assertLess(module.index('if(NOT image STREQUAL "mage_g")'), module.index('target_sources('))
        lists = (ROOT / 'CMakeLists.txt').read_text()
        self.assertIn('include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagVoice.cmake")', lists)
        self.assertIn('mag_enable_voice(${PROJECT_NAME} "${PS3RECOMP_DIR}" "${MAG_IMAGE}")', lists)
        self.assertIn('list(APPEND MAG_RECEIPT_EXTRA ${MAG_VOICE_RECEIPT_EXTRA})', lists)

    def test_retail_v212_includes_the_same_opt_in_service(self):
        # Voice binds no title address, so 2.12 takes the identical opt-in module: both target
        # branches include it and enable it, and with MAG_VOICE off nothing is added on either.
        lists = (ROOT / 'CMakeLists.txt').read_text()
        include = 'include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagVoice.cmake")'
        enable = 'mag_enable_voice(${PROJECT_NAME} "${PS3RECOMP_DIR}" "${MAG_IMAGE}")'
        self.assertEqual(lists.count(include), 2)
        self.assertEqual(lists.count(enable), 2)
        v212 = lists[lists.index('if(NOT MAG_RETAIL_V212)\n    include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagExtensions.cmake")'):]
        v212 = v212[v212.index('else()'):v212.index('endif()')]
        self.assertIn(include, v212)
        # 2.12 also includes the controls adapter, whose push to talk voice reads (its own 2.12 table).
        self.assertIn('MagControls', v212)
        # The render frontend module defines its options only; MagRetailTarget refuses them on 2.12
        # outside the lab option.
        self.assertIn('include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagRender.cmake")', v212)
        # Every Apple engine (both targets) builds the settings module, so Objective-C++ is on for
        # the permission request too.
        apple = lists[lists.index('if(APPLE)\n    target_sources(${PROJECT_NAME} PRIVATE src/mag_env_cache.cpp)'):]
        apple = apple[:apple.index('else()')]
        self.assertIn('enable_language(OBJC OBJCXX)', apple)
        self.assertIn('mag_enable_player_settings(${PROJECT_NAME} "${PS3RECOMP_DIR}")', apple)
        self.assertNotIn('MAG_RETAIL_V212', apple)
        guard = (ROOT / 'cmake/MagRetailTarget.cmake').read_text()
        rejected = guard[guard.index('set(_unported'):guard.index('foreach(_switch IN LISTS _unported')]
        self.assertNotIn('MAG_VOICE', rejected)
        self.assertNotIn('MAG_GAME_CONTROLS', rejected)
        self.assertIn('MAG_RENDER_ADAPTER', rejected)

    def test_receipt_extras_are_paths_the_receipt_can_hash(self):
        # A MAG_VOICE=ON engine build hashes every receipt extra (tools/provenance.py); a value that
        # is not a file or directory fails the build after linking. Configure a stand-in project.
        if not shutil.which('cmake'):
            self.skipTest('cmake required')
        from tools.provenance import extension_record
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)
            shutil.copytree(SOURCES, p / 'src/voice')
            (p / 'cmake').mkdir()
            shutil.copyfile(ROOT / 'cmake/MagVoice.cmake', p / 'cmake/MagVoice.cmake')
            (p / 'opus/include/opus').mkdir(parents=True)
            (p / 'opus/include/opus/opus.h').write_text('')
            (p / 'opus/lib').mkdir()
            for name in ('libopus.a', 'opus.lib'):
                (p / 'opus/lib' / name).write_bytes(b'')
            (p / 'sdl2').mkdir()
            (p / 'sdl2/SDL2Config.cmake').write_text('set(SDL2_INCLUDE_DIRS "${CMAKE_CURRENT_LIST_DIR}")\n'
                                                     'set(SDL2_LIBRARIES "")\n')
            (p / 'main.cpp').write_text('int main() { return 0; }\n')
            (p / 'CMakeLists.txt').write_text(
                'cmake_minimum_required(VERSION 3.20)\nproject(Fixture C CXX)\nadd_executable(fixture main.cpp)\n'
                'include(cmake/MagVoice.cmake)\nmag_enable_voice(fixture "${CMAKE_SOURCE_DIR}/sdk" mage_g)\n'
                'file(WRITE "${CMAKE_BINARY_DIR}/voice-extra.txt" "${MAG_VOICE_RECEIPT_EXTRA}")\n')
            for sdl in ('OFF', 'ON'):
                build_dir = p / f'build-{sdl}'
                args = ['cmake', '-S', str(p), '-B', str(build_dir), '-DMAG_VOICE=ON', '-DMAG_OPUS_ROOT=' + str(p / 'opus'),
                        '-DSDL2_DIR=' + str(p / 'sdl2'), '-DPS3RECOMP_PAD_USE_SDL2=' + sdl]
                if shutil.which('ninja'):
                    args += ['-G', 'Ninja']
                result = subprocess.run(args, capture_output=True, text=True, timeout=300)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                entries = dict(item.split('=', 1) for item in (build_dir / 'voice-extra.txt').read_text().split(';'))
                self.assertEqual(set(entries), {'voice-sources', 'voice-build', 'voice-opus', 'voice-capture', 'voice-output'})
                backend = 'wasapi' if sys.platform == 'win32' and sdl == 'OFF' else 'sdl'
                self.assertEqual(Path(entries['voice-capture']).name, f'mag_voice_capture_{backend}.cpp')
                self.assertEqual(Path(entries['voice-output']).name, f'mag_voice_output_{backend}.cpp')
                record = extension_record(entries)
                self.assertIn('sha256', record['voice-capture'])
                self.assertIn('sha256', record['voice-output'])

    def test_registers_only_from_its_start_callback(self):
        glue = (SOURCES / 'mag_voice_hle.cpp').read_text()
        # Handlers are registered in one place, after the environment selected a mode.
        self.assertEqual(len(re.findall(r'ps3_hle_register_ctx\(ps3_compute_nid', glue)), 1)
        start = glue[glue.index('void voice_start('):glue.index('struct Registration')]
        self.assertLess(start.index('return;'), start.index('ps3_hle_register_ctx('))
        # After the player settings exported MAG_VOICE_* (main.cpp: extensions' prepare, then the
        # settings, then the ELF load and the extensions' start).
        self.assertIn('callbacks.start = voice_start;', glue)
        self.assertNotIn('callbacks.prepare', glue)
        main = (ROOT / 'src/main.cpp').read_text()
        self.assertLess(main.index('mag_player_settings_prepare()'), main.index('mag_extension()->start'))
        # The fork is not patched: no SDK source is renamed or replaced.
        self.assertNotIn('libs/audio', (ROOT / 'cmake/MagVoice.cmake').read_text())


if __name__ == '__main__':
    unittest.main()
