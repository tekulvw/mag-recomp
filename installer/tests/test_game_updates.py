from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from mag_installer.model import InstallerError
from mag_installer.safety import Cancellation, Cancelled
from mag_installer.game_updates import acquire_updates, load_catalog

INSTALLER = Path(__file__).resolve().parents[1]
CATALOG_FILE = 'profiles/retail-v2.12-updates.json'
PKG = 'UP9000-BCUS98110_00-MAGPATCH00000001-A0212-V0100-PE.pkg'
PKG_PAYLOAD = bytes(range(256)) * 3000


class UpdateAcquisitionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cache = self.root / 'cache'
        self.local = self.root / 'source'
        self.local.mkdir()
        self.catalog = json.loads((INSTALLER / CATALOG_FILE).read_text())
        # Synthetic identities retain the shipped dependency chain, never game data.
        self.catalog.pop('base_url', None)
        self.payloads = {PKG: PKG_PAYLOAD}
        for row in self.catalog['patches']:
            self.payloads[row['name']] = ('synthetic ' + row['name']).encode()
        for row in [self.catalog['update_pkg'], *self.catalog['patches']]:
            body = self.payloads[row['name']]
            row.update(size=len(body), sha256=hashlib.sha256(body).hexdigest())
        for name, body in self.payloads.items():
            (self.local / name).write_bytes(body)
        (self.root / 'profiles').mkdir()
        self.save_catalog()
        for target in ('socket.create_connection', 'socket.socket.connect'):
            guard = patch(target, side_effect=AssertionError('Game inputs must not use the network'))
            guard.start()
            self.addCleanup(guard.stop)

    def save_catalog(self):
        (self.root / CATALOG_FILE).write_text(json.dumps(self.catalog))

    def acquire(self, *, token=None, events=lambda _event: None):
        return acquire_updates(self.root, self.cache, token or Cancellation(), events,
                               local_dir=self.local)

    def assert_verified(self, results):
        self.assertEqual(set(results), self.payloads.keys())
        for name, payload in self.payloads.items():
            self.assertEqual(results[name].read_bytes(), payload)
            self.assertEqual(results[name].name, hashlib.sha256(payload).hexdigest() + '.blob')
            self.assertEqual((self.local / name).read_bytes(), payload)

    def part_path(self):
        return self.cache / (hashlib.sha256(PKG_PAYLOAD).hexdigest() + '.part')

    def test_shipped_catalog_contains_identities_only_and_matches_input_profile(self):
        source = json.loads((INSTALLER.parent / 'profiles/retail-v2.12-inputs.json').read_text())
        catalog = load_catalog(INSTALLER)
        self.assertEqual(set(catalog), {'schema', 'target', 'update_pkg', 'patches'})
        self.assertEqual(catalog['update_pkg'], source['update_pkg'])
        self.assertEqual(catalog['patches'], source['patches'])

    def test_copies_verified_local_inputs_without_network_and_preserves_originals(self):
        events = []
        self.assert_verified(self.acquire(events=events.append))
        self.assertFalse(any('download' in event['event'] for event in events))
        self.assertEqual(sum(event['event'] == 'update-verified' for event in events), 5)

    def test_local_selection_is_required_even_with_a_complete_verified_cache(self):
        self.acquire()
        for selection in (None, '', '   '):
            with self.subTest(selection=selection), self.assertRaisesRegex(InstallerError, 'local update folder'):
                acquire_updates(self.root, self.cache, Cancellation(), lambda _event: None,
                                local_dir=selection)

    def test_missing_local_inputs_are_listed_before_cache_creation(self):
        for path in self.local.iterdir():
            path.unlink()
        with self.assertRaises(InstallerError) as failure:
            self.acquire()
        self.assertIn('Missing required local update', str(failure.exception))
        for name in self.payloads:
            self.assertIn(name, str(failure.exception))
        self.assertFalse(self.cache.exists())

    def test_invalid_local_folder_is_rejected_without_network(self):
        for path in (self.root / 'missing', self.local / PKG):
            with self.subTest(path=path), self.assertRaisesRegex(InstallerError, 'update folder'):
                acquire_updates(self.root, self.cache, Cancellation(), lambda _event: None,
                                local_dir=path)
        self.assertFalse(self.cache.exists())

    def test_cache_hit_still_requires_matching_local_files(self):
        self.acquire()
        events = []
        self.assert_verified(self.acquire(events=events.append))
        self.assertEqual(sum(event['event'] == 'cache-hit' for event in events), 5)
        (self.local / PKG).write_bytes(b'A' * len(PKG_PAYLOAD))
        with self.assertRaisesRegex(InstallerError, 'SHA-256'):
            self.acquire()
        (self.local / PKG).unlink()
        with self.assertRaisesRegex(InstallerError, 'Missing required local update'):
            self.acquire()

    def test_wrong_size_fails_before_copying_or_creating_cache(self):
        (self.local / PKG).write_bytes(b'truncated')
        with self.assertRaisesRegex(InstallerError, 'size'):
            self.acquire()
        self.assertFalse(self.cache.exists())

    def test_wrong_hash_cannot_promote(self):
        (self.local / PKG).write_bytes(b'A' * len(PKG_PAYLOAD))
        with self.assertRaisesRegex(InstallerError, 'SHA-256'):
            self.acquire()
        self.assertEqual(list(self.cache.glob('*.blob')), [])
        self.assertFalse(self.part_path().exists())

    def test_corrupt_cache_is_repaired_from_local_original(self):
        self.cache.mkdir()
        self.part_path().with_suffix('.blob').write_bytes(b'corrupt')
        self.assert_verified(self.acquire())

    def test_partial_copy_restarts_from_local_original(self):
        self.cache.mkdir()
        self.part_path().write_bytes(b'old partial copy')
        self.assert_verified(self.acquire())
        self.assertFalse(self.part_path().exists())

    def test_cancel_keeps_bounded_partial_and_retry_verifies_originals(self):
        token = Cancellation()
        def events(event):
            if event['event'] == 'local-copy':
                token.cancel()
        with self.assertRaises(Cancelled):
            self.acquire(token=token, events=events)
        partial = self.part_path().read_bytes()
        self.assertGreater(len(partial), 0)
        self.assertLess(len(partial), len(PKG_PAYLOAD))
        self.assertTrue(PKG_PAYLOAD.startswith(partial))
        self.assertEqual(list(self.cache.glob('*.blob')), [])
        self.assert_verified(self.acquire())

    def test_simultaneous_local_copies_share_verified_cache(self):
        start = threading.Barrier(2)
        def acquire_concurrently():
            start.wait(timeout=5)
            return self.acquire()
        with ThreadPoolExecutor(max_workers=2) as callers:
            results = [callers.submit(acquire_concurrently) for _ in range(2)]
            for result in results:
                self.assert_verified(result.result(timeout=5))

    def test_catalog_cannot_configure_a_download_provider(self):
        self.catalog['base_url'] = 'https://example.invalid/'
        self.save_catalog()
        with self.assertRaisesRegex(InstallerError, 'fields'):
            load_catalog(self.root)

    def test_rejects_conflicting_dependencies_and_nonbasenames(self):
        self.catalog['patches'][1]['requires'] = 1
        self.save_catalog()
        with self.assertRaisesRegex(InstallerError, 'dependency'):
            load_catalog(self.root)
        self.catalog['patches'][1]['requires'] = 445230
        self.catalog['update_pkg']['name'] = '../fixture.pkg'
        self.save_catalog()
        with self.assertRaisesRegex(InstallerError, 'basename'):
            load_catalog(self.root)


if __name__ == '__main__':
    unittest.main()
