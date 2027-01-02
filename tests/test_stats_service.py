"""The 2.12 career statistics service (docs/stats-service.md). All inputs are made up by the tests."""
import http.server
import json
import os
import pathlib
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
COMPILER = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
SERVICE = [str(ROOT / 'src/mag_stats_service.cpp'), str(ROOT / 'src/player_portal.cpp')]
FLAGS = ['-std=c++17', '-Wall', '-Wextra', '-Werror', '-I' + str(ROOT / 'src'), '-pthread']
FAKE_PPU = '''#pragma once
#include <cstdint>
struct ppu_context { uint64_t gpr[32]{}; uint64_t lr{}; };
extern "C" { extern uint8_t* vm_base; extern uint32_t ppu_vm_size; void ppu_register_function(uint64_t, void (*)(ppu_context*)); }
uint8_t vm_read8(uint64_t); uint16_t vm_read16(uint64_t); uint32_t vm_read32(uint64_t);
void vm_write8(uint64_t, uint8_t); void vm_write32(uint64_t, uint32_t);
'''


def compile_to(binary, *arguments):
    build = subprocess.run([COMPILER, *FLAGS, *map(str, arguments), '-o', str(binary)], capture_output=True, text=True, timeout=300)
    if build.returncode:
        raise AssertionError(build.stderr)


def thread_sanitizer(tmp):
    """How to start a program built with it on this computer ([] for directly), or None: some cannot
    run even an empty one. Linux kernels with much address randomisation need it off."""
    source, binary = tmp / 'empty.cpp', tmp / 'empty'
    source.write_text('int main() { return 0; }\n')
    setarch = shutil.which('setarch')
    try:
        if subprocess.run([COMPILER, '-fsanitize=thread', str(source), '-o', str(binary)], capture_output=True, timeout=120).returncode:
            return None
        for start in ([], [setarch, '-R'] if setarch else None):
            if start is not None and not subprocess.run([*start, str(binary)], capture_output=True, timeout=60).returncode:
                return start
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


