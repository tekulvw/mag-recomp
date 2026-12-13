from pathlib import Path
import shutil
import os
import subprocess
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
        """Measured on Windows 2.12 only (docs/ps3recomp-flags.md); v1.0 and other hosts keep the runtime default."""
        import re
        text=(ROOT/'src/mag_runtime_defaults.h').read_text()
        blocks=re.findall(r'#if defined\(MAG_RETAIL_V212\) && defined\(_WIN32\)\n(.*?)#endif', text, re.S)
        found=dict(item for block in blocks for item in re.findall(r'Setting\{"([A-Z0-9_]+)", "([^"]*)"\}', block))
        self.assertEqual(found.get('SPURS_JOB_FAST'),'1')
        self.assertEqual(len(re.findall(r'Setting\{"SPURS_JOB_FAST"', text)),1)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/'jobfast.cpp'; binary=root/'jobfast'
            source.write_text('#include "mag_runtime_defaults.h"\n#include <cstdio>\n'
                'int main() { if (mag_apply_runtime_defaults()) return 2;\n'
                ' const char* value=getenv("SPURS_JOB_FAST"); std::printf("%s\\n",value?value:"<unset>"); }\n')
            env={key:value for key,value in os.environ.items() if key!='SPURS_JOB_FAST'}
            on_windows='1' if os.name=='nt' else '<unset>'
            for defines,expected in (([],'<unset>'),(['-DMAG_RETAIL_V212=1'],on_windows)):
                with self.subTest(defines=defines):
                    subprocess.run(['clang++','-std=c++17','-Wall','-Wextra','-Werror',*defines,'-I',str(ROOT/'src'),
                        str(source),'-o',str(binary)],check=True,capture_output=True)
                    result=subprocess.run([str(binary)],env=env,check=True,capture_output=True,text=True)
                    self.assertEqual(result.stdout.strip(),expected)
            # SPURS_JOB_FAST=0 restores the original path.
            result=subprocess.run([str(binary)],env={**env,'SPURS_JOB_FAST':'0'},check=True,capture_output=True,text=True)
            self.assertEqual(result.stdout.strip(),'0')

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
