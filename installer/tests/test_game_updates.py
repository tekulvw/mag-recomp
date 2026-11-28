from concurrent.futures import ThreadPoolExecutor
import contextlib
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest

from mag_installer.model import InstallerError
from mag_installer.safety import Cancellation, Cancelled

from mag_installer.game_updates import acquire_updates, load_catalog


INSTALLER = Path(__file__).resolve().parents[1]
CATALOG_FILE = 'profiles/retail-v2.12-updates.json'
BUCKET = 'https://action-update-pkgs-035326208058-us-west-2-an.s3.us-west-2.amazonaws.com/'
PKG = 'UP9000-BCUS98110_00-MAGPATCH00000001-A0212-V0100-PE.pkg'
PKG_PAYLOAD = bytes(range(256)) * 3000


@contextlib.contextmanager
def serve(respond):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            status, headers, body = respond(self.path[1:], self.headers)
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .02}, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}/'
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


class UpdateAcquisitionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cache = self.root / 'cache'
        self.catalog = json.loads((INSTALLER / CATALOG_FILE).read_text())
        self.payloads = {PKG: PKG_PAYLOAD}
        for patch in self.catalog['patches']:
            self.payloads[patch['name']] = ('synthetic ' + patch['name']).encode()
        for entry in [self.catalog['update_pkg'], *self.catalog['patches']]:
            body = self.payloads[entry['name']]
            entry.update(size=len(body), sha256=hashlib.sha256(body).hexdigest())
        (self.root / 'profiles').mkdir()

    def save_catalog(self, url):
        self.catalog['base_url'] = url
        (self.root / CATALOG_FILE).write_text(json.dumps(self.catalog))

    def acquire(self, *, local_dir=None, allow_loopback=True, token=None, events=lambda _event: None):
        return acquire_updates(self.root, self.cache, token or Cancellation(), events, local_dir,
                               allow_loopback=allow_loopback)

    def assert_verified(self, results):
        self.assertEqual(set(results), self.payloads.keys())
        for name, payload in self.payloads.items():
            self.assertEqual(results[name].read_bytes(), payload)
            self.assertEqual(results[name].name, hashlib.sha256(payload).hexdigest() + '.blob')

    def complete(self, name, _request):
        body = self.payloads[name]
        return 200, {'Content-Length': str(len(body))}, body

    def test_shipped_catalog_matches_profile_and_approved_source(self):
        source = json.loads((INSTALLER.parent / 'profiles/retail-v2.12-inputs.json').read_text())
        catalog = load_catalog(INSTALLER)
        self.assertEqual(catalog['base_url'], BUCKET)
        self.assertEqual(catalog['update_pkg'], source['update_pkg'])
        self.assertEqual(catalog['patches'], source['patches'])

    def test_downloads_exact_bytes_anonymously_and_reuses_cache_offline(self):
        requested = []

        def respond(name, request):
            requested.append((name, request.get('Authorization'), request.get('Cookie')))
            return self.complete(name, request)

        with serve(respond) as url:
            self.save_catalog(url)
            self.assert_verified(self.acquire())
        self.assertEqual(requested, [(name, None, None) for name in self.payloads])
        self.save_catalog(BUCKET)
        self.assert_verified(self.acquire(allow_loopback=False))

    def test_interrupted_response_resumes_only_remaining_bytes(self):
        requested = []
        cutoff = 128000

        def respond(name, request):
            if name != PKG:
                return self.complete(name, request)
            requested.append(request.get('Range'))
            if len(requested) == 1:
                return 200, {'Content-Length': str(len(PKG_PAYLOAD))}, PKG_PAYLOAD[:cutoff]
            return 206, {'Content-Range': f'bytes {cutoff}-{len(PKG_PAYLOAD) - 1}/{len(PKG_PAYLOAD)}',
                         'Content-Length': str(len(PKG_PAYLOAD) - cutoff)}, PKG_PAYLOAD[cutoff:]

        with serve(respond) as url:
            self.save_catalog(url)
            self.assert_verified(self.acquire())
        self.assertEqual(requested, [None, 'bytes=128000-'])

    def test_ignored_range_restarts_without_appending(self):
        self.cache.mkdir()
        self.part_path().write_bytes(b'bad partial that must be replaced')
        requests = []

        def respond(name, request):
            if name == PKG:
                requests.append(request.get('Range'))
            return self.complete(name, request)

        with serve(respond) as url:
            self.save_catalog(url)
            self.assert_verified(self.acquire())
        self.assertEqual(requests, ['bytes=33-'])
        self.assertFalse(self.part_path().exists())

    def part_path(self):
        return self.cache / (hashlib.sha256(PKG_PAYLOAD).hexdigest() + '.part')

    def test_malformed_range_preserves_unmodified_partial(self):
        self.cache.mkdir()
        self.part_path().write_bytes(PKG_PAYLOAD[:100])

        def respond(_name, _request):
            return 206, {'Content-Range': f'bytes 99-{len(PKG_PAYLOAD)-1}/{len(PKG_PAYLOAD)}',
                         'Content-Length': str(len(PKG_PAYLOAD) - 100)}, PKG_PAYLOAD[100:]

        with serve(respond) as url:
            self.save_catalog(url)
            with self.assertRaisesRegex(InstallerError, 'Content-Range'):
                self.acquire()
        self.assertEqual(self.part_path().read_bytes(), PKG_PAYLOAD[:100])
        self.assertEqual(list(self.cache.glob('*.blob')), [])

    def test_wrong_hash_and_unframed_oversize_cannot_promote(self):
        for payload, error in ((b'A' * len(PKG_PAYLOAD), 'SHA-256'),
                               (PKG_PAYLOAD + b'A', 'size')):
            with self.subTest(error=error), serve(lambda *_: (200, {}, payload)) as url:
                self.save_catalog(url)
                with self.assertRaisesRegex(InstallerError, error):
                    self.acquire()
                self.assertFalse(self.part_path().exists())
                self.assertEqual(list(self.cache.glob('*.blob')), [])

    def test_cancel_retains_bounded_partial_and_no_final_blob(self):
        token = Cancellation()

        def events(event):
            if event['event'] == 'download':
                token.cancel()

        with serve(self.complete) as url:
            self.save_catalog(url)
            with self.assertRaises(Cancelled):
                self.acquire(token=token, events=events)
        partial = self.part_path().read_bytes()
        self.assertGreater(len(partial), 0)
        self.assertLess(len(partial), len(PKG_PAYLOAD))
        self.assertTrue(PKG_PAYLOAD.startswith(partial))
        self.assertEqual(list(self.cache.glob('*.blob')), [])

    def test_corrupt_cache_repaired_from_verified_local_folder_without_network(self):
        self.save_catalog(BUCKET)
        self.cache.mkdir()
        poisoned = self.part_path().with_suffix('.blob')
        poisoned.write_bytes(b'corrupt')
        local = self.root / 'source'
        local.mkdir()
        for name, body in self.payloads.items():
            (local / name).write_bytes(body)
        self.assert_verified(self.acquire(local_dir=local, allow_loopback=False))
        for name, body in self.payloads.items():
            self.assertEqual((local / name).read_bytes(), body)

    def test_wrong_local_file_cannot_promote(self):
        self.save_catalog(BUCKET)
        local = self.root / 'source'
        local.mkdir()
        (local / PKG).write_bytes(b'A' * len(PKG_PAYLOAD))
        with self.assertRaisesRegex(InstallerError, 'SHA-256'):
            self.acquire(local_dir=local, allow_loopback=False)
        self.assertEqual(list(self.cache.glob('*.blob')), [])
        self.assertFalse(self.part_path().exists())

    def test_loopback_requires_opt_in(self):
        self.save_catalog('http://127.0.0.1:1/')
        with self.assertRaisesRegex(InstallerError, 'HTTPS'):
            self.acquire(allow_loopback=False)

    def test_simultaneous_acquisitions_share_one_cache_without_duplicate_requests(self):
        requested = []
        start = threading.Barrier(2)

        def respond(name, request):
            requested.append(name)
            return self.complete(name, request)

        def acquire_concurrently():
            start.wait(timeout=5)
            return self.acquire()

        with serve(respond) as url, ThreadPoolExecutor(max_workers=2) as callers:
            self.save_catalog(url)
            results = [callers.submit(acquire_concurrently) for _ in range(2)]
            for result in results:
                self.assert_verified(result.result(timeout=5))
        self.assertEqual(requested, list(self.payloads))

    def test_rejects_conflicting_response_length_without_modifying_partial(self):
        self.cache.mkdir()
        self.part_path().write_bytes(PKG_PAYLOAD[:100])

        def respond(_name, _request):
            return 206, {'Content-Range': f'bytes 100-{len(PKG_PAYLOAD)-1}/{len(PKG_PAYLOAD)}',
                         'Content-Length': str(len(PKG_PAYLOAD) - 101)}, b''

        with serve(respond) as url:
            self.save_catalog(url)
            with self.assertRaisesRegex(InstallerError, 'Content-Length'):
                self.acquire()
        self.assertEqual(self.part_path().read_bytes(), PKG_PAYLOAD[:100])
        self.assertEqual(list(self.cache.glob('*.blob')), [])

    def test_rejects_wrong_dependencies_and_nonbasenames(self):
        self.catalog['patches'][1]['requires'] = 1
        self.save_catalog(BUCKET)
        with self.assertRaisesRegex(InstallerError, 'dependency'):
            load_catalog(self.root)
        self.catalog['patches'][1]['requires'] = 445230
        self.catalog['update_pkg']['name'] = '../fixture.pkg'
        self.save_catalog(BUCKET)
        with self.assertRaisesRegex(InstallerError, 'basename'):
            load_catalog(self.root)


if __name__ == '__main__':
    unittest.main()
