"""Each build's public server, and a retail 2.12 build's first launch carrying over the v1.0 identity.

All inputs are synthetic. One driver (tests/player_settings_seed.cpp) is built as a v1.0 build and
as a 2.12 build (MAG_RETAIL_V212), from the sources the packaged supervisors compile.
"""
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
COMPILER = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
SOURCES = ['tests/player_settings_seed.cpp', 'src/player_settings_seed.cpp', 'src/player_settings_file.cpp',
           'src/player_portal.cpp']
V1_HOST, V212_HOST = 'play.magtest.online', 'play212.magtest.online'
PORTAL = 'https://magtest.online'
TOKEN = 'mgd_synthetic-device-token_0001'


def header_string(name):
    text = (ROOT / 'src/player_servers.h').read_text()
    return re.search(r'#define %s "([^"]+)"' % name, text).group(1)


def controls(schema=3, revision=5):
    body = {'schema_version': schema, 'mode': 'kbm', 'controller_remap': False,
            'mouse': {'radians_per_count': 0.001, 'x_gain': 1, 'y_gain': 1, 'hip_gain': 1, 'ads_gain': 1,
                      'scoped_gain': 1, 'invert_y': False},
            'controller': {'response': 'native'}, 'bindings': [
                {'source': 'keyboard', 'code': 26, 'action': 1, 'contexts': 1, 'behavior': 'hold'}]}
    if schema == 3:
        body['catalog_revision'] = revision
    return (json.dumps(body, indent=1) + '\n').encode()


def link(portal=PORTAL, token=TOKEN, name='Rook_7'):
    return (json.dumps({'schema_version': 1, 'portal': portal, 'device_token': token, 'player_name': name}) + '\n').encode()


