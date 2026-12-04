"""Bounded update failure metadata, never a portal client.

Contract with player_reports.cpp: schema 1 at <MAG folder>-build/logs/update-failure.json,
maximum 4096 bytes. Only an update that started owned work may publish; preflight leaves
no artifacts. Missing/linked log directories and existing files are preserved. A supervisor
consumes this record once at next start, applying the ordinary automatic-report policy.
"""
from __future__ import annotations

import errno
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

from .safety import Cancelled

STAGES = frozenset(('validate', 'prepare-source', 'acquire', 'build', 'package', 'update-swap', 'migrate-layout'))
PHASES = STAGES | frozenset(('preflight', 'staging', 'swapping', 'verifying', 'keeping', 'cleaning', 'done', 'rolled-back'))
VERSION = re.compile(r'v?[0-9]{1,6}(?:\.[0-9]{1,6}){1,3}(?:-[A-Za-z0-9.]{1,24})?\Z')
MAX_DURATION_MS = 86400000


def version(value):
    return value if isinstance(value, str) and VERSION.fullmatch(value) else 'unknown'


class FailureRecorder:
    def __init__(self, output):
        self.output = Path(output).expanduser().absolute()
        self.build = self.output.with_name(self.output.name + '-build')
        self.platform = {'darwin': 'macos', 'win32': 'windows'}.get(sys.platform, 'linux')
        self.from_version = self.to_version = 'unknown'
        self.phase = 'preflight'
        self.stage = None
        self.started = time.monotonic()
        self.durations = {}
        self.active = False

    def _elapsed(self):
        now = time.monotonic()
        if self.stage:
            elapsed = max(0, min(MAX_DURATION_MS, int((now - self.started) * 1000)))
            self.durations[self.stage] = min(MAX_DURATION_MS, self.durations.get(self.stage, 0) + elapsed)
        self.started = now

    def event(self, event):
        # Do not retain or stringify any event payload.
        if event.get('event') == 'update-recovering' and isinstance(event.get('phase'), str) and event['phase'] in PHASES:
            self._elapsed()
            self.stage, self.phase, self.active = 'update-swap', event['phase'], True
        if event.get('event') == 'update-start':
            self.from_version = version(event.get('from_version'))
            self.to_version = version(event.get('to_version'))
        if event.get('event') == 'stage-start' and isinstance(event.get('stage'), str) and event.get('stage') in STAGES:
            self._elapsed()
            self.stage = self.phase = event['stage']
            if self.stage in ('prepare-source', 'acquire', 'build', 'package', 'update-swap'):
                self.active = True

    def failed(self, error):
        if isinstance(error, (Cancelled, KeyboardInterrupt, SystemExit)) or not self.active:
            return
        # Best effort: diagnostics must never change the transaction result or its rollback.
        try:
            logs = self.build / 'logs'
            for path in (self.output.parent, self.output, self.build, logs):
                if path.is_symlink() or not path.is_dir():
                    return
            self._elapsed()
            phase, rollback = self.phase, False
            journal = self.build / 'build.json'
            if journal.is_file() and not journal.is_symlink() and journal.stat().st_size <= (1 << 20):
                status = json.loads(journal.read_text(encoding='utf-8'))
                swap = status.get('swap') or {}
                if isinstance(swap, dict):
                    if swap.get('phase') in PHASES:
                        phase = swap['phase']
                    rollback = phase == 'rolled-back'
                    self.from_version = version(swap.get('from_version')) if self.from_version == 'unknown' else self.from_version
                    self.to_version = version(swap.get('to_version')) if self.to_version == 'unknown' else self.to_version
            error_class = ('acl' if isinstance(error, PermissionError) else
                           'disk-space' if isinstance(error, OSError) and error.errno == errno.ENOSPC else
                           'locked' if isinstance(error, OSError) and error.errno in (errno.EBUSY, errno.EAGAIN) else
                           'io' if isinstance(error, OSError) else
                           'verify' if self.phase == 'update-swap' else
                           'build' if self.phase == 'build' else 'installer')
            data = {'schema_version': 1, 'created_at': int(time.time()), 'platform': self.platform,
                    'from_version': self.from_version, 'to_version': self.to_version, 'phase': phase,
                    'error_class': error_class, 'rollback': rollback, 'stage_durations_ms': self.durations}
            raw = (json.dumps(data, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()
            if len(raw) > 4096:
                return
            # Atomic, no-replace publication. A linked temp/final is never followed or overwritten.
            descriptor, temporary = tempfile.mkstemp(prefix='.update-failure-', dir=logs)
            try:
                with os.fdopen(descriptor, 'wb') as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.link(temporary, logs / 'update-failure.json')
            finally:
                os.unlink(temporary)
        except (OSError, ValueError, TypeError, AttributeError):
            pass
