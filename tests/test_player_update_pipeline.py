"""Connected loopback downloader -> native supervisor -> real installer update -> relaunch.

Every archive, key, input, receipt and image is generated in disposable folders. The
POSIX script payload simulates frozen-loader state unless MAG_SYNTHETIC_FROZEN_INSTALLER names
a cached-tools frozen executable. Windows instead uses a native bootstrap and local source
Python when cached freezing tools are absent; that mode is explicitly not a frozen installer. Neither mode qualifies a MAG client or uses game files.
"""
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'installer'), str(ROOT/'installer/tests'), str(ROOT/'tests')]
import minisign_signer
from fake_update_download_server import DownloadServer
import test_player_update_download as download_tests
from test_player_update import CXX, CC, transport, CORE, REVISION
from test_update import UpdateFixture, digest_tree
from mag_installer import player_build, update as updating


@unittest.skipUnless(CXX and CC and transport(), 'C/C++ compiler and native transport')
class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Compile the exact downloader fixture, then link an installed supervisor fixture to
        # production launch_update. Test binaries are rebuilt from this checkout every run.
        download_tests.DownloadTests.setUpClass.__func__(cls)
        cls.download = cls.binary
        cls.supervisor = cls.root/('pipeline-supervisor.exe' if os.name == 'nt' else 'pipeline-supervisor')
        sources, flags = transport()
        command = [CXX, '-std=c++17', '-Wall', '-Wextra', '-Werror',
                   *(['-D_CRT_SECURE_NO_WARNINGS'] if os.name=='nt' else []), '-I'+str(ROOT/'src'),
                   *[str(ROOT/s) for s in ['tests/player_update_pipeline.cpp', 'src/player_update_install.cpp', 'src/player_update_restore.cpp', *CORE[1:], *sources]],
                   *map(str, cls.root.glob('*.obj' if os.name=='nt' else '*.o')), *flags,
                   *([] if os.name=='nt' else ['-pthread']), '-o', str(cls.supervisor)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=120)
        if result.returncode: raise AssertionError(result.stderr)
        if os.name == 'nt' and not os.environ.get('MAG_SYNTHETIC_FROZEN_INSTALLER'):
            cls.bootstrap=cls.root/'pipeline-installer-bootstrap.exe'
            result=subprocess.run([CXX,'-std=c++17','-Wall','-Wextra','-Werror',
                str(ROOT/'tests/player_update_pipeline_bootstrap.cpp'),'-lshell32','-o',str(cls.bootstrap)],
                capture_output=True,text=True,timeout=60)
            if result.returncode:raise AssertionError(result.stderr)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='mag-update-pipeline-')
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name).resolve()
        self.fixture = UpdateFixture()
        self.host = 'windows-x86_64' if os.name == 'nt' else 'linux-x86_64'
        self.old, self.new, self.tag = '1.2.0', '1.3.0', 'v1.3.0'
        self.source = self.work/'inputs'; self.fixture.inputs(self.source)
        self.output, self.cache = self.work/'MAG', self.work/'build-cache'
        with ExitStack() as stack:
            self.fixture.setup_host(stack, self.host, self.old)
            stack.enter_context(patch_package(self.fixture, self.old, self.supervisor.read_bytes()))
            player_build.install(self.work, self.source, self.output, self.cache, voice=True)
        (self.output/'home').mkdir(exist_ok=True); (self.output/'home/save.txt').write_text('synthetic save preserved')
        self.before = digest_tree(self.output)
        self.marker, self.terminal = self.work/'relaunch.json', self.work/'terminal.json'
        self.config_path = self.work/'synthetic-pipeline.json'
        # Like a production launch log folder, the updater creates this new parent
        # privately rather than inheriting an SSH/admin temporary folder's ACL.
        self.download_cache, self.request = self.work/'update-cache', self.work/'private-handoff/ready.json'
        if os.name!='nt':self.download_cache.mkdir(mode=0o700)
        # Windows production downloader must create its own current-user-owned private
        # cache; Python mkdir(mode=0700) under elevated SSH gives it a different owner.
        self.secret, self.key, _ = minisign_signer.keypair(b'connected-update-pipeline')

    def archive(self):
        executable = os.environ.get('MAG_SYNTHETIC_FROZEN_INSTALLER')
        name = 'mag-installer.exe' if os.name == 'nt' else 'mag-installer'
        if executable:
            program = Path(executable).read_bytes()
        elif os.name=='nt':
            program = self.bootstrap.read_bytes()
        else:
            program = ('#!'+sys.executable+'\nimport sys\nsys.path[:0]='+repr([str(ROOT/'tests'),str(ROOT/'installer/tests'),str(ROOT/'installer')])+\
                       '\nfrom player_update_pipeline_installer import main\nsys.exit(main())\n').encode()
        provenance = dict(schema_version=2, version=self.tag, target=self.host, kind='release', source_revision=REVISION,
            tooling_revision=REVISION, source_repository='tekulvw/mag-recomp', source_registry_sha256='a'*64,
            source_encoding='UTF-8-LF', pyinstaller_version='synthetic', python_version='3.14.0', smoke_verified=True, release_ready=True)
        files = {name:program, 'PROVENANCE.json':json.dumps(provenance).encode(), 'NOTICE.txt':b'SYNTHETIC PIPELINE ONLY'}
        inventory = {key:dict(size=len(data),sha256=hashlib.sha256(data).hexdigest(),mode=0o755 if key==name else 0o644)
                     for key,data in files.items()}
        files['INVENTORY.json'] = json.dumps(dict(schema_version=1, files=inventory)).encode()
        suffix = '.zip' if os.name=='nt' else '.tar.gz'
        archive_name = f'mag-installer-{self.tag}-{self.host}{suffix}'
        prefix = archive_name[:-len(suffix)]
        buffer = io.BytesIO()
        if suffix == '.zip':
            with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
                for key,data in files.items():
                    info=zipfile.ZipInfo(prefix+'/'+key); info.create_system=3; info.compress_type=zipfile.ZIP_DEFLATED
                    info.external_attr=(0o100000 | (0o755 if key==name else 0o644))<<16
                    archive.writestr(info,data)
        else:
            with tarfile.open(fileobj=buffer, mode='w:gz', format=tarfile.USTAR_FORMAT) as archive:
                for key,data in files.items():
                    info=tarfile.TarInfo(prefix+'/'+key);info.size=len(data);info.mode=0o755 if key==name else 0o644
                    archive.addfile(info,io.BytesIO(data))
        payload = buffer.getvalue()
        sums=(hashlib.sha256(payload).hexdigest()+'  '+archive_name+'\n').encode()
        signature=minisign_signer.sign(self.secret,sums,f'mag-recomp release {self.tag} source {REVISION}')
        return DownloadServer(self.tag,sums,signature.encode(),payload,platform=self.host)

    def download_ready(self, server, *, cancel=False):
        self.config = json.dumps(dict(repository='tekulvw/mag-recomp', platform=self.host, version=self.old,
            api=server.api, channel='test', keys=[self.key]))
        state = self.work/'checker-state.json'
        checked = subprocess.run([str(self.download),'live',self.config,str(state),'forced'],capture_output=True,text=True,timeout=15)
        self.assertEqual(checked.returncode,0,checked.stderr)
        self.assertEqual(checked.stdout.splitlines()[0],'available',checked.stdout)
        result = subprocess.run([str(self.download),'live-download',self.config,str(state),str(self.download_cache),
            str(self.output),str(self.request),*(['1'] if cancel else [])],capture_output=True,text=True,timeout=15)
        return result

    def handoff(self, mode='success'):
        self.config_path.write_text(json.dumps(dict(host=self.host,mode=mode,supervisor=str(self.supervisor),
            output=str(self.output),terminal=str(self.terminal))))
        environment=dict(os.environ, MAG_SYNTHETIC_UPDATE_CONFIG=str(self.config_path),
            MAG_SYNTHETIC_RELAUNCH_MARKER=str(self.marker), MAG_SYNTHETIC_TERMINAL=str(self.terminal),
            MAG_UPDATE_REQUEST=str(self.request))
        if os.name=='nt' and not os.environ.get('MAG_SYNTHETIC_FROZEN_INSTALLER'):
            environment.update(MAG_SYNTHETIC_PYTHON=sys.executable,
                MAG_SYNTHETIC_PIPELINE_ENTRY=str(ROOT/'tests/player_update_pipeline_installer.py'),
                PYTHONPATH=os.pathsep.join([str(ROOT/'installer'),str(ROOT/'installer/tests'),str(ROOT/'tests')]))
        if mode=='timeout':environment['MAG_SYNTHETIC_HOLD_PARENT']='1'
        supervisor=updating.supervisor_path(self.output/updating.app_name(self.host),self.host)
        result=subprocess.run([str(supervisor),self.config,str(self.request),str(self.output),str(self.download_cache)],
            capture_output=True,text=True,env=environment,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        deadline=time.monotonic()+15
        while not self.terminal.exists() and time.monotonic()<deadline:time.sleep(.02)
        self.assertTrue(self.terminal.exists(),'detached installer did not reach terminal state')
        terminal=json.loads(self.terminal.read_text())
        # A terminal receipt precedes Python shutdown and the onefile parent's extraction
        # cleanup. Wait for these exact creation identities before removing the test tree;
        # never signal a process or wait on a reused PID.
        from mag_installer.update_handoff import _process_identity
        self.assertTrue(terminal.get('processes'),'installer omitted its owned-process receipt')
        exit_deadline=time.monotonic()+5
        for process in terminal['processes']:
            while True:
                identity=_process_identity(process['pid'])
                if identity is None or json.loads(json.dumps(identity))!=process['identity']:break
                self.assertLess(time.monotonic(),exit_deadline,'owned installer did not exit within its cleanup bound')
                time.sleep(.02)
        return terminal

    def await_marker(self):
        deadline=time.monotonic()+5
        while not self.marker.exists() and time.monotonic()<deadline:time.sleep(.02)
        self.assertTrue(self.marker.exists(),'verified launcher did not restart')
        self.assertFalse(json.loads(self.marker.read_text())['inherited_update_request'])

    def test_connected_download_installer_transaction_and_detached_relaunch(self):
        with self.archive() as server:
            self.assertEqual(self.download_ready(server).returncode,0)
            terminal=self.handoff()
        self.assertEqual((terminal['code'],terminal['version']),(0,self.new),terminal)
        self.assertIn('v1.3.0',terminal['argv'])
        expected_loader='pyinstaller' if os.environ.get('MAG_SYNTHETIC_FROZEN_INSTALLER') else (
            'native-bootstrap/source-fixture' if os.name=='nt' else 'synthetic-frozen-shape')
        self.assertEqual(terminal['loader'],expected_loader)
        self.assertIn('--handoff-window',terminal['argv'])
        self.await_marker()
        self.assertEqual((self.output/'home/save.txt').read_text(),'synthetic save preserved')
        self.assertTrue(updating.kept_previous(player_build.build_folder(self.output),self.host)[0])
        notice=json.loads((self.output/'home/player/update-result.json').read_text())
        self.assertEqual((notice['outcome'],notice['version']),('updated',self.new))
        self.assertTrue(updating.read_runtime(self.output/updating.app_name(self.host),self.host)['build_options']['voice'])

    def test_frozen_withdrawn_gui_runs_real_transaction(self):
        if os.name != 'nt' or not os.environ.get('MAG_SYNTHETIC_FROZEN_INSTALLER'):
            self.skipTest('Windows frozen bundled-Tk acceptance')
        with self.archive() as server:
            self.assertEqual(self.download_ready(server).returncode,0)
            terminal=self.handoff('gui-success')
        self.assertEqual((terminal['code'],terminal['version'],terminal['loader']),
                         (0,self.new,'pyinstaller'),terminal)
        gui=terminal['gui']
        self.assertTrue(gui['created'])
        self.assertTrue(gui['initially_withdrawn'])
        self.assertFalse(gui['mapped'])
        self.assertFalse(gui['expired'])
        self.assertTrue(gui['tk_module_in_bundle'])
        self.assertTrue(gui['tcl_library_in_bundle'])
        self.assertTrue(gui['tk_version'])
        self.assertTrue(gui['tcl_version'])
        self.assertIn('--handoff-window',terminal['argv'])
        self.await_marker()

    def test_connected_failure_rolls_back_and_relaunches_safe_previous(self):
        with self.archive() as server:
            self.assertEqual(self.download_ready(server).returncode,0)
            terminal=self.handoff('rollback')
        self.assertEqual((terminal['code'],terminal['version']),(2,self.old),terminal)
        self.assertTrue(any(event.get('event')=='update-handoff-failed' for event in terminal['events']))
        self.assertIn('synthetic pipeline verification failure', str(terminal['events']))
        journal=json.loads((player_build.build_folder(self.output)/'build.json').read_text())
        self.assertEqual(journal['swap']['phase'],'rolled-back')
        self.await_marker()

    def restore_ready(self, version):
        self.marker.unlink(missing_ok=True);self.terminal.unlink(missing_ok=True);self.request.unlink(missing_ok=True)
        config=json.loads(self.config);config['version']=version;self.config=json.dumps(config)
        supervisor=updating.supervisor_path(self.output/updating.app_name(self.host),self.host)
        ready=subprocess.run([str(supervisor),self.config,str(self.request),str(self.output),str(self.download_cache),
                              'prepare-restore'],capture_output=True,text=True,timeout=20)
        self.assertEqual(ready.returncode,0,ready.stderr)
        request=json.loads(self.request.read_text())
        receipt=player_build.build_folder(self.output)/'previous/previous.json'
        self.assertEqual(request['previous_receipt_sha256'],hashlib.sha256(receipt.read_bytes()).hexdigest())
        return request

    def forward_then_restore_ready(self):
        with self.archive() as server:
            self.assertEqual(self.download_ready(server).returncode,0)
            terminal=self.handoff()
        self.assertEqual((terminal['code'],terminal['version']),(0,self.new),terminal)
        self.await_marker()
        return self.restore_ready(self.new)

    def test_connected_restore_backward_and_forward_with_bound_previous_receipt(self):
        request=self.forward_then_restore_ready()
        self.assertEqual(request['previous_version'],self.old)
        terminal=self.handoff('restore')
        self.assertEqual((terminal['code'],terminal['version']),(0,self.old),terminal)
        self.assertIn('--restore-previous',terminal['argv']);self.await_marker()
        request=self.restore_ready(self.old);self.assertEqual(request['previous_version'],self.new)
        terminal=self.handoff('restore')
        self.assertEqual((terminal['code'],terminal['version']),(0,self.new),terminal)
        self.assertIn('--expect-previous-receipt',terminal['argv']);self.await_marker()
        self.assertEqual((self.output/'home/save.txt').read_text(),'synthetic save preserved')

    def test_connected_restore_stale_consent_never_executes(self):
        self.forward_then_restore_ready()
        receipt=player_build.build_folder(self.output)/'previous/previous.json'
        receipt.write_bytes(receipt.read_bytes()+b' ')
        supervisor=updating.supervisor_path(self.output/updating.app_name(self.host),self.host)
        result=subprocess.run([str(supervisor),self.config,str(self.request),str(self.output),str(self.download_cache)],
                              capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,1,result.stderr)
        self.assertIn('previous version changed',result.stderr)
        self.assertFalse(self.terminal.exists());self.assertFalse(self.marker.exists())
        self.assertEqual(updating.app_version(self.output/updating.app_name(self.host),self.host),self.new)

    def test_connected_restore_failure_rolls_back_and_relaunches_safe_current(self):
        self.forward_then_restore_ready()
        terminal=self.handoff('rollback')
        self.assertEqual((terminal['code'],terminal['version']),(2,self.new),terminal)
        journal=json.loads((player_build.build_folder(self.output)/'build.json').read_text())
        self.assertEqual(journal['swap']['phase'],'rolled-back');self.await_marker()

    def test_handoff_timeout_never_changes_installation_or_relaunches(self):
        with self.archive() as server:
            self.assertEqual(self.download_ready(server).returncode,0)
            terminal=self.handoff('timeout')
        self.assertEqual((terminal['code'],terminal['version']),(2,self.old),terminal)
        after=digest_tree(self.output)
        after.pop('home/player/update-result.json')
        after.pop('home/player')
        self.assertEqual(after,self.before)
        notice=json.loads((self.output/'home/player/update-result.json').read_text())
        self.assertEqual(notice['outcome'],'failed')
        self.assertFalse(self.marker.exists())
        self.assertIn('Timed out',str(terminal['events']))

    def test_bad_download_metadata_never_hands_off(self):
        with self.archive() as server:
            server.signature=b'bad synthetic signature'
            config=json.dumps(dict(repository='tekulvw/mag-recomp',platform=self.host,version=self.old,
                api=server.api,channel='test',keys=[self.key]))
            state=self.work/'bad-check.json'
            result=subprocess.run([str(self.download),'live',config,str(state),'forced'],capture_output=True,text=True,timeout=15)
        self.assertEqual(result.stdout.splitlines()[0],'failed',result.stdout)
        self.assertFalse(self.request.exists())
        self.assertFalse(self.terminal.exists())
        self.assertEqual(digest_tree(self.output),self.before)

    def test_cancelled_download_never_hands_off(self):
        with self.archive() as server:
            result=self.download_ready(server,cancel=True)
        self.assertEqual(result.returncode,3,result.stderr)
        self.assertFalse(self.request.exists())
        self.assertFalse(self.terminal.exists())
        self.assertFalse(self.marker.exists())
        self.assertEqual(digest_tree(self.output),self.before)


def patch_package(fixture, version, supervisor):
    from unittest.mock import patch
    return patch('mag_installer.native_package.package',side_effect=fixture.packager(version,supervisor=supervisor))


if __name__=='__main__':unittest.main()
