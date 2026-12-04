"""Generated supervisor handoff contract; synthetic source/build integration only."""
import tempfile
import unittest
import platform
import subprocess
import sys
import os
import json
import hashlib
import shutil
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

 @unittest.skipUnless(os.name=='nt','native Windows supervisor compile')
 def test_real_windows_update_supervisor_compiles_with_private_launch_directory(self):
  from mag_installer.safety import Cancellation
  compiler=shutil.which('clang-cl')
  if not compiler:self.skipTest('cached clang-cl toolchain')
  root=Path(__file__).resolve().parents[2]
  with tempfile.TemporaryDirectory(prefix='mag-win-supervisor-') as tmp:
   folder=Path(tmp);windows.copy_supervisor_sources(root,folder);mac.copy_update_sources(root,folder,windows=True)
   digest='"'+'0'*64+'"'
   config='#define MAG_GAME_ROOT L"..\\\\game"\n'+''.join(f'#define {name} {digest}\n' for name in
    ('MAG_LAUNCHER_SHA256','MAG_ENGINE_SHA256','MAG_LAUNCHER_ELF_SHA256','MAG_ENGINE_ELF_SHA256','MAG_ENGINE_SELF_SHA256'))
   config+='#define MAG_UPDATE_CONFIG L"{}"\n'
   (folder/'supervisor_config.h').write_text(config,encoding='utf-8');(folder/'supervisor.c').write_text(windows._SUPERVISOR,encoding='utf-8')
   self.assertIn('if (!mag_update_create_private_directory(logs))',windows._SUPERVISOR)
   output=folder/'MAG.exe';windows._compile(compiler,dict(os.environ),folder,output,Cancellation())
   self.assertEqual(output.read_bytes()[:2],b'MZ')
   print('WINDOWS_SYNTHETIC_SUPERVISOR',json.dumps(dict(sha256=hashlib.sha256(output.read_bytes()).hexdigest(),size=output.stat().st_size)))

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
