"""Bounded synthetic updater download fixtures; no public requests or persistent keys."""
import hashlib
import json
import pathlib
import subprocess
import sys
import unittest
import test_player_update as checker
from fake_update_download_server import DownloadServer
from test_player_update import ROOT, CORE, CXX, transport, REVISION

@unittest.skipUnless(CXX and checker.CC and transport(), "C/C++ compilers and native HTTPS transport")
class DownloadTests(unittest.TestCase):
    run_binary = checker.UpdateCheckTests.run_binary
    signed = checker.UpdateCheckTests.signed
    key_line = checker.UpdateCheckTests.key_line
    release = checker.UpdateCheckTests.release
    config = checker.UpdateCheckTests.config
    check = checker.UpdateCheckTests.check
    @classmethod
    def setUpClass(cls):
        checker.UpdateCheckTests.setUpClass.__func__(cls)
        cls.root = cls.root.resolve()
        sources, flags = transport()
        binary = cls.root / ('download.exe' if sys.platform == 'win32' else 'download')
        build_sources = ['tests/player_update_download.cpp', *CORE[1:], 'src/player_update_download.cpp', *sources]
        result = subprocess.run([CXX, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I'+str(ROOT/'src'),
                                 *(['-D_CRT_SECURE_NO_WARNINGS'] if sys.platform=='win32' else []),
                                 *[str(ROOT/s) for s in build_sources],
                                 *map(str, cls.root.glob('*.obj' if sys.platform=='win32' else '*.o')), *flags,
                                 *([] if sys.platform=='win32' else ['-pthread']), '-o', str(binary)], capture_output=True, text=True, timeout=120)
        if result.returncode: raise AssertionError(result.stderr)
        cls.binary = binary

    def test_download_core(self):
        scratch = self.root/'download-core'; scratch.mkdir()
        self.run_binary(scratch)

    def test_download_loopback(self):
        with self.release() as server:
            state=self.root/'download-state.json'
            outcome,_,_=self.check(server,state)
            self.assertEqual(outcome,'available')
            cache=self.root/'download-cache'; install=self.root/'installed'; install.mkdir(exist_ok=True)
            request=cache/'request.json'
            self.run_binary('live-download',self.config(server),state,cache,install,request)
            record=json.loads(request.read_text())
            archive=cache/record['tag']/record['archive']
            self.assertEqual(archive.read_bytes(),server.archive)
            self.assertEqual(record['archive_sha256'],hashlib.sha256(server.archive).hexdigest())
            self.assertEqual(record['source_revision'],REVISION)
            # The download refreshes the release through the API as JSON (GitHub answers 415 to
            # an octet-stream Accept there) and asks for every asset as bytes.
            latest=server.latest_requests()[-1][2]
            self.assertEqual((latest.get('Accept'),latest.get('X-GitHub-Api-Version')),('application/vnd.github+json','2022-11-28'))
            assets=[h for _,p,h in server.requests if p.startswith('/assets/')]
            self.assertTrue(assets)
            self.assertTrue(all(h.get('Accept')=='application/octet-stream' for h in assets))

    def test_native_stream_cancel_resume_restart_and_framing(self):
        archive=b'x'*(2*1024*1024+123);tag='v0.16.0'
        sums=(hashlib.sha256(archive).hexdigest()+f'  mag-installer-{tag}-windows-x86_64.zip\n').encode()
        with DownloadServer(tag,sums,self.signed(sums,tag),archive) as server:
            state=self.root/'stream-state.json'; self.assertEqual(self.check(server,state)[0],'available')
            install=self.root/'stream-install';install.mkdir()
            def run(folder,*args,check=True):
                return self.run_binary('live-download',self.config(server),state,self.root/folder,install,self.root/folder/'request.json',*args,check=check)
            cache=self.root/'resume';part=cache/tag/(server.archive_name()+'.part')
            server.mode='hold'
            try:result=run('resume',65536,check=False)
            finally:server.released.set();server.mode='range'
            self.assertEqual(result.returncode,3,result.stderr)
            self.assertGreater(part.stat().st_size,0);self.assertLess(part.stat().st_size,len(archive));offset=part.stat().st_size
            run('resume')
            self.assertTrue(any(h.get('Range')==f'bytes={offset}-' for _,_,h in server.requests))
            self.assertEqual((cache/tag/server.archive_name()).read_bytes(),archive)
            for mode in ('restart','bad-range','chunked','bad-chunk','hash','redirect-away'):
                folder='native-'+mode;cache=self.root/folder
                if mode in ('restart','bad-range'):
                    (cache/tag).mkdir(parents=True);(cache/tag/(server.archive_name()+'.part')).write_bytes(b'prefix')
                server.mode=mode
                result=run(folder,check=False)
                self.assertEqual(result.returncode,0 if mode in ('restart','chunked') else 1,(mode,result.stderr))
                if result.returncode:self.assertFalse((cache/'request.json').exists())

class FakeNegotiationTests(unittest.TestCase):
    """The fakes negotiate content as strictly as GitHub, so a wrong Accept cannot pass unseen."""
    def test_api_requires_json_and_assets_require_octet_stream(self):
        import urllib.error, urllib.request
        for server_type in (checker.FakeReleaseServer, DownloadServer):
            with self.subTest(server=server_type.__name__), server_type('v0.16.0',b'sums',b'sig',b'archive') as server:
                latest=server.api+'/repos/tekulvw/mag-recomp/releases/latest'
                asset=server.origin+'/assets/SHA256SUMS.txt'
                def status(url,accept):
                    try:
                        with urllib.request.urlopen(urllib.request.Request(url,headers={'Accept':accept}),timeout=10) as r:return r.status
                    except urllib.error.HTTPError as e:
                        with e:return e.code
                self.assertEqual(status(latest,'application/octet-stream'),415)
                self.assertEqual(status(latest,'application/vnd.github+json'),200)
                self.assertEqual(status(latest,'application/json'),200)
                self.assertEqual(status(asset,'application/vnd.github+json'),415)
                self.assertEqual(status(asset,'application/octet-stream'),200)

if __name__=='__main__': unittest.main()
