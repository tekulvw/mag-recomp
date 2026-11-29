#!/usr/bin/env python3
"""Owned 2.12 native controller and OSK mailboxes; no desktop event injection.

The SDK owns focus, input cancellation, guest packet delivery and the real OSK
sheet. A mailbox admission is never a delivery acknowledgement. Evidence and
machine-specific identities belong only in fresh private ignored directories.
"""
import argparse
import ctypes
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import sys
import subprocess
import tempfile
import threading
import time
import uuid

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.handoff import checked_hash, regular_file
from tools.prepare_inputs import data_path, sha256_file
from tools.targets import get_target
from tools.v212_boot_probe import (ARCHIVE, MAX_LOG_BYTES, TARGET, ClosedLoopback,
    run_owned, validate_inputs, long_connected_identity)
from tools.v212_visible_probe import ensure_bundle, visible_environment
from tools.verified_spu_jobs import fresh_output
from tools.v212_renderer_atomics import validate_capability as validate_renderer_atomic_capability

# Source-only capability from ps3recomp PR195 and AppKit lifecycle PR194. The
# complete runtime candidate is independently checked by validate_inputs.
D1_SOURCES = {
    'libs/input/cellPad.h': 'eb8c753609b4dc4c9aa3f1f35299b9895da87cfbc634ded237630e7ea7efd703',
    'libs/input/cellPad.c': 'dfca5b417ea6f54d030217210e52f2e3291e641ec635e7f1049aa9c4d4605a2a',
    'libs/input/pad_file_analog.h': 'ebc8d46eb0403b3f865e7a479b3095deb7ba260cfd9d7181e8918aef36b2b14b',
    'libs/input/pad_file_analog_io.h': '54dd6527ea780e977f39c46b4b3ffc2a1fc3ae2a65c01483da4980e474b1d070',
    'libs/input/pad_file_owned.h': '39ef2cf83d899e4b47b609119d5cb51dc62a0ff5e1aaeecd676922aba95319a6',
    'libs/input/pad_macos.h': '7777362986d7d6a04a2a755e099d10744856463ffffe2d04ad436d5dccf0b193',
    'libs/input/pad_macos.m': '7548a278ce91a0f4e44d7a1e493c2afd34bc2486508783e823f7f1bcc7abac1a',
    'libs/misc/osk_native.h': '6da8ae27925eeb653ea771a7f07c5e8bf78f751e85b11e30a5026fa48823bd71',
    'libs/misc/osk_native.c': '4c1a3fd2ed3365c99b05739c1ee5a35352da59b0437b430aedda941a642b7bbc',
    'libs/misc/osk_macos.m': '5a693330d4f4a8358b009fbfb8d8fd38658490b19905f18f3789b364531841ca',
    'libs/video/rsx_metal_backend.m': 'aea6e48bc70d9d568696f119e171b76fca72a9458aa655ac814d07475f889d6f',
}
# Qualified independently of controller and native WWS fence capabilities.
# The fixed SDK window starts ten seconds after the first SDK kernel pass.
SPURS_DISPATCH_SOURCES = {
    'libs/spurs/cellSpurs.c': 'b509f6e17196768f3f6a4ed082493a81f3e948414655077e098254595209dd80'}


# Fixed, previously observed Renderer dependency word. No address adaptation.
RENDERER_GATE_WRITE_SOURCES = {
    'runtime/ppu/ppu_loader.cpp': '7c4129863d58a0bb5f717517796fe63a072129377095418a4701bdb5c5a91873',
    'runtime/ppu/ppu_memory.h': 'bf017906e7e87af21685a8392299f08a54ed8e138e817f96dbbf3b88b94b92fb',
    'runtime/spu/spu_channels.c': '084836b25ef3804d6f4480e27be667f643d9d191f9a9f0149bfd41d11423c2ac',
    'runtime/spu/spu_dma.h': '0fa3a28c2cd28d66a6fec329ab3a3dfc3cde6017513ebbe0e6e8f96842ae4eac',
    'runtime/spu/spu_fast_path_env.h': '18a79b4281893b2b05a07e29eb50fb1bdac80f7a6540b24d3d661d2adb45b69e',
    'runtime/spu/spu_channel_inline.h': '870b35d45a6fba111636b7acde79cf5b38e9416a86f3eeee8b365369ed5cd135',
}
RENDERER_GATE_WRITE_ENV = {
    'PPU_WWATCH': '01768914', 'PPU_WWATCH_LEN': '32', 'PPU_WWATCH_MAX': '2048',
    'PS3RECOMP_SPU_LINE_WATCH': '01768914:0:20', 'PS3RECOMP_SPU_PUT_WATCH': '01768914',
}


RENDERER_GATE_PPU_SLOW_ENV = {'PPU_WWATCH': '0'}
RENDERER_GATE_SPU_ONLY_ENV = {
    'PS3RECOMP_SPU_LINE_WATCH': '01768914:0:20', 'PS3RECOMP_SPU_PUT_WATCH': '01768914',
}


BUTTONS = {'cross': 0x4000, 'start': 0x0008, 'up': 0x0010, 'right': 0x0020,
    'down': 0x0040, 'left': 0x0080, 'circle': 0x2000, 'triangle': 0x1000, 'square': 0x8000}


def validate_capability(runtime):
    sdk = Path(runtime['sdk_path'])
    for relative, digest in D1_SOURCES.items():
        try: checked_hash(sdk/relative, digest)
        except OSError as error:
            raise ValueError('Required SDK D1 capability source is missing: '+relative) from error
    return dict(protocol='D1', source_sha256=dict(D1_SOURCES), locked_session=False,
        source_revision=runtime['sdk_revision'], source_pr='https://github.com/tekulvw/ps3recomp/pull/195',
        lifecycle_source_pr='https://github.com/tekulvw/ps3recomp/pull/194',
        delivery='positive guest packet then neutral terminal ACK', not_runtime_verified=True)


