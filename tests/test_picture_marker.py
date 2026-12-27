"""Synthetic registration and presentation through the production CMake seam."""
import os
import pathlib
import platform
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('cmake'), 'CMake')
class PictureMarkerTests(unittest.TestCase):
    def test_marker_registration(self):
        for retail in ('OFF', 'ON'):
            with self.subTest(v212=retail), tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp)
                # Compile the shader's coverage function against the fixture's
                # vector types so the pixel checks also run on hosts without a GPU.
                shader = (ROOT / 'src/mag_picture_marker.cpp').read_text()
                coverage = re.search(r'float2 coverage\(.*?\n}', shader, re.S)
                self.assertIsNotNone(coverage)
                (root / 'sdk').mkdir()
                (root / 'sdk/marker_coverage.h').write_text(coverage.group() + '\n')
                video = root / 'sdk/libs/video'
                video.mkdir(parents=True)
                shutil.copyfile(ROOT / 'tests/player_render_backend_fixture.h', video / 'rsx_draw_engine.h')
                (video / 'rsx_vulkan_backend.c').write_text('''#include "rsx_draw_engine.h"
void fixture_register(const rsx_draw_backend* b) { rsx_draw_engine_set_backend(b); }
''')
                (root / 'sdk/CMakeLists.txt').write_text(
                    'add_library(sdk STATIC libs/video/rsx_vulkan_backend.c)\n')
                (root / 'CMakeLists.txt').write_text(f'''cmake_minimum_required(VERSION 3.20)
project(Marker LANGUAGES C CXX)
set(CMAKE_CXX_STANDARD 20)
set(MAG_RETAIL_V212 {retail})
set(MAG_GAME_CONTROLS ON)
set(MAG_IMAGE mage_g)
add_subdirectory(sdk)
add_executable(marker "{ROOT.as_posix()}/tests/picture_marker.cpp")
target_include_directories(marker PRIVATE "{ROOT.as_posix()}/src" sdk)
if(MAG_RETAIL_V212)
    target_compile_definitions(marker PRIVATE MAG_RETAIL_V212=1)
endif()
target_link_libraries(marker PRIVATE sdk)
include("{ROOT.as_posix()}/cmake/MagRenderScale.cmake")
mag_enable_player_render_scale(marker "${{CMAKE_CURRENT_SOURCE_DIR}}/sdk" vulkan)
file(GENERATE OUTPUT "${{CMAKE_BINARY_DIR}}/binary-$<CONFIG>.txt" CONTENT "$<TARGET_FILE:marker>")
''')
                build = root / 'build'
                for args in (['-S', root, '-B', build, '-DCMAKE_BUILD_TYPE=Debug'],
                             ['--build', build, '--config', 'Debug', '--parallel', '2']):
                    result = subprocess.run(['cmake', *args], capture_output=True, text=True, timeout=90)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                binary = (build / 'binary-Debug.txt').read_text()
                result = subprocess.run([binary], capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr.count('not available'), 7, result.stderr)
                self.assertEqual(result.stderr.count('skipping picture'), 1, result.stderr)


@unittest.skipUnless(platform.system() == 'Darwin' and os.getenv('MAG_TEST_METAL_SDK_DIR')
                     and os.getenv('MAG_TEST_METAL_RUNTIME_ARCHIVE'), 'opt-in headless Metal test')
class PictureMarkerMetalTests(unittest.TestCase):
    def test_headless_marker(self):
        sdk = pathlib.Path(os.environ['MAG_TEST_METAL_SDK_DIR'])
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp)
            includes = ['-I' + str(p) for p in (ROOT / 'src', sdk, sdk / 'include', sdk / 'libs/video')]
            objects = []
            for source, flags in (
                    ('tests/picture_marker_metal.m', ['-fobjc-arc', '-Drsx_draw_engine_set_backend=mag_picture_marker_set_backend']),
                    ('src/mag_picture_marker.cpp', ['-DMAG_PICTURE_MARKER_SCALE=1']),
                    ('src/player_render_scale.cpp', ['-Drsx_draw_engine_set_backend=marker_capture_backend']),
                    ('tests/picture_marker_gpu.cpp', [])):
                objects.append(out / (pathlib.Path(source).stem + '.o'))
                compiler = ['clang'] if source.endswith('.m') else ['clang++', '-std=c++20']
                self.run_checked(['xcrun', *compiler, '-O1', *includes, *flags,
                                  '-c', ROOT / source, '-o', objects[-1]])
            binary = out / 'test'
            self.run_checked(['xcrun', 'clang++', *objects, os.environ['MAG_TEST_METAL_RUNTIME_ARCHIVE'],
                              '-Wl,-dead_strip', '-framework', 'Metal', '-framework', 'Cocoa',
                              '-framework', 'QuartzCore', *shlex.split(os.getenv('MAG_TEST_METAL_LINK_FLAGS', '')),
                              '-o', binary])
            for encode, present, aa in [('0', '0', ''), ('1', '0', ''), ('0', '1', ''), ('0', '0', 'fxaa')]:
                env = dict(os.environ, MTL_DEBUG_LAYER='1', PS3RECOMP_RSX_NATIVE_OWNER='0',
                           PS3RECOMP_RSX_ENCODE_THREAD=encode, PS3RECOMP_RSX_PRESENT_THREAD=present,
                           PS3_AA=aa, PS3_SHARPEN='0')
                for scale in ('100', '150', '200', '300'):
                    with self.subTest(scale=scale, encode=encode, present=present, aa=aa):
                        self.assertIn('0 failures', self.run_checked([binary, scale], env))

    def run_checked(self, command, env=None):
        result = subprocess.run(command, capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout
