"""src/render_adapter headers: including every one into two translation units links.

A header that defines a namespace-scope object with external linkage (for example a
`constexpr const T&` alias, which a reference keeps external) links in a lab build only while one
translation unit includes it. The second includer turns it into a duplicate symbol at link time,
which no single-file compile catches (lld-link: duplicate symbol `mag_render_cohort_seams`, once
mag_render_main_capture.cpp also included the cohort seam table). This links two translation units
that each include every adapter header, under the v1.0 and the retail 2.12 lab definitions.
"""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / 'src/render_adapter'
NATIVE = ROOT / 'crates/mag-render-native/native'

LAB_V212 = ['-DMAG_RETAIL_V212=1', '-DMAG_RENDER_ADAPTER=1', '-DMAG_RENDER_ADAPTER_SHADOW_VIEW=1',
            '-DMAG_RENDER_ADAPTER_UPDATE_LOOP=1', '-DMAG_RENDER_ADAPTER_COHORT=1',
            '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION=1', '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN=1',
            '-DMAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET=1']
LAB_V1 = ['-DMAG_RENDER_ADAPTER=1', '-DMAG_RENDER_ADAPTER_SHADOW_VIEW=1', '-DMAG_RENDER_ADAPTER_UPDATE_LOOP=1',
          '-DMAG_RENDER_ADAPTER_COHORT=1']


def headers():
    return sorted(path.name for path in ADAPTER.glob('*.h'))


@unittest.skipUnless(shutil.which('c++'), 'needs a C++ compiler')
class AdapterHeadersLink(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='mag-adapter-headers-'))
        self.addCleanup(shutil.rmtree, self.tmp)

    def link(self, definitions):
        includes = ''.join(f'#include "{name}"\n' for name in headers())
        (self.tmp / 'first.cpp').write_text(includes + 'int main() { return 0; }\n')
        (self.tmp / 'second.cpp').write_text(includes + 'int mag_render_adapter_headers_second() { return 0; }\n')
        result = subprocess.run(['c++', '-std=c++20', *definitions, f'-I{ROOT / "src"}', f'-I{ADAPTER}', f'-I{NATIVE}',
                                 str(self.tmp / 'first.cpp'), str(self.tmp / 'second.cpp'),
                                 '-o', str(self.tmp / 'linked')], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_every_header_is_self_contained(self):
        self.assertGreater(len(headers()), 10)

    def test_retail_v212_lab_headers_link_from_two_translation_units(self):
        self.link(LAB_V212)

    def test_v1_headers_link_from_two_translation_units(self):
        self.link(LAB_V1)


if __name__ == '__main__':
    unittest.main()
