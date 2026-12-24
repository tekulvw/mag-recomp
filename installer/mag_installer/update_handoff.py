"""Release-bound supervisor -> installer update handoff.

Only explicit handoff arguments activate this path. The normal journaled updater owns all
builds, locks, input selection and rollback. No request chooses a command to execute here.
"""
from __future__ import annotations

import json
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from . import player_build, update as updating
from .model import InstallerError
from .safety import Cancellation, Cancelled, contained


_STABLE = r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)'


def target_update_options(runtime):
    """Keep installed target identity while normal update recovers its remembered inputs."""
    targets = set()
    for field in ('target', 'retail_target', 'content_profile'):
        value = runtime.get(field)
        if value is None:
            continue
        if not isinstance(value, str) or value not in ('v1', 'retail-v1.0', 'retail-v2.12'):
            raise InstallerError('This installer cannot update the installed target. '
                                 'Use an installer supporting that target. Nothing was changed.')
        targets.add('retail-v1.0' if value == 'v1' else value)
    if len(targets) > 1:
        raise InstallerError('The installed target metadata conflicts. Nothing was changed.')
    return {'retail_target': 'retail-v2.12'} if targets == {'retail-v2.12'} else {}


def _installed(root, output, from_version, expect_version, expect_source):
    if not isinstance(from_version, str) or not re.fullmatch(_STABLE, from_version):
        raise InstallerError('The handoff needs a stable installed --from-version.')
    if not isinstance(expect_version, str) or not re.fullmatch('v' + _STABLE, expect_version):
        raise InstallerError('The handoff needs a stable release tag in --expect-version.')
    if not isinstance(expect_source, str) or not re.fullmatch(r'[0-9a-f]{40}', expect_source):
        raise InstallerError('The handoff needs the release source revision in --expect-source.')
    if not getattr(sys, 'frozen', False):
        raise InstallerError('An automatic update requires the frozen release installer.')
    provenance = player_build.installer_provenance()
    if not isinstance(provenance, dict) or provenance.get('kind') != 'release' \
            or provenance.get('source_repository') != player_build.UPDATE_REPOSITORY \
            or provenance.get('version') != expect_version or provenance.get('source_revision') != expect_source:
        raise InstallerError('This frozen installer provenance does not match the requested release version and source.')
    host = player_build._manifest(root)['host']
    if player_build.host_key() != host:
        raise InstallerError('This release installer does not support this computer.')
    app = updating.validate_mag_folder(output, host)
    runtime = updating.read_runtime(app, host)
    if updating.app_version(app, host) != from_version:
        raise InstallerError('The installed MAG version changed or does not match --from-version. Nothing was changed.')
    return host, target_update_options(runtime)


def verify_previous_snapshot(output, host, version, receipt_sha256, token=None):
    """Recheck the exact consented previous app/receipt; starts no process and writes nothing.

    The normal updater invokes this again inside its session guard immediately before
    start_swap, so waiting for a supervisor or concurrent installer cannot change consent.
    """
    if not isinstance(version, str) or not re.fullmatch(_STABLE, version) or \
            not isinstance(receipt_sha256, str) or not re.fullmatch('[0-9a-f]{64}', receipt_sha256):
        raise InstallerError('A bound restore needs the exact previous version and receipt identity.')
    output = Path(output)
    def ordinary_parents(path):
        for parent in (path, *path.parents):
            if parent.is_symlink() or getattr(parent, 'is_junction', lambda: False)() or not parent.is_dir():
                raise InstallerError('The previous app path contains a link or non-folder.')
    ordinary_parents(output)
    build = player_build.build_folder(output)
    kept = contained(output.parent, build.name + '/previous')
    ordinary_parents(kept)
    path = contained(kept, updating.PREVIOUS_RECORD)
    if not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size > 16384:
        raise InstallerError('The previous receipt is missing or unsafe. Nothing was changed.')
    with path.open('rb') as stream:
        data = stream.read(16385)
    if len(data) > 16384 or hashlib.sha256(data).hexdigest() != receipt_sha256:
        raise InstallerError('The consented previous receipt changed. Confirm the previous version again.')
    try:
        record = json.loads(data, object_pairs_hook=_notice_object)
    except (ValueError, UnicodeError) as exc:
        raise InstallerError('The previous receipt is invalid.') from exc
    if not isinstance(record, dict) or set(record) != {'schema_version', 'version', 'kept', 'swap', 'game'} or \
            type(record['schema_version']) is not int or record['schema_version'] != 1 or \
            record['version'] != version or type(record['game']) is not bool or \
            not all(isinstance(record[key], str) and record[key] for key in ('kept', 'swap')):
        raise InstallerError('The previous receipt does not name the consented previous version.')
    app = contained(kept, updating.app_name(host))
    ordinary_parents(app)
    runtime = updating.read_runtime(app, host)
    if updating.app_version(app, host) != version:
        raise InstallerError('The consented previous app version changed.')
    for role in ('launcher', 'engine'):
        ordinary_parents(contained(app, runtime.get(role)).parent)
    ordinary_parents(updating.runtime_path(app, host).parent)
    ordinary_parents(updating.receipts_folder(app, host))
    ordinary_parents(updating.supervisor_path(app, host).parent)
    updating.verify_app(app, host, kept if record['game'] else output, token)
    return app


