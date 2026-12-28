"""Windows and Linux player settings: decoder, digest, settings file, overlay and launch hook.

All inputs are synthetic. The driver builds on the host, without zlib, as the portable players do.
"""
import hashlib
import json
import os
import pathlib
import random
import re
import shutil
import struct
import subprocess
import tempfile
import time
import unittest
import zlib
from tools import psarc

ROOT = pathlib.Path(__file__).resolve().parents[1]
MEMBER = '/run/mag/ps3/settings/maglocalsettings.lua'
ARCHIVE = pathlib.Path('PS3_GAME/USRDIR/run/mag/ps3/game.psarc.sdat')
COMPILER = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
# A made-up settings member the driver's launch hook treats as the retail one.
RETAIL_LIKE = b'MAGClientNetConfig = { UseNPTicket = true } -- synthetic\n'


def files_under(folder):
    return sorted(str(p.relative_to(folder)) for p in folder.rglob('*') if not p.is_dir())


def synthetic_archive(script, compress=True):
    chunks = [(MEMBER + '\n/asset.bin\n').encode(), script, bytes(range(200))]
    stored = [min((c, zlib.compress(c, 9)), key=len) if compress else c for c in chunks]
    toc = 32 + 30 * len(chunks) + 2 * len(chunks); offset = toc
    data = bytearray(struct.pack('>4sI4sIIIII', b'PSAR', 0x10003, b'zlib', toc, 30, len(chunks), 65536, 2))
    for i, (raw, encoded) in enumerate(zip(chunks, stored)):
        data += bytes(16) + i.to_bytes(4, 'big') + len(raw).to_bytes(5, 'big') + offset.to_bytes(5, 'big'); offset += len(encoded)
    data += b''.join(len(c).to_bytes(2, 'big') for c in stored) + b''.join(stored)
    return bytes(data)