def validate_spurs_dispatch_capability(runtime):
    sdk=Path(runtime['sdk_path'])
    for relative,digest in SPURS_DISPATCH_SOURCES.items():
        if not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest):
            raise ValueError('SPURS dispatch capability source is not qualified')
        try: checked_hash(sdk/relative,digest)
        except OSError as error:
            raise ValueError('Required SPURS dispatch source capability is missing: '+relative) from error
    return dict(mode='fixed_window',window='10:1',environment='PS3RECOMP_SPURS_DISPATCH_DIAG=10:1',
        start_seconds=10,duration_seconds=1,relative_to='first SDK kernel pass',
        sdk_line_cap=400000,owned_log_limit_bytes=MAX_LOG_BYTES,
        source_revision=runtime['sdk_revision'],source_sha256=dict(SPURS_DISPATCH_SOURCES),
        scheduler_behavior_changes=False,not_runtime_verified=True)


def validate_renderer_gate_write_capability(runtime, variant='full'):
    if type(variant) is not str or variant not in ('full','ppu-slow','spu-only'):
        raise ValueError('Unknown Renderer gate diagnostic variant')
    sdk=Path(runtime['sdk_path'])
    for relative,digest in RENDERER_GATE_WRITE_SOURCES.items():
        if not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest):
            raise ValueError('Renderer gate writer source capability is not qualified')
        try: checked_hash(sdk/relative,digest)
        except OSError as error:
            raise ValueError('Required Renderer gate writer source capability is missing: '+relative) from error
    proof=dict(mode='fixed_renderer_gate_writes',variant='full',gate_ea=0x01768914,
        active_hooks=['ppu','spu_atomic','spu_put'],
        ppu_path_selection='fallback selected by PPU_WWATCH presence with fixed writer window',
        environment=dict(RENDERER_GATE_WRITE_ENV),source_revision=runtime['sdk_revision'],
        source_sha256=dict(RENDERER_GATE_WRITE_SOURCES),owned_log_limit_bytes=MAX_LOG_BYTES,
        maximum_seconds=60,inline_store_path_changes=True,intentional_guest_state_changes=False,
        address_qualification='fixed observed gate only; if actual gate address changes, old-address records are unqualified; no silent pointer adaptation',
        ppu=dict(span_start=0x01768910,span_end_exclusive=0x01768930,span_bytes=32,
            log_cap=2048,plain_timing='before validation/commit;64bit stores report two32bit halves',
            conditional_timing='successful normal stwcx/stdcx after success',
            attributes=['address','value','width','mapped guest function','LR','thread','first-hit stack'],
            exact_store_pc=False,hle_log_cap=64,hle_cap_affected_by_max=False,
            hle_attributes=['address','value','width'],hle_pc_lr=False,
            inline_path='PPU_WWATCH presence disables inline guest-store bypass; timing may change'),
        spu_atomic=dict(word_ea=0x01768914,line_ea=0x01768900,window='0:20',
            start_seconds=0,duration_seconds=20,relative_to='first atomic watch helper invocation',
            log_cap=400000,timing='after commit and lock release; printed word may race later writers',
            covered=['successful PUTLLC','PUTLLUC','PUTQLLUC'],exact_store_pc=False,
            field_change_required=False),
        spu_put=dict(log_cap=20000,timing='before validation/commit; attempt is not commit proof',
            proposed_view_bytes=4,exact_store_pc=False,
            covered=['ordinary PUT','list-element PUT','SDCRZ']),
        all_writers_covered=False,limitations=[
            'PPU watch matches store starting address, not every overlapping write range',
            'HLE inline cap64 is separate and carries no guest function/LR',
            'raw host memcpy/memset/direct VM writes can be missed',
            'SPU atomic line commits can leave the watched word unchanged',
            'SPU contextPC is not guaranteed to identify the exact issuing MFC instruction',
            'PUT four-byte proposed view may include bytes outside a short transfer',
            'PUT predicate can miss writes starting inside later bytes of the watched word',
            'missing or capped logs do not prove no writer;65535 does not establish underflow'],
        page_protection=False,scheduler_behavior_changes=False,coherence_scheme_changes=False,
        not_runtime_verified=True)
    if variant=='ppu-slow':
        proof.update(mode='renderer_gate_control',variant=variant,gate_ea=None,
            environment=dict(RENDERER_GATE_PPU_SLOW_ENV),active_hooks=[],
            ppu_path_selection='fallback selected by PPU_WWATCH presence; no nonzero window',
            address_qualification='no watched address; path-selection control only',
            ppu=dict(active=False,target_window=False,log_cap=0),spu_atomic=None,spu_put=None,
            limitations=['PPU_WWATCH=0 selects slow diagnostic checks without a target window',
                'fallback changes timing and is not a cost-neutral selector',
                'no target writer capture; no all-writer or fault proof'])
    elif variant=='spu-only':
        proof.update(mode='renderer_gate_control',variant=variant,
            environment=dict(RENDERER_GATE_SPU_ONLY_ENV),active_hooks=['spu_atomic','spu_put'],
            ppu_path_selection='unmodified; PPU_WWATCH absent and compiled fast stores remain eligible',
            inline_store_path_changes=False,ppu=dict(active=False,target_window=False,log_cap=0),
            limitations=['PPU/HLE writers are not captured in this variant']+proof['limitations'][3:])
    return proof



def sdk_clock_ms():
    # macOS Python monotonic_ns can have another origin. D1 uses this clock.
    clock = getattr(time, 'clock_gettime_ns', None)
    if not callable(clock) or not hasattr(time, 'CLOCK_MONOTONIC'):
        raise ValueError('Native mailbox requires POSIX CLOCK_MONOTONIC')
    return clock(time.CLOCK_MONOTONIC)//1_000_000


def read_json(path, limit=65536):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError('Duplicate metadata field')
            value[key] = item
        return value
    with regular_file(Path(path)) as stream:
        if os.fstat(stream.fileno()).st_uid != os.getuid():
            raise ValueError('Mailbox metadata belongs to another owner')
        raw = stream.read(limit+1)
    if len(raw) > limit:
        raise ValueError('Mailbox metadata exceeds its bounded size')
    result = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(result, dict):
        raise ValueError('Mailbox metadata must be an object')
    return result


