"""Performance and error reports (src/player_reports.cpp): triggers and thresholds, the report body
against the portal's contract, redaction, payload caps, the queue and retries, and an upload through
the platform's HTTPS transport to a fake portal. Every input is synthetic."""
import base64
import gzip
import http.server
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
COMPILER = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
SOURCES = ['tests/player_reports.cpp', 'src/player_reports.cpp', 'src/player_gzip.cpp', 'src/player_portal.cpp',
           'src/player_report_request.cpp',
           # The monitor, whose largest summary the metrics' limit is tested with.
           'src/mag_session_monitor.cpp', 'src/mag_session_network.cpp', 'src/mag_session_host.cpp']
TOKEN = 'mgd_SyntheticDeviceToken0123456789abcdef'
UUID = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')
LOG_NAME = re.compile(r'^[a-z0-9][a-z0-9._-]{0,63}$')


def transport():
    """The platform transport's sources and link flags, or None where none builds here."""
    if sys.platform == 'darwin':
        return ['src/player_portal_macos.mm'], ['-fobjc-arc', '-framework', 'AppKit']
    if sys.platform == 'linux' and pathlib.Path('/usr/include/openssl/ssl.h').is_file():
        return ['src/player_portal_openssl.cpp'], ['-lssl', '-lcrypto']
    if os.name == 'nt':
        return ['src/player_portal_winhttp.cpp'], ['-lwinhttp', '-ladvapi32']
    return None


def check_contract(test, body):
    """The portal's rules (POST /api/v1/reports, schema_version 1)."""
    test.assertLessEqual(len(body), 4 << 20)
    report = json.loads(body)
    test.assertLessEqual(set(report), {'schema_version', 'report_id', 'trigger', 'client', 'session', 'metrics', 'logs'})
    test.assertEqual(report['schema_version'], 1)
    test.assertRegex(report['report_id'], UUID)
    test.assertIn(report['trigger'], {'crash', 'launch_error', 'halt', 'slow_frames', 'network', 'audio', 'manual', 'update_failed', 'sample'})
    client = report['client']
    test.assertTrue(1 <= len(client['version']) <= 64)
    test.assertIn(client['platform'], {'macos', 'linux', 'windows'})
    test.assertIn(client['retail_target'], {'retail-v1.0', 'retail-v2.12'})
    if report['trigger'] == 'update_failed':  # metadata only
        test.assertEqual(set(client), {'platform', 'version', 'retail_target'})
    test.assertLessEqual(len(json.dumps(client).encode()), 16 << 10)
    test.assertLessEqual(len(json.dumps(report.get('session', {})).encode()), 12 << 10)
    test.assertLessEqual(len(json.dumps(report.get('metrics', {})).encode()), 64 << 10)
    test.assertNotIn(b'\\u0000', body)  # the portal's database refuses NUL
    if 'user_comment' in report.get('session', {}):
        test.assertLessEqual(len(report['session']['user_comment']), 1000)  # Unicode scalar values
    logs = report.get('logs', {})
    test.assertLessEqual(len(logs), 8)
    total, decoded = 0, {}
    for name, blob in logs.items():
        test.assertRegex(name, LOG_NAME)
        test.assertEqual(set(blob), {'encoding', 'data'})
        test.assertEqual(blob['encoding'], 'gzip+base64')
        raw = base64.b64decode(blob['data'], validate=True)
        test.assertEqual(raw[:2], b'\x1f\x8b')
        test.assertLessEqual(len(raw), 2 << 20)
        total += len(raw)
        decoded[name] = gzip.decompress(raw).decode('utf-8', 'replace')
    test.assertLessEqual(total, 3 << 20)
    return report, decoded


def compile_reports(binary, definitions=()):
    """Builds the test program; a 2.12 supervisor's shared sources get MAG_RETAIL_V212
    (installer/mag_installer/native_package_target.py, supervisor_definitions). Returns whether
    it can send (a platform transport builds here)."""
    platform = transport()
    sources, flags = platform if platform else ([], [])
    main = SOURCES if platform else SOURCES + ['tests/player_reports_no_transport.cpp']
    build = subprocess.run([COMPILER, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-I' + str(ROOT / 'src'),
                            *(['-D_CRT_SECURE_NO_WARNINGS'] if os.name == 'nt' else []), *['-D' + d for d in definitions],
                            *[str(ROOT / s) for s in main + sources], *flags, '-pthread', '-o', str(binary)],
                           capture_output=True, text=True, timeout=300)
    if build.returncode:
        raise AssertionError(build.stderr)
    return platform is not None