@unittest.skipUnless(COMPILER, 'C++ compiler')
class PlayerSettingsSeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        root = pathlib.Path(cls.temp.name)
        cls.drivers = {}
        for build, defines in (('v1', []), ('v212', ['-DMAG_RETAIL_V212=1'])):
            binary = root / ('driver-' + build)
            result = subprocess.run([COMPILER, '-std=c++20', '-Wall', '-Wextra', '-Werror', *defines,
                                     '-I' + str(ROOT / 'src'), *[str(ROOT / s) for s in SOURCES], '-o', str(binary)],
                                    capture_output=True, text=True, timeout=180)
            if result.returncode:
                raise AssertionError(result.stderr)
            cls.drivers[build] = binary

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def run_driver(self, build, *args):
        result = subprocess.run([str(self.drivers[build]), *map(str, args)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return dict(line.split('=', 1) for line in result.stdout.splitlines())

    def setUp(self):
        self.home = pathlib.Path(tempfile.mkdtemp(dir=self.temp.name))
        self.v1 = self.home / 'MAG'
        self.own = self.v1 / 'retail-v2.12'
        self.v1.mkdir()

    def seed(self):
        return self.run_driver('v212', 'seed', self.own / 'settings.json', self.v1 / 'settings.json')

    def write_v1(self, **files):
        for name, data in files.items():
            (self.v1 / name.replace('_', '-').replace('-json', '.json')).write_bytes(data)

    def snapshot(self, folder):
        return {p.name: (p.read_bytes(), p.stat().st_mtime_ns, stat.S_IMODE(p.stat().st_mode))
                for p in folder.iterdir() if p.is_file()}

    # ---- Each build's public server ----

    def test_hostnames_are_named_once(self):
        self.assertEqual(header_string('MAG_SERVER_HOST_V1'), V1_HOST)
        self.assertEqual(header_string('MAG_SERVER_HOST_V212'), V212_HOST)
        for path in [*(ROOT / 'src').rglob('*.[ch]*'), *(ROOT / 'src').rglob('*.m*'),
                     *(ROOT / 'installer/mag_installer').glob('*.py')]:
            if path.name == 'player_servers.h':
                continue
            with self.subTest(path=path.relative_to(ROOT)):
                text = path.read_text(errors='replace')
                self.assertFalse(V1_HOST in text or V212_HOST in text, 'a hostname outside player_servers.h')

    def test_v1_build_is_unchanged(self):
        values = self.run_driver('v1', 'defaults')
        self.assertEqual(values['default_server'], V1_HOST)
        self.assertEqual(values['official_server'], V1_HOST)
        self.assertEqual(values['account_no_portal'], 'Accounts are for ' + V1_HOST)
        self.assertEqual(values['portal_v1'], PORTAL)
        self.assertEqual(values['portal_v212'], '')
        self.assertEqual(values['portal_other'], '')
        self.assertEqual(values['ticket_audience'], V1_HOST)

    def test_212_build_defaults_to_its_own_server_on_the_same_portal(self):
        values = self.run_driver('v212', 'defaults')
        self.assertEqual(values['default_server'], V212_HOST)
        self.assertEqual(values['official_server'], V212_HOST)
        self.assertEqual(values['account_no_portal'], 'Accounts are for ' + V212_HOST)
        # The same portal signs players in to the 2.12 world, for that world's audience.
        self.assertEqual(values['portal_v212'], PORTAL)
        self.assertEqual(values['ticket_audience'], V212_HOST)
        # The v1.0 server is not the 2.12 build's.
        self.assertEqual(values['portal_v1'], '')

    def maps_port(self, build, server, port=0):
        return int(self.run_driver(build, 'maps-port', server, port)['tcp_port'])

    def test_maps_ports_are_named_once(self):
        text = (ROOT / 'src/player_servers.h').read_text()
        ports = dict(re.findall(r'#define (MAG_SERVER_MAPS_PORT_V\w+) (\d+)', text))
        self.assertEqual(ports, {'MAG_SERVER_MAPS_PORT_V1': '10073', 'MAG_SERVER_MAPS_PORT_V212': '11073'})
        self.assertEqual(self.run_driver('v1', 'defaults')['default_maps_port'], '10073')
        self.assertEqual(self.run_driver('v212', 'defaults')['default_maps_port'], '11073')

    def test_v1_build_connects_on_the_game_default_port(self):
        # 0 is the game's own default (10073): a v1.0 launch writes no port, as before.
        for server in (V1_HOST, V212_HOST, 'test.magtest.online', '127.0.0.1', ''):
            self.assertEqual(self.maps_port('v1', server), 0, server)
        self.assertEqual(self.maps_port('v1', V1_HOST, 10075), 10075)

    def test_212_build_connects_to_its_world_on_the_shifted_port(self):
        self.assertEqual(self.maps_port('v212', V212_HOST), 11073)
        self.assertEqual(self.maps_port('v212', ' PLAY212.MagTest.Online '), 11073)
        # The player's own port always wins, on the public world too.
        self.assertEqual(self.maps_port('v212', V212_HOST, 10073), 10073)
        self.assertEqual(self.maps_port('v212', V212_HOST, 12345), 12345)
        # Any other server (a test server, the v1.0 world, an address) keeps its own port or the game's.
        for server in ('test.magtest.online', V1_HOST, '127.0.0.1', ''):
            self.assertEqual(self.maps_port('v212', server), 0, server)
        self.assertEqual(self.maps_port('v212', 'test.magtest.online', 10075), 10075)
        # The ticket audience stays the bare host.
        self.assertEqual(self.run_driver('v212', 'defaults')['ticket_audience'], V212_HOST)

    def test_212_settings_with_a_port_keep_it(self):
        self.own.mkdir()
        for saved, port in ((0, '11073'), (12345, '12345')):
            (self.own / 'settings.json').write_text(json.dumps({'server_address': V212_HOST, 'tcp_port': saved,
                                                                'player_name': 'Rook_7'}))
            self.assertEqual(self.run_driver('v212', 'launch-port', self.own / 'settings.json')['tcp_port'], port)
        (self.own / 'settings.json').write_text(json.dumps({'server_address': 'test.magtest.online', 'tcp_port': 0,
                                                            'player_name': 'Rook_7'}))
        self.assertEqual(self.run_driver('v212', 'launch-port', self.own / 'settings.json')['tcp_port'], '0')

    def test_launch_connects_on_the_resolved_port(self):
        # The launch hands the overlay the resolved port, never the raw setting.
        source = (ROOT / 'src/player_settings_portable.cpp').read_text()
        self.assertIn('mag::maps_tcp_port(settings.server_address, settings.tcp_port)', source)
        # The macOS 2.12 game's settings hook resolves it the same way (only a 2.12 build calls it).
        macos = (ROOT / 'src/player_settings_runtime.mm').read_text()
        self.assertIn('mag::maps_tcp_port(server,[settings[@"tcp_port"] intValue])', macos)
        build = (ROOT / 'cmake/MagPlayerSettings.cmake').read_text()
        self.assertIn('"${player_src}/player_settings_file.cpp"', build)

    def test_controls_catalog_revision_matches_the_controls_code(self):
        catalog = (ROOT / 'src/game_controls/mag_game_controls_catalog.h').read_text()
        revision = int(re.search(r'MagGameControlsCatalogRevision = (\d+);', catalog).group(1))
        self.assertEqual(int(self.run_driver('v212', 'defaults')['controls_catalog_revision']), revision)
        # Both builds read controls with the same catalog: nothing in it depends on the target.
        for name in ('mag_game_controls_catalog.cpp', 'mag_game_controls_catalog.h'):
            self.assertNotIn('MAG_RETAIL_V212', (ROOT / 'src/game_controls' / name).read_text())
        self.assertNotIn('MAG_RETAIL_V212', (ROOT / 'src/player_controls_store.cpp').read_text())

    # ---- The first 2.12 launch ----

    def test_first_launch_carries_over_link_settings_and_controls(self):
        settings = {'schema_version': 1, 'server_address': 'test.example.org', 'tcp_port': 10075, 'udp_port': 10076,
                    'player_name': 'Rook_7', 'ticket_file': '/synthetic/ticket.bin', 'portal_url': 'https://example.org',
                    'display_mode': 'borderless', 'output_width': 1920, 'output_height': 1080, 'render_scale': 200,
                    'anti_aliasing': 'fxaa', 'edge_smoothing': 'off', 'vertical_fov_degrees': 65, 'send_reports': False, 'check_updates': False, 'voice_chat': 'ptt',
                    'voice_volume': 150, 'voice_input': 'Synthetic Mic'}
        self.write_v1(settings_json=json.dumps(settings).encode(), portal_link_json=link(),
                      controls_json=controls(), update_state_json=b'{"synthetic": "update state"}\n')
        (self.v1 / 'controls-trace').write_bytes(b'')
        before = self.snapshot(self.v1)

        result = self.seed()
        self.assertEqual((result['settings'], result['link'], result['controls']), ('1', '1', '1'))
        self.assertIn('carried over', result['note'])

        seeded = json.loads((self.own / 'settings.json').read_text())
        # The 2.12 world's server, never the v1.0 one; nothing that belonged to the v1.0 server or renderer.
        self.assertEqual(seeded['server_address'], V212_HOST)
        self.assertEqual((seeded['tcp_port'], seeded['udp_port']), (0, 0))
        # With no port of its own, the launch connects to the 2.12 world's MAPS port.
        self.assertEqual(self.run_driver('v212', 'launch-port', self.own / 'settings.json')['tcp_port'], '11073')
        for dropped in ('ticket_file', 'portal_url', 'anti_aliasing', 'edge_smoothing', 'vertical_fov_degrees'):
            self.assertNotIn(dropped, seeded)
        # The player's identity and own choices stay.
        self.assertEqual(seeded['player_name'], 'Rook_7')
        for kept in ('display_mode', 'output_width', 'output_height', 'render_scale', 'send_reports', 'check_updates',
                     'voice_chat', 'voice_volume', 'voice_input'):
            self.assertEqual(seeded[kept], settings[kept], kept)
        self.assertEqual(json.loads((self.own / 'portal-link.json').read_text()), json.loads(link()))
        self.assertEqual((self.own / 'controls.json').read_bytes(), controls())
        # Never the update state or anything else.
        self.assertEqual(sorted(p.name for p in self.own.iterdir()), ['controls.json', 'portal-link.json', 'settings.json'])
        # Nothing in the v1.0 folder changed (Go back still finds it as it was).
        self.assertEqual(self.snapshot(self.v1), before)
        if os.name == 'posix':
            for name in ('settings.json', 'portal-link.json', 'controls.json'):
                self.assertEqual(stat.S_IMODE((self.own / name).stat().st_mode), 0o600, name)
            self.assertEqual(stat.S_IMODE(self.own.stat().st_mode), 0o700)

    @unittest.skipUnless(sys.platform == 'darwin' and shutil.which('xcrun'), 'macOS settings loader')
    def test_macos_loader_reads_the_seeded_file(self):
        # The macOS game reads the seeded file with its own loader (src/player_settings_store.m).
        loader = self.home / 'loader'
        subprocess.run(['xcrun', 'clang', '-fobjc-arc', '-Wall', '-Wextra', '-Werror', '-DMAG_RETAIL_V212=1',
                        '-I' + str(ROOT / 'src'), str(ROOT / 'tests/player_settings_store.m'),
                        str(ROOT / 'src/player_settings_store.m'), '-framework', 'Foundation', '-o', str(loader)],
                       check=True, capture_output=True, timeout=60)
        defaults = {'schema_version': 1, 'server_address': V212_HOST, 'tcp_port': 0, 'udp_port': 0, 'player_name': 'Rook_7',
                    'display_mode': 'windowed', 'output_width': 1280, 'output_height': 720, 'render_scale': 100,
                    'anti_aliasing': 'off'}
        # The first case is what the macOS v1.0 panel writes; each other one leaves other fields out.
        for choices in ({'render_scale': 200, 'anti_aliasing': 'fxaa'}, {}, {'display_mode': 'borderless'},
                        {'output_width': 1920, 'output_height': 1080, 'render_scale': 150},
                        {'send_reports': False, 'voice_chat': 'ptt', 'voice_volume': 150}):
            with self.subTest(choices):
                v1 = {**defaults, 'server_address': V1_HOST, **choices}
                self.write_v1(settings_json=json.dumps(v1).encode())
                self.assertEqual(self.seed()['settings'], '1')
                result = subprocess.run([str(loader), 'load', str(self.own / 'settings.json')],
                                        capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), {**defaults, **choices, 'anti_aliasing': 'off'})
                (self.own / 'settings.json').unlink()

    def test_v1_public_server_is_replaced_too(self):
        self.write_v1(settings_json=json.dumps({'server_address': V1_HOST, 'player_name': 'Rook_7'}).encode())
        self.assertEqual(self.seed()['settings'], '1')
        self.assertEqual(json.loads((self.own / 'settings.json').read_text())['server_address'], V212_HOST)

    def test_second_launch_does_not_seed_again(self):
        self.write_v1(settings_json=json.dumps({'server_address': V1_HOST, 'player_name': 'Rook_7'}).encode(),
                      portal_link_json=link(), controls_json=controls())
        self.assertEqual(self.seed()['settings'], '1')
        # The player then changes the 2.12 settings, unlinks 2.12 and the v1.0 files change.
        (self.own / 'settings.json').write_text(json.dumps({'server_address': '10.0.0.5', 'player_name': 'Other_1'}))
        (self.own / 'portal-link.json').unlink()
        self.write_v1(settings_json=json.dumps({'server_address': V1_HOST, 'player_name': 'Rook_8'}).encode())
        own = self.snapshot(self.own)
        again = self.seed()
        self.assertEqual((again['settings'], again['link'], again['controls'], again['note']), ('0', '0', '0', ''))
        self.assertEqual(self.snapshot(self.own), own)

    def test_existing_212_settings_are_never_overwritten(self):
        self.own.mkdir()
        (self.own / 'settings.json').write_bytes(b'{"server_address": "10.0.0.5", "player_name": "Own_212"}\n')
        self.write_v1(settings_json=json.dumps({'player_name': 'Rook_7'}).encode(),
                      portal_link_json=link(), controls_json=controls())
        result = self.seed()
        self.assertEqual((result['settings'], result['link'], result['controls']), ('0', '0', '0'))
        self.assertEqual((self.own / 'settings.json').read_bytes(),
                         b'{"server_address": "10.0.0.5", "player_name": "Own_212"}\n')
        self.assertEqual(sorted(p.name for p in self.own.iterdir()), ['settings.json'])

    def test_files_the_212_folder_already_holds_are_kept(self):
        # A seed interrupted before settings.json is finished by the next launch, without replacing
        # the link or controls it already wrote (or the player made).
        self.own.mkdir()
        (self.own / 'portal-link.json').write_bytes(link(token='mgd_own-212-token'))
        (self.own / 'controls.json').write_bytes(b'{"own": "controls"}\n')
        self.write_v1(settings_json=json.dumps({'player_name': 'Rook_7'}).encode(),
                      portal_link_json=link(), controls_json=controls())
        result = self.seed()
        self.assertEqual((result['settings'], result['link'], result['controls']), ('1', '0', '0'))
        self.assertEqual((self.own / 'portal-link.json').read_bytes(), link(token='mgd_own-212-token'))
        self.assertEqual((self.own / 'controls.json').read_bytes(), b'{"own": "controls"}\n')

    def test_controls_only_when_this_build_reads_them(self):
        marked = json.loads(controls())
        marked['mouse']['gun_aim_marker'] = True
        cases = {'schema 1': (controls(schema=1), True), 'schema 2': (controls(schema=2), True),
                 'mounted gun marker': (json.dumps(marked).encode(), True),
                 'current revision': (controls(revision=5), True), 'older revision': (controls(revision=2), True),
                 'newer revision': (controls(revision=6), False), 'newer schema': (controls(schema=4), False),
                 'not a controls file': (b'{"synthetic": "v1 controls"}\n', False), 'not JSON': (b'\x00\x01', False)}
        for name, (data, copied) in cases.items():
            with self.subTest(name):
                self.setUp()
                self.write_v1(settings_json=b'{"player_name": "Rook_7"}', controls_json=data)
                result = self.seed()
                self.assertEqual(result['controls'], '1' if copied else '0')
                self.assertEqual((self.own / 'controls.json').exists(), copied)
                if copied:
                    self.assertEqual((self.own / 'controls.json').read_bytes(), data)
                else:
                    self.assertIn('controls', result['note'])
                self.assertEqual(result['settings'], '1')

    def test_link_only_when_it_is_for_the_official_portal(self):
        for name, data in {'another portal': link(portal='https://portal.example.org'),
                           'damaged': b'{"synthetic": "v1 link"}\n', 'bad token': link(token='not-a-token')}.items():
            with self.subTest(name):
                self.setUp()
                self.write_v1(settings_json=b'{"player_name": "Rook_7"}', portal_link_json=data)
                result = self.seed()
                self.assertEqual((result['link'], result['settings']), ('0', '1'))
                self.assertFalse((self.own / 'portal-link.json').exists())
                self.assertEqual((self.v1 / 'portal-link.json').read_bytes(), data)

    def test_damaged_v1_settings_leave_the_defaults(self):
        self.write_v1(settings_json=b'{"server_address": 7}', portal_link_json=link())
        result = self.seed()
        self.assertEqual((result['settings'], result['link']), ('0', '1'))
        self.assertFalse((self.own / 'settings.json').exists())
        self.assertIn('settings (damaged)', result['note'])

    def test_nothing_to_carry_over(self):
        result = self.seed()
        self.assertEqual((result['settings'], result['link'], result['controls'], result['note']), ('0', '0', '0', ''))
        self.assertEqual(list(self.own.iterdir()), [])

    @unittest.skipIf(sys.platform == 'win32', 'symbolic links')
    def test_v1_links_are_not_followed(self):
        target = self.home / 'elsewhere.json'
        target.write_text(json.dumps({'player_name': 'Rook_7'}))
        (self.v1 / 'settings.json').symlink_to(target)
        self.assertEqual(self.seed()['settings'], '0')


if __name__ == '__main__':
    unittest.main()