def publish(path, payload, *, replace=False):
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix='.v212-command-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(payload)
        if replace:
            os.replace(temporary, path)
        else:
            os.link(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class InputPaused(ValueError):
    """An input pause leaves the owned client's lifetime unchanged."""


def process_identity(pid):
    output = subprocess.check_output(['/bin/ps', '-p', str(pid), '-o', 'uid=', '-o', 'stat=',
        '-o', 'lstart='], text=True, stderr=subprocess.DEVNULL, timeout=2,
        env={'PATH': os.defpath, 'LC_ALL': 'C'}).strip().split(None, 2)
    if len(output) != 3 or output[0] != str(os.getuid()) or output[1].startswith('Z'):
        raise ValueError('Owned process exited or changed owner')
    if sys.platform == 'darwin':
        libproc = ctypes.CDLL('/usr/lib/libproc.dylib')
        buffer = ctypes.create_string_buffer(4096)
        libproc.proc_pidpath.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
        if libproc.proc_pidpath(pid, buffer, len(buffer)) <= 0:
            raise ValueError('Cannot resolve exact owned executable')
        executable = Path(os.fsdecode(buffer.value)).resolve(strict=True)
    else:
        executable = Path('/proc')/str(pid)/'exe'
        executable = executable.resolve(strict=True)
    return executable, output[2], os.getpgid(pid), os.getsid(pid)


class ProcessGuard:
    def __init__(self, pid, executable, digest):
        if type(pid) is not int or pid <= 0 or not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError('Exact positive PID and executable SHA256 required')
        self.pid, self.executable, self.digest = pid, Path(executable).resolve(strict=True), digest
        self.started = None

    def verify(self, *, hash_executable=True):
        executable, started, group, session = process_identity(self.pid)
        if (executable != self.executable or group != self.pid or session != self.pid or
                (self.started is not None and started != self.started)):
            raise ValueError('Owned executable/start identity or exclusive group changed')
        if hash_executable or self.started is None: checked_hash(self.executable, self.digest)
        self.started = started


class D1Channel:
    def __init__(self, path, nonce, pid, window_id, *, sequence=0, pending=None):
        self.path = Path(path)
        if (not self.path.is_absolute() or not isinstance(nonce, str) or
                not re.fullmatch('[0-9a-f]{32}', nonce) or type(pid) is not int or pid <= 0 or
                type(window_id) is not int or window_id <= 0 or type(sequence) is not int or sequence < 0):
            raise ValueError('D1 requires an exact owned nonce, PID, native window and sequence')
        self.nonce, self.pid, self.window_id = nonce, pid, window_id
        self.sequence, self.pending = sequence, pending

    def state(self):
        record = read_json(str(self.path)+'.state', 4096)
        self._identity(record)
        for name in ('focused', 'osk_active', 'osk_focused'):
            if type(record.get(name)) is not bool:
                raise ValueError('D1 state requires explicit focus and OSK facts')
        if type(record.get('focus_generation')) is not int or record['focus_generation'] <= 0:
            raise ValueError('D1 focus generation is invalid')
        if type(record.get('clock_ms')) is not int or not 0 <= sdk_clock_ms()-record['clock_ms'] <= 250:
            raise InputPaused('D1 focus state is stale or has a foreign clock')
        return record

    def _identity(self, record):
        expected = dict(version=1, protocol='D1', nonce=self.nonce, pid=self.pid, window_id=self.window_id)
        for name, value in expected.items():
            if type(record.get(name)) is not type(value) or record[name] != value:
                raise ValueError('D1 identity mismatch: '+name)

    def submit(self, mask, *, reports=2, timeout_ms=1000):
        if (type(mask) is not int or not 0 <= mask <= 65535 or type(reports) is not int or
                not 0 <= reports <= 120 or (reports == 0 and mask != 0) or
                type(timeout_ms) is not int or not 1 <= timeout_ms <= 10000):
            raise ValueError('D1 command has invalid buttons, reports or expiry')
        if self.pending is not None:
            raise ValueError('Previous D1 command lacks its terminal neutral ACK')
        state = self.state()
        if not state['focused'] or state['osk_active']:
            raise InputPaused('Native window focus or OSK requires pausing controller input')
        with regular_file(self.path) as stream:
            if os.fstat(stream.fileno()).st_uid != os.getuid() or stream.read(1):
                raise ValueError('D1 mailbox is not empty and owned')
        now = sdk_clock_ms()
        self.sequence += 1
        self.pending = dict(sequence=self.sequence, mask=mask, requested=reports,
            focus_generation=state['focus_generation'], issued_ms=now, deadline_ms=now+timeout_ms)
        command = (f'D1 {self.nonce} {self.sequence} {reports} {now+timeout_ms} '
                   f'{self.pid} {self.window_id} {state["focus_generation"]} {mask}\n')
        self.pending['command'] = command
        publish(self.path, command.encode('ascii'), replace=True)
        return command

    def acknowledgement(self):
        if self.pending is None:
            return None
        path = Path(str(self.path)+'.ack')
        if not path.exists():
            return None
        with regular_file(self.path) as stream:
            if stream.read(1):
                return None
        receipt = read_json(path, 4096)
        self._identity(receipt)
        if type(receipt.get('sequence')) is int and receipt['sequence'] < self.pending['sequence']:
            return None
        for name in ('sequence', 'mask', 'requested', 'focus_generation'):
            if type(receipt.get(name)) is not int or receipt[name] != self.pending[name]:
                raise ValueError('D1 terminal ACK does not match the command: '+name)
        status = receipt.get('status')
        if (status not in ('consumed', 'released', 'canceled', 'expired') or
                receipt.get('neutral_delivered') is not True or
                type(receipt.get('delivered')) is not int or not 0 <= receipt['delivered'] <= receipt['requested'] or
                (status == 'consumed' and (not receipt['requested'] or receipt['delivered'] != receipt['requested'])) or
                (status == 'released' and (receipt['requested'] != 0 or receipt['mask'] != 0)) or
                type(receipt.get('clock_ms')) is not int or
                not self.pending['issued_ms'] <= receipt['clock_ms'] <= sdk_clock_ms() or
                sdk_clock_ms()-receipt['clock_ms'] > 1000):
            raise ValueError('D1 terminal ACK lacks exact delivery and neutral proof')
        self.pending = None
        return receipt


class OskLifecycle:
    """Current original native OSK generation, independent of title addresses."""
    LOAD = re.compile(r'\[cellOskDialog\] LoadAsync native token=([0-9]{1,20}) limit=[0-9]+ panels=0x[0-9A-Fa-f]+')
    READY = re.compile(r'\[cellOskDialog\] native control ready token=([0-9]{1,20})')
    CLOSED = re.compile(r'\[cellOskDialog\] (?:sysutil status=0x50[34]|Abort\(\)|UnloadAsync\(\))')

    def __init__(self):
        self.highest = 0
        self.loaded = None
        self.ready_token = None

    def observe(self, line):
        if self.CLOSED.fullmatch(line):
            self.loaded = self.ready_token = None
        if line.startswith('[cellOskDialog] LoadAsync native'):
            self.loaded = self.ready_token = None
            match = self.LOAD.fullmatch(line)
            token = int(match[1]) if match else 0
            if self.highest < token <= 18446744073709551615:
                self.highest = self.loaded = token
        if line.startswith('[cellOskDialog] native control ready'):
            match = self.READY.fullmatch(line)
            token = int(match[1]) if match else 0
            self.ready_token = token if token and token == self.loaded else None


class BoundLog:
    """Bounded append-only snapshot reader; incomplete lines never count."""
    def __init__(self, path):
        self.path = Path(path)
        with regular_file(self.path) as stream:
            info = os.fstat(stream.fileno())
        self.inode = (info.st_dev, info.st_ino)
        self.offset = 0
        self.digest = hashlib.sha256(b'').digest()
        self.pending = b''

    def read_lines(self):
        with regular_file(self.path) as stream:
            info = os.fstat(stream.fileno())
            if (info.st_dev, info.st_ino) != self.inode or not self.offset <= info.st_size <= MAX_LOG_BYTES:
                raise ValueError('Bound console was replaced, truncated or exceeded its budget')
            snapshot = stream.read(info.st_size)
        if len(snapshot) != info.st_size or hashlib.sha256(snapshot[:self.offset]).digest() != self.digest:
            raise ValueError('Bound console history changed during this run')
        parts = (self.pending+snapshot[self.offset:]).split(b'\n')
        self.pending = parts.pop()
        if len(self.pending) > 262144 or any(len(part) > 262144 for part in parts):
            raise ValueError('Console line exceeded its bounded size')
        self.offset = len(snapshot)
        self.digest = hashlib.sha256(snapshot).digest()
        return [part.decode('utf-8', errors='replace').rstrip('\r') for part in parts]


def confirm_osk(channel, log, control_file, lifecycle=None):
    """Request the real sheet's OK; only later guest events can prove closure."""
    if channel.pending is not None:
        raise InputPaused('Wait for the controller neutral terminal ACK before OSK confirmation')
    state = channel.state()
    if not state['osk_active'] or not state['osk_focused']:
        raise InputPaused('The exact owned native OSK sheet is not currently focused')
    lifecycle = lifecycle if lifecycle is not None else OskLifecycle()
    for line in log.read_lines():
        lifecycle.observe(line)
    token = lifecycle.ready_token
    if type(state.get('osk_token')) is not int or token is None or state['osk_token'] != token:
        raise ValueError('Current native sheet token differs from the bound ready generation')
    current = channel.state()
    if (not current['osk_active'] or not current['osk_focused'] or
            current['focus_generation'] != state['focus_generation'] or current.get('osk_token') != token):
        raise InputPaused('Native OSK focus or generation changed before confirmation')
    publish(control_file, f'confirm {token}\n'.encode('ascii'))
    return dict(published=True, token=token, closure_verified=False)


class Controller:
    """Privileged supervisor side. External command clients do file I/O only."""
    def __init__(self, session, cancel_event, *, max_seconds=60):
        if max_seconds>180 and (session.get('offline') is not False or not long_connected_identity(session) or
                session['functional_budget_seconds']>max_seconds):
            raise ValueError('Extended controller budget requires a connected session')
        self.session, self.cancel_event = session, cancel_event
        self.max_seconds = max_seconds
        self.guard = self.channel = self.log = None
        self.ownership_hash = None
        self.lifecycle = OskLifecycle()
        self.pending_request = None
        self.seen = set()

    def _owned(self, *, hash_executable=True, require_ready=True):
        session = self.session
        if not 0 < session['deadline_ms']-sdk_clock_ms() <= self.max_seconds*1000:
            raise InputPaused('Owned session deadline expired')
        if session.get('offline') is False and require_ready:
            # Revoking/replacing the owner GO also revokes companion commands.
            from tools.v212_session_probe import load_readiness
            checked_hash(Path(session['owner_readiness_path']), session['owner_readiness_sha256'])
            load_readiness(session['owner_readiness_path'])
            for field in ('mapping', 'handoff_request'):
                checked_hash(Path(session[field+'_path']), session[field+'_sha256'])
        path = Path(session['ownership'])
        owner = read_json(path)
        pid = owner.get('pid')
        if (type(pid) is not int or owner.get('ownership_verified') is not True or
                owner.get('owner_pid') != session['supervisor_pid'] or
                owner.get('owned_process_group') != pid or owner.get('session_id') != pid or
                owner.get('target') != TARGET or owner.get('image') != 'mage_g' or
                owner.get('interactive_nonce') != session['nonce'] or
                owner.get('command') != [session['executable'], session['elf']]):
            raise ValueError('Process manifest differs from the exact launched harness session')
        if session.get('offline') is False and (session.get('actor') != 'v212probe' or
                owner.get('actor') != 'v212probe' or
                owner.get('owner_readiness_sha256') != session.get('owner_readiness_sha256')):
            raise ValueError('Connected process manifest does not bind its selected actor and GO')
        if self.guard is None:
            self.guard = ProcessGuard(pid, session['executable'], session['binary_sha256'])
            self.ownership_hash = sha256_file(path)
            self.log = BoundLog(session['console'])
        checked_hash(path, self.ownership_hash)
        self.guard.verify(hash_executable=hash_executable)
        for line in self.log.read_lines(): self.lifecycle.observe(line)

    def _focused_channel(self):
        if self.channel is None:
            raw = read_json(self.session['pad_file']+'.state', 4096)
            if type(raw.get('window_id')) is not int or raw['window_id'] <= 0:
                raise InputPaused('Owned native window has not initialized yet')
            self.channel = D1Channel(self.session['pad_file'], self.session['nonce'], self.guard.pid, raw.get('window_id'))
        return self.channel.state()

    def handle(self, record):
        try:
            common = {'version', 'nonce', 'request_id', 'kind', 'issued_ms'}
            kind = record.get('kind')
            fields = common | ({'button', 'reports', 'timeout_ms'} if kind == 'press' else set())
            ident = record.get('request_id')
            if (set(record) != fields or type(record.get('version')) is not int or record['version'] != 1 or
                    record.get('nonce') != self.session['nonce'] or not isinstance(ident, str) or
                    not re.fullmatch('[0-9a-f]{32}', ident) or ident in self.seen or len(self.seen) >= 100 or
                    type(record.get('issued_ms')) is not int or not 0 <= sdk_clock_ms()-record['issued_ms'] <= 1000 or
                    kind not in ('status', 'press', 'osk-confirm', 'stop')):
                raise ValueError('Invalid, stale, duplicate or over-budget harness request')
            self.seen.add(ident)
            self._owned(require_ready=(kind != 'stop'))
            if kind == 'stop':
                self.cancel_event.set()
                return dict(ok=True, stop_requested=True, cleanup_verified=False)
            state = self._focused_channel()
            if kind == 'status':
                return dict(ok=True, state=state, paused=not state['focused'] or state['osk_active'],
                    current_ready_token=self.lifecycle.ready_token, pending=self.channel.pending is not None)
            if kind == 'osk-confirm':
                return dict(ok=True, **confirm_osk(self.channel, self.log, self.session['osk_control_file'], self.lifecycle))
            if self.pending_request is not None or self.channel.pending is not None:
                raise InputPaused('A previous input still lacks its neutral terminal ACK')
            if (record['button'] not in BUTTONS or type(record['reports']) is not int or not 1 <= record['reports'] <= 8 or
                    type(record['timeout_ms']) is not int or not 1 <= record['timeout_ms'] <= 10000 or
                    record['timeout_ms']+1000 >= self.session['deadline_ms']-sdk_clock_ms()):
                raise ValueError('Named menu input must fit the remaining owned deadline')
            self.channel.submit(BUTTONS[record['button']], reports=record['reports'], timeout_ms=record['timeout_ms'])
            self.pending_request = (ident, sdk_clock_ms()+record['timeout_ms']+1000)
            return None
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            return dict(ok=False, paused=isinstance(error, (InputPaused, FileNotFoundError)), error=str(error))

    def poll(self):
        if self.pending_request is None:
            return None
        ident, deadline = self.pending_request
        try:
            self._owned(hash_executable=False)
            receipt = self.channel.acknowledgement()
            if receipt is not None:
                self.pending_request = None
                success = receipt['status'] in ('consumed', 'released')
                return ident, dict(ok=success, paused=not success, delivery_verified=success,
                    ack=receipt, game_action_verified=False)
            if sdk_clock_ms() > deadline:
                raise InputPaused('Neutral terminal ACK deadline passed; input delivery unverified')
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            self.pending_request = None
            return ident, dict(ok=False, paused=True, delivery_verified=False, error=str(error))
        return None


def request(output, kind, *, button=None, reports=2, timeout_ms=1000):
    """Offline policy stays fixed; connected callers have their own GO gate."""
    session = read_json(Path(output)/'session.json')
    if session.get('offline') is not True:
        raise ValueError('No current exact offline owned harness session')
    full_intro = session.get('full_intro', False)
    if type(full_intro) is not bool or (full_intro and session.get('movies') is not True):
        raise ValueError('Extended offline commands require explicit full-intro movie proof')
    return rpc_request(output, kind, button=button, reports=reports, timeout_ms=timeout_ms,
        max_seconds=120 if full_intro else 60)


def rpc_request(output, kind, *, button=None, reports=2, timeout_ms=1000, max_seconds=60):
    """Unprivileged per-action client: bounded local files, no process/UI APIs."""
    if type(max_seconds) is not int or not 1 <= max_seconds <= 360:
        raise ValueError('RPC deadline cap must be an explicit bounded integer')
    output = Path(output).resolve(strict=True)
    session = read_json(output/'session.json')
    nonce = session.get('nonce')
    if max_seconds>180 and (not long_connected_identity(session) or
            session.get('offline') is not False or session['functional_budget_seconds']>max_seconds):
        raise ValueError('Extended RPC budget requires an owned connected session')
    if (session.get('schema_version') != 1 or session.get('target') != TARGET or
            not isinstance(nonce, str) or not re.fullmatch('[0-9a-f]{32}', nonce) or
            type(session.get('deadline_ms')) is not int or not 0 < session['deadline_ms']-sdk_clock_ms() <= max_seconds*1000 or
            kind not in ('status', 'press', 'osk-confirm', 'stop')):
        raise ValueError('No current exact offline owned harness session')
    if (type(timeout_ms) is not int or not 1 <= timeout_ms <= 10000 or
            type(reports) is not int or not 1 <= reports <= 8 or (kind == 'press' and button not in BUTTONS)):
        raise ValueError('Invalid named input or bounded command timeout')
    ident = uuid.uuid4().hex
    record = dict(version=1, nonce=nonce, request_id=ident, kind=kind, issued_ms=sdk_clock_ms())
    if kind == 'press': record.update(button=button, reports=reports, timeout_ms=timeout_ms)
    controls = output/'controls'
    if controls.is_symlink() or (controls/'replies').is_symlink():
        raise ValueError('Owned control directories must not be symlinks')
    publish(controls/'request.json', (json.dumps(record)+'\n').encode())
    deadline = time.monotonic()+min((timeout_ms+1500)/1000, (session['deadline_ms']-sdk_clock_ms())/1000)
    reply = controls/'replies'/(ident+'.json')
    while time.monotonic() < deadline:
        if reply.exists():
            result = read_json(reply)
            if (result.get('version') != 1 or result.get('nonce') != nonce or result.get('request_id') != ident or
                    not isinstance(result.get('result'), dict)):
                raise ValueError('Harness reply identity mismatch')
            return result['result']
        time.sleep(.02)
    raise ValueError('Owned supervisor reply deadline passed; no input success is claimed')


def supervise(command, environment, output, seconds, identity, session, *, max_seconds=60, log_limit=MAX_LOG_BYTES):
    """Only the existing owned loop signals/reaps; parent signals set its event."""
    if (type(max_seconds) is not int or not 1 <= max_seconds <= 360 or
            type(seconds) not in (int, float) or not math.isfinite(seconds) or not 1 <= seconds <= max_seconds or
            type(log_limit) is not int or not 1 <= log_limit <= MAX_LOG_BYTES):
        raise ValueError('Supervisor needs explicit bounded duration and log limits')
    if max_seconds>180 and (not long_connected_identity(session) or not long_connected_identity(identity) or
            session.get('offline') is not False or session['functional_budget_seconds']>max_seconds or
            session['functional_budget_seconds']!=identity['functional_budget_seconds'] or
            seconds>session['functional_budget_seconds'] or
            session['nonce']!=identity['interactive_nonce'] or
            session['owner_readiness_sha256']!=identity['owner_readiness_sha256']):
        raise ValueError('Extended supervisor budget requires the matching connected session')
    cancel = threading.Event()
    box = {}
    signals = []
    previous = {}

    def interrupted(number, frame):
        del frame
        signals.append(number)
        cancel.set()

    def owned_worker():
        try:
            limits = {}
            if max_seconds != 60: limits['max_seconds'] = max_seconds
            if log_limit != MAX_LOG_BYTES: limits['log_limit'] = log_limit
            box['result'] = run_owned(command, environment, output, seconds, identity,
                headless=False, input_mode='focus_checked_mailbox', cancel_event=cancel, **limits)
        except BaseException as error:
            box['result'] = dict(identity, errors=[type(error).__name__+': '+str(error)],
                reaped=False, group_cleanup_verified=False)

    controller = Controller(session, cancel, max_seconds=max_seconds)
    controls = Path(session['pad_file']).parent
    request_path = controls/'request.json'

    def reply(ident, result):
        if isinstance(ident, str) and re.fullmatch('[0-9a-f]{32}', ident):
            publish(controls/'replies'/(ident+'.json'), (json.dumps(dict(version=1,
                nonce=session['nonce'], request_id=ident, result=result))+'\n').encode())

    if threading.current_thread() is threading.main_thread():
        for number in (signal.SIGTERM, signal.SIGINT):
            previous[number] = signal.signal(number, interrupted)
    worker = threading.Thread(target=owned_worker, name='v212-owned-native')
    try:
        worker.start()
        while worker.is_alive():
            completed = controller.poll()
            if completed: reply(*completed)
            if request_path.exists():
                record = read_json(request_path, 4096)
                request_path.unlink()
                result = controller.handle(record)
                if result is not None: reply(record.get('request_id'), result)
            worker.join(timeout=.02)
    except BaseException:
        cancel.set()
        raise
    finally:
        cancel.set()
        # run_owned has a finite child deadline and bounded signal/reap cleanup.
        # Never signal a cached PGID here after that worker might have reaped it.
        worker.join(timeout=seconds+10)
        for number, handler in previous.items(): signal.signal(number, handler)
    if worker.is_alive():
        raise RuntimeError('Owned worker exceeded its cleanup deadline; cleanup is unverified')
    result = box['result']
    result.update(supervisor_signal=signals[-1] if signals else None,
        command_requests=len(controller.seen))
    if controller.pending_request is not None:
        reply(controller.pending_request[0], dict(ok=False, paused=True, delivery_verified=False,
            error='Owned native process ended before terminal input ACK'))
    return result


def probe(binary, elf, disc_root, hdd_root, settings_receipt, output, seconds=None, movies=True, *, osk_initial_text=None, loopback_sockets=False, trace_network=False, full_intro=False, trace_wws_fence=False, trace_spurs_dispatch=False, trace_renderer_gate_writes=False, renderer_gate_control=None, trace_renderer_producer_atomics=False):
    """Launch one offline engine; explicit companion commands drive its SDK."""
    if type(full_intro) is not bool or (full_intro and movies is not True):
        raise ValueError('Full-intro mode requires an explicit movie-enabled engine')
    if full_intro:
        if seconds is not None and (type(seconds) not in (int, float) or seconds != 120):
            raise ValueError('Full-intro mode has a fixed 120-second deadline')
        seconds = 120
    else:
        seconds = 60 if seconds is None else seconds
    if (type(seconds) not in (int, float) or not math.isfinite(seconds) or not 1 <= seconds <= (120 if full_intro else 60) or
            type(movies) is not bool):
        raise ValueError('Interactive harness requires a 1-60 second deadline and explicit movie mode')
    if type(loopback_sockets) is not bool:
        raise ValueError('Offline loopback sockets require an explicit boolean selection')
    if type(trace_network) is not bool:
        raise ValueError('Offline network tracing requires an explicit boolean selection')
    if type(trace_wws_fence) is not bool:
        raise ValueError('WWS fence tracing requires an explicit boolean selection')
    if type(trace_spurs_dispatch) is not bool:
        raise ValueError('SPURS dispatch tracing requires an explicit boolean selection')
    if type(trace_renderer_producer_atomics) is not bool or (trace_renderer_producer_atomics and
            (full_intro or trace_renderer_gate_writes or renderer_gate_control is not None)):
        raise ValueError('Deferred Renderer atomic recording requires an exclusive boolean mode and cap60')
    fence_implied_by_recorder=trace_renderer_producer_atomics
    trace_wws_fence=trace_wws_fence or trace_renderer_producer_atomics
    if type(trace_renderer_gate_writes) is not bool or (trace_renderer_gate_writes and full_intro):
        raise ValueError('Renderer gate writer tracing requires an explicit boolean and a maximum60-second run')
    if renderer_gate_control is not None:
        if (type(renderer_gate_control) is not str or renderer_gate_control not in ('ppu-slow','spu-only')
                or trace_renderer_gate_writes or full_intro):
            raise ValueError('Renderer gate control requires ppu-slow/spu-only, no full writer trace and maximum60seconds')
    if osk_initial_text is not None and (not isinstance(osk_initial_text, str) or
            not re.fullmatch('[A-Za-z][A-Za-z0-9_-]{2,14}', osk_initial_text)):
        raise ValueError('Initial OSK test name must be 3-15 ASCII letters/digits/_/- starting with a letter')
    if sys.platform != 'darwin':
        raise ValueError('Native focus/ACK harness currently requires macOS')
    binary, elf, disc, hdd, settings = (Path(path).resolve(strict=True) for path in
        (binary, elf, disc_root, hdd_root, settings_receipt))
    identity = validate_inputs(binary, elf, 'mage_g', disc, hdd, settings)
    if movies and identity.get('movie_playback_available') is not True:
        raise ValueError('Interactive movies require verified movie_playback=true and capture source')
    capability = validate_capability(identity['runtime_validation'])
    from tools.v212_wws_fence_profile import validate_capability as validate_fence_capability
    fence_capability = validate_fence_capability(binary) if trace_wws_fence else None
    dispatch_capability = validate_spurs_dispatch_capability(identity['runtime_validation']) if trace_spurs_dispatch else None
    gate_write_capability = (validate_renderer_gate_write_capability(identity['runtime_validation'],renderer_gate_control or 'full')
        if trace_renderer_gate_writes or renderer_gate_control is not None else None)
    atomic_capability=(validate_renderer_atomic_capability(binary,identity['runtime_validation'])
        if trace_renderer_producer_atomics else None)
    retained = {str(path): sha256_file(path) for path in (binary, elf, binary.with_suffix('.receipt.json'),
        settings, hdd/ARCHIVE, hdd/'game/BCUS98110/PARAM.SFO', data_path(get_target(TARGET).profile))}
    for relative, (digest, _) in get_target(TARGET).executables.items():
        retained[str(hdd/'game/BCUS98110/USRDIR'/relative)] = digest
    for diagnostic in (dispatch_capability,gate_write_capability):
        if diagnostic:
            for relative,digest in diagnostic['source_sha256'].items():
                retained[str(Path(identity['runtime_validation']['sdk_path'])/relative)] = digest
    if atomic_capability:
        for relative,digest in atomic_capability['sdk_source_sha256'].items():
            retained[str(Path(identity['runtime_validation']['sdk_path'])/relative)] = digest
        from tools.prepare_inputs import ROOT
        for relative,digest in atomic_capability['native_source_sha256'].items():
            retained[str(ROOT/relative)]=digest
    values = identity['settings']['values']
    with ClosedLoopback(values['MAPSServerTCPPort'], values['MAPSServerUDPPort']) as held:
        executable, bundle = ensure_bundle(binary, identity['binary_sha256'])
        for path in (executable, executable.parents[1]/'Info.plist',
                     executable.parents[1]/'Resources/v212-probe-bundle.json'):
            retained[str(path)] = sha256_file(path)
        output = fresh_output(output)
        controls = output/'controls'; controls.mkdir(mode=0o700)
        (controls/'replies').mkdir(mode=0o700)
        pad = controls/'pad'; publish(pad, b'')
        nonce = uuid.uuid4().hex
        child_output = output/'engine'
        session = dict(schema_version=1, target=TARGET, image='mage_g', offline=True,
            actor='Port212Test', loopback_sockets=loopback_sockets, trace_network=trace_network,
            full_intro=full_intro, movies=movies, trace_wws_fence=trace_wws_fence,
            trace_spurs_dispatch=trace_spurs_dispatch, spurs_dispatch_observer=dispatch_capability,
            trace_renderer_producer_atomics=trace_renderer_producer_atomics,
            renderer_producer_atomic_observer=atomic_capability,
            fence_implied_by_renderer_producer_atomics=fence_implied_by_recorder,
            trace_renderer_gate_writes=trace_renderer_gate_writes,
            renderer_gate_write_observer=gate_write_capability if trace_renderer_gate_writes else None,
            renderer_gate_control=renderer_gate_control,
            renderer_gate_control_observer=gate_write_capability if renderer_gate_control else None,
            supervisor_pid=os.getpid(), nonce=nonce,
            ownership=str(child_output/'ownership.json'), executable=str(executable), elf=str(elf),
            binary_sha256=identity['binary_sha256'], console=str(child_output/'console.log'),
            pad_file=str(pad), osk_control_file=str(controls/'osk'),
            deadline_ms=sdk_clock_ms()+int(seconds*1000), capability=capability)
        publish(output/'session.json', (json.dumps(session, indent=2)+'\n').encode())
        retained[str(output/'session.json')] = sha256_file(output/'session.json')
        identity.update(movies=movies, full_intro=full_intro, bundle=bundle, interactive_harness=capability,
            trace_wws_fence=trace_wws_fence, wws_fence_observer=fence_capability,
            trace_spurs_dispatch=trace_spurs_dispatch, spurs_dispatch_observer=dispatch_capability,
            trace_renderer_producer_atomics=trace_renderer_producer_atomics,
            renderer_producer_atomic_observer=atomic_capability,
            fence_implied_by_renderer_producer_atomics=fence_implied_by_recorder,
            trace_renderer_gate_writes=trace_renderer_gate_writes,
            renderer_gate_write_observer=gate_write_capability if trace_renderer_gate_writes else None,
            renderer_gate_control=renderer_gate_control,
            renderer_gate_control_observer=gate_write_capability if renderer_gate_control else None,
            interactive_nonce=nonce, loopback_reservations=held.proof(), loopback_sockets=loopback_sockets,
            trace_network=trace_network,
            input_policy='explicit SDK D1 commands; focus loss cancels and pauses; no automatic resume',
            network_scope=('verified reserved loopback; native host sockets enabled with 127.0.0.1 address override; no OS egress sandbox'
                if loopback_sockets else 'verified reserved loopback; host sockets disabled; no OS egress sandbox'))
        if osk_initial_text is not None: identity['osk_initial_text'] = osk_initial_text
        env = visible_environment(os.environ, disc, hdd, child_output,
            loopback_sockets=loopback_sockets, image='mage_g', movies=movies)
        env.update(PAD_NO_KEYBOARD='1', PAD_FILE_PROTOCOL='D1', PAD_FILE_REQUIRE_FOCUS='1',
            PAD_FILE_ANALOG_NONCE=nonce, PAD_FILE=str(pad), OSK_NATIVE_CONTROL_FILE=session['osk_control_file'])
        if trace_network: env['MAG_TRACE_NETWORK'] = '1'
        if trace_wws_fence: env['MAG_V212_WWS_FENCE_TRACE'] = '1'
        if trace_renderer_producer_atomics: env['MAG_V212_RENDERER_PRODUCER_ATOMICS']='1'
        if trace_spurs_dispatch: env['PS3RECOMP_SPURS_DISPATCH_DIAG'] = '10:1'
        if gate_write_capability: env.update(gate_write_capability['environment'])
        if osk_initial_text is not None: env['PS3RECOMP_OSK_INITIAL_TEXT'] = osk_initial_text
        for path, digest in retained.items(): checked_hash(Path(path), digest)
        limits = {'max_seconds': 120} if full_intro else {}
        result = supervise([str(executable), str(elf)], env, child_output, seconds, identity, session, **limits)
    result['reservations_released'] = True
    changed = []
    for path, digest in retained.items():
        try: checked_hash(Path(path), digest)
        except (OSError, ValueError): changed.append(path)
    result['input_changes_after_run'] = changed
    if changed: result['errors'].append('Validated interactive inputs changed during the owned run')
    (output/'result.json').write_text(json.dumps(result, indent=2)+'\n')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='kind', required=True)
    launch = commands.add_parser('run', help='launch one source-qualified offline engine; ordinary cap60, explicit full-intro120')
    for name in ('binary', 'elf', 'disc-root', 'hdd-root', 'settings-receipt', 'output'):
        launch.add_argument('--'+name, type=Path, required=True)
    launch.add_argument('--seconds', type=float, help='ordinary deadline defaults to60 and cannot exceed60; full-intro is fixed120')
    launch.add_argument('--full-intro', action='store_true', help='fixed120-second offline movie mode; incompatible with --no-movies')
    launch.add_argument('--loopback-sockets', action='store_true', help='enable native sockets only with the verified reserved literal loopback settings')
    gate_mode = launch.add_mutually_exclusive_group()
    gate_mode.add_argument('--trace-renderer-gate-writes', action='store_true', help='fixed01768914 writer diagnostics with source-qualified coverage limits; cap60, no page guards')
    gate_mode.add_argument('--trace-renderer-producer-atomics',action='store_true',help='deferred last256 producer atomic records once at first guarded stall; implies fence trace; cap60')
    gate_mode.add_argument('--renderer-gate-control', choices=('ppu-slow','spu-only'), help='fixed diagnostic control: log-free PPU fallback, or unchanged PPU path with SPU watches only; cap60')
    launch.add_argument('--trace-spurs-dispatch', action='store_true', help='fixed source-qualified SDK scheduler diagnostic10:1; no scheduling or socket changes')
    launch.add_argument('--trace-wws-fence', action='store_true', help='capture at most eight qualified read-only WWS fence observations; does not enable sockets')
    launch.add_argument('--trace-network', action='store_true', help='enable source-qualified network/settings diagnostics; does not enable sockets')
    launch.add_argument('--no-movies', action='store_true', help='leave the three optional movie switches disabled')
    launch.add_argument('--osk-initial-text', help='optional 3-15 character isolated test name; first eligible non-password native OSK only')
    for kind in ('status', 'press', 'osk-confirm', 'stop'):
        command = commands.add_parser(kind)
        command.add_argument('--output', type=Path, required=True, help='exact fresh owned run directory')
        if kind == 'press':
            command.add_argument('--button', choices=tuple(BUTTONS), required=True)
            command.add_argument('--reports', type=int, default=2)
            command.add_argument('--timeout-ms', type=int, default=1000)
    args = parser.parse_args()
    try:
        if args.kind == 'run':
            result = probe(args.binary, args.elf, args.disc_root, args.hdd_root,
                args.settings_receipt, args.output, args.seconds, movies=not args.no_movies,
                osk_initial_text=args.osk_initial_text, loopback_sockets=args.loopback_sockets,
                trace_network=args.trace_network, full_intro=args.full_intro, trace_wws_fence=args.trace_wws_fence, trace_spurs_dispatch=args.trace_spurs_dispatch, trace_renderer_gate_writes=args.trace_renderer_gate_writes, renderer_gate_control=args.renderer_gate_control, trace_renderer_producer_atomics=args.trace_renderer_producer_atomics)
            success = result.get('reaped') and result.get('group_cleanup_verified') and not result['errors']
        else:
            result = request(args.output, args.kind, button=getattr(args, 'button', None),
                reports=getattr(args, 'reports', 2), timeout_ms=getattr(args, 'timeout_ms', 1000))
            success = result.get('ok') is True
        print(json.dumps(result, indent=2))
        return 0 if success else 1
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(json.dumps(dict(ok=False, error=str(error))))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