def update_failure_fixture(scratch):
    """An installation whose last update failed (installer/mag_installer/update_reporting.py)."""
    sys.path.insert(0, str(ROOT / 'installer'))
    from mag_installer.update_reporting import FailureRecorder
    output = scratch / 'MAG'
    output.mkdir()
    (scratch / 'MAG-build/logs').mkdir(parents=True)
    recorder = FailureRecorder(output)
    recorder.platform = 'linux'  # matches the synthetic C++ supervisor fixture
    recorder.event({'event': 'update-start', 'from_version': '0.8.0', 'to_version': '0.9.0',
                    'private_path': '/private/token'})
    recorder.event({'event': 'stage-start', 'stage': 'build'})
    recorder.failed(OSError('secret file /private/token'))
    return output


@unittest.skipUnless(COMPILER, 'C++ compiler')
class PlayerReportsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.binary = pathlib.Path(cls.temp.name) / 'player_reports'
        cls.can_send = compile_reports(cls.binary)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def run_binary(self, *args, timeout=300):
        return subprocess.run([str(self.binary), *map(str, args)], capture_output=True, text=True, timeout=timeout)

    def test_triggers_redaction_caps_and_queue(self):
        with tempfile.TemporaryDirectory() as scratch:
            result = self.run_binary('selftest', scratch)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('[player_reports] PASS', result.stdout)

    def test_report_body_follows_the_contract_and_hides_secrets(self):
        with tempfile.TemporaryDirectory() as scratch:
            result = self.run_binary('build', scratch)
            self.assertEqual(result.returncode, 0, result.stderr)
            body = pathlib.Path(result.stdout.strip()).read_bytes()
            report, logs = check_contract(self, body)
            self.assertEqual(report['trigger'], 'crash')
            self.assertEqual(report['session']['engine_exit'], 139)
            # The player's Send report: its id, and its comment redacted inside session.
            self.assertEqual(report['report_id'], '0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d')
            self.assertEqual(report['session']['user_comment'], 'Froze in ~/MAG\nafter [redacted]')  # the linked token itself
            self.assertNotIn('user_comment', report)
            self.assertEqual(report['client']['render']['output'], '1280x720')
            self.assertNotIn('vertical_fov_degrees', report['client']['render'])
            self.assertNotIn('edge_smoothing', report['client']['render'])
            self.assertEqual(report['client']['cpu_threads'], 8)  # counts are numbers
            self.assertEqual(report['metrics']['engine']['role'], 'engine')
            self.assertEqual(set(logs), {'engine.log', 'launcher.log', 'supervisor.log'})
            everything = body.decode() + ''.join(logs.values())
            for secret in (TOKEN, 'SyntheticDeviceToken', 'synthetic-player', 'synthetic.player', 'portal-link', '/home' + '/someone'):
                self.assertNotIn(secret.lower(), everything.lower())
            self.assertIn('~/MAG/game', logs['launcher.log'])
            self.assertIn('Bearer [redacted]', logs['launcher.log'])
            self.assertIn('~\\MAG\\game', logs['engine.log'])
            self.assertIn('C:\\Users\\Public\\ok', logs['engine.log'])

    def test_graphics_results_are_independent(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            (root / 'settings.json').write_text('{}')
            start = '=== ps3recomp game runner ===\n'
            boot = '[boot] VFS root: synthetic\n'
            off = '[mag] Edge smoothing disabled\n'
            refused = '[mag] Edge smoothing unchanged: address outside guest memory\n'
            wide = '[mag] Vertical field of view: 68\n'
            unavailable = '[mag] Vertical field of view: unavailable\n'
            for text, edge, fov in [(boot, 'on', 55), (off + wide + boot, 'off', 68), (wide + off, 'off', 68),
                                    (refused + wide + boot, None, 68), (off + unavailable + boot, 'off', None),
                                    (refused + unavailable + boot, None, None)]:
                (root / 'engine.log').write_text(start + text)
                result = self.run_binary('render', root, 'retail-v2.12')
                self.assertEqual(result.returncode, 0, result.stderr)
                render = json.loads(result.stdout)['client']['render']
                self.assertEqual((render.get('edge_smoothing'), render.get('vertical_fov_degrees')), (edge, fov))

    def test_vertical_fov_reports_the_running_session(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            log = root / 'engine.log'
            start = '=== ps3recomp game runner ===\r\n'
            boot = '[boot] VFS root: synthetic\r\n'
            marker = '[mag] Vertical field of view: '

            def render(saved, target='retail-v2.12'):
                (root / 'settings.json').write_text(json.dumps({'vertical_fov_degrees': saved, 'anti_aliasing': 'fxaa'}))
                result = self.run_binary('render', root, target)
                self.assertEqual(result.returncode, 0, result.stderr)
                values = json.loads(result.stdout)['client']['render']
                self.assertEqual(values['anti_aliasing'], 'fxaa')
                return values

            # A later settings edit must not affect the launch that produced this log.
            log.write_bytes((start + marker + '68\r\n' + boot).encode())
            self.assertEqual(render(55).get('vertical_fov_degrees'), 68)
            self.assertNotIn('vertical_fov_degrees', render(68, 'retail-v1.0'))
            with log.open('ab') as stream:
                stream.truncate((256 << 20) + 1)  # larger than the full-log reader accepts
            self.assertEqual(render(55).get('vertical_fov_degrees'), 68)
            log.write_bytes((start + boot + marker + '75\n').encode())
            self.assertEqual(render(75).get('vertical_fov_degrees'), 55)
            for evidence in (start, boot, start + marker + 'unavailable\n' + boot,
                             start + marker + '76\n' + boot, start + marker + '70x\n' + boot):
                log.write_bytes(evidence.encode())
                self.assertNotIn('vertical_fov_degrees', render(65))
            log.unlink()
            self.assertNotIn('vertical_fov_degrees', render(65))

    def test_edge_smoothing_reports_the_running_session(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            log = root / 'engine.log'
            start = '=== ps3recomp game runner ===\r\n'
            boot = '[boot] VFS root: synthetic\r\n'
            disabled = '[mag] Edge smoothing disabled\r\n'

            def render(saved, target='retail-v2.12'):
                (root / 'settings.json').write_text(json.dumps({'edge_smoothing': saved, 'anti_aliasing': 'fxaa'}))
                result = self.run_binary('render', root, target)
                self.assertEqual(result.returncode, 0, result.stderr)
                values = json.loads(result.stdout)['client']['render']
                self.assertEqual(values['anti_aliasing'], 'fxaa')
                return values

            # The player has already changed the next launch in both directions.
            log.write_bytes((start + disabled + boot).encode())
            self.assertEqual(render('on').get('edge_smoothing'), 'off')
            self.assertNotIn('edge_smoothing', render('off', 'retail-v1.0'))
            # Even when the full-log reader refuses the size, startup is still in the prefix.
            with log.open('ab') as stream:
                stream.truncate((256 << 20) + 1)
            self.assertEqual(render('on').get('edge_smoothing'), 'off')
            log.write_bytes((start + boot + disabled).encode())  # later text isn't a startup result
            self.assertEqual(render('off').get('edge_smoothing'), 'on')
            refused = '[mag] Edge smoothing unchanged: '
            log.write_bytes((start + refused + 'expected 1, found 0\n' + boot).encode())
            self.assertEqual(render('on').get('edge_smoothing'), 'off')
            for evidence in (start, boot, start + refused + 'address outside guest memory\n' + boot,
                             start + refused + 'expected 1, found 2\n' + boot):
                log.write_bytes(evidence.encode())
                self.assertNotIn('edge_smoothing', render('off'))
            log.unlink()
            self.assertNotIn('edge_smoothing', render('on'))

    def serve(self, replies):
        seen = []
        class Portal(http.server.BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            def log_message(self, *args): pass
            def do_POST(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                seen.append((self.path, self.headers.get('Authorization'), self.headers.get('Content-Type'), body))
                status, headers = replies.pop(0) if replies else (201, {})
                report_id = json.loads(body).get('report_id', '')
                reply = json.dumps({'report_id': report_id, 'received_at': '2026-11-23T00:00:00Z'}).encode()
                self.send_response(status)
                for name, value in headers.items(): self.send_header(name, value)
                self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(reply)))
                self.send_header('Connection', 'close'); self.end_headers(); self.wfile.write(reply)
                self.close_connection = True
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Portal)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        return f'http://127.0.0.1:{server.server_address[1]}', seen

    def test_installer_failure_metadata_uploads_without_log_attachments(self):
        if not self.can_send:
            self.skipTest('no platform transport builds here')
        with tempfile.TemporaryDirectory() as scratch:
            scratch = pathlib.Path(scratch)
            output = update_failure_fixture(scratch)
            result = self.run_binary('update-build', output)
            self.assertEqual(result.returncode, 0, result.stderr)
            report_path = pathlib.Path(result.stdout.strip())
            report, logs = check_contract(self, report_path.read_bytes())
            self.assertEqual(report['trigger'], 'update_failed')
            self.assertEqual(report['client'], {'platform': 'linux', 'version': '0.9.0', 'retail_target': 'retail-v1.0'})
            self.assertEqual(set(report['session']), {'update'})
            self.assertEqual(report['session']['update']['error_class'], 'io')
            self.assertEqual(logs, {})
            self.assertEqual(report['metrics'], {})
            portal, seen = self.serve([])
            config = output / 'config'
            (config / 'portal-link.json').write_text(json.dumps(
                {'schema_version': 1, 'portal': portal, 'device_token': TOKEN, 'player_name': 'Synthetic'}))
            sent = self.run_binary('send', output / 'home/reports', config / 'settings.json')
            self.assertEqual(sent.returncode, 0, sent.stderr)
            self.assertIn('sent 1', sent.stdout)
            self.assertEqual(len(seen), 1)
            wire = seen[0][3]
            self.assertEqual(json.loads(wire), report)
            for private in (b'private', b'secret', b'filename', TOKEN.encode(), b'engine.log'):
                self.assertNotIn(private, wire)

    def test_each_report_names_its_retail_target(self):
        """client.retail_target sits next to the app version: retail-v1.0 by default, retail-v2.12
        from a MAG_RETAIL_V212 build, which otherwise writes the same report."""
        v212 = pathlib.Path(self.temp.name) / 'player_reports_v212'
        compile_reports(v212, ('MAG_RETAIL_V212=1',))
        reports = {}
        for binary, target in ((self.binary, 'retail-v1.0'), (v212, 'retail-v2.12')):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as scratch:
                scratch = pathlib.Path(scratch)
                result = subprocess.run([str(binary), 'build', str(scratch / 'session')], capture_output=True, text=True, timeout=300)
                self.assertEqual(result.returncode, 0, result.stderr)
                report, _ = check_contract(self, pathlib.Path(result.stdout.strip()).read_bytes())
                self.assertEqual(list(report['client'])[:3], ['version', 'platform', 'retail_target'])
                self.assertEqual(report['client']['retail_target'], target)
                result = subprocess.run([str(binary), 'update-build', str(update_failure_fixture(scratch))],
                                        capture_output=True, text=True, timeout=300)
                self.assertEqual(result.returncode, 0, result.stderr)
                update, _ = check_contract(self, pathlib.Path(result.stdout.strip()).read_bytes())
                self.assertEqual(update['client'], {'platform': 'linux', 'version': '0.9.0', 'retail_target': target})
                del report['client']['retail_target'], report['session']['ended_unix']
                reports[target] = report
        self.assertEqual(reports['retail-v1.0'], reports['retail-v2.12'])

    def test_upload_to_a_fake_portal(self):
        if not self.can_send:
            self.skipTest('no platform transport builds here')
        with tempfile.TemporaryDirectory() as scratch:
            scratch = pathlib.Path(scratch)
            queued = pathlib.Path(self.run_binary('build', scratch).stdout.strip())
            self.assertTrue(queued.is_file())
            replies = [(429, {'Retry-After': '60'})]
            portal, seen = self.serve(replies)
            config = scratch / 'config'
            (config / 'portal-link.json').write_text(json.dumps(
                {'schema_version': 1, 'portal': portal, 'device_token': TOKEN, 'player_name': 'Synthetic'}))
            queue = scratch / 'home/reports'
            # Rate limited: the report stays queued until Retry-After has passed.
            result = self.run_binary('send', queue, config / 'settings.json', timeout=120)
            self.assertIn('kept 1', result.stdout)
            self.assertTrue(queued.is_file())
            state = (queue / (queued.stem + '.state')).read_text().split()
            self.assertEqual(state[0], 'crash')
            state[2] = '0'  # due now
            (queue / (queued.stem + '.state')).write_text(' '.join(state) + '\n')
            result = self.run_binary('send', queue, config / 'settings.json', timeout=120)
            self.assertIn('sent 1', result.stdout)
            self.assertFalse(queued.exists())
            self.assertEqual(len(seen), 2)
            path, authorization, content_type, body = seen[1]
            self.assertEqual((path, authorization, content_type), ('/api/v1/reports', 'Bearer ' + TOKEN, 'application/json'))
            self.assertEqual(seen[0][3], body)  # the same report, with the same id, on retry
            check_contract(self, body)


if __name__ == '__main__':
    unittest.main()
