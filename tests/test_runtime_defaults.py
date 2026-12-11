"""Fresh launches use the pinned SDK baseline; explicit diagnostic overrides survive."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
DEFAULTS={'SPU_DISPATCH_CACHE':'1','SPU_MFC_LOOKUP_CACHE':'1','SPU_FLOAT_RZ':'1','PS3_VERBOSE':'0',
          'PS3RECOMP_GCM_INLINE_NO_GPU_WAIT':'1','MAG_NATIVE_CONSUMER':'1',
          'PS3RECOMP_RSX_DEFERRED_REPORTS':'1','PS3RECOMP_RSX_DEFERRED_REPORT_BATCH':'256',
          'PS3RECOMP_RSX_DEFERRED_REPORT_CAPACITY':'8192',
          'PS3RECOMP_RSX_EARLY_LABEL_RELEASE':'1','PS3RECOMP_RSX_EARLY_FIFO_SYNC':'1','PS3RECOMP_RSX_GPU_DEPTH_VIEW':'1',
          'PS3RECOMP_PPU_STORE_FASTPATH':'1','SPU_REGION_FRAMED':'1','SPU_INTERP_REJOIN_PREFILTER':'1',
          'PS3RECOMP_SPURS_WORKLOAD_STACK_ARG9':'1','PS3RECOMP_GCM_FAST_WALK':'1','PS3RECOMP_SPU_TASK_POOL':'1',
          'PS3RECOMP_COH_VERSIONS':'1','PS3RECOMP_GCM_SPU_PUT_KICK':'1'}
LINUX_VULKAN={'PS3RECOMP_VK_BATCHED_ENGINE':'1','PS3RECOMP_VK_MERGE_PASSES':'1','PS3RECOMP_VK_DESCRIPTOR_REUSE':'1','PS3RECOMP_RSX_PRESENT_THREAD':'1'}
if sys.platform.startswith('linux'): DEFAULTS.update(LINUX_VULKAN)
MACOS_METAL={'PS3RECOMP_RSX_ENCODE_THREAD':'1'}
if sys.platform=='darwin': DEFAULTS.update(MACOS_METAL)
MFC_FAST={'PS3RECOMP_MFC_FAST':'1'}
DEFAULTS.update(MFC_FAST)   # Windows, Linux and macOS
CHANNEL_INLINE={'PS3RECOMP_SPU_CHANNEL_INLINE':'1'}
if sys.platform=='win32' or sys.platform.startswith('linux'): DEFAULTS.update(CHANNEL_INLINE)
WALKER={'PS3RECOMP_RSX_PIPELINE_REUSE':'1','PS3RECOMP_RSX_VERTEX_SIMD':'1','PS3RECOMP_RSX_VS_CONSTANT_ROWS':'1'}
if sys.platform=='win32' or sys.platform.startswith('linux'): DEFAULTS.update(WALKER)
IB_FAST={'PS3RECOMP_SPU_IB_FAST':'1'}
if sys.platform=='win32' or sys.platform.startswith('linux'): DEFAULTS.update(IB_FAST)
NATIVE_PM={'PS3RECOMP_SPURS_NATIVE_PM':'1'}
if sys.platform=='win32' or sys.platform.startswith('linux'): DEFAULTS.update(NATIVE_PM)   # off on macOS
PAD_CLAIM={'PS3RECOMP_PAD_CLAIM_ON_INPUT':'1'}
if sys.platform=='win32': DEFAULTS.update(PAD_CLAIM)   # Windows controllers through SDL2
# SDL watches for Windows controllers on its own thread, which reads the message window its Raw
# Input controller driver registers; unread, it starved the game window's keyboard and mouse Raw Input.
SDL_THREAD={'SDL_JOYSTICK_THREAD':'1'}
if sys.platform=='win32': DEFAULTS.update(SDL_THREAD)
KEYS=tuple(DEFAULTS)+tuple(PAD_CLAIM)+tuple(SDL_THREAD)+('RUST_MIN_STACK','MAG_NATIVE_EDGEGEOM')+tuple(LINUX_VULKAN)+tuple(MACOS_METAL)+tuple(MFC_FAST)+tuple(CHANNEL_INLINE)+tuple(WALKER)+tuple(IB_FAST)+tuple(NATIVE_PM)


def windows_block_settings():
    """The Setting{} names and values inside the header's `#if defined(_WIN32)` blocks."""
    import re
    text=(ROOT/'src/mag_runtime_defaults.h').read_text()
    found={}
    for block in re.findall(r'#if defined\(_WIN32\)\n(.*?)#endif', text, re.S):
        found.update(re.findall(r'Setting\{"([A-Z0-9_]+)", "([^"]*)"\}', block))
    return found


