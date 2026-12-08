"""Native Windows supervisor extraction/bridge tests with a local synthetic recorder EXE.
No game files, real keys, network requests, existing installs or interactive windows.
"""
import ctypes
from ctypes import wintypes
import csv
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'installer/tests'))
import minisign_signer
from fake_release_server import FakeReleaseServer
CXX=os.environ.get('CXX') or shutil.which('clang++')
CC=os.environ.get('CC') or shutil.which('clang')
REV='0123456789abcdef0123456789abcdef01234567'

@unittest.skipUnless(os.name=='nt' and CXX and CC,'native Windows C/C++ toolchain')
class WindowsInstallHandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory(prefix='mag-win-handoff-build-')
        cls.addClassCleanup(cls.temp.cleanup);cls.build=Path(cls.temp.name)
        objects=[]
        for name in ('monocypher','monocypher-ed25519'):
            target=cls.build/(name+'.obj')
            subprocess.run([CC,'-O1','-c',str(ROOT/f'src/third_party/monocypher/{name}.c'),'-o',str(target)],check=True,capture_output=True,timeout=60)
            objects.append(str(target))
        cls.binary=cls.build/'supervisor-fixture.exe';cls.recorder=cls.build/'mag-installer.exe'
        common=[CXX,'-std=c++17','-O1','-Wall','-Wextra','-Werror','-D_CRT_SECURE_NO_WARNINGS','-I'+str(ROOT/'src')]
        sources=['tests/player_update_install_windows.cpp','src/player_update_install.cpp','src/player_update_restore.cpp','src/player_update_install_win32.cpp','src/player_update_download.cpp','src/player_update.cpp','src/player_portal.cpp','src/player_portal_winhttp.cpp','src/player_sha256.cpp']
        builds=[[*common,*[str(ROOT/s) for s in sources],*objects,'-ladvapi32','-lwinhttp','-o',str(cls.binary)],
                [*common,'-DMAG_WINDOWS_INSTALLER_RECORDER',str(ROOT/'tests/player_update_install_windows.cpp'),'-o',str(cls.recorder)]]
        for command in builds:
            result=subprocess.run(command,capture_output=True,text=True,timeout=120)
            if result.returncode:raise AssertionError(result.stderr)

    def setUp(self):
        self.work=tempfile.TemporaryDirectory(prefix='mag-win-handoff-')
        self.addCleanup(self.work.cleanup);self.root=Path(self.work.name).resolve()/'Unicode 雪 with spaces';self.root.mkdir()
        self.cache=self.root/'private cache';self.cache.mkdir();self.install=self.root/'MAG installation 雪 spaces';self.install.mkdir()
        # SSH/admin-created Temp folders can inherit read ACEs for other users. Construct the
        # same private cache contract explicitly, touching only this temporary fixture tree.
        identity=subprocess.check_output(['whoami.exe','/user','/fo','csv','/nh'],text=True).strip()
        self.sid=next(csv.reader([identity]))[1]
        self.private_directory(self.cache)
        self.tag='v1.3.0';self.platform='windows-x86_64';self.tagdir=self.cache/self.tag;self.tagdir.mkdir();self.private_directory(self.tagdir)
        self.archive=f'mag-installer-{self.tag}-{self.platform}.zip';self.prefix=self.archive[:-4]
        self.marker=self.root/'recorder 雪.json';self.request=self.root/'ready 雪.json'
        self.secret,self.key,_=minisign_signer.keypair(b'windows-native-synthetic-handoff')
        self.config=dict(repository='tekulvw/mag-recomp',platform=self.platform,version='1.2.0',keys=[self.key])
        self.environment=os.environ.copy();self.environment.update(HOME=str(self.root/'desktop HOME 雪'),MAG_SYNTHETIC_RECORD=str(self.marker),MAG_SYNTHETIC_DESKTOP='desktop 雪 marker')
        self.environment.pop('MAG_GAME_SYNTHETIC',None);self.environment.pop('MAG_UPDATE_REQUEST',None)
        self.environment['PATH']=str(self.root/'desktop PATH 雪')+os.pathsep+self.environment['PATH']

    def private_directory(self,path):
        for command in (["icacls.exe",str(path),"/setowner","*"+self.sid],
                        ["icacls.exe",str(path),"/inheritance:r","/grant:r","*"+self.sid+":(OI)(CI)F","*S-1-5-18:(OI)(CI)F","*S-1-5-32-544:(OI)(CI)F"]):
            subprocess.run(command,check=True,capture_output=True,timeout=15)

    def fixture(self,hostile=None):
        provenance=dict(schema_version=2,version=self.tag,target=self.platform,kind='release',source_revision=REV,tooling_revision=REV,source_repository='tekulvw/mag-recomp',source_registry_sha256='a'*64,source_encoding='UTF-8-LF',pyinstaller_version='6.0.0',python_version='3.12.0',smoke_verified=True,release_ready=True)
        files={'mag-installer.exe':self.recorder.read_bytes(),'PROVENANCE.json':json.dumps(provenance).encode(),'NOTICE.txt':b'synthetic fixture'}
        records={name:dict(size=len(data),sha256=hashlib.sha256(data).hexdigest(),mode=0o755 if name=='mag-installer.exe' else 0o644) for name,data in files.items()}
        files['INVENTORY.json']=json.dumps(dict(schema_version=1,files=records)).encode()
        with zipfile.ZipFile(self.tagdir/self.archive,'w',zipfile.ZIP_DEFLATED) as out:
            for name,data in files.items():
                path=self.prefix+'/'+name;mode=0o100755 if name=='mag-installer.exe' else 0o100644
                if hostile=='escape' and name=='NOTICE.txt':path='../escaped.txt'
                if hostile=='symlink' and name=='NOTICE.txt':mode=0o120777;data=b'../../escaped.txt'
                if hostile=='collision' and name=='NOTICE.txt':path=self.prefix+'/provenance.JSON'
                info=zipfile.ZipInfo(path);info.create_system=3;info.compress_type=zipfile.ZIP_DEFLATED;info.external_attr=mode<<16
                out.writestr(info,data)
        data=(self.tagdir/self.archive).read_bytes();sha=hashlib.sha256(data).hexdigest();sums=(sha+'  '+self.archive+'\n').encode()
        (self.tagdir/'SHA256SUMS.txt').write_bytes(sums)
        (self.tagdir/'SHA256SUMS.txt.minisig').write_text(minisign_signer.sign(self.secret,sums,f'mag-recomp release {self.tag} source {REV}'))
        self.request.write_text(json.dumps(dict(schema_version=1,tag=self.tag,archive=self.archive,archive_sha256=sha,archive_size=len(data),sums_sha256=hashlib.sha256(sums).hexdigest(),source_revision=REV,output=str(self.install),from_version='1.2.0')))

    def handoff(self,mode='plain',success=False):
        result=subprocess.run([str(self.binary),json.dumps(self.config),str(self.request),str(self.install),str(self.cache),mode],env=self.environment,capture_output=True,encoding='utf-8',timeout=75)
        self.assertEqual(result.returncode,0 if success else 1,result.stderr)
        if not success:
            time.sleep(.3);self.assertFalse(self.marker.exists());return result
        deadline=time.monotonic()+12
        while not self.marker.exists() and time.monotonic()<deadline:time.sleep(.02)
        self.assertTrue(self.marker.exists(),result.stderr)
        record=json.loads(self.marker.read_text(encoding='utf-8'))
        # The marker proves parent exit; also wait for this owned recorder to close its EXE
        # before TemporaryDirectory removes the extracted synthetic payload on Windows.
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD];kernel.WaitForSingleObject.restype=wintypes.DWORD
        kernel.CloseHandle.argtypes=[wintypes.HANDLE];kernel.CloseHandle.restype=wintypes.BOOL
        child=kernel.OpenProcess(0x00100000,False,record['pid'])
        if child:
            try:self.assertEqual(kernel.WaitForSingleObject(child,5000),0)
            finally:kernel.CloseHandle(child)
        else:self.assertEqual(ctypes.get_last_error(),87)
        parent=json.loads(result.stdout)['parent_pid'];self.assertTrue(record['parent_exited']);self.assertEqual(record['parent_pid'],parent)
        expected=['update','--output',str(self.install),'--from-version',self.config['version'],'--expect-version',self.tag,'--expect-source',REV,'--wait-pid',str(parent),'--relaunch','--handoff-window']
        request=json.loads(self.request.read_text())
        if request.get('action')=='restore':
            expected+=['--restore-previous','--expect-previous-version',request['previous_version'],
                       '--expect-previous-receipt',request['previous_receipt_sha256']]
        self.assertEqual(record['argv'],expected)
        for key in ('HOME','PATH','USERPROFILE','MAG_SYNTHETIC_DESKTOP'):
            self.assertEqual(record['environment'][key],self.environment.get(key,''),key)
        self.assertEqual(record['environment']['MAG_GAME_SYNTHETIC'],'');self.assertEqual(record['environment']['MAG_UPDATE_REQUEST'],'')
        return record

    def test_detached_bridge_preserves_unicode_arguments_and_desktop_environment(self):
        self.fixture();self.handoff(success=True)

    def python_previous(self):
        from test_update import UpdateFixture
        from mag_installer import player_build
        synthetic=self.root/'Python transaction 雪';synthetic.mkdir()
        fixture=UpdateFixture()
        root,source,self.install,cache=fixture.installed(synthetic,host=self.platform,version='1.2.0')
        self.fixture();self.handoff(success=True)
        self.marker.unlink();self.request.unlink()
        with ExitStack() as stack:
            fixture.setup_host(stack,self.platform,'1.3.0')
            player_build.update(root,self.install,cache)
        self.config['version']='1.3.0'
        self.private_directory(self.root)
        return player_build.build_folder(self.install)/'previous/previous.json'

    def test_restore_offer_uses_real_python_previous_receipt_and_exact_detached_arguments(self):
        previous=self.python_previous();before=previous.read_bytes()
        private=self.root/'supervisor-created private 雪'
        command=[str(self.binary),json.dumps(self.config),str(private),str(self.install),str(self.cache),'private-parent']
        self.assertEqual(subprocess.run(command,env=self.environment,capture_output=True,timeout=15).returncode,0)
        before_stat=private.stat()
        self.assertEqual(subprocess.run(command,env=self.environment,capture_output=True,timeout=15).returncode,1)
        self.assertEqual(private.stat().st_ino,before_stat.st_ino)
        self.request=private/'ready 雪.json'
        self.handoff(mode='restore',success=True)
        request=json.loads(self.request.read_text())
        self.assertEqual(request['previous_receipt_sha256'],hashlib.sha256(before).hexdigest())
        self.assertEqual(request['previous_version'],'1.2.0')

    def test_stale_real_python_previous_receipt_never_executes(self):
        previous=self.python_previous()
        result=subprocess.run([str(self.binary),json.dumps(self.config),str(self.request),str(self.install),str(self.cache),'restore-prepare'],env=self.environment,capture_output=True,encoding='utf-8',timeout=30)
        self.assertEqual(result.returncode,0,result.stderr)
        previous.write_bytes(previous.read_bytes()+b' ')
        result=self.handoff();self.assertIn('previous version changed',result.stderr)

    def stale(self,path):
        moment=time.time()-2*86400;os.utime(path,(moment,moment));return path

    def sweep(self):
        result=subprocess.run([str(self.binary),json.dumps(self.config),'unused','unused',str(self.cache),'sweep'],env=self.environment,capture_output=True,encoding='utf-8',timeout=60)
        self.assertEqual(result.returncode,0,result.stderr)
        return {line.split(' ',1)[1] for line in result.stdout.splitlines() if line.startswith('removed ')},result.stdout

    def test_sweep_removes_exited_staging_keeps_live_and_never_follows_junctions(self):
        import _winapi
        self.fixture();record=self.handoff(success=True)
        [stage]=self.cache.glob('install-*')
        # The owner is the detached installer, which handoff() saw exit.
        self.assertEqual(json.loads((stage/'owner.json').read_text(encoding='utf-8'))['pid'],record['pid'])
        removed,report=self.sweep();self.assertEqual(removed,set(),report);self.assertIn('recent',report)
        live=self.cache/'install-3-1-0';live.mkdir();self.private_directory(live);(live/'payload.bin').write_bytes(b'synthetic')
        command=[str(self.binary),json.dumps(self.config),str(live),str(os.getpid()),str(self.cache),'own']
        result=subprocess.run(command,env=self.environment,capture_output=True,encoding='utf-8',timeout=30);self.assertEqual(result.returncode,0,result.stderr)
        outside=self.root/'outside 雪';outside.mkdir();(outside/'keep.txt').write_text('keep')
        linked=self.cache/'install-5-1-0';linked.mkdir();self.private_directory(linked)
        junction=linked/'escape';_winapi.CreateJunction(str(outside),str(junction));self.addCleanup(lambda:os.path.lexists(junction) and os.rmdir(junction))
        for path in (stage,live,linked):self.stale(path)
        removed,report=self.sweep()
        self.assertEqual(removed,{stage.name},report);self.assertFalse(stage.exists())
        self.assertIn('kept install-3-1-0: its installer is still running',report);self.assertTrue(live.is_dir())
        self.assertIn('kept install-5-1-0: holds a link',report);self.assertTrue(os.path.lexists(junction))
        self.assertEqual([p.name for p in outside.iterdir()],['keep.txt'])

    def test_detached_installer_survives_kill_on_job_close(self):
        self.fixture();record=self.handoff(mode='job',success=True);self.assertFalse(record['in_job'])

    def test_real_downloader_created_cache_passes_strict_verifier(self):
        self.fixture()
        archive=(self.tagdir/self.archive).read_bytes();sums=(self.tagdir/'SHA256SUMS.txt').read_bytes();signature=(self.tagdir/'SHA256SUMS.txt.minisig').read_bytes()
        with FakeReleaseServer(self.tag,sums,signature,archive) as server:
            self.config.update(api=server.api,channel='test')
            self.cache=self.root/'download-created cache 雪'
            self.assertFalse(self.cache.exists())
            self.handoff(mode='download',success=True)
            self.assertEqual((self.cache/self.tag/self.archive).read_bytes(),archive)

    def test_hostile_zip_never_executes(self):
        for kind in ('escape','symlink','collision'):
            with self.subTest(kind=kind):
                self.fixture(hostile=kind);result=self.handoff()
                self.assertRegex(result.stderr,r'Unsafe archive|ordinary files only|colliding archive')
        self.assertFalse((self.cache/'escaped.txt').exists());self.assertFalse((self.root/'escaped.txt').exists())

    def test_changed_archive_and_untrusted_signature_never_execute(self):
        self.fixture();(self.tagdir/self.archive).write_bytes(b'changed archive');result=self.handoff()
        self.assertIn('archive hash/size mismatch',result.stderr)
        self.fixture();self.config['keys']=[minisign_signer.keypair(b'stranger')[1]];result=self.handoff()
        self.assertIn('signed metadata mismatch',result.stderr)

if __name__=='__main__':unittest.main()
