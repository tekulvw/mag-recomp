from pathlib import Path
import shutil
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('clang++'), 'C++ compiler required')
class V212BootTests(unittest.TestCase):
    def test_v212_uses_player_runtime_defaults_without_title_adapters(self):
        from tests import test_runtime_defaults as player
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / 'defaults.cpp'; binary = root / 'defaults'
            source.write_text('#include "mag_runtime_defaults.h"\n#include <cstdio>\n#include <cassert>\n'
                'int main() { assert(mag_apply_runtime_defaults() == 0);\n'
                'assert(getenv("MAG_NATIVE_EDGEGEOM") == nullptr);\n'
                'assert(getenv("PS3RECOMP_SPU_BODY_FASTPATH") == nullptr);\n'
                'for(auto key : {' + ','.join('"'+key+'"' for key in player.DEFAULTS) +
                '}) { const char* value=getenv(key); std::printf("%s=%s\\n",key,value?value:"<unset>"); } }\n')
            subprocess.run(['clang++','-std=c++17','-DMAG_RETAIL_V212=1','-I',str(ROOT/'src'),
                str(source),'-o',str(binary)],check=True,capture_output=True)
            env={key:value for key,value in os.environ.items() if key not in player.KEYS and key!='PS3RECOMP_SPU_BODY_FASTPATH'}
            result=subprocess.run([str(binary)],env=env,check=True,capture_output=True,text=True)
            self.assertEqual(result.stdout.splitlines(),[key+'='+value for key,value in player.DEFAULTS.items()])
            overrides={key:'0' for key in player.DEFAULTS}
            result=subprocess.run([str(binary)],env={**env,**overrides},check=True,capture_output=True,text=True)
            self.assertEqual(result.stdout.splitlines(),[key+'=0' for key in player.DEFAULTS])

    def test_v212_alone_waits_on_rsx_semaphore_acquires(self):
        """2.12's SPU MLAA output is complete only after the RSX waits at its acquire; v1.0 keeps the runtime default."""
        keys=('GCM_SEMA_ACQUIRE','GCM_SEMA_ACQUIRE_MS')
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/'sema.cpp'; binary=root/'sema'
            source.write_text('#include "mag_runtime_defaults.h"\n#include <cstdio>\n'
                'int main() { if (mag_apply_runtime_defaults()) return 2;\n'
                'for (auto key : {' + ','.join('"'+key+'"' for key in keys) + '}) {'
                ' const char* value=getenv(key); std::printf("%s=%s\\n",key,value?value:"<unset>"); } }\n')
            env={key:value for key,value in os.environ.items() if key not in keys}
            for defines,expected in (([],['GCM_SEMA_ACQUIRE=<unset>','GCM_SEMA_ACQUIRE_MS=<unset>']),
                                     (['-DMAG_RETAIL_V212=1'],['GCM_SEMA_ACQUIRE=1','GCM_SEMA_ACQUIRE_MS=100'])):
                with self.subTest(defines=defines):
                    subprocess.run(['clang++','-std=c++17','-Wall','-Wextra','-Werror',*defines,'-I',str(ROOT/'src'),
                        str(source),'-o',str(binary)],check=True,capture_output=True)
                    result=subprocess.run([str(binary)],env=env,check=True,capture_output=True,text=True)
                    self.assertEqual(result.stdout.splitlines(),expected)
            # An explicit value, 0 included, still wins on 2.12.
            result=subprocess.run([str(binary)],env={**env,'GCM_SEMA_ACQUIRE':'0','GCM_SEMA_ACQUIRE_MS':'0'},
                check=True,capture_output=True,text=True)
            self.assertEqual(result.stdout.splitlines(),['GCM_SEMA_ACQUIRE=0','GCM_SEMA_ACQUIRE_MS=0'])

    def test_v212_windows_alone_takes_the_fast_spurs_job_bookkeeping(self):
        """Measured on Windows 2.12 (and macOS 2.12, with its own set); v1.0 and Linux keep the runtime default."""
        import re
        text=(ROOT/'src/mag_runtime_defaults.h').read_text()
        blocks=re.findall(r'#if defined\(MAG_RETAIL_V212\) && defined\(_WIN32\)\n(.*?)#endif', text, re.S)
        found=dict(item for block in blocks for item in re.findall(r'Setting\{"([A-Z0-9_]+)", "([^"]*)"\}', block))
        self.assertEqual(found.get('SPURS_JOB_FAST'),'1')
        # Once for Windows, once for macOS (test_v212_macos_takes_the_measured_runtime_speedups).
        self.assertEqual(len(re.findall(r'Setting\{"SPURS_JOB_FAST"', text)),2)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/'jobfast.cpp'; binary=root/'jobfast'
            source.write_text('#include "mag_runtime_defaults.h"\n#include <cstdio>\n'
                'int main() { if (mag_apply_runtime_defaults()) return 2;\n'
                ' const char* value=getenv("SPURS_JOB_FAST"); std::printf("%s\\n",value?value:"<unset>"); }\n')
            env={key:value for key,value in os.environ.items() if key!='SPURS_JOB_FAST'}
            # Windows, and macOS with its own measured set; Linux keeps the runtime default.
            on_v212='1' if os.name=='nt' or sys.platform=='darwin' else '<unset>'
            for defines,expected in (([],'<unset>'),(['-DMAG_RETAIL_V212=1'],on_v212)):
                with self.subTest(defines=defines):
                    subprocess.run(['clang++','-std=c++17','-Wall','-Wextra','-Werror',*defines,'-I',str(ROOT/'src'),
                        str(source),'-o',str(binary)],check=True,capture_output=True)
                    result=subprocess.run([str(binary)],env=env,check=True,capture_output=True,text=True)
                    self.assertEqual(result.stdout.strip(),expected)
            # SPURS_JOB_FAST=0 restores the original path.
            result=subprocess.run([str(binary)],env={**env,'SPURS_JOB_FAST':'0'},check=True,capture_output=True,text=True)
            self.assertEqual(result.stdout.strip(),'0')

    def test_v212_windows_wakes_the_walker_on_spu_label_writes(self):
        """GCM_SEMA_KICK, measured on Windows 2.12 and macOS 2.12 (docs/ps3recomp-flags.md); v1.0 and Linux keep it off."""
        import re
        text=(ROOT/'src/mag_runtime_defaults.h').read_text()
        blocks=re.findall(r'#if defined\(MAG_RETAIL_V212\) && defined\(_WIN32\)\n(.*?)#endif', text, re.S)
        found=dict(item for block in blocks for item in re.findall(r'Setting\{"([A-Z0-9_]+)", "([^"]*)"\}', block))
        self.assertEqual(found.get('GCM_SEMA_KICK'),'1')
        keys=('GCM_SEMA_ACQUIRE','GCM_SEMA_KICK')
        on_v212='1' if os.name=='nt' or sys.platform=='darwin' else '<unset>'
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/'kick.cpp'; binary=root/'kick'
            source.write_text('#include "mag_runtime_defaults.h"\n#include <cstdio>\n'
                'int main() { if (mag_apply_runtime_defaults()) return 2;\n'
                'for (auto key : {' + ','.join('"'+key+'"' for key in keys) + '}) {'
                ' const char* value=getenv(key); std::printf("%s=%s\\n",key,value?value:"<unset>"); } }\n')
            env={key:value for key,value in os.environ.items() if key not in keys}
            # The kick acts only with the acquire wait, which every 2.12 host sets.
            for defines,expected in (([],['GCM_SEMA_ACQUIRE=<unset>','GCM_SEMA_KICK=<unset>']),
                                     (['-DMAG_RETAIL_V212=1'],['GCM_SEMA_ACQUIRE=1','GCM_SEMA_KICK='+on_v212])):
                with self.subTest(defines=defines):
                    subprocess.run(['clang++','-std=c++17','-Wall','-Wextra','-Werror',*defines,'-I',str(ROOT/'src'),
                        str(source),'-o',str(binary)],check=True,capture_output=True)
                    result=subprocess.run([str(binary)],env=env,check=True,capture_output=True,text=True)
                    self.assertEqual(result.stdout.splitlines(),expected)
            # GCM_SEMA_KICK=0 restores the original path and leaves the acquire wait on.
            result=subprocess.run([str(binary)],env={**env,'GCM_SEMA_KICK':'0'},check=True,capture_output=True,text=True)
            self.assertEqual(result.stdout.splitlines(),['GCM_SEMA_ACQUIRE=1','GCM_SEMA_KICK=0'])

    def test_v212_windows_takes_the_lwmutex_fast_path_and_tsc_usleep(self):
        """LWMUTEX_FAST and USLEEP_TSC, measured on Windows 2.12 (docs/ps3recomp-flags.md); other hosts and v1.0 keep them off."""
        import re
        text=(ROOT/'src/mag_runtime_defaults.h').read_text()
        blocks=re.findall(r'#if defined\(MAG_RETAIL_V212\) && defined\(_WIN32\)\n(.*?)#endif', text, re.S)
        found=dict(item for block in blocks for item in re.findall(r'Setting\{"([A-Z0-9_]+)", "([^"]*)"\}', block))
        keys=('LWMUTEX_FAST','USLEEP_TSC')
        self.assertEqual({key:found.get(key) for key in keys},{key:'1' for key in keys})
        # Windows 2.12 only: set nowhere else.
        for key in keys:
            self.assertEqual(len(re.findall(r'Setting\{"'+key+'"', text)),1)
        on_v212='1' if os.name=='nt' else '<unset>'
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/'lwmutex.cpp'; binary=root/'lwmutex'
            source.write_text('#include "mag_runtime_defaults.h"\n#include <cstdio>\n'
                'int main() { if (mag_apply_runtime_defaults()) return 2;\n'
                'for (auto key : {' + ','.join('"'+key+'"' for key in keys) + '}) {'
                ' const char* value=getenv(key); std::printf("%s=%s\\n",key,value?value:"<unset>"); } }\n')
            env={key:value for key,value in os.environ.items() if key not in keys}
            for defines,expected in (([],['LWMUTEX_FAST=<unset>','USLEEP_TSC=<unset>']),
                                     (['-DMAG_RETAIL_V212=1'],['LWMUTEX_FAST='+on_v212,'USLEEP_TSC='+on_v212])):
                with self.subTest(defines=defines):
                    subprocess.run(['clang++','-std=c++17','-Wall','-Wextra','-Werror',*defines,'-I',str(ROOT/'src'),
                        str(source),'-o',str(binary)],check=True,capture_output=True)
                    result=subprocess.run([str(binary)],env=env,check=True,capture_output=True,text=True)
                    self.assertEqual(result.stdout.splitlines(),expected)
            # Each NAME=0 restores its original path on its own.
            result=subprocess.run([str(binary)],env={**env,'LWMUTEX_FAST':'0'},check=True,capture_output=True,text=True)
            self.assertEqual(result.stdout.splitlines(),['LWMUTEX_FAST=0','USLEEP_TSC='+on_v212])
            result=subprocess.run([str(binary)],env={**env,'USLEEP_TSC':'0'},check=True,capture_output=True,text=True)
            self.assertEqual(result.stdout.splitlines(),['LWMUTEX_FAST='+on_v212,'USLEEP_TSC=0'])

    def test_v212_macos_takes_the_measured_runtime_speedups(self):
        """The macOS 2.12 A/B set (docs/ps3recomp-flags.md); v1.0 macOS and other 2.12 hosts are unchanged."""
        import re
        text=(ROOT/'src/mag_runtime_defaults.h').read_text()
        spu_rsx=('PS3RECOMP_SPU_CHANNEL_INLINE','PS3RECOMP_SPU_IB_FAST','PS3RECOMP_SPURS_NATIVE_PM',
                 'PS3RECOMP_RSX_PIPELINE_REUSE','PS3RECOMP_RSX_VERTEX_SIMD','PS3RECOMP_RSX_VS_CONSTANT_ROWS')
        keys=spu_rsx+('SPURS_JOB_FAST','GCM_SEMA_KICK')
        def block(condition):
            found={}
            for body in re.findall(r'#if '+re.escape(condition)+r'\n(.*?)#endif', text, re.S):
                found.update(re.findall(r'Setting\{"([A-Z0-9_]+)", "([^"]*)"\}', body))
            return found
        mac=block('defined(MAG_RETAIL_V212) && defined(__APPLE__)')
        self.assertEqual(mac,{key:'1' for key in keys})
        # The same values as the Windows/Linux defaults, and nowhere else for v1.0 macOS.
        other=block('defined(_WIN32) || defined(__linux__)')
        self.assertEqual({key:other.get(key) for key in spu_rsx},{key:mac[key] for key in spu_rsx})
        self.assertFalse(set(keys)&set(block('defined(__APPLE__)')))
        # Once for macOS, once for Windows (test_v212_windows_wakes_the_walker_on_spu_label_writes).
        self.assertEqual(len(re.findall(r'Setting\{"GCM_SEMA_KICK"', text)),2)
        # GCM_SEMA_KICK acts only with the 2.12 acquire wait, set on every 2.12 host.
        self.assertEqual(block('defined(MAG_RETAIL_V212)').get('GCM_SEMA_ACQUIRE'),'1')
        if sys.platform=='darwin':
            host_v1={key:'<unset>' for key in keys}
            host_v212={key:'1' for key in keys}
        else:
            # Windows and Linux already set the six; only Windows 2.12 takes SPURS_JOB_FAST
            # and GCM_SEMA_KICK.
            host_v1={key:('1' if key in spu_rsx else '<unset>') for key in keys}
            on_windows='1' if os.name=='nt' else '<unset>'
            host_v212=dict(host_v1,SPURS_JOB_FAST=on_windows,GCM_SEMA_KICK=on_windows)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/'macset.cpp'; binary=root/'macset'
            source.write_text('#include "mag_runtime_defaults.h"\n#include <cstdio>\n'
                'int main() { if (mag_apply_runtime_defaults()) return 2;\n'
                'for (auto key : {' + ','.join('"'+key+'"' for key in keys) + '}) {'
                ' const char* value=getenv(key); std::printf("%s=%s\\n",key,value?value:"<unset>"); } }\n')
            env={key:value for key,value in os.environ.items() if key not in keys and key!='GCM_SEMA_ACQUIRE'}
            for defines,expected in (([],host_v1),(['-DMAG_RETAIL_V212=1'],host_v212)):
                with self.subTest(defines=defines):
                    subprocess.run(['clang++','-std=c++17','-Wall','-Wextra','-Werror',*defines,'-I',str(ROOT/'src'),
                        str(source),'-o',str(binary)],check=True,capture_output=True)
                    result=subprocess.run([str(binary)],env=env,check=True,capture_output=True,text=True)
                    self.assertEqual(result.stdout.splitlines(),[key+'='+value for key,value in expected.items()])
            # Each NAME=0 restores its original path on its own; the others keep their default.
            for key in keys:
                with self.subTest(off=key):
                    result=subprocess.run([str(binary)],env={**env,key:'0'},check=True,capture_output=True,text=True)
                    self.assertEqual(result.stdout.splitlines(),
                        [name+'='+('0' if name==key else value) for name,value in host_v212.items()])

    def test_explicit_mounts_select_update_metadata_and_missing_roots_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'disc/PS3_GAME').mkdir(parents=True)
            (root / 'hdd/game/BCUS98110').mkdir(parents=True)
            (root / 'disc/PS3_GAME/PARAM.SFO').write_text('synthetic disc')
            (root / 'hdd/game/BCUS98110/PARAM.SFO').write_text('synthetic update')
            source = root / 'test.cpp'
            source.write_text('''#include "v212_boot.h"
#include <cassert>
int main(int argc, char** argv) {
    mag::V212BootPaths paths; std::string error;
    assert(!mag::v212_boot_paths(nullptr, argv[2], paths, error));
    assert(!mag::v212_boot_paths(argv[1], nullptr, paths, error));
    assert(!mag::v212_boot_paths("missing", argv[2], paths, error));
    assert(mag::v212_boot_paths(argv[1], argv[2], paths, error));
    assert(paths.paramsfo == (std::filesystem::canonical(argv[2]) / "game/BCUS98110/PARAM.SFO").string());
    assert(paths.disc_root == std::filesystem::canonical(argv[1]).string());
    return 0;
}
''')
            binary = root / 'test'
            subprocess.run(['clang++', '-std=c++20', '-I', str(ROOT/'src'), str(source), '-o', str(binary)],
                           check=True, capture_output=True)
            subprocess.run([str(binary), str(root/'disc'), str(root/'hdd')], check=True)


if __name__ == '__main__':
    unittest.main()