class WindowsControllerDefaultsTests(unittest.TestCase):
    def test_windows_runs_sdl_controller_watching_on_its_own_thread(self):
        """With a controller attached, keyboard and mouse Raw Input must still reach the game window."""
        settings=windows_block_settings()
        self.assertEqual(settings.get('SDL_JOYSTICK_THREAD'),'1')
        self.assertEqual(settings.get('PS3RECOMP_PAD_CLAIM_ON_INPUT'),'1')

@unittest.skipUnless(shutil.which('clang++'),'clang++ required')
class RuntimeDefaultsTests(unittest.TestCase):
    def test_defaults_and_explicit_overrides(self):
        self.assertTrue((ROOT/'src/mag_runtime_defaults.h').is_file(), 'runtime defaults are missing')
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp)
            source=tmp/'test.cpp'
            source.write_text('''#include "mag_runtime_defaults.h"
#include <cstdio>
int main() { if (mag_apply_runtime_defaults()) return 2;
for (auto k : {'''+','.join(f'"{k}"' for k in DEFAULTS)+'''}) { const char* v=std::getenv(k); std::printf("%s=%s\\n",k,v?v:"<unset>"); } }
''')
            subprocess.run(['clang++','-std=c++17','-Wall','-Wextra','-Werror','-I'+str(ROOT/'src'),str(source),'-o',str(tmp/'test')],check=True,capture_output=True,text=True)
            base={k:v for k,v in os.environ.items() if k not in KEYS}
            result=subprocess.run([str(tmp/'test')],env=base,check=True,capture_output=True,text=True)
            self.assertEqual(result.stdout.splitlines(),[f'{k}={v}' for k,v in DEFAULTS.items()])
            # Every switch can be turned off (or otherwise overridden) from the environment.
            overrides={k:('shadow' if k=='SPU_DISPATCH_CACHE' else '0') for k in DEFAULTS}
            result=subprocess.run([str(tmp/'test')],env={**base,**overrides},check=True,capture_output=True,text=True)
            self.assertEqual(result.stdout.splitlines(),[f'{k}={v}' for k,v in overrides.items()])

    def test_retail_v212_builds_alone_grant_every_entitlement(self):
        """MAG 2.12 asks NP for entitlements and upgrade licenses by ID; v1.0 builds never set the grant."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp)
            source=tmp/'test.cpp'
            source.write_text('''#include "mag_runtime_defaults.h"
#include <cstdio>
int main() { if (mag_apply_runtime_defaults()) return 2;
const char* v=std::getenv("PS3RECOMP_NP_ENTITLEMENTS"); std::printf("%s\\n",v?v:"<unset>"); }
''')
            base={k:v for k,v in os.environ.items() if k not in KEYS and k!='PS3RECOMP_NP_ENTITLEMENTS'}
            for defines,expected in (([],'<unset>'),(['-DMAG_RETAIL_V212=1'],'*')):
                subprocess.run(['clang++','-std=c++17','-Wall','-Wextra','-Werror',*defines,'-I'+str(ROOT/'src'),
                                str(source),'-o',str(tmp/'test')],check=True,capture_output=True,text=True)
                result=subprocess.run([str(tmp/'test')],env=base,check=True,capture_output=True,text=True)
                self.assertEqual(result.stdout.strip(),expected,defines)
            # An explicit value, an empty one included, still wins.
            result=subprocess.run([str(tmp/'test')],env={**base,'PS3RECOMP_NP_ENTITLEMENTS':''},check=True,capture_output=True,text=True)
            self.assertEqual(result.stdout.strip(),'')

    @unittest.skipUnless(shutil.which('clang') and shutil.which('ar'),'clang and ar required')
    def test_defaults_reach_sdk_constructors(self):
        """An SDK constructor that reads its switches before main() sees the defaults."""
        keys=('PS3RECOMP_RSX_DEFERRED_REPORTS','PS3RECOMP_RSX_DEFERRED_REPORT_BATCH','PS3RECOMP_RSX_DEFERRED_REPORT_CAPACITY',
              'PS3RECOMP_RSX_EARLY_LABEL_RELEASE','PS3RECOMP_RSX_EARLY_FIFO_SYNC','PS3RECOMP_COH_VERSIONS')
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp)
            # Stands in for cellGcmSys.c: a default-priority constructor in a static library.
            (tmp/'sdk.c').write_text('#include <stdio.h>\n#include <stdlib.h>\nchar seen[512];\n'
                '__attribute__((constructor)) static void sdk_init(void) { size_t n = 0;\n'
                + ''.join(f'  {{ const char* v = getenv("{k}"); n += snprintf(seen + n, sizeof seen - n, "{k}=%s\\n", v ? v : "<unset>"); }}\n' for k in keys)
                + '}\n')
            (tmp/'main.cpp').write_text('#include <cstdio>\nextern "C" char seen[512];\nint main() { std::fputs(seen, stdout); }\n')
            run=lambda *argv: subprocess.run(list(argv),check=True,capture_output=True,text=True,cwd=tmp)
            run('clang','-c','sdk.c','-o','sdk.o'); run('ar','rcs','libsdk.a','sdk.o')
            run('clang++','-std=c++17','-Wall','-Wextra','-Werror','-I'+str(ROOT/'src'),'-c',
                str(ROOT/'src/mag_runtime_defaults_early.cpp'),'-o','early.o')
            run('clang++','-std=c++17','-c','main.cpp','-o','main.o')
            builds=[['main.o','early.o','libsdk.a']]  # as the game links: its objects, then the SDK library
            if sys.platform.startswith('linux'):
                builds.append(['sdk.o','main.o','early.o'])  # ELF honours the constructor priority in any order
            base={k:v for k,v in os.environ.items() if k not in KEYS}
            for i,objects in enumerate(builds):
                run('clang++',*objects,'-o',f'game{i}')
                result=subprocess.run([str(tmp/f'game{i}')],env=base,check=True,capture_output=True,text=True)
                self.assertEqual(result.stdout.splitlines(),[f'{k}={DEFAULTS[k]}' for k in keys],objects)
                result=subprocess.run([str(tmp/f'game{i}')],env={**base,**{k:'0' for k in keys}},check=True,capture_output=True,text=True)
                self.assertEqual(result.stdout.splitlines(),[f'{k}=0' for k in keys])  # explicit values still win

    def test_native_edge_default_requires_linked_build_and_precedes_static_flags(self):
        """The default follows the link on every platform; no runtime or game needed."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp)
            # Match the runtime's C++ static cached flag, before main() applies defaults.
            (tmp/'edge.cpp').write_text('#include <cstdlib>\n#include <cstring>\n'
                'const bool enabled = [] { const char* e = std::getenv("MAG_NATIVE_EDGEGEOM"); '
                'return e && !std::strcmp(e, "1"); }();\n'
                'extern "C" bool edge_enabled() { return enabled; }\n')
            (tmp/'main.cpp').write_text('#include <cstdio>\nextern "C" bool edge_enabled();\n'
                'int main() { std::printf("%d\\n", edge_enabled()); }\n')
            base={k:v for k,v in os.environ.items() if k not in KEYS}
            for linux in (False, True):
                for linked, v212 in ((False, False), (True, False), (True, True)):
                    with self.subTest(linux=linux, linked=linked, v212=v212):
                        # Select only this header's platform branch; on macOS glibc stays off.
                        flags=['-D__linux__=1' if linux else '-U__linux__']
                        if linked: flags += ['-DMAG_HAS_NATIVE_EDGEGEOM=1']
                        # Retail 2.12 links it for an A/B and keeps it off until one shows a gain.
                        if v212: flags += ['-DMAG_RETAIL_V212=1']
                        binary=tmp/f'flags-{int(linux)}-{int(linked)}-{int(v212)}'
                        # Put edge.o before early.o: ELF must use priority, not link order.
                        # Mach-O uses link order, so keep its early constructor first.
                        sources=[ROOT/'src/mag_runtime_defaults_early.cpp', tmp/'edge.cpp', tmp/'main.cpp']
                        if sys.platform.startswith('linux'): sources.reverse()
                        subprocess.run(['clang++','-std=c++17','-Wall','-Wextra','-Werror',
                            '-I'+str(ROOT/'src'),*flags,*map(str,sources),'-o',str(binary)],
                            check=True,capture_output=True,text=True)
                        for value, expected in ((None,int(linked and not v212)),('0',0),('1',1),('',0)):
                            env=base if value is None else {**base,'MAG_NATIVE_EDGEGEOM':value}
                            result=subprocess.run([str(binary)],env=env,check=True,capture_output=True,text=True)
                            self.assertEqual(result.stdout.strip(),str(expected),(linux,linked,value))

    @unittest.skipUnless(sys.platform.startswith('linux'),'glibc static TLS is carved from thread stacks only on Linux')
    def test_rust_threads_keep_their_stack_beside_static_tls(self):
        # A large static TLS block, as the runtime has: a Rust-style 2 MiB
        # thread stack would keep almost none of it usable.
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp)
            source=tmp/'test.cpp'
            source.write_text('''#include "mag_runtime_defaults.h"
#include <pthread.h>
// External linkage and volatile access keep the block from being optimized away.
__attribute__((used)) thread_local unsigned char big_tls[3u << 20];
static void* run(void* out) {
    volatile unsigned char frame[6u << 20];
    volatile unsigned char* tls = big_tls;
    frame[0] = 1; frame[sizeof frame - 1] = 2; tls[0] = 3; tls[sizeof big_tls - 1] = 4;
    *(int*)out = frame[0] + frame[sizeof frame - 1] + tls[0] + tls[sizeof big_tls - 1];
    return nullptr;
}
int main() {
    if (mag_apply_runtime_defaults()) return 2;
    const char* value = std::getenv("RUST_MIN_STACK");
    std::printf("RUST_MIN_STACK=%s\\n", value ? value : "");
    if (!value) return 0;
    pthread_attr_t attr; pthread_attr_init(&attr);
    if (pthread_attr_setstacksize(&attr, std::strtoull(value, nullptr, 10))) return 3;
    pthread_t t; int sum = 0;
    if (pthread_create(&t, &attr, run, &sum)) return 4;
    pthread_join(t, nullptr);
    return sum == 10 ? 0 : 5;
}
''')
            subprocess.run(['clang++','-std=c++17','-Wall','-Wextra','-Werror','-I'+str(ROOT/'src'),str(source),'-o',str(tmp/'test'),'-pthread','-ldl'],check=True,capture_output=True,text=True)
            base={k:v for k,v in os.environ.items() if k not in KEYS}
            result=subprocess.run([str(tmp/'test')],env=base,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertGreaterEqual(int(result.stdout.split('=',1)[1]),(8<<20)+(3<<20))
            result=subprocess.run([str(tmp/'test')],env={**base,'RUST_MIN_STACK':'123'},capture_output=True,text=True)
            self.assertEqual(result.stdout.strip(),'RUST_MIN_STACK=123')

if __name__=='__main__': unittest.main()