def _process_identity(pid):
    """(creation identity, executable), None when gone; never signal or terminate a process."""
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel.GetProcessTimes.argtypes = (wintypes.HANDLE, *[ctypes.POINTER(wintypes.FILETIME)] * 4)
        kernel.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                     ctypes.POINTER(wintypes.DWORD))
        handle = kernel.OpenProcess(0x1000, False, pid)  # query only, never a terminate right
        if not handle:
            if ctypes.get_last_error() == 87: return None  # no such PID
            raise InstallerError('Cannot inspect the update parent process safely.')
        try:
            code = wintypes.DWORD()
            if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
                raise InstallerError('Cannot inspect the update parent process state.')
            if code.value != 259: return None
            created, exited, system, user = (wintypes.FILETIME() for _ in range(4))
            size = wintypes.DWORD(32768); name = ctypes.create_unicode_buffer(size.value)
            if not kernel.GetProcessTimes(handle, *map(ctypes.byref, (created, exited, system, user))) \
                    or not kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size)):
                # It may have exited since the check above, which is what the caller waits for.
                if kernel.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value != 259: return None
                raise InstallerError('Cannot identify the update parent process safely.')
            return (created.dwHighDateTime << 32 | created.dwLowDateTime, name.value)
        finally:
            kernel.CloseHandle(handle)
    if sys.platform.startswith('linux'):
        try:
            stat = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
            if stat[0] == 'Z': return None
            return stat[19], os.readlink(f'/proc/{pid}/exe')
        except (OSError, IndexError) as exc:
            # A process that ends between two of these steps, which is what the caller waits for, can be
            # reported as no such file or process, or as one that may not be read.
            if isinstance(exc, (FileNotFoundError, ProcessLookupError)) or not os.path.exists(f'/proc/{pid}'):
                return None
            raise InstallerError('Cannot identify the update parent process safely.') from exc
    if sys.platform == 'darwin':
        import ctypes
        import errno
        # sys/proc_info.h: PROC_PIDTBSDINFO records microsecond creation identity.
        # Query the specific PID only; no process enumeration or subprocess is needed.
        class BsdInfo(ctypes.Structure):
            _fields_ = [('ids', ctypes.c_uint32 * 12), ('comm', ctypes.c_char * 16),
                        ('name', ctypes.c_char * 32), ('details', ctypes.c_uint32 * 6),
                        ('started', ctypes.c_uint64), ('started_usec', ctypes.c_uint64)]
        library = ctypes.CDLL('/usr/lib/libproc.dylib', use_errno=True)
        library.proc_pidinfo.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_uint64,
                                        ctypes.c_void_p, ctypes.c_int)
        library.proc_pidpath.argtypes = (ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32)
        info = BsdInfo()
        count = library.proc_pidinfo(pid, 3, 0, ctypes.byref(info), ctypes.sizeof(info))
        if count <= 0 and ctypes.get_errno() in (errno.ESRCH, errno.ENOENT): return None
        if count != ctypes.sizeof(info):
            raise InstallerError('Cannot identify the update parent process safely.')
        if info.ids[1] == 5: return None  # SZOMB: exited, not yet reaped
        executable = ctypes.create_string_buffer(4096)
        count = library.proc_pidpath(pid, executable, len(executable))
        if count <= 0:
            if ctypes.get_errno() in (errno.ESRCH, errno.ENOENT): return None
            raise InstallerError('Cannot identify the update parent executable safely.')
        return (info.started, info.started_usec), os.fsdecode(executable.value)
    raise InstallerError('This computer does not support safe update parent process inspection.')


def wait_for_parent(pid, supervisor, token=None, timeout=60):
    """Wait at most 60 seconds for this installed supervisor, preserving unrelated/reused PIDs."""
    if type(pid) is not int or pid <= 0 or pid == os.getpid():
        raise InstallerError('The update parent PID must name the departing MAG supervisor.')
    if timeout <= 0 or timeout > 60:
        raise InstallerError('The update parent wait must be bounded to 60 seconds.')
    token = token or Cancellation()
    deadline = time.monotonic() + timeout
    identity = _process_identity(pid)
    if identity is None: return
    same_path = lambda path: os.path.normcase(os.path.realpath(path))
    if same_path(identity[1]) != same_path(supervisor):
        raise InstallerError('The update parent PID does not belong to this installed MAG supervisor.')
    while True:
        token.check()
        current = _process_identity(pid)
        if current is None or current != identity: return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise InstallerError('Timed out waiting for the MAG supervisor to close (maximum 60 seconds). Nothing was changed.')
        time.sleep(min(0.1, remaining))


