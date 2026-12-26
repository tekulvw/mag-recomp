"""Retail 2.12 player settings use the installed HDD archive, over synthetic inputs."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import unittest

from tests import test_player_settings_portable as portable
from tools import psarc

ARCHIVE = Path('game/BCUS98110/USRDIR/tpps.psarc.sdat')


@unittest.skipUnless(portable.COMPILER, 'C++ compiler')
class V212PlayerSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        portable.PortablePlayerSettingsTests.setUpClass.__func__(cls)
        root = cls.binary.parent
        cls.binary = root / 'driver-v212'
        subprocess.run([portable.COMPILER, '-std=c++20', '-Wall', '-Wextra', '-Werror',
                        '-DMAG_RETAIL_V212=1', '-DMAG_PLAYER_ARCHIVE_NO_ZLIB=1',
                        '-DMAG_PLAYER_SETTINGS_MEMBER_SHA256="%s"' % hashlib.sha256(portable.RETAIL_LIKE).hexdigest(),
                        '-I' + str(portable.ROOT / 'src'), '-I' + str(root),
                        *[str(portable.ROOT / p) for p in cls.sources], '-o', str(cls.binary)],
                       check=True, capture_output=True, timeout=120)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_edge_smoothing_engine_snapshot(self):
        row = subprocess.check_output([str(self.binary), 'edge-row'], text=True, timeout=30)
        self.assertEqual(row.strip(), '1 Off leaves harder edges. Applies on the next launch.')
        root = self.binary.parent
        settings = root / 'settings.json'
        env = {k: v for k, v in os.environ.items() if not k.startswith(('MAG_', 'PS3'))}
        env.update(MAG_PLAYER_SETTINGS_PATH=str(settings), MAG_PLAYER_OVERLAY_ROOT=str(root / 'owned'))

        def prepare(**phase):
            result = subprocess.run([str(self.binary), 'prepare'], env={**env, **phase},
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            return dict(line.split('=', 1) for line in result.stdout.splitlines())['MAG_EDGE_SMOOTHING']

        for choice in ({}, {'edge_smoothing': 'on'}, {'edge_smoothing': 'off'}):
            settings.write_text(json.dumps({'server_address': '', **choice}))
            self.assertEqual(prepare(MAG_PLAYER_SETUP='1', MAG_EDGE_SMOOTHING='0'), '')
            # Mid-launch edits wait until next time. Only the launcher's snapshot counts.
            off = choice.get('edge_smoothing') == 'off'
            settings.write_text(json.dumps({'server_address': '', 'edge_smoothing': 'on' if off else 'off'}))
            self.assertEqual(prepare(), '0' if off else '')
            self.assertEqual(prepare(MAG_EDGE_SMOOTHING='0'), '0' if off else '')

    def test_edge_smoothing_guest_byte(self):
        env = dict(os.environ)
        env.pop('MAG_EDGE_SMOOTHING', None)

        def check(initial, bounds, switch, expected, message):
            with self.subTest(initial=initial, bounds=bounds, switch=switch):
                extra = {} if switch is None else {'MAG_EDGE_SMOOTHING': switch}
                result = subprocess.run([str(self.binary), 'edge-byte', str(initial), bounds], env={**env, **extra},
                                        capture_output=True, text=True, timeout=30)
                self.assertEqual((result.returncode, result.stdout.strip()), (0, str(expected)), result.stderr)
                self.assertEqual(result.stderr.splitlines(), ['[mag] Edge smoothing ' + message] if message else [])

        for bounds in ('last', 'full'):
            check(1, bounds, '0', 0, 'disabled')
        for value in (0, 2, 255):
            check(value, 'last', '0', value, f'unchanged: expected 1, found {value}')
        for bounds in ('short', 'null'):
            check(1, bounds, '0', 1, 'unchanged: address outside guest memory')
        for switch in (None, '1', '00', ''):
            check(1, 'last', switch, 1, '')
            check(1, 'null', switch, 1, '')  # even the range check must be skipped

    def test_server_name_without_an_address_ends_the_launch_with_a_note(self):
        root = self.binary.parent / self._testMethodName
        archive = root / 'hdd0' / ARCHIVE
        archive.parent.mkdir(parents=True)
        archive.write_bytes(portable.synthetic_archive(portable.RETAIL_LIKE))
        settings = root / 'settings.json'
        env = {k: v for k, v in os.environ.items() if not k.startswith(('MAG_', 'PS3'))}
        env.update(MAG_PLAYER_SETTINGS_PATH=str(settings), MAG_PLAYER_OVERLAY_ROOT=str(root / 'owned'),
                   PS3_VFS_ROOT=str(root), PS3_HDD0_ROOT=str(root / 'hdd0'), MAG_SKIP_SETUP='1', MAG_PLAYER_SETUP='1')
        note = root / 'owned/sign-in-notice.txt'
        for server, code in (('nothing.invalid', 10), ('', 0)):  # 10: the hook ends the launch, exit code 0
            settings.write_text(json.dumps(dict(server_address=server, player_name='Player212')))
            result = subprocess.run([str(self.binary), 'prepare'], env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertIn('PS3_NET_ONLINE=\n', result.stdout)
            self.assertEqual(note.exists(), bool(server))
            if server:
                self.assertIn("MAG couldn't look up the game server nothing.invalid", note.read_text())
                note.unlink()

    def test_a_moved_server_is_found_at_the_next_launch(self):
        root = self.binary.parent / self._testMethodName
        archive, owned = root / 'hdd0' / ARCHIVE, root / 'owned'
        archive.parent.mkdir(parents=True)
        archive.write_bytes(portable.synthetic_archive(portable.RETAIL_LIKE))
        marker = owned / 'server-overlay.txt'
        for answer in ('192.0.2.1', '192.0.2.2', '192.0.2.3'):
            if answer == '192.0.2.3':  # an installation from before the marker named the address
                marker.write_text(''.join(line for line in marker.read_text().splitlines(True) if not line.startswith('server_ipv4=')))
            subprocess.run([str(self.binary), 'overlay', str(root / 'hdd0'), str(owned), 'play212.example.org',
                            hashlib.sha256(portable.RETAIL_LIKE).hexdigest()], env={**os.environ, 'MAG_TEST_LOOKUP': answer},
                           check=True, capture_output=True, timeout=30)
            payload = psarc.parse((owned / 'overlay' / ARCHIVE).read_bytes())[2](1)
            self.assertIn(('MAPSServerAddr = "%s"' % answer).encode(), payload)

    def test_selected_server_rewrites_only_hdd_settings_and_reuses_them_for_engine(self):
        root = self.binary.parent / self._testMethodName
        hdd, disc, owned = root / 'hdd0', root / 'disc', root / 'owned'
        archive = hdd / ARCHIVE
        archive.parent.mkdir(parents=True)
        original = portable.synthetic_archive(portable.RETAIL_LIKE)
        archive.write_bytes(original)
        (disc / portable.ARCHIVE).parent.mkdir(parents=True)
        (disc / portable.ARCHIVE).write_bytes(b'disc settings must stay unused')
        settings = root / 'settings.json'
        settings.write_text(json.dumps(dict(server_address='127.0.0.1', player_name='Player212')))
        env = {k: v for k, v in os.environ.items() if not k.startswith(('MAG_', 'PS3'))}
        env.update(MAG_PLAYER_SETTINGS_PATH=str(settings), MAG_PLAYER_OVERLAY_ROOT=str(owned),
                   PS3_VFS_ROOT=str(disc), PS3_HDD0_ROOT=str(hdd), MAG_SKIP_SETUP='1')

        def prepare(**extra):
            result = subprocess.run([str(self.binary), 'prepare'], env={**env, **extra},
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            return dict(line.split('=', 1) for line in result.stdout.splitlines())

        values = prepare(MAG_PLAYER_SETUP='1', PS3_HDD0_OVERLAY=str(root / 'stale'))
        overlay = owned / 'server-v212/overlay'
        self.assertEqual(values['PS3_HDD0_OVERLAY'], str(overlay))
        self.assertEqual(values['PS3_HDD0_ROOT'], str(hdd))
        self.assertEqual(values['PS3_VFS_ROOT'], str(disc))
        self.assertEqual(values['PS3_VFS_OVERLAY'], '')
        self.assertEqual(values['MAG_LOCAL_ACCOUNT_NAME'], 'Player212')
        self.assertEqual(values['MAG_LOCAL_NO_TICKET'], '1')
        self.assertEqual(portable.files_under(overlay), [str(ARCHIVE)])
        payload = psarc.parse((overlay / ARCHIVE).read_bytes())[2](1)
        self.assertTrue(payload.startswith(portable.RETAIL_LIKE))
        self.assertIn(b'MAPSServerAddr = "127.0.0.1"', payload)
        # The 2.12 engine's own add-on checks keep their retail value as the final setting:
        # a pack that is not installed is not owned (docs/retail-v2.12-branch.md, "Entitlements").
        self.assertTrue(payload.rstrip().endswith(b'MAGClientNetConfig.CheckEntitlements = true'))
        self.assertNotIn(b'CheckEntitlements = false', payload)
        self.assertEqual(archive.read_bytes(), original)
        self.assertEqual((disc / portable.ARCHIVE).read_bytes(), b'disc settings must stay unused')
        inode = (overlay / ARCHIVE).stat().st_ino
        self.assertEqual(prepare()['PS3_HDD0_OVERLAY'], str(overlay))
        self.assertEqual((overlay / ARCHIVE).stat().st_ino, inode)

        # A same-server overlay from the earlier all-owned policy (CheckEntitlements = false)
        # must be rebuilt, even when its cached archive digest is internally consistent.
        legacy_payload = payload.removesuffix(b'MAGClientNetConfig.CheckEntitlements = true\n') + \
            b'MAGClientNetConfig.CheckEntitlements = false\n'
        legacy_archive, _ = psarc.replace((overlay / ARCHIVE).read_bytes(), portable.MEMBER, legacy_payload)
        (overlay / ARCHIVE).write_bytes(legacy_archive)
        marker = owned / 'server-v212/server-overlay.txt'
        identity = marker.read_text().split('archive_sha256=', 1)[0]
        self.assertIn('entitlement_policy=retail-v212-installed-packs-v1\n', identity)
        identity = identity.replace('entitlement_policy=retail-v212-installed-packs-v1\n',
                                    'entitlement_policy=retail-v212-all-owned-v1\n')
        marker.write_text(identity + 'archive_sha256=' + hashlib.sha256(legacy_archive).hexdigest() + '\n')
        prepare()
        restored = psarc.parse((overlay / ARCHIVE).read_bytes())[2](1)
        self.assertTrue(restored.rstrip().endswith(b'MAGClientNetConfig.CheckEntitlements = true'))
        self.assertNotIn(b'CheckEntitlements = false', restored)
        self.assertEqual(archive.read_bytes(), original)

        # A ticket-backed server uses the same HDD resource, with ticket policy retained
        # when the engine starts as a separate process from the saved launch snapshot.
        ticket = root / 'synthetic-ticket.bin'
        ticket.write_bytes(b'synthetic ticket')
        settings.write_text(json.dumps(dict(server_address='127.0.0.1', player_name='Player212',
                                            ticket_file=str(ticket))))
        values = prepare(MAG_PLAYER_SETUP='1')
        self.assertEqual(values['MAG_LOCAL_NO_TICKET'], '')
        self.assertEqual(values['PS3RECOMP_NP_TICKET_FILE'], str(ticket))
        self.assertIn(b'MAGClientNetConfig.UseNPTicket = true', psarc.parse((overlay / ARCHIVE).read_bytes())[2](1))
        self.assertEqual(prepare()['PS3RECOMP_NP_TICKET_FILE'], str(ticket))
        self.assertEqual(archive.read_bytes(), original)

        # A later offline launch withdraws the inherited replacement and connection identity.
        settings.write_text(json.dumps(dict(server_address='', player_name='Player212')))
        values = prepare(MAG_PLAYER_SETUP='1', PS3_HDD0_OVERLAY=str(overlay))
        self.assertEqual(values['PS3_HDD0_OVERLAY'], '')
        self.assertEqual(values['MAG_LOCAL_NO_TICKET'], '')
