"""Generated supervisor handoff contract; synthetic source/build integration only."""
import tempfile
import unittest
import platform
import subprocess
import sys
from pathlib import Path
from mag_installer import native_package as mac, native_package_linux as linux, native_package_windows as windows
class NativeUpdateHandoffTests(unittest.TestCase):
 def test_every_supervisor_dispatches_update_result(self):
  self.assertIn('if(result==4)',mac._LAUNCHER)
  self.assertIn('if(chosen==4)',linux._SUPERVISOR)
  self.assertIn('if (chosen == 4)',windows._SUPERVISOR)
  for source in (mac._LAUNCHER,linux._SUPERVISOR,windows._SUPERVISOR):
   for name in ('MAG_UPDATE_REQUEST','MAG_UPDATE_INSTALL_ROOT','MAG_UPDATE_CACHE'):self.assertIn(name,source)
 def test_update_sources_are_separate_and_copy_nested_crypto(self):
  root=Path(__file__).resolve().parents[2]
  with tempfile.TemporaryDirectory() as tmp:
   scratch=Path(tmp);names=mac.copy_update_sources(root,scratch)
   self.assertIn('player_update_install.cpp',names)
   self.assertTrue((scratch/'third_party/monocypher/monocypher.c').is_file())
   self.assertTrue(all((scratch/n).is_file() for n in names))
 def test_default_source_lists_do_not_link_update_crypto(self):
  for names in (mac.SUPERVISOR_SOURCES,linux.SUPERVISOR_SOURCES,windows.SUPERVISOR_SOURCES):self.assertNotIn('player_update_install.cpp',names)

 @unittest.skipUnless(platform.system()=='Darwin','real macOS synthetic supervisor build')
 def test_real_macos_supervisor_compiles_with_updates_and_c_crypto(self):
  from test_native_package import NativePackageTests
  from unittest.mock import patch
  sys.path.insert(0,str(Path(__file__).resolve().parent))
  import minisign_signer
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve();fixture=NativePackageTests();workspace=fixture.supervisor_workspace(root)
   updates={'repository':'tekulvw/mag-recomp','api':'https://api.github.com','keys':[minisign_signer.keypair(b'update-compile-fixture')[1]]}
   folder=fixture.mag_folder(root)
   app=mac.package({'updates':updates},workspace,folder/'MAG.app')
   result=subprocess.run([str(app/'Contents/MacOS/MAG'),'--mag-verify-install'],capture_output=True,text=True,timeout=10)
   self.assertEqual(result.returncode,0,result.stderr)

if __name__=='__main__':unittest.main()