def _safe_supervisor(output, host, version, token):
    build = player_build.build_folder(output)
    journal = build / 'build.json'
    if journal.exists() or journal.is_symlink():
        status = player_build._read_journal(journal)
        swap = (status or {}).get('swap')
        if status is None or (swap is not None and (not isinstance(swap, dict)
                              or swap.get('phase') not in ('done', 'rolled-back'))):
            raise InstallerError('MAG has an unfinished update; run the installer again before starting it.')
    app = updating.validate_mag_folder(output, host)
    if updating.app_version(app, host) != version:
        raise InstallerError('The installed MAG version is not the safe version expected after this update.')
    updating.verify_app(app, host, output, token)
    updating.supervisor_check(app, host)
    return updating.supervisor_path(app, host)


def _relaunch(output, host, version, token):
    supervisor = _safe_supervisor(output, host, version, token)
    # Retain the desktop session and normal player environment, but never inherit handoff
    # request paths, download/test-channel overrides or another automatic-update request.
    environment = {key: value for key, value in os.environ.items()
                   if not key.upper().startswith(('MAG_UPDATE_', 'MAG_UPDATER_'))}
    options = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   cwd=str(output), env=environment, close_fds=True)
    if os.name == 'nt':
        options['creationflags'] = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
                                    | subprocess.CREATE_BREAKAWAY_FROM_JOB)
    else:
        options['start_new_session'] = True
    subprocess.Popen([str(supervisor)], **options)


RESULT_PATH = 'home/player/update-result.json'
RESULT_LIMIT = 16 * 1024


def _notice_object(pairs):
    record = {}
    for key, value in pairs:
        if key in record:
            raise ValueError('Duplicate result field')
        record[key] = value
    return record


def _valid_result(record):
    if not isinstance(record, dict) or set(record) != {'schema_version', 'outcome', 'message', 'version', 'source_revision'}:
        return False
    if type(record['schema_version']) is not int or record['schema_version'] != 1 \
            or record['outcome'] not in ('updated', 'failed', 'cancelled'):
        return False
    message, version, source = (record[key] for key in ('message', 'version', 'source_revision'))
    stable = r'(?:0|[1-9][0-9]{0,8})\.(?:0|[1-9][0-9]{0,8})\.(?:0|[1-9][0-9]{0,8})'
    if not isinstance(message, str) or not message or any(ord(char) < 32 and char not in '\n\t' for char in message) \
            or not isinstance(version, str) or (version and not re.fullmatch(stable, version)) \
            or not isinstance(source, str) or (source and not re.fullmatch('[0-9a-f]{40}', source)):
        return False
    try:
        return len(message.encode('utf-8')) <= 12000
    except UnicodeError:
        return False