@unittest.skipUnless(COMPILER and os.name == 'posix', 'C++ compiler')
class ServiceTests(unittest.TestCase):
    def test_service_with_a_fake_transport(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            compile_to(tmp / 'plain', ROOT / 'tests/mag_stats_service.cpp', *SERVICE)
            result = subprocess.run([str(tmp / 'plain')], capture_output=True, text=True, timeout=120)
            self.assertEqual((result.returncode, result.stdout), (0, 'stats service checks passed\n'), result.stderr)

    def test_service_under_the_thread_sanitizer(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            start = thread_sanitizer(tmp)
            if start is None:
                print('\nstats service race check: NOT RUN, the thread sanitizer does not work here', file=sys.stderr)
                if sys.platform == 'linux' and os.environ.get('CI'):
                    self.fail('the race check must run on Linux CI')
                self.skipTest('the thread sanitizer does not work here')
            compile_to(tmp / 'threads', '-g', '-fsanitize=thread', ROOT / 'tests/mag_stats_service.cpp', *SERVICE)
            result = subprocess.run([*start, str(tmp / 'threads')], capture_output=True, text=True, timeout=300)
            self.assertEqual((result.returncode, result.stdout), (0, 'stats service checks passed\n'), result.stderr)
            print('\nstats service race check: ran, no race found', file=sys.stderr)

    def test_engine_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            (tmp / 'ppu_recomp.h').write_text(FAKE_PPU)
            compile_to(tmp / 'hooks', '-I' + str(tmp), ROOT / 'src/v212_stats_hooks.cpp', ROOT / 'tests/v212_stats_hooks_fixture.cpp', *SERVICE)
            logs = {}
            for mode in ('off', 'zero', 'slot', 'code', 'toc', 'no-server', 'ip-server', 'other', 'lab', 'on'):
                with self.subTest(mode=mode):
                    result = subprocess.run([str(tmp / 'hooks'), mode], capture_output=True, text=True, timeout=60)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    logs[mode] = result.stderr
            self.assertEqual(logs['off'] + logs['zero'] + logs['other'], '')
            self.assertIn('not the reviewed 2.12 engine', logs['slot'])
            self.assertEqual(logs['ip-server'], '[mag-stats] off: the game server is not set by a full host name\n')
            self.assertEqual(logs['no-server'], '[mag-stats] off: no game server is configured\n')
            self.assertIn('[mag-stats] on (lab address)\n', logs['lab'])
            self.assertIn('[mag-stats] #1 at=', logs['on'])
            for secret in ('fake', 'made-up', 'PlayerID', 'sig', 'example.test'):
                self.assertNotIn(secret, logs['on'] + logs['lab'])

    def test_adapter_matches_the_reviewed_profile(self):
        profile = json.loads((ROOT / 'profiles/retail-v2.12-engine-network.json').read_text())
        source = (ROOT / 'src/v212_stats_hooks.cpp').read_text()
        entries = profile['dispatch']['stats_service']
        self.assertEqual(len(entries), 6)
        spans = {span['address'] for span in profile['guard_spans']}
        for entry in entries:
            self.assertIn('{0x%x, 0x%x, 0x%x, %s}' % (entry['code'], entry['opd'], entry['vtable_reference'], entry['name']), source)
            self.assertIn('void func_%08X(ppu_context*);' % entry['code'], source)
            self.assertEqual(entry['toc'], 0x160c978)
            self.assertIn(entry['code'], spans)


@unittest.skipUnless(sys.platform == 'linux' and COMPILER and shutil.which('openssl') and
                     pathlib.Path('/usr/include/openssl/ssl.h').is_file(), 'Linux with OpenSSL development headers')
class HttpsTests(unittest.TestCase):
    """The service over real TLS to a local server whose certificate only these tests trust."""

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(); cls.root = pathlib.Path(cls.temp.name)
        compile_to(cls.root / 'client', ROOT / 'tests/mag_stats_https.cpp', ROOT / 'src/player_portal_openssl.cpp', *SERVICE, '-lssl', '-lcrypto')
        for name, host in (('good', 'localhost'), ('wrong', 'other.example')):
            subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-subj', '/CN=' + host,
                            '-addext', 'subjectAltName=DNS:' + host, '-keyout', str(cls.root / (name + '.key')),
                            '-out', str(cls.root / (name + '.pem'))], check=True, capture_output=True, timeout=60)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def serve(self, answer, certificate='good'):
        seen = []
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
                seen.append((self.command, self.path, dict(self.headers), body))
                try:
                    answer(self, len(seen))
                except OSError:
                    pass  # the client gave up, as it should
            do_POST = do_GET
        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True
            def handle_error(self, *args): pass  # refused handshakes
        server = Server(('127.0.0.1', 0), Handler)
        if certificate:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(self.root / (certificate + '.pem'), self.root / (certificate + '.key'))
            server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        return server.server_address[1], seen

    def client(self, port, *requests, trust='good', seconds=10):
        env = {'PATH': '/usr/bin:/bin'}
        if trust:
            env['SSL_CERT_FILE'] = str(self.root / (trust + '.pem'))
        began = time.monotonic()
        result = subprocess.run([str(self.root / 'client'), 'localhost', str(port), str(seconds), *requests],
                                capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        for secret in ('made-up-ticket', 'session-secret', '777', 'Hidden', 'PlayerID', 'sig=', 'localhost', '127.0.0.1', f'{port}'):
            self.assertNotIn(secret, result.stderr)
        return result.stdout.splitlines(), result.stderr, time.monotonic() - began

    @staticmethod
    def reply(handler, status, body=b'', **headers):
        handler.send_response(status)
        for name, value in headers.items():
            handler.send_header(name.replace('_', '-'), value)
        handler.send_header('Content-Length', str(len(body))); handler.end_headers()
        handler.wfile.write(body)

    def test_sign_in_stats_sign_out(self):
        def answer(handler, _):
            if 'Login' in handler.path:
                return self.reply(handler, 200, b'<in/>', Set_Cookie='S=session-secret; Path=/; Secure; HttpOnly')
            signed_in = handler.headers.get('Cookie') == 'S=session-secret'
            self.reply(handler, 200 if signed_in else 401, b'<stats/>' if signed_in else b'who')
        port, seen = self.serve(answer)
        out, log, _ = self.client(port, 'login', 'career', 'logout', 'career')
        self.assertEqual(out, ['200 <in/>', '200 <stats/>', '200 <stats/>', '401 '])
        self.assertEqual([(method, path) for method, path, _, _ in seen],
                         [('POST', '/svo/account/SP_Login_Submit_MAG.do'), ('GET', '/svo/stats/Stats_CareerStatsByID.do?PlayerID=777&gameMode=0'),
                          ('GET', '/svo/account/Account_Logout.do'), ('GET', '/svo/stats/Stats_CareerStatsByID.do?PlayerID=777&gameMode=0')])
        self.assertEqual(seen[0][3], b'made-up-ticket')
        self.assertEqual(seen[0][2].get('Content-Type'), 'application/octet-stream')
        for _, _, headers, _ in seen:
            self.assertNotIn('X-SVOMac', headers)
        self.assertIn('GET stats/Stats_CareerStatsByID.do status=200', log)

    def test_bad_certificates_get_nothing(self):
        for certificate, trust in (('good', None), ('good', 'wrong'), ('wrong', 'wrong')):
            with self.subTest(certificate=certificate, trust=trust):
                port, seen = self.serve(lambda handler, _: self.reply(handler, 200), certificate)
                out, log, _ = self.client(port, 'login', trust=trust)
                self.assertEqual((out, seen), (['FAILED'], []))
                self.assertIn('status=0', log); self.assertRegex(log, 'error=certificate refused\n')

    def test_plain_http_server_gets_nothing(self):
        port, seen = self.serve(lambda handler, _: self.reply(handler, 200), certificate=None)
        self.assertEqual(self.client(port, 'login')[0], ['FAILED']); self.assertEqual(seen, [])

    def test_redirects_are_refused(self):
        other, hits = self.serve(lambda handler, _: self.reply(handler, 200))
        port, seen = self.serve(lambda handler, _: self.reply(handler, 307, Location=f'https://localhost:{other}/svo/x'))
        out, log, _ = self.client(port, 'login', 'career')
        self.assertEqual((out, hits, len(seen)), (['FAILED', 'FAILED'], [], 2)); self.assertIn('refused a redirect', log)

    def test_slow_and_large_replies_are_bounded(self):
        def stall(handler, _): time.sleep(8)
        def drip(handler, _):  # never idle, never finished
            handler.send_response(200); handler.send_header('Content-Length', '60000'); handler.end_headers()
            for _ in range(80):
                handler.wfile.write(b'x'); handler.wfile.flush(); time.sleep(0.1)
        for answer in (stall, drip):
            with self.subTest(answer=answer.__name__):
                port, _ = self.serve(answer)
                out, _, seconds = self.client(port, 'career', seconds=2)
                self.assertEqual(out, ['FAILED']); self.assertLess(seconds, 6)
        def large(handler, _): self.reply(handler, 200, b'x' * (64 * 1024 + 1))
        def endless(handler, _):
            handler.send_response(200); handler.end_headers()
            while True: handler.wfile.write(b'x' * 65536)
        for answer in (large, endless):
            with self.subTest(answer=answer.__name__):
                port, _ = self.serve(answer)
                out, _, seconds = self.client(port, 'career')
                self.assertEqual(out, ['FAILED']); self.assertLess(seconds, 8)
        port, _ = self.serve(lambda handler, _: self.reply(handler, 200, b'x' * (64 * 1024)))
        self.assertEqual(self.client(port, 'career')[0], ['200 ' + 'x' * 65536])

    def raw_server(self, talk):
        """A server that gets the bare TCP connection."""
        listener = socket.create_server(('127.0.0.1', 0))
        self.addCleanup(listener.close)
        def accept():
            while True:
                try:
                    connection, _ = listener.accept()
                except OSError:
                    return
                with connection:
                    try:
                        talk(connection)
                    except OSError:
                        pass  # the client gave up, as it should
        threading.Thread(target=accept, daemon=True).start()
        return listener.getsockname()[1]

    @staticmethod
    def drip(connection, data):
        for byte in data:
            connection.sendall(bytes([byte])); time.sleep(0.2)

    def test_dripped_tls_records_do_not_stretch_the_limit(self):
        """OpenSSL hands over nothing until a record is whole, so the limit must hold inside its calls."""
        def handshake(connection):
            connection.recv(4096)
            self.drip(connection, b'\x16\x03\x03\x40\x00' + b'\x02' * 60)
        def silent(connection):
            time.sleep(8)
        def reply(connection):
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(self.root / 'good.pem', self.root / 'good.key')
            incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
            tls = context.wrap_bio(incoming, outgoing, server_side=True)
            def until(step):
                while True:
                    try:
                        return step()
                    except ssl.SSLWantReadError:
                        connection.sendall(outgoing.read()); incoming.write(connection.recv(65536))
            until(tls.do_handshake); connection.sendall(outgoing.read())
            reached.append(until(lambda: tls.read(4096))[:3])
            self.drip(connection, b'\x17\x03\x03\x40\x00' + b'\x02' * 60)
        for talk in (handshake, silent, reply):
            with self.subTest(talk=talk.__name__):
                reached = []
                out, log, seconds = self.client(self.raw_server(talk), 'career', seconds=2)
                self.assertEqual(out, ['FAILED']); self.assertIn('error=timed out\n', log)
                self.assertGreater(seconds, 1.5); self.assertLess(seconds, 3.5)
                self.assertEqual(reached, [b'GET'] if talk is reply else [])

    def test_slow_but_complete_handshake_works(self):
        """Pieces that arrive in time are no failure."""
        port, _ = self.serve(lambda handler, _: self.reply(handler, 200, b'<stats/>'))
        def relay(connection):
            with socket.create_connection(('127.0.0.1', port)) as server:
                def back():
                    try:
                        while data := server.recv(200):
                            connection.sendall(data); time.sleep(0.02)
                        connection.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
                thread = threading.Thread(target=back, daemon=True); thread.start()
                while data := connection.recv(100):
                    server.sendall(data); time.sleep(0.02)
                thread.join(5)
        self.assertEqual(self.client(self.raw_server(relay), 'career')[0], ['200 <stats/>'])

    def test_exit_during_a_request(self):
        """A normal exit with the worker anywhere in a request, OpenSSL included, never crashes."""
        port, _ = self.serve(lambda handler, _: self.reply(handler, 200, b'ok'))
        env = {'PATH': '/usr/bin:/bin', 'SSL_CERT_FILE': str(self.root / 'good.pem')}
        codes = {}
        for i in range(300):
            result = subprocess.run([str(self.root / 'client'), 'localhost', str(port), '5', f'exit={200 + i * 50}', 'logout'],
                                    capture_output=True, timeout=30, env=env)
            codes[result.returncode] = codes.get(result.returncode, 0) + 1
        self.assertEqual(codes, {0: 300})

    def test_offline_server(self):
        closed = http.server.ThreadingHTTPServer(('127.0.0.1', 0), http.server.BaseHTTPRequestHandler)
        port = closed.server_address[1]; closed.server_close()
        out, log, seconds = self.client(port, 'login', 'career')
        self.assertEqual(out, ['FAILED', 'FAILED']); self.assertLess(seconds, 5); self.assertIn('error=cannot connect\n', log)


if __name__ == '__main__':
    unittest.main()
