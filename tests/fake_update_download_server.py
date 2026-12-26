"""Loopback-only release server with streaming/range faults for synthetic download tests."""
import http.server
import json
import threading
from fake_release_server import API_TYPES, ASSET_TYPES, FakeReleaseServer, accepts, unsupported

class DownloadServer(FakeReleaseServer):
    mode = 'range'
    def start(self):
        fake=self
        self.released=threading.Event()  # ends the pause of mode 'hold'
        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version='HTTP/1.1'
            def log_message(self,*args): pass
            def do_GET(self):
                fake.requests.append(('GET',self.path,dict(self.headers.items())))
                path=self.path.split('?',1)[0]
                # GitHub's content negotiation, strictly: JSON for the API, bytes for assets.
                wanted=API_TYPES if path.endswith('/releases/latest') else ASSET_TYPES if path.startswith('/assets/') else None
                if wanted and not accepts(self.headers,wanted):
                    body=unsupported(self.headers)
                    self.send_response(415);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)))
                    self.send_header('Connection','close');self.end_headers();self.wfile.write(body);self.close_connection=True;return
                if path.endswith('/releases/latest'):
                    payload=json.dumps(fake.release()).encode(); status=200; extra=[]
                elif '/releases/download/' in path:
                    self.send_response(302);self.send_header('Location',fake.origin+'/assets/'+path.rsplit('/',1)[1]);self.send_header('Content-Length','0');self.send_header('Connection','close');self.end_headers();self.close_connection=True;return
                elif path.startswith('/assets/'):
                    name=path.rsplit('/',1)[1]; payload=fake.assets().get(name)
                    if payload is None: self.send_error(404);return
                    status=200;extra=[]
                    if name==fake.archive_name():
                        if fake.mode=='redirect-away':
                            self.send_response(302);self.send_header('Location','https://github.com/forbidden');self.send_header('Content-Length','0');self.send_header('Connection','close');self.end_headers();self.close_connection=True;return
                        if fake.mode=='hash':payload=b'y'*len(payload)
                        if 'Range' in self.headers and fake.mode!='restart':
                            offset=int(self.headers['Range'].split('=')[1].split('-')[0]);total=len(payload)
                            payload=payload[offset:];status=206
                            extra=[('Content-Range',f'bytes {offset if fake.mode!="bad-range" else 0}-{total-1}/{total}')]
                else: self.send_error(404);return
                self.send_response(status)
                for name,value in extra:self.send_header(name,value)
                self.send_header('Connection','close')
                chunked=fake.mode in ('chunked','bad-chunk') and path.endswith(fake.archive_name())
                self.send_header('Transfer-Encoding','chunked') if chunked else self.send_header('Content-Length',str(len(payload)))
                self.end_headers()
                try:
                    for at in range(0,len(payload),16384):
                        chunk=payload[at:at+16384]
                        if chunked:self.wfile.write(f'{len(chunk):x}\r\n'.encode())
                        self.wfile.write(chunk)
                        if chunked:self.wfile.write(b'\r\n')
                        self.wfile.flush()
                        # 'hold': half of the archive, then nothing more, so a client that cancels in the
                        # meantime never has all of it, however late or in what pieces it reads.
                        if fake.mode=='hold' and path.endswith(fake.archive_name()) and at+len(chunk)>=len(payload)//2:
                            fake.released.wait(60);break
                    if chunked:self.wfile.write(b'0\r\n\r\n' if fake.mode!='bad-chunk' else b'xyz\r\n')
                except (BrokenPipeError,ConnectionResetError):pass
                self.close_connection=True
        self.server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        return self