def _record_result(root, output, outcome, message, source, events):
    """Persist a bounded notice only inside an independently validated installation.

    Diagnostics must not overwrite unrelated files or follow links, including a link left
    at the reserved result path. The next normal launcher consumes this reserved JSON file.
    """
    temporary = None
    try:
        host = player_build._manifest(root)['host']
        app = updating.validate_mag_folder(output, host)
        for relative in ('home', 'home/player'):
            folder = contained(output, relative)
            if getattr(folder, 'is_junction', lambda: False)() or (folder.exists() and not folder.is_dir()):
                raise InstallerError('The update result folder must be an ordinary folder.')
            player_build.private_directory(folder, exist_ok=True)
        path = contained(output, RESULT_PATH)
        before = None
        if path.exists():
            if not path.is_file() or path.stat().st_size > RESULT_LIMIT:
                raise InstallerError('The update result path already holds an unrelated file.')
            before = path.stat()
            try:
                previous = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=_notice_object)
            except (ValueError, UnicodeError) as exc:
                raise InstallerError('The update result path already holds an unrelated file.') from exc
            if not _valid_result(previous):
                raise InstallerError('The update result path already holds an unrelated file.')
        clean_message = ''.join(char for char in str(message) if ord(char) >= 32 or char in '\n\t')
        clean_message = clean_message.encode('utf-8', 'replace').decode('utf-8')[:3000] or 'MAG update result is available.'
        record = dict(schema_version=1, outcome=outcome, message=clean_message,
                      version=updating.app_version(app, host) or '',
                      source_revision=source if isinstance(source, str) and re.fullmatch('[0-9a-f]{40}', source) else '')
        if not _valid_result(record):
            raise InstallerError('The update result does not match the supported notice format.')
        data = (json.dumps(record, ensure_ascii=False) + '\n').encode('utf-8')
        if len(data) > RESULT_LIMIT:
            raise InstallerError('The update result notice is too large.')
        descriptor, name = tempfile.mkstemp(prefix='.update-result-', suffix='.pending', dir=path.parent)
        temporary = Path(name)
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(data); stream.flush(); os.fsync(stream.fileno())
        # Recheck parent/link ownership immediately before publishing, preserving a notice
        # or user file another process wrote while this result was prepared.
        contained(output, RESULT_PATH)
        for folder in (path.parent, path.parent.parent):
            if getattr(folder, 'is_junction', lambda: False)() or not folder.is_dir():
                raise InstallerError('The update result folder changed.')
        now = path.stat() if path.exists() else None
        if (before is None) != (now is None) or (before is not None and
                (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) !=
                (now.st_dev, now.st_ino, now.st_size, now.st_mtime_ns)):
            raise InstallerError('The update result path changed; its contents were preserved.')
        temporary.replace(path)
        events({'event': 'update-result', 'outcome': outcome, 'path': str(path), 'message': record['message']})
        return True
    except (InstallerError, OSError) as exc:
        events({'event': 'update-notice', 'message': f'The update result could not be saved: {exc}'})
        return False
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def run(root, output, cache, *, from_version, expect_version, expect_source, wait_pid=None,
        relaunch=False, token=None, events=None, source=None, firmware=None, jobs=None, voice=None,
        restore_previous=False, expect_previous_version=None, expect_previous_receipt=None):
    """Validate, wait, update and optionally restart; relaunch is a bool or live zero-arg choice."""
    token = token or Cancellation()
    events = events or (lambda event: None)
    output = Path(output).expanduser().absolute()
    update_started = False
    target_version = expect_previous_version if restore_previous else (expect_version[1:] if isinstance(expect_version, str) else None)
    try:
        if restore_previous:
            if source is not None or firmware is not None or jobs is not None or voice is not None:
                raise InstallerError('A bound restore cannot change build inputs or options.')
        elif expect_previous_version is not None or expect_previous_receipt is not None:
            raise InstallerError('Previous-version consent arguments require --restore-previous.')
        host, options = _installed(root, output, from_version, expect_version, expect_source)
        if restore_previous:
            verify_previous_snapshot(output, host, expect_previous_version, expect_previous_receipt, token)
        if wait_pid is not None:
            wait_for_parent(wait_pid, updating.supervisor_path(output / updating.app_name(host), host), token)
        token.check()
        # Parent exit does not grant a stale request permission to update a different installation.
        host, options = _installed(root, output, from_version, expect_version, expect_source)
        if restore_previous:
            verify_previous_snapshot(output, host, expect_previous_version, expect_previous_receipt, token)
            options = dict(restore_previous=True, expected_previous_version=expect_previous_version,
                           expected_previous_receipt_sha256=expect_previous_receipt)
        update_started = True
        result = player_build.update(root, output, cache, source=source, firmware=firmware, token=token,
                                     events=events, jobs=jobs, voice=voice, **options)
        _safe_supervisor(output, host, target_version, token)
        if not _record_result(root, output, 'updated', f'MAG was {"restored" if restore_previous else "updated"} to {target_version}.', expect_source, events):
            raise InstallerError('MAG was updated, but its result notice could not be saved. Start MAG manually.')
    except Exception as exc:
        outcome = 'cancelled' if isinstance(exc, Cancelled) else 'failed'
        message = f'The update was cancelled: {exc}' if outcome == 'cancelled' else f'The update did not finish: {exc}'
        saved = _record_result(root, output, outcome, message, expect_source, events)
        events({'event': 'update-handoff-failed', 'message': message})
        if update_started and saved and (relaunch() if callable(relaunch) else relaunch):
            try:
                # The updater already rolled back when possible. Never launch a staged app,
                # open swap, mismatched version, or damaged previous binary. Binding and wait
                # failures never authorize relaunch, even when their notice could be saved.
                _relaunch(output, host, from_version, Cancellation())
                events({'event': 'update-notice', 'message': 'The update failed. The verified previous MAG was restarted.'})
            except (InstallerError, OSError) as start_error:
                events({'event': 'update-notice', 'message': f'MAG was not restarted: {start_error}'})
        raise
    if (relaunch() if callable(relaunch) else relaunch):
        try:
            _relaunch(output, host, target_version, token)
        except (InstallerError, OSError) as exc:
            _record_result(root, output, 'updated', f'MAG was updated to {target_version}, but could not restart: {exc}. Start MAG manually.',
                           expect_source, events)
            raise
        events({'event': 'update-relaunched', 'message': 'The updated MAG launcher was restarted.'})
    return result