@unittest.skipUnless(COMPILER, 'C++ compiler')
class PortablePlayerSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(); root = pathlib.Path(cls.temp.name)
        # No game SDK or encrypted inputs: the fixture refuses encrypted data.
        (root / 'sdata_decrypt.h').write_text('#include <stddef.h>\n#include <stdint.h>\n'
            'static inline uint8_t* sdata_decrypt(const uint8_t*,size_t,size_t*) { return NULL; }\n')
        cls.binary = root / 'driver'
        cls.sources = sources = ['tests/player_settings_portable.cpp', 'src/player_settings_portable.cpp', 'src/player_settings_file.cpp',
                   'src/player_settings_form.cpp', 'src/player_portal.cpp',
                   'src/player_server_overlay_portable.cpp', 'src/player_archive.cpp',
                   'src/player_inflate.cpp', 'src/player_sha256.cpp']
        # As Windows and Linux players build it: the Vulkan renderer, with rendering scale, and the
        # voice service. The launch hook accepts the synthetic RETAIL_LIKE member as the retail one.
        result = subprocess.run([COMPILER, '-std=c++20', '-Wall', '-Wextra', '-Werror', '-DMAG_PLAYER_ARCHIVE_NO_ZLIB=1',
                                 '-DMAG_PLAYER_RENDER_SCALE_SUPPORTED=1', '-DMAG_PLAYER_VOICE_SUPPORTED=1',
                                 '-DMAG_PLAYER_SETTINGS_MEMBER_SHA256="%s"' % hashlib.sha256(RETAIL_LIKE).hexdigest(),
                                 '-I' + str(ROOT / 'src'), '-I' + str(root), *[str(ROOT / s) for s in sources],
                                 '-o', str(cls.binary)], capture_output=True, text=True, timeout=120)
        if result.returncode:
            raise AssertionError(result.stderr)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def run_driver(self, *args, env=None):
        return subprocess.run([str(self.binary), *map(str, args)], capture_output=True, timeout=30, env=env)

    def test_decoder_matches_zlib_on_every_block_type(self):
        rng = random.Random(7)
        samples = [b'', b'a', b'MAGClientNetConfig = { EnableNetwork = true }\n' * 40,
                   bytes(rng.randrange(256) for _ in range(70000)), bytes(rng.randrange(4) for _ in range(50000))]
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'z'
            for sample in samples:
                for level in (0, 1, 6, 9):  # stored, fixed and dynamic blocks
                    for strategy in (zlib.Z_DEFAULT_STRATEGY, zlib.Z_FIXED, zlib.Z_HUFFMAN_ONLY):
                        encoder = zlib.compressobj(level, zlib.DEFLATED, 15, 9, strategy)
                        encoded = encoder.compress(sample) + encoder.flush()
                        path.write_bytes(encoded)
                        result = self.run_driver('inflate', path, len(sample))
                        self.assertEqual(result.returncode, 0, (len(sample), level, strategy))
                        self.assertEqual(result.stdout, sample)
            encoded = zlib.compress(samples[2])
            for bad in (encoded[:-1], encoded[:-4] + bytes(4), b'\x78\x9c' + encoded[2:10], b'\x00' + encoded[1:]):
                path.write_bytes(bad)
                self.assertNotEqual(self.run_driver('inflate', path, len(samples[2])).returncode, 0)
            path.write_bytes(encoded)
            self.assertNotEqual(self.run_driver('inflate', path, len(samples[2]) + 1).returncode, 0)
            self.assertNotEqual(self.run_driver('inflate', path, len(samples[2]) - 1).returncode, 0)

    def test_digest_matches_sha256(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'data'
            for size in (0, 1, 3, 55, 56, 63, 64, 65, 119, 120, 1000, 100000):
                data = random.Random(size).randbytes(size); path.write_bytes(data)
                self.assertEqual(self.run_driver('sha256', path).stdout.decode().strip(), hashlib.sha256(data).hexdigest())

    def test_settings_file_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'settings.json'
            def parse(value):
                path.write_text(value if isinstance(value, str) else json.dumps(value))
                result = self.run_driver('parse', path)
                return (json.loads(result.stdout) if result.returncode == 0 else None), result.stderr.decode()
            settings, _ = parse({})
            self.assertEqual(settings, {'schema_version': 1, 'server_address': 'play.magtest.online',
                                        'tcp_port': 0, 'udp_port': 0, 'player_name': ''})
            # A macOS settings file is accepted; its other fields are ignored.
            settings, _ = parse({'schema_version': 1, 'server_address': ' Example.ORG ', 'tcp_port': 1, 'udp_port': 2,
                                 'display_mode': 'windowed', 'render_scale': 100, 'player_name': 'Rook_7'})
            self.assertEqual((settings['server_address'], settings['tcp_port'], settings['udp_port'], settings['player_name']),
                             ('example.org', 1, 2, 'Rook_7'))
            self.assertEqual(parse({'server_address': ''})[0]['server_address'], '')
            # Display mode: written only when not the default, and only the two macOS values.
            self.assertNotIn('display_mode', parse({'display_mode': 'windowed'})[0])
            self.assertEqual(parse({'display_mode': 'borderless'})[0]['display_mode'], 'borderless')
            for bad in ({'display_mode': 'fullscreen'}, {'display_mode': 1}):
                self.assertIsNone(parse(bad)[0], bad)
            # The macOS file's output size, rendering scale and anti-aliasing: the same values, kept
            # and written back only when not the default.
            settings, _ = parse({'output_width': 2560, 'output_height': 1440, 'render_scale': 200, 'anti_aliasing': 'fxaa'})
            self.assertEqual((settings['output_width'], settings['output_height'], settings['render_scale'], settings['anti_aliasing']),
                             (2560, 1440, 200, 'fxaa'))
            for default in ({'output_width': 1280, 'output_height': 720}, {'render_scale': 100}, {'anti_aliasing': 'off'}):
                self.assertEqual(parse(default)[0], parse({})[0], default)
            for bad in ({'output_width': 1234, 'output_height': 720}, {'output_width': 1920}, {'render_scale': 125},
                        {'anti_aliasing': 'msaa'}, {'render_scale': '200'}, {'output_width': -1}):
                self.assertIsNone(parse(bad)[0], bad)
            self.assertEqual(parse({'player_name': 'a' * 15})[0]['player_name'], 'a' * 15)  # the launcher's name capacity
            self.assertEqual(parse({'server_address': '192.0.2.5'})[0]['server_address'], '192.0.2.5')
            for bad in ({'schema_version': 2}, {'server_address': 'http://x.org'}, {'server_address': 'x.org:80'},
                        {'server_address': '-x.org'}, {'server_address': '300.1.1.1'}, {'server_address': 5},
                        {'tcp_port': 70000}, {'tcp_port': '1'}, {'udp_port': -1}, {'player_name': 'ab'},
                        {'player_name': '7up'}, {'player_name': 'a' * 16}, {'player_name': 'bad name'},
                        '{"tcp_port": 1.5}', '{"a": 1, "a": 2}', '[]', '{"a": 1} x', '{"a" 1}'):
                self.assertIsNone(parse(bad)[0], bad)
            # The optional ticket file: an absolute UTF-8 path, written back only when set.
            ticket = str(pathlib.Path(tmp).resolve() / 'portal tïcket.bin')
            settings, _ = parse({'server_address': 'x.org', 'player_name': 'Rook_7', 'ticket_file': ticket})
            self.assertEqual(settings['ticket_file'], ticket)  # escaped by json.dumps, kept as UTF-8
            path.write_text(json.dumps({'ticket_file': ticket}, ensure_ascii=False), encoding='utf-8')
            self.assertEqual(json.loads(self.run_driver('parse', path).stdout)['ticket_file'], ticket)
            self.assertEqual(parse({'ticket_file': '/\U0001F3AE/t'})[0]['ticket_file'], '/\U0001F3AE/t')  # a surrogate pair
            for bad in ('{"ticket_file": "/\\ud83c"}', '{"ticket_file": "/\\udfae"}', '{"ticket_file": "/\\u12"}'):
                self.assertIsNone(parse(bad)[0], bad)
            self.assertEqual(parse({'ticket_file': ''})[0], parse({})[0])
            self.assertNotIn('ticket_file', parse({})[0])
            for bad in ({'ticket_file': 'relative/ticket.bin'}, {'ticket_file': 7}, {'ticket_file': '/a\nb'},
                        {'ticket_file': '/' + 'x' * 1024}):
                self.assertIsNone(parse(bad)[0], bad)
            # The optional portal address: https (http only for localhost), normalised, written back only when set.
            self.assertEqual(parse({'portal_url': ' HTTPS://Portal.Example.org/ '})[0]['portal_url'], 'https://portal.example.org')
            self.assertEqual(parse({'portal_url': 'http://127.0.0.1:8080'})[0]['portal_url'], 'http://127.0.0.1:8080')
            self.assertNotIn('portal_url', parse({'portal_url': ''})[0])
            for bad in ({'portal_url': 'http://portal.example.org'}, {'portal_url': 'portal.example.org'},
                        {'portal_url': 'https://u@portal.example.org'}, {'portal_url': 'https://p.example.org/?x=1'},
                        {'portal_url': 3}):
                self.assertIsNone(parse(bad)[0], bad)
            # Reports: no field means on (existing files keep reporting), written back only when off.
            self.assertNotIn('send_reports', parse({})[0])
            self.assertEqual(parse({'send_reports': True})[0], parse({})[0])
            self.assertIs(parse({'send_reports': False})[0]['send_reports'], False)
            self.assertIs(parse(parse({'send_reports': False})[0])[0]['send_reports'], False)  # round trip
            self.assertIs(parse('{"send_reports":false,"player_name":"Rook_7"}')[0]['send_reports'], False)
            for bad in ({'send_reports': 'yes'}, {'send_reports': 0}, {'send_reports': 1}, {'send_reports': None},
                        '{"send_reports": tru}', '{"send_reports": falsey}', {'tcp_port': True}, {'render_scale': False},
                        {'player_name': True}, {'schema_version': True}):
                self.assertIsNone(parse(bad)[0], bad)
            self.assertIn('true or false', parse({'send_reports': 'yes'})[1])

    def test_future_settings_do_not_trigger_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'settings.json'
            known = dict(schema_version=1, player_name='Rook_7', tcp_port=8001, udp_port=8002,
                         server_address='', send_reports=False, edge_smoothing='off', vertical_fov_degrees=64)
            original = json.dumps(dict(known, future={'send_reports': True, 'levels': [None, 1.25]},
                                       extra=None, threshold=0.5, option='new', enabled=True))
            path.write_text(original)
            loaded = self.run_driver('form', path)
            self.assertEqual(loaded.returncode, 0, loaded.stderr)
            self.assertIn(b'dirty=0', loaded.stdout)
            self.assertEqual(path.read_text(), original)
            self.assertEqual(self.run_driver('form', path, 0, 2, '').returncode, 0)
            self.assertEqual(json.loads(path.read_text()), dict(known, voice_volume=50))
            for broken in ('{"future":-}', '{"future":01}', '{"future":[1,]}', '{"future":{"x":}}',
                           '{"future":null,"udp_port":null}', '{"unknown":[],"send_reports":0}',
                           '{"unknown":{},"schema_version":2}', '{"future":0,"tcp_port":{}}'):
                path.write_text(broken)
                self.assertEqual(self.run_driver('parse', path).returncode, 1, broken)
                self.assertEqual(path.read_text(), broken)

    def test_vertical_fov_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'settings.json'
            for fields in [{}] + [{'vertical_fov_degrees': i} for i in range(55, 76)]:
                path.write_text(json.dumps(fields))
                result = self.run_driver('parse', path)
                self.assertEqual(result.returncode, 0, result.stderr)
                saved = json.loads(result.stdout)
                degrees = fields.get('vertical_fov_degrees', 55)
                if degrees == 55:
                    self.assertNotIn('vertical_fov_degrees', saved)
                else:
                    self.assertEqual(saved['vertical_fov_degrees'], degrees)
                path.write_bytes(result.stdout)
                self.assertEqual(self.run_driver('parse', path).stdout, result.stdout)
            for bad in (54, 76, 65.5, '65', True, None):
                path.write_text(json.dumps({'vertical_fov_degrees': bad}))
                self.assertNotEqual(self.run_driver('parse', path).returncode, 0, bad)

    def test_vertical_fov_preserved_but_inactive_on_v1(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            path = root / 'settings.json'
            path.write_text(json.dumps({'server_address': '', 'vertical_fov_degrees': 63}))
            self.assertEqual(self.run_driver('form', path, 0, 2, '').returncode, 0)
            self.assertEqual(json.loads(path.read_text())['vertical_fov_degrees'], 63)
            common = dict(MAG_PLAYER_SETTINGS_PATH=str(path), MAG_PLAYER_OVERLAY_ROOT=str(root / 'owned'),
                          MAG_VERTICAL_FOV_DEGREES='75')
            for phase in ({'MAG_PLAYER_SETUP': '1'}, {}):
                code, values, err = self.prepare(root, **common, **phase)
                self.assertEqual((code, values['MAG_VERTICAL_FOV_DEGREES']), (0, ''), err)

    def test_edge_smoothing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'settings.json'
            for fields in ({}, {'edge_smoothing': 'on'}, {'edge_smoothing': 'off'}):
                path.write_text(json.dumps(fields))
                result = self.run_driver('parse', path)
                self.assertEqual(result.returncode, 0, result.stderr)
                saved = json.loads(result.stdout)
                self.assertEqual(saved.get('edge_smoothing', 'on'), fields.get('edge_smoothing', 'on'))
                if fields.get('edge_smoothing') != 'off':
                    self.assertNotIn('edge_smoothing', saved)
                path.write_bytes(result.stdout)
                self.assertEqual(self.run_driver('parse', path).stdout, result.stdout)
            for bad in ('fxaa', 'OFF', False, 0, None):
                path.write_text(json.dumps({'edge_smoothing': bad}))
                self.assertNotEqual(self.run_driver('parse', path).returncode, 0, bad)

    def test_edge_smoothing_form(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'settings.json'
            missing = self.run_driver('edge-form', path)
            self.assertEqual((missing.returncode, missing.stdout), (0, b'0 dirty=1\n'))
            self.assertFalse(path.exists())
            path.write_text(json.dumps({'server_address': '', 'anti_aliasing': 'fxaa'}))
            for before, after in ((0, 1), (1, 0)):
                result = self.run_driver('edge-form', path, after)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.decode().splitlines(), [
                    f'{before} dirty=0', f'{after} dirty=1', f'{before} dirty=0', f'{after} dirty=0'])
                # An unrelated voice edit keeps both graphics choices.
                self.assertEqual(self.run_driver('form', path, 0, 2, '').returncode, 0)
                saved = json.loads(path.read_text())
                self.assertEqual(saved.get('edge_smoothing', 'on'), 'off' if after else 'on')
                self.assertEqual(saved['anti_aliasing'], 'fxaa')
            path.write_text('{"edge_smoothing":"broken"}')
            damaged = self.run_driver('edge-form', path, 1)
            self.assertEqual((damaged.returncode, damaged.stdout), (1, b'0 dirty=1\n'))
            self.assertEqual(path.read_text(), '{"edge_smoothing":"broken"}')

    def test_edge_smoothing_unsupported_build(self):
        self.assertEqual(self.run_driver('edge-row').stdout.splitlines(), [b'0 Retail 2.12 only', b'Applies on the next launch'])
        self.assertNotIn(b'edge smoothing', self.run_driver('saved-status').stdout)
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            path = root / 'settings.json'
            path.write_text(json.dumps({'server_address': '', 'edge_smoothing': 'off'}))
            common = dict(MAG_PLAYER_SETTINGS_PATH=str(path), MAG_PLAYER_OVERLAY_ROOT=str(root / 'owned'),
                          MAG_EDGE_SMOOTHING='0')
            for phase in ({'MAG_PLAYER_SETUP': '1'}, {}):
                code, values, err = self.prepare(root, **common, **phase)
                self.assertEqual((code, values['MAG_EDGE_SMOOTHING']), (0, ''), err)
            for switch in ({'MAG_EDGE_SMOOTHING': '0'}, {'MAG_PLAYER_RENDER_SCALE': '200'}):
                result = self.run_driver('edge-byte', 1, 'full', env={**os.environ, **switch})
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b'1\n', b''))

    def test_voice_settings_file_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'settings.json'
            def parse(value):
                path.write_text(value if isinstance(value, str) else json.dumps(value))
                result = self.run_driver('parse', path)
                return (json.loads(result.stdout) if result.returncode == 0 else None), result.stderr.decode()
            defaults = parse({})[0]
            # Older files have none of the voice fields: voice chat off, 100%, the system's microphone.
            for key in ('voice_chat', 'voice_volume', 'voice_input'):
                self.assertNotIn(key, defaults)
            # Each is written only when not the default.
            for default in ({'voice_chat': 'off'}, {'voice_volume': 100}, {'voice_input': ''}):
                self.assertEqual(parse(default)[0], defaults, default)
            chosen = parse({'voice_chat': 'ptt', 'voice_volume': 35, 'voice_input': 'USB Mic (2- Desk) \u00e9'})[0]
            self.assertEqual((chosen['voice_chat'], chosen['voice_volume'], chosen['voice_input']), ('ptt', 35, 'USB Mic (2- Desk) \u00e9'))
            self.assertEqual(parse(chosen)[0], chosen)  # round trip
            for volume in (0, 1, 199, 200):
                self.assertEqual(parse({'voice_volume': volume})[0]['voice_volume'], volume)
            self.assertEqual(parse({'voice_input': 'x' * 256})[0]['voice_input'], 'x' * 256)
            for bad in ({'voice_chat': 'on'}, {'voice_chat': 'open'}, {'voice_chat': 'PTT'}, {'voice_chat': ''}, {'voice_chat': 1},
                        {'voice_chat': True}, {'voice_volume': 201}, {'voice_volume': -1}, {'voice_volume': '50'},
                        {'voice_volume': True}, {'voice_volume': None}, '{"voice_volume": 50.5}', {'voice_input': 'a\nb'},
                        {'voice_input': '\x7f'}, {'voice_input': '\u0085'}, {'voice_input': 'x' * 257}, {'voice_input': 5}):
                self.assertIsNone(parse(bad)[0], bad)
            self.assertIn('Push to talk', parse({'voice_chat': 'on'})[1])
            self.assertIn('0 to 200', parse({'voice_volume': 201})[1])
            # Raw bytes that are not UTF-8 are refused too.
            path.write_bytes(b'{"voice_input": "\xff\xfe"}')
            self.assertNotEqual(self.run_driver('parse', path).returncode, 0)

    def test_voice_environment_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'settings.json'
            def environment(value):
                path.write_text(json.dumps(value))
                result = self.run_driver('voice-environment', path)
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout.decode()
            # Off: nothing at all, whatever volume or device the file names.
            self.assertEqual(environment({}), '')
            self.assertEqual(environment({'voice_chat': 'off', 'voice_volume': 150, 'voice_input': 'Desk Mic'}), '')
            self.assertEqual(environment({'voice_chat': 'ptt'}), 'MAG_VOICE_MODE=ptt\nMAG_VOICE_VOLUME=100\n')
            self.assertEqual(environment({'voice_chat': 'ptt', 'voice_volume': 0, 'voice_input': 'Desk Mic'}),
                             'MAG_VOICE_MODE=ptt\nMAG_VOICE_VOLUME=0\nMAG_VOICE_INPUT=Desk Mic\n')

    def test_a_save_keeps_the_settings_it_replaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'settings.json'; previous = path.with_name('settings.previous.json')
            def save(volume_step):
                result = self.run_driver('form', path, '0', volume_step, '')
                self.assertEqual(result.returncode, 0, result.stderr)
            save('2')
            self.assertFalse(previous.exists())  # nothing to keep the first time
            first = path.read_bytes(); path.chmod(0o600)
            save('0')
            self.assertNotEqual(path.read_bytes(), first)
            self.assertEqual(previous.read_bytes(), first)
            self.assertEqual(previous.stat().st_mode & 0o777, 0o600)
            save('0')  # the same settings again
            self.assertEqual(previous.read_bytes(), first)
            path.write_text('{broken')
            save('4')  # a damaged file is replaced, not kept
            self.assertEqual(previous.read_bytes(), first)
            previous.unlink(); previous.mkdir(); (previous / 'x').touch()
            save('0')  # no copy possible: the save still works
            self.assertEqual(json.loads(path.read_text())['voice_volume'], 0)
            self.assertEqual(sorted(p.name for p in path.parent.iterdir() if p.name.endswith('.json')),
                             ['settings.json', 'settings.previous.json'])

    def test_voice_form_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'settings.json'
            def form(*edits):
                result = self.run_driver('form', path, *edits)
                return result.returncode, result.stdout.decode().splitlines(), result.stderr.decode()
            # No file: the defaults.
            code, lines, _ = form()
            self.assertEqual(lines, ['loaded=1 voice_chat=0 voice_volume=100 step=4 voice_input= dirty=1'])
            # A volume between the menu's steps shows as the nearest step and is kept until another is picked.
            path.write_text(json.dumps({'server_address': '', 'voice_chat': 'ptt', 'voice_volume': 90, 'voice_input': 'Desk Mic'}))
            self.assertEqual(form()[1], ['loaded=1 voice_chat=1 voice_volume=90 step=4 voice_input=Desk Mic dirty=0'])
            for step in ('keep', '4'):
                code, lines, err = form('1', step, 'Desk Mic')
                self.assertEqual((code, lines[1]), (0, 'dirty=0'), err)
            self.assertEqual(json.loads(path.read_text())['voice_volume'], 90)
            code, lines, err = form('1', '6', '  Desk Mic  ')
            self.assertEqual((code, lines[1:]), (0, ['dirty=1', 'voice_chat=1 voice_volume=150 voice_input=Desk Mic dirty=0']), err)
            saved = json.loads(path.read_text())
            self.assertEqual((saved['voice_chat'], saved['voice_volume'], saved['voice_input']), ('ptt', 150, 'Desk Mic'))
            # Off keeps the volume and the device for next time; the defaults leave the file.
            code, _, err = form('0', '4', '')
            self.assertEqual(code, 0, err)
            saved = json.loads(path.read_text())
            for key in ('voice_chat', 'voice_volume', 'voice_input'):
                self.assertNotIn(key, saved)
            # A name the file could not hold: nothing is written.
            unchanged = path.read_text()
            code, _, err = form('1', 'keep', 'x' * 300)
            self.assertEqual(code, 3); self.assertIn('256 bytes', err)
            self.assertEqual(path.read_text(), unchanged)

    def test_server_sign_in_profiles(self):
        def profile(name, ticket):
            result = self.run_driver('sign-in', name, ticket)
            self.assertEqual(result.returncode, 0)
            return [line.split('=', 1) for line in result.stdout.decode().splitlines()]
        # Without a ticket file: exactly the community no-ticket profile, as before.
        self.assertEqual(profile('Rook_7', ''), [['PS3_NET_ONLINE', '1'], ['MAG_LOCAL_NO_TICKET', '1'],
                                                 ['MAG_LOCAL_ACCOUNT_NAME', 'Rook_7']])
        # With one: the game keeps its NP ticket setting and the runtime returns the file's bytes.
        self.assertEqual(profile('Rook_7', '/tmp/t.bin'), [['PS3_NET_ONLINE', '1'], ['PS3RECOMP_NP_LOCAL_TICKET', '1'],
                                                          ['PS3RECOMP_NP_TICKET_FILE', '/tmp/t.bin']])

    def vfs(self, root, script):
        vfs = root / 'vfs'; source = vfs / ARCHIVE; source.parent.mkdir(parents=True)
        source.write_bytes(synthetic_archive(script))
        (source.parent / 'other.asset').write_bytes(b'unchanged sibling')
        (vfs / 'PS3_GAME/PARAM.SFO').write_bytes(b'sfo')
        return vfs

    def test_overlay_view_reuse_and_refusals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); script = b'MAGClientNetConfig = { UseNPTicket = true }\n'
            vfs = self.vfs(root, script); owned = root / 'owned'; sha = hashlib.sha256(script).hexdigest()
            original = (vfs / ARCHIVE).read_bytes()
            bad = self.run_driver('overlay', vfs, owned, '127.0.0.1', '0' * 64)
            self.assertEqual(bad.returncode, 1); self.assertTrue(bad.stdout.startswith(b'2\n'))  # archive error
            self.assertIn(b'supported retail version', bad.stdout); self.assertFalse((owned / 'overlay').exists())
            blank = self.run_driver('overlay', vfs, owned, '', sha)
            self.assertEqual(blank.stdout.split(b'\n')[:2], [b'0', b''])
            good = self.run_driver('overlay', vfs, owned, '127.0.0.1', sha)
            self.assertEqual(good.returncode, 0, good.stdout)
            view = pathlib.Path(good.stdout.split(b'\n')[1].decode())
            self.assertEqual(view, owned / 'overlay')
            # Only the rewritten archive: the runtime reads every other file from the game folder.
            self.assertEqual(files_under(view), [str(ARCHIVE)])
            _, _, extract, *_ = psarc.parse((view / ARCHIVE).read_bytes())
            text = extract(1)
            self.assertTrue(text.startswith(script))
            for line in (b'MAGClientNetConfig.UseNPTicket = false', b'MAPSServerAddr = "127.0.0.1"',
                         b'MAGClientNetConfig.MAPSServerTCPPort = 54321', b'MAGClientNetConfig.EnableServerOnClient = false'):
                self.assertIn(line, text)
            self.assertEqual(extract(2), bytes(range(200)))
            self.assertEqual((vfs / ARCHIVE).read_bytes(), original)
            self.assertEqual((vfs / ARCHIVE.parent / 'other.asset').stat().st_nlink, 1)  # never linked or copied
            inode = (view / ARCHIVE).stat().st_ino
            self.assertEqual(self.run_driver('overlay', vfs, owned, '127.0.0.1', sha).returncode, 0)
            self.assertEqual((view / ARCHIVE).stat().st_ino, inode)  # reused
            (view / ARCHIVE).write_bytes(b'changed')  # a damaged view is rebuilt, never trusted
            self.assertEqual(self.run_driver('overlay', vfs, owned, '127.0.0.1', sha).returncode, 0)
            self.assertNotEqual((view / ARCHIVE).read_bytes(), b'changed')
            self.assertEqual(self.run_driver('overlay', vfs, owned, '127.0.0.2', sha).returncode, 0)
            self.assertIn(b'"127.0.0.2"', psarc.parse((view / ARCHIVE).read_bytes())[2](1))
            self.assertEqual((vfs / ARCHIVE.parent / 'other.asset').read_bytes(), b'unchanged sibling')
            self.assertEqual((vfs / ARCHIVE).read_bytes(), original)
            self.assertEqual(sorted(p.name for p in owned.iterdir()), ['overlay', 'server-overlay.txt'])
            self.assertEqual(files_under(view), [str(ARCHIVE)])
            # A stage a stopped launch left behind is cleared on the next build.
            (owned / '.overlay-123').mkdir(); (owned / '.overlay-123/partial').write_bytes(b'x')
            self.assertEqual(self.run_driver('overlay', vfs, owned, '127.0.0.3', sha).returncode, 0)
            self.assertEqual(sorted(p.name for p in owned.iterdir()), ['overlay', 'server-overlay.txt'])

    def test_ticket_profile_overlay_keeps_np_tickets_on(self):
        # The engine is its own process with no launcher init to turn UseNPTicket on again: in the
        # portal ticket profile the override must leave it on, or the engine signs in without the
        # ticket. The no-ticket profile keeps turning it off, and neither view is reused for the other.
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); script = b'MAGClientNetConfig = { UseNPTicket = true }\n'
            vfs = self.vfs(root, script); owned = root / 'owned'; sha = hashlib.sha256(script).hexdigest()
            def last_setting(text):
                at = text.rfind(b'UseNPTicket = ')
                return text[at:text.index(b'\n', at)]
            for profile, expected in ((('ticket',), b'UseNPTicket = true'), ((), b'UseNPTicket = false'),
                                      (('ticket',), b'UseNPTicket = true')):
                result = self.run_driver('overlay', vfs, owned, '127.0.0.1', sha, *profile)
                self.assertEqual(result.returncode, 0, result.stdout)
                text = psarc.parse((owned / 'overlay' / ARCHIVE).read_bytes())[2](1)
                self.assertTrue(text.startswith(script))
                self.assertEqual(last_setting(text), expected)
                marker = (owned / 'server-overlay.txt').read_text()
                self.assertIn('connection_profile=' + ('portal-ticket-v1' if profile else 'community-no-ticket-v1'), marker)

    def test_linked_restart_refreshes_previously_installed_settings(self):
        # First launch installs the unlinked settings. Linking must refresh what the engine
        # opens through /dev_hdd0, not just the disc archive the installer copied earlier.
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); vfs = self.vfs(root, RETAIL_LIKE)
            settings = root / 'config/MAG/settings.json'; owned = root / 'owned'
            common = dict(MAG_PLAYER_SETTINGS_PATH=str(settings), MAG_PLAYER_OVERLAY_ROOT=str(owned),
                          PS3_VFS_ROOT=str(vfs))
            code, values, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1',
                                             MAG_PLAYER_SET_SERVER='192.0.2.5', MAG_PLAYER_SET_NAME='Rook_7')
            self.assertEqual(code, 0, err)
            self.assertEqual(values['MAG_LOCAL_NO_TICKET'], '1')
            disc_before = (vfs / ARCHIVE).read_bytes()
            unlinked = (pathlib.Path(values['PS3_VFS_OVERLAY']) / ARCHIVE).read_bytes()
            self.assertTrue(psarc.parse(unlinked)[2](1).rstrip().endswith(b'UseNPTicket = false'))
            installed_path = pathlib.Path('game/BCUS98110/USRDIR/game.psarc.sdat')
            installed = vfs / installed_path; installed.parent.mkdir(parents=True)
            # Preserve an installed archive's unrelated content, even if it differs from the disc.
            unlinked, _ = psarc.replace(unlinked, '/asset.bin', b'installed-only asset')
            installed.write_bytes(unlinked)
            saved_settings = settings.read_bytes()
            ticket = str(root / 'player/portal-ticket.bin')  # supervisor's normal linked phase boundary
            for phase in ({'MAG_PLAYER_SETUP': '1'}, {}):  # restarted launcher, then fresh engine
                code, values, err = self.prepare(root, **common, **phase, MAG_PLAYER_PORTAL_TICKET=ticket)
                self.assertEqual(code, 0, err)
                self.assertEqual(values['PS3RECOMP_NP_LOCAL_TICKET'], '1')
                self.assertEqual(values['MAG_LOCAL_NO_TICKET'], '')
                effective = pathlib.Path(values['PS3_VFS_OVERLAY']) / installed_path
                self.assertTrue(effective.is_file(), 'installed game-data settings need their own override')
                _, _, extract, *_ = psarc.parse(effective.read_bytes())
                text = extract(1)
                self.assertTrue(text.rstrip().endswith(b'UseNPTicket = true'))
                self.assertIn(b'MAPSServerAddr = "192.0.2.5"', text)
                self.assertEqual(extract(2), b'installed-only asset')
                self.assertEqual(installed.read_bytes(), unlinked)
                self.assertEqual((vfs / ARCHIVE).read_bytes(), disc_before)
                self.assertEqual(settings.read_bytes(), saved_settings)

    def test_installed_overlay_revalidates_source_and_private_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); vfs = self.vfs(root, RETAIL_LIKE); owned = root / 'owned'
            installed_path = pathlib.Path('game/BCUS98110/USRDIR/game.psarc.sdat')
            installed = vfs / installed_path; installed.parent.mkdir(parents=True)
            installed.write_bytes(synthetic_archive(RETAIL_LIKE + b'-- installed copy\n'))
            source_before = installed.read_bytes(); sha = hashlib.sha256(RETAIL_LIKE).hexdigest()
            def prepare(host='127.0.0.1'):
                result = self.run_driver('overlay', vfs, owned, host, sha, 'ticket')
                self.assertEqual(result.returncode, 0, result.stdout)
                return owned / 'overlay' / installed_path
            target = prepare(); expected = target.read_bytes(); inode = target.stat().st_ino
            self.assertEqual(prepare().stat().st_ino, inode)  # unchanged inputs reuse both private archives
            for damaged in (b'changed', None):
                if damaged is None: target.unlink()
                else: target.write_bytes(damaged)
                self.assertEqual(prepare().read_bytes(), expected)
                self.assertEqual(installed.read_bytes(), source_before)
            changed, _ = psarc.replace(source_before, '/asset.bin', b'new installed asset')
            installed.write_bytes(changed)
            _, _, extract, *_ = psarc.parse(prepare().read_bytes())
            self.assertEqual(extract(2), b'new installed asset')  # same profile, changed installed source
            _, _, extract, *_ = psarc.parse(prepare('127.0.0.2').read_bytes())
            self.assertIn(b'MAPSServerAddr = "127.0.0.2"', extract(1))
            self.assertEqual(installed.read_bytes(), changed)
            installed.write_bytes(b'not an archive')
            refused = self.run_driver('overlay', vfs, owned, '127.0.0.2', sha, 'ticket')
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn(b'Installed game settings:', refused.stdout)
            self.assertEqual(installed.read_bytes(), b'not an archive')

    def legacy_view(self, vfs, owned):
        """The whole-folder view earlier versions built: real folders, hard links, the rewritten archive."""
        view = owned / 'vfs'
        for path in sorted(vfs.rglob('*')):
            target = view / path.relative_to(vfs)
            if path.is_dir(): target.mkdir(parents=True, exist_ok=True)
            elif path.relative_to(vfs) == ARCHIVE: target.parent.mkdir(parents=True, exist_ok=True); target.write_bytes(b'rewritten')
            else: target.parent.mkdir(parents=True, exist_ok=True); os.link(path, target)
        (owned / 'server-overlay.txt').write_text('source=' + str(vfs) + '\n')
        return view

    def test_legacy_whole_folder_view_is_removed_only_when_it_holds_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); vfs = self.vfs(root, RETAIL_LIKE); owned = root / 'owned'
            before = {p: p.read_bytes() for p in vfs.rglob('*') if p.is_file()}
            self.assertEqual(self.run_driver('legacy', vfs, owned).stdout.strip(), b'')  # nothing to do
            view = self.legacy_view(vfs, owned)
            stage = owned / '.vfs-42'; (stage / 'PS3_GAME').mkdir(parents=True); os.link(vfs / 'PS3_GAME/PARAM.SFO', stage / 'PS3_GAME/PARAM.SFO')
            self.assertEqual((vfs / 'PS3_GAME/PARAM.SFO').stat().st_nlink, 3)
            result = self.run_driver('legacy', vfs, owned)
            self.assertEqual(result.returncode, 0)
            self.assertIn(b'Removed the old private game view', result.stdout)
            self.assertFalse(view.exists()); self.assertFalse(stage.exists())
            self.assertEqual({p: p.read_bytes() for p in vfs.rglob('*') if p.is_file()}, before)  # game files intact
            self.assertEqual((vfs / 'PS3_GAME/PARAM.SFO').stat().st_nlink, 1)
            # Files with no other name (the game's system cache written into the view, or copies left
            # by unzipping an old folder) belong to the view alone: removed with it.
            view = self.legacy_view(vfs, owned)
            sibling = view / ARCHIVE.parent / 'other.asset'
            sibling.unlink(); sibling.write_bytes(b'unchanged sibling')
            (view / 'cache/index').parent.mkdir(); (view / 'cache/index').write_bytes(b'system cache')
            self.assertIn(b'Removed the old private game view', self.run_driver('legacy', vfs, owned).stdout)
            self.assertFalse(view.exists())
            self.assertEqual({p: p.read_bytes() for p in vfs.rglob('*') if p.is_file()}, before)
            # A symbolic link, or a link to some other file: kept, and said.
            for damage in ('symlink', 'misplaced link'):
                view = self.legacy_view(vfs, owned)
                sibling = view / ARCHIVE.parent / 'other.asset'
                sibling.unlink()
                if damage == 'symlink': sibling.symlink_to(vfs / ARCHIVE.parent / 'other.asset')
                else: os.link(vfs / 'PS3_GAME/PARAM.SFO', sibling)
                result = self.run_driver('legacy', vfs, owned)
                self.assertIn(b'in place', result.stdout, damage); self.assertIn(b'delete it to free the space', result.stdout)
                self.assertTrue(view.is_dir(), damage)
                self.assertEqual({p: p.read_bytes() for p in vfs.rglob('*') if p.is_file()}, before)
                shutil.rmtree(view)
            # The game folder itself is never treated as a view, nor is a link to a folder.
            elsewhere = root / 'elsewhere'; shutil.copytree(vfs, elsewhere / 'vfs')
            self.assertIn(b'it is the game folder', self.run_driver('legacy', elsewhere / 'vfs', elsewhere).stdout)
            self.assertEqual(files_under(elsewhere / 'vfs'), files_under(vfs))
            linked = root / 'linked'; linked.mkdir(); (linked / 'vfs').symlink_to(vfs, target_is_directory=True)
            self.assertIn(b'not an ordinary folder', self.run_driver('legacy', vfs, linked).stdout)
            self.assertEqual({p: p.read_bytes() for p in vfs.rglob('*') if p.is_file()}, before)

    def test_launch_hook_points_the_runtime_at_the_one_file_overlay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); vfs = self.vfs(root, RETAIL_LIKE)
            settings = root / 'config/MAG/settings.json'; owned = root / 'owned'
            settings.parent.mkdir(parents=True)
            settings.write_text(json.dumps({'server_address': '127.0.0.1', 'player_name': 'Rook_7'}))
            legacy = self.legacy_view(vfs, owned / 'server')
            common = {'MAG_PLAYER_SETTINGS_PATH': str(settings), 'MAG_PLAYER_OVERLAY_ROOT': str(owned), 'PS3_VFS_ROOT': str(vfs)}
            code, values, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1', PS3_VFS_OVERLAY=str(root / 'stale'))
            self.assertEqual(code, 0, err)
            # The game folder stays the root; the overlay holds only the rewritten archive.
            overlay = owned / 'server/overlay'
            self.assertEqual((values['PS3_VFS_ROOT'], values['PS3_VFS_OVERLAY'], values['PS3_NET_ONLINE']),
                             (str(vfs), str(overlay), '1'))
            self.assertEqual(values['MAG_SERVER_ADDRESS'], '127.0.0.1')  # named in a failed sign-in's note
            self.assertEqual(files_under(overlay), [str(ARCHIVE)])
            self.assertIn(b'"127.0.0.1"', psarc.parse((overlay / ARCHIVE).read_bytes())[2](1))
            # The upgrade removed the old whole-folder view, and only it.
            self.assertFalse(legacy.exists()); self.assertIn('Removed the old private game view', err)
            self.assertEqual((vfs / ARCHIVE).read_bytes(), synthetic_archive(RETAIL_LIKE))
            self.assertEqual(files_under(owned / 'server'), ['overlay/' + str(ARCHIVE), 'server-overlay.txt'])
            # The engine phase reuses it.
            inode = (overlay / ARCHIVE).stat().st_ino
            code, values, err = self.prepare(root, **common)
            self.assertEqual((code, values['PS3_VFS_OVERLAY']), (0, str(overlay)), err)
            self.assertEqual((overlay / ARCHIVE).stat().st_ino, inode)
            # A server change rebuilds it; offline play uses no overlay at all, even an inherited one.
            settings.write_text(json.dumps({'server_address': '127.0.0.2', 'player_name': 'Rook_7'}))
            code, values, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1')
            self.assertEqual(code, 0, err)
            member = psarc.parse((overlay / ARCHIVE).read_bytes())[2](1)
            self.assertIn(b'"127.0.0.2"', member)
            # A v1.0 build keeps the game's MAPS port unless the player sets one.
            self.assertNotIn(b'MAPSServerTCPPort', member)
            settings.write_text(json.dumps({'server_address': '127.0.0.2', 'tcp_port': 12345, 'player_name': 'Rook_7'}))
            code, values, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1')
            self.assertEqual(code, 0, err)
            self.assertIn(b'MAGClientNetConfig.MAPSServerTCPPort = 12345\n', psarc.parse((overlay / ARCHIVE).read_bytes())[2](1))
            settings.write_text(json.dumps({'server_address': '', 'player_name': 'Rook_7'}))
            code, values, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1', PS3_VFS_OVERLAY=str(overlay))
            self.assertEqual((code, values['PS3_VFS_ROOT'], values['PS3_VFS_OVERLAY'], values['PS3_NET_ONLINE']),
                             (0, str(vfs), '', ''), err)

    def prepare(self, root, **variables):
        env = {k: v for k, v in os.environ.items() if not k.startswith(('MAG_', 'PS3'))}
        env.update(variables)
        result = self.run_driver('prepare', env=env)
        values = dict(line.split('=', 1) for line in result.stdout.decode().splitlines())
        return result.returncode, values, result.stderr.decode()

    def test_rendering_resolution_reaches_the_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); vfs = self.vfs(root, b'-- not the retail member\n')
            settings = root / 'config/MAG/settings.json'; settings.parent.mkdir(parents=True)
            common = {'MAG_PLAYER_SETTINGS_PATH': str(settings), 'MAG_PLAYER_OVERLAY_ROOT': str(root / 'owned'),
                      'PS3_VFS_ROOT': str(vfs)}
            for scale in (100, 150, 200, 300):
                settings.write_text(json.dumps({'server_address': '', 'render_scale': scale}))
                for phase in ({'MAG_PLAYER_SETUP': '1'}, {}):  # the launcher, then the engine from its snapshot
                    code, values, err = self.prepare(root, **common, **phase)
                    self.assertEqual((code, values['MAG_PLAYER_RENDER_SCALE']), (0, str(scale)), err)
            settings.write_text(json.dumps({'server_address': ''}))
            self.assertEqual(self.prepare(root, **common, MAG_PLAYER_SETUP='1')[1]['MAG_PLAYER_RENDER_SCALE'], '100')

    def test_voice_settings_reach_the_engine_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); vfs = self.vfs(root, b'-- not the retail member\n')
            settings = root / 'config/MAG/settings.json'; settings.parent.mkdir(parents=True)
            common = {'MAG_PLAYER_SETTINGS_PATH': str(settings), 'MAG_PLAYER_OVERLAY_ROOT': str(root / 'owned'),
                      'PS3_VFS_ROOT': str(vfs)}
            voice = ('MAG_VOICE_MODE', 'MAG_VOICE_VOLUME', 'MAG_VOICE_INPUT', 'MAG_VOICE_TEST_TONE', 'MAG_VOICE_TRACE')
            # An older file without the voice fields: nothing voice-related, and the file is not rewritten.
            settings.write_text(json.dumps({'server_address': '', 'player_name': 'Rook_7'}))
            before = settings.read_bytes()
            for phase in ({'MAG_PLAYER_SETUP': '1'}, {}):  # the launcher, then the engine from its snapshot
                code, values, err = self.prepare(root, **common, **phase)
                self.assertEqual(code, 0, err)
                self.assertEqual([values[name] for name in voice], [''] * 5)
            self.assertEqual(settings.read_bytes(), before)
            # Off with a volume and a device saved: still nothing.
            settings.write_text(json.dumps({'server_address': '', 'voice_volume': 150, 'voice_input': 'Desk Mic'}))
            code, values, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1')
            self.assertEqual([values[name] for name in voice], [''] * 5, err)
            # Push to talk: the mode and volume, and the device only when one is named.
            settings.write_text(json.dumps({'server_address': '', 'voice_chat': 'ptt'}))
            for phase in ({'MAG_PLAYER_SETUP': '1'}, {}):
                code, values, err = self.prepare(root, **common, **phase)
                self.assertEqual((code, [values[name] for name in voice]), (0, ['ptt', '100', '', '', '']), err)
            settings.write_text(json.dumps({'server_address': '', 'voice_chat': 'ptt', 'voice_volume': 40, 'voice_input': 'Desk Mic'}))
            for phase in ({'MAG_PLAYER_SETUP': '1'}, {}):
                code, values, err = self.prepare(root, **common, **phase)
                self.assertEqual((code, [values[name] for name in voice]), (0, ['ptt', '40', 'Desk Mic', '', '']), err)

    def test_rendering_resolution_without_the_vulkan_adapter_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); vfs = self.vfs(root, b'-- not the retail member\n')
            shutil.copyfile(self.binary.parent / 'sdata_decrypt.h', root / 'sdata_decrypt.h')
            binary = root / 'driver-no-scale'
            result = subprocess.run([COMPILER, '-std=c++20', '-Wall', '-Wextra', '-Werror', '-DMAG_PLAYER_ARCHIVE_NO_ZLIB=1',
                                     '-I' + str(ROOT / 'src'), '-I' + str(root), *[str(ROOT / s) for s in self.sources],
                                     '-o', str(binary)], capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stderr)
            settings = root / 'config/MAG/settings.json'; settings.parent.mkdir(parents=True)
            # Nor the voice service: its settings are kept and said, and nothing reaches the engine.
            settings.write_text(json.dumps({'server_address': '', 'render_scale': 200, 'voice_chat': 'ptt'}))
            env = {k: v for k, v in os.environ.items() if not k.startswith(('MAG_', 'PS3'))}
            env.update(MAG_PLAYER_SETTINGS_PATH=str(settings), MAG_PLAYER_OVERLAY_ROOT=str(root / 'owned'),
                       PS3_VFS_ROOT=str(vfs), MAG_PLAYER_SETUP='1')
            result = subprocess.run([str(binary), 'prepare'], capture_output=True, text=True, timeout=30, env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('MAG_PLAYER_RENDER_SCALE=\n', result.stdout)
            self.assertIn('Rendering resolution 200% needs the Vulkan renderer', result.stderr)
            self.assertIn('MAG_VOICE_MODE=\nMAG_VOICE_VOLUME=\n', result.stdout)
            self.assertIn('Voice chat needs a build with the voice service', result.stderr)
            self.assertEqual(json.loads(settings.read_text())['voice_chat'], 'ptt')

    def test_official_server_without_an_account_link_stops_before_the_game(self):
        # The official server refuses the no-ticket profile's name sign-in, and the game would retry
        # it without end. An unlinked launch there stops before the game starts, says how to link,
        # and leaves the marker that makes the supervisors open MAG Settings on the account link.
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); vfs = self.vfs(root, RETAIL_LIKE)
            settings = root / 'config/MAG/settings.json'; settings.parent.mkdir(parents=True); owned = root / 'owned'
            common = {'MAG_PLAYER_SETTINGS_PATH': str(settings), 'MAG_PLAYER_OVERLAY_ROOT': str(owned), 'PS3_VFS_ROOT': str(vfs)}
            settings.write_text(json.dumps({'server_address': 'play.magtest.online', 'player_name': 'Rook_7'}))
            code, values, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1', MAG_SKIP_SETUP='1')
            self.assertEqual(code, 9, err)
            self.assertEqual((values['PS3_NET_ONLINE'], values['MAG_LOCAL_NO_TICKET'], values['MAG_LOCAL_ACCOUNT_NAME']), ('', '', ''))
            note = (owned / 'launch-message.txt').read_text()  # what the supervisor's dialog shows without a window
            self.assertIn('play.magtest.online accepts only players signed in with a magtest.online account', note)
            self.assertIn('Link Account', note); self.assertIn(' --link.', note)
            self.assertTrue((owned / 'needs-account-link').is_file())  # the supervisors' cue to open the account link
            self.assertFalse((owned / 'needs-player-name').exists())
            # Linked: the supervisor's fetched ticket selects the ticket profile, and the marker is cleared.
            ticket = str(owned / 'portal-ticket.bin')
            for phase in ({'MAG_PLAYER_SETUP': '1', 'MAG_SKIP_SETUP': '1'}, {}):  # the launcher, then the engine
                code, values, err = self.prepare(root, **common, **phase, MAG_PLAYER_PORTAL_TICKET=ticket)
                self.assertEqual(code, 0, err)
                self.assertEqual((values['PS3RECOMP_NP_LOCAL_TICKET'], values['MAG_LOCAL_NO_TICKET']), ('1', ''))
            self.assertFalse((owned / 'needs-account-link').exists())
            # The engine phase without a ticket stops too, with no marker (the launch is past setup).
            code, values, err = self.prepare(root, **common)
            self.assertEqual(code, 9, err); self.assertIn('accepts only players signed in', err)
            self.assertFalse((owned / 'needs-account-link').exists())
            # A ticket_file setting is the ticket profile too, and any other server keeps the name sign-in.
            settings.write_text(json.dumps({'server_address': 'play.magtest.online', 'player_name': 'Rook_7',
                                            'ticket_file': str(root / 'fixed-ticket.bin')}))
            code, values, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1', MAG_SKIP_SETUP='1')
            self.assertEqual((code, values['PS3RECOMP_NP_LOCAL_TICKET']), (0, '1'), err)
            settings.write_text(json.dumps({'server_address': '192.0.2.5', 'player_name': 'Rook_7'}))
            code, values, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1', MAG_SKIP_SETUP='1')
            self.assertEqual((code, values['MAG_LOCAL_NO_TICKET'], values['MAG_LOCAL_ACCOUNT_NAME']), (0, '1', 'Rook_7'), err)

    def test_server_lookup_is_retried(self):
        text = ('MAG couldn\'t look up the game server play.example.org. Check your internet connection and the server '
                'address in MAG Settings.\n')
        for failures, each_ms, expected in (
                (0, 5, '192.0.2.7 after 1\n'),
                (1, 5, 'wait 1000\n192.0.2.7 after 2\n'),            # as just after the computer woke up
                (2, 5, 'wait 1000\nwait 2000\n192.0.2.7 after 3\n'),
                (9, 5, 'wait 1000\nwait 2000\n' + text + 'failed after 3\n'),
                (9, 5000, 'wait 1000\n' + text + 'failed after 2\n'),  # a slow resolver waited by itself
                (9, 20000, text + 'failed after 1\n')):
            result = self.run_driver('lookup', str(failures), str(each_ms))
            self.assertEqual((result.returncode, result.stdout.decode()), (0, expected))

    def test_server_name_without_an_address_ends_the_launch_with_a_note(self):
        # The launcher would otherwise start without the server and show only its background.
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); vfs = self.vfs(root, RETAIL_LIKE)
            settings = root / 'config/MAG/settings.json'; settings.parent.mkdir(parents=True); owned = root / 'owned'
            common = {'MAG_PLAYER_SETTINGS_PATH': str(settings), 'MAG_PLAYER_OVERLAY_ROOT': str(owned), 'PS3_VFS_ROOT': str(vfs)}
            launcher = {'MAG_PLAYER_SETUP': '1', 'MAG_SKIP_SETUP': '1'}; note = owned / 'sign-in-notice.txt'
            # A name reserved to never have an address (RFC 6761).
            settings.write_text(json.dumps({'server_address': 'nothing.invalid', 'player_name': 'Rook_7'}))
            for phase in (launcher, {}):  # the launcher, then the engine
                code, values, err = self.prepare(root, **common, **phase)
                self.assertEqual(code, 10, err)  # the hook's 0: the process ends with exit code 0
                text = note.read_text(); note.unlink()  # what every supervisor shows once the game is gone
                self.assertTrue(text.startswith("MAG couldn't look up the game server nothing.invalid. Check your internet connection"), text)
                self.assertIn('start MAG again', text); self.assertIn(text.strip(), err); self.assertNotIn('Playing offline', err)
                self.assertEqual((values['PS3_NET_ONLINE'], values['PS3_VFS_OVERLAY']), ('', ''))
                self.assertFalse((owned / 'launch-message.txt').exists())  # one note, not two
                self.assertFalse((owned / 'server/overlay').exists())
            # No server chosen: nothing is looked up and nothing stops the launch.
            settings.write_text(json.dumps({'server_address': '', 'player_name': 'Rook_7'}))
            for phase in (launcher, {}):
                code, values, err = self.prepare(root, **common, **phase)
                self.assertEqual((code, values['PS3_NET_ONLINE']), (0, ''), err); self.assertFalse(note.exists())
            # An address needs no lookup.
            settings.write_text(json.dumps({'server_address': '127.0.0.1', 'player_name': 'Rook_7'}))
            code, values, err = self.prepare(root, **common, **launcher)
            self.assertEqual((code, values['PS3_NET_ONLINE']), (0, '1'), err); self.assertFalse(note.exists())

    def test_server_name_is_looked_up_at_every_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); vfs = self.vfs(root, RETAIL_LIKE); owned = root / 'owned/server'
            sha = hashlib.sha256(RETAIL_LIKE).hexdigest()
            archive, marker = owned / 'overlay' / ARCHIVE, owned / 'server-overlay.txt'

            def launch(answer, host='play.example.org', engine=False, code=0, seconds=0):
                env = {**os.environ, 'MAG_TEST_LOOKUP': answer, 'MAG_TEST_LOOKUP_SECONDS': str(seconds), **({'MAG_TEST_ENGINE': '1'} if engine else {})}
                result = self.run_driver('overlay', vfs, owned, host, sha, env=env)
                self.assertEqual(result.returncode, code, result.stdout)
                lookups = result.stderr.decode().count('[driver] lookup')
                return lookups, result.stdout.decode().split('\n')[2]

            def address():
                return re.findall(rb'MAPSServerAddr = "([^"]*)"', psarc.parse(archive.read_bytes())[2](1))[-1].decode()

            self.assertEqual(launch('192.0.2.1'), (1, '')); self.assertEqual(address(), '192.0.2.1')
            inode = archive.stat().st_ino
            self.assertEqual(launch('192.0.2.1'), (1, '')); self.assertEqual(archive.stat().st_ino, inode)  # reused
            # A name with several addresses keeps the one it has, in whatever order they come.
            self.assertEqual(launch('192.0.2.9 192.0.2.1'), (1, '')); self.assertEqual(archive.stat().st_ino, inode)
            # The server moved: the next launch follows it. The engine phase keeps the launcher's address.
            lookups, said = launch('192.0.2.2'); self.assertEqual((lookups, address()), (1, '192.0.2.2'))
            self.assertIn('new address: 192.0.2.2 (was 192.0.2.1)', said)
            self.assertEqual(launch('192.0.2.3', engine=True), (0, '')); self.assertEqual(address(), '192.0.2.2')
            # The lookup fails: the last known address, and the log says so. Also when the overlay is rebuilt.
            inode = archive.stat().st_ino
            lookups, said = launch(''); self.assertEqual((lookups, address(), archive.stat().st_ino), (1, '192.0.2.2', inode))
            self.assertIn('could not be looked up; using its last known address 192.0.2.2', said)
            archive.write_bytes(b'damaged'); self.assertIn('last known address', launch('')[1]); self.assertEqual(address(), '192.0.2.2')
            # An installation from before the marker named the address is cured by its next launch.
            old = ''.join(line for line in marker.read_text().splitlines(True) if not line.startswith('server_ipv4='))
            marker.write_text(old); launch('192.0.2.4'); self.assertEqual(address(), '192.0.2.4')
            self.assertIn('server_ipv4=192.0.2.4\n', marker.read_text())
            # Even there, a failed lookup finds the old address: in the archive.
            marker.write_text(old.split('archive_sha256=')[0] + 'archive_sha256=' + hashlib.sha256(archive.read_bytes()).hexdigest() + '\n')
            self.assertIn('last known address 192.0.2.4', launch('')[1]); self.assertEqual(address(), '192.0.2.4')
            # An answer no server can have is a failed lookup; a private network address is not.
            for useless in ('0.0.0.0', '0.1.2.3', '127.0.0.1', '127.0.1.1', '224.0.0.1', '239.255.255.250', '240.0.0.1', '255.255.255.255'):
                self.assertIn('last known address 192.0.2.4', launch(useless)[1], useless); self.assertEqual(address(), '192.0.2.4')
            launch('0.0.0.0 192.0.2.5'); self.assertEqual(address(), '192.0.2.5')
            self.assertIn("couldn't look up the game server other.example.org", launch('0.0.0.0', host='other.example.org', code=1)[1])
            for lan in ('10.0.0.5', '172.16.0.5', '192.168.1.5', '169.254.1.5', '100.64.0.5'):
                launch(lan, host='gamebox.lan'); self.assertEqual(address(), lan)
            launch('127.0.0.1', host='LocalHost'); self.assertEqual(address(), '127.0.0.1')
            launch('192.0.2.4')
            # DNS that does not answer: five seconds, then the last known address. A slow answer still counts.
            began = time.monotonic(); said = launch('192.0.2.6', seconds=25)[1]
            self.assertLess(time.monotonic() - began, 20); self.assertGreater(time.monotonic() - began, 4)
            self.assertIn('last known address 192.0.2.4', said); self.assertEqual(address(), '192.0.2.4')
            launch('192.0.2.4', seconds=1); launch('192.0.2.6', seconds=1); self.assertEqual(address(), '192.0.2.6')
            # Another server never gets this one's address, and a numeric address needs no lookup.
            self.assertIn("couldn't look up the game server other.example.org", launch('', host='other.example.org', code=1)[1])
            self.assertEqual(launch('', host='192.0.2.8'), (0, '')); self.assertEqual(address(), '192.0.2.8')
            self.assertEqual(launch('', host=''), (0, ''))  # no server: nothing to look up

    def test_launch_uses_the_last_known_address(self):
        # The whole launch hook, with the system's resolver and a name reserved to have no address (RFC 6761).
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); vfs = self.vfs(root, RETAIL_LIKE); owned = root / 'owned'
            settings = root / 'settings.json'
            settings.write_text(json.dumps({'server_address': 'nothing.invalid', 'player_name': 'Rook_7', 'tcp_port': 54321}))
            common = {'MAG_PLAYER_SETTINGS_PATH': str(settings), 'MAG_PLAYER_OVERLAY_ROOT': str(owned), 'PS3_VFS_ROOT': str(vfs)}
            result = self.run_driver('overlay', vfs, owned / 'server', 'nothing.invalid', hashlib.sha256(RETAIL_LIKE).hexdigest(),
                                     env={**os.environ, 'MAG_TEST_LOOKUP': '192.0.2.1'})
            self.assertEqual(result.returncode, 0, result.stdout)
            code, values, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1', MAG_SKIP_SETUP='1')
            self.assertEqual((code, values['PS3_NET_ONLINE']), (0, '1'), err); self.assertIn('last known address 192.0.2.1', err)
            code, values, err = self.prepare(root, **common)  # the engine: the same address, no second lookup
            self.assertEqual((code, values['PS3_NET_ONLINE']), (0, '1'), err); self.assertNotIn('looked up', err)

    def test_launch_hook(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); vfs = self.vfs(root, b'-- not the retail member\n')
            settings = root / 'config/MAG/settings.json'; owned = root / 'owned'
            common = {'MAG_PLAYER_SETTINGS_PATH': str(settings), 'MAG_PLAYER_OVERLAY_ROOT': str(owned), 'PS3_VFS_ROOT': str(vfs)}
            # Inert without the supervisor's settings path.
            code, values, _ = self.prepare(root, PS3_VFS_ROOT=str(vfs))
            self.assertEqual((code, values['PS3_VFS_ROOT'], values['PS3_NP_ONLINE_ID']), (0, str(vfs), ''))
            self.assertFalse(settings.exists())
            # First run without options: the settings window opens before the game; Cancel keeps defaults.
            code, values, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1', MAG_PLAYER_SET_SERVER='')
            self.assertIn('settings window opened', err)
            settings.unlink(missing_ok=True)
            code, values, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1',
                                             MAG_TEST_WINDOW_SAVES=json.dumps({'server_address': '', 'player_name': 'Rook_9',
                                                                               'display_mode': 'borderless'}))
            self.assertEqual(code, 0, err); self.assertIn('settings window opened', err)
            self.assertEqual(json.loads(settings.read_text())['display_mode'], 'borderless')
            self.assertEqual((values['PS3_NP_ONLINE_ID'], values['PS3RECOMP_VK_FULLSCREEN']), ('Rook_9', '1'))
            code, values, err = self.prepare(root, **common)  # the engine applies the same display mode
            self.assertEqual((code, values['PS3RECOMP_VK_FULLSCREEN']), (0, '1'))
            code, values, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1')
            self.assertNotIn('settings window opened', err)  # later launches go straight in
            self.assertEqual(values['MAG_PLAYER_OUTPUT_SIZE'], '')  # borderless: the desktop size
            settings.write_text(json.dumps({'server_address': '', 'output_width': 1920, 'output_height': 1080}))
            code, values, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1')
            self.assertEqual((code, values['MAG_PLAYER_OUTPUT_SIZE'], values['PS3RECOMP_VK_FULLSCREEN']), (0, '1920x1080', ''))
            settings.unlink()
            # MAG_SKIP_SETUP: the Windows supervisor already ran setup, or the caller wants none.
            code, values, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1', MAG_SKIP_SETUP='1')
            self.assertNotIn('settings window opened', err)
            # Defaults: the official server, which asks for the account link (it supplies the name too).
            self.assertEqual(code, 9, err); self.assertIn('accepts only players signed in', err)
            self.assertNotIn('Choose a player name', err)
            self.assertTrue((owned / 'needs-account-link').is_file()); self.assertFalse((owned / 'needs-player-name').exists())
            settings.unlink()
            # First run: options are validated and saved; the name reaches the runtime and the keyboard.
            code, _, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1', MAG_PLAYER_SET_NAME='no')
            self.assertEqual(code, 9); self.assertIn('--name', err); self.assertFalse(settings.exists())
            code, values, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1',
                                             MAG_PLAYER_SET_SERVER='127.0.0.1', MAG_PLAYER_SET_NAME='Rook_7')
            self.assertEqual(code, 0, err); self.assertNotIn('settings window opened', err)  # options skip it
            self.assertEqual(json.loads(settings.read_text())['server_address'], '127.0.0.1')
            self.assertEqual(values['PS3RECOMP_VK_FULLSCREEN'], '')  # windowed by default
            self.assertEqual(values['PS3_NP_ONLINE_ID'], 'Rook_7'); self.assertEqual(values['PS3RECOMP_OSK_INITIAL_TEXT'], 'Rook_7')
            # A server needs a name: the launcher signs in with it, so the launch stops and says how.
            saved = settings.read_text()
            settings.write_text(json.dumps({'server_address': '127.0.0.1'}))
            unnamed, _, unnamed_err = self.prepare(root, **common, MAG_PLAYER_SETUP='1')
            self.assertEqual(unnamed, 9); self.assertIn('--name', unnamed_err)
            note = (owned / 'launch-message.txt').read_text()  # what the supervisor's dialog shows
            self.assertIn('--name YourName', note); self.assertIn('3 to 15', note)
            self.assertTrue((owned / 'needs-player-name').is_file())  # the Windows supervisor's cue to ask
            settings.write_text(saved)
            self.assertEqual(self.prepare(root, **common, MAG_PLAYER_SETUP='1')[0], 0)
            self.assertFalse((owned / 'needs-player-name').exists())  # cleared once a name is set
            # A non-retail archive never hangs or fails the launch: it is reported, and play is offline.
            self.assertIn('Playing offline', err)
            self.assertEqual((values['PS3_VFS_ROOT'], values['PS3_NET_ONLINE'], values['MAG_LOCAL_ACCOUNT_NAME'], values['MAG_SERVER_ADDRESS']),
                             (str(vfs), '', '', ''))
            self.assertEqual((values['PS3RECOMP_NP_LOCAL_TICKET'], values['PS3RECOMP_NP_TICKET_FILE']), ('', ''))
            # A ticket file is kept in the file and the engine's snapshot; with no server it does nothing.
            ticketed = json.loads(saved); ticketed.update(server_address='', ticket_file=str(root / 'ticket.bin'))
            settings.write_text(json.dumps(ticketed))
            code, values, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1', MAG_PLAYER_SET_NAME='Rook_8')
            self.assertEqual(code, 0, err); self.assertIn('only on a server', err)
            self.assertEqual(json.loads(settings.read_text())['ticket_file'], str(root / 'ticket.bin'))
            self.assertEqual(json.loads((owned / 'launch-settings.json').read_text())['ticket_file'], str(root / 'ticket.bin'))
            self.assertEqual((values['PS3_NET_ONLINE'], values['PS3RECOMP_NP_LOCAL_TICKET'], values['MAG_LOCAL_NO_TICKET']), ('', '', ''))
            settings.write_text(saved)
            self.assertEqual(self.prepare(root, **common, MAG_PLAYER_SETUP='1')[0], 0)
            # A ticket the supervisor fetched from the portal applies to this phase only: never saved.
            fetched = str(root / 'owned/portal-ticket.bin')
            code, _, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1', MAG_PLAYER_PORTAL_TICKET=fetched)
            self.assertEqual(code, 0, err); self.assertIn('ticket file ' + fetched, err)
            self.assertNotIn('ticket_file', json.loads(settings.read_text()))
            self.assertNotIn('ticket_file', json.loads((owned / 'launch-settings.json').read_text()))
            code, _, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1', MAG_PLAYER_PORTAL_TICKET='relative.bin')
            self.assertEqual(code, 0, err); self.assertIn('Signing in without it', err); self.assertNotIn(', ticket file', err)
            # The engine phase applies the launcher's snapshot, not a file edited meanwhile.
            settings.write_text(json.dumps({'player_name': 'Other'}))
            code, values, _ = self.prepare(root, **common)
            self.assertEqual((code, values['PS3_NP_ONLINE_ID']), (0, 'Rook_7'))
            # A damaged file is reported, kept, and the launch plays offline with no server.
            settings.write_text('{broken')
            code, values, err = self.prepare(root, **common, MAG_PLAYER_SETUP='1')
            self.assertEqual(code, 0); self.assertIn('Playing offline', err); self.assertEqual(settings.read_text(), '{broken')
            self.assertEqual(values['PS3_NET_ONLINE'], '')
            # No snapshot: the engine refuses visibly.
            (owned / 'launch-settings.json').unlink()
            self.assertEqual(self.prepare(root, **common)[0], 9)


if __name__ == '__main__':
    unittest.main()
