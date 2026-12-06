#!/usr/bin/env python3
"""Owned, bounded headless 2.12 bootstrap against proven closed loopback settings.

No input injection, ticket, live host override or UI mode is exposed. Native runs
are never tests of this tool: lifecycle tests use synthetic child processes.
Configuration checks constrain the selected settings; they are not an OS network
sandbox. Original logs and receipts belong only in fresh ignored output folders.
Only explicit --full-intro with engine movies selects a fixed 120-second
diagnostic; all ordinary probes retain their existing 60-second maximum.
"""
import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import selectors
import signal
import socket
import subprocess
import sys
import threading
import time

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.prepare_inputs import data_path, load_framework, sha256_file, verify_hash
from tools.provenance import validate_receipt, validate_runtime_record, validate_v212_lift_extensions
from tools.targets import get_target, validate_target_profile
from tools.verified_spu_jobs import fresh_output
from tools.psarc import parse as parse_psarc

TARGET = 'retail-v2.12'
MEMBER = '/run/mag/ps3/settings/maglocalsettings.lua'
# The installed title reads this higher-priority archive before game.psarc.
ARCHIVE = 'game/BCUS98110/USRDIR/tpps.psarc.sdat'
MAX_LOG_BYTES = 8 * 1024 * 1024
FIELDS = {'EnableNetwork', 'EnableServerOnClient', 'UseTestClient', 'UseNPTicket',
          'MAPSServerAddr', 'MAPSServerTCPPort', 'MAPSServerUDPPort', 'CheckEntitlements'}
# Every 2.12 settings override grants all entitlements: the retail root settings
# set MAGClientNetConfig.CheckEntitlements = true, and with it the engine asks NP
# DRM about each unlock product. False makes every engine entitlement check
# report "owned" (docs/retail-v2.12-branch.md, "Entitlements").
ENTITLEMENT_GRANT = '\n-- MAG 2.12: every entitlement is owned\nMAGClientNetConfig.CheckEntitlements = false\n'


def parse_literal_settings(text):
    """Accept literal configuration only, including the original table + override.

    Executable Lua, unknown fields, duplicate initial tables and dynamic values
    cannot be mistaken for a final static endpoint configuration.
    """
    values, table, initialized = {}, False, False
    debug_table, debug_seen, debug_tag_seen = False, False, False
    character_table, character_seen = False, False
    literal = r'(true|false|[0-9]+|"[A-Za-z0-9._:-]+")'
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('--'):
            continue
        if character_table:
            if line in ('}', '};'):
                if 'PlayerName' not in values:
                    raise ValueError('Character settings require one literal PlayerName')
                character_table = False
                continue
            name = re.fullmatch(r'PlayerName\s*=\s*"([A-Za-z][A-Za-z0-9_-]{2,14})",?', line)
            if not name or 'PlayerName' in values:
                raise ValueError('Character settings allow only one valid literal PlayerName')
            values['PlayerName'] = name[1]
            continue
        if re.fullmatch(r'MAGDebugSettings\s*=\s*\{', line):
            if initialized or debug_seen:
                raise ValueError('Static debug settings are allowed only once before network settings')
            debug_table, debug_seen = True, True
            continue
        if debug_table:
            if line in ('}', '};'):
                if not debug_tag_seen:
                    raise ValueError('Static debug settings require one literal dbgTag')
                debug_table = False
                continue
            tag = re.fullmatch(r'dbgTag\s*=\s*"([^"\\\r\n]{0,128})",?', line)
            if not tag or debug_tag_seen or any(not 32 <= ord(char) <= 126 for char in tag[1]):
                raise ValueError('Debug settings allow only one bounded literal dbgTag')
            debug_tag_seen = True
            continue
        if not table and re.fullmatch(r'MAGCharacterData\s*=\s*\{', line):
            if character_seen:
                raise ValueError('Unexpected character settings table reset')
            character_table, character_seen = True, True
            continue
        if line == 'MAGClientNetConfig = {':
            if initialized or table:
                raise ValueError('Unexpected settings table reset')
            table, initialized = True, True
            continue
        if table and line in ('}', '};'):
            table = False
            continue
        if not table and line == 'MAGClientNetConfig = MAGClientNetConfig or {}':
            initialized = True
            continue
        prefix = '' if table else r'MAGClientNetConfig\.'
        match = re.fullmatch(prefix + r'([A-Za-z][A-Za-z0-9]*)\s*=\s*' + literal + r',?', line)
        if not initialized or not match or match[1] not in FIELDS:
            raise ValueError('Settings contain an unreviewed executable statement or field')
        word = match[2]
        values[match[1]] = (word == 'true' if word in ('true', 'false') else
                            word[1:-1] if word.startswith('"') else int(word))
    missing = FIELDS - set(values)
    if table or debug_table or character_table or missing - {'CheckEntitlements'}:
        raise ValueError('Incomplete literal connection settings')
    if missing:
        raise ValueError('2.12 settings must grant every entitlement (CheckEntitlements = false)')
    expected = {'EnableNetwork': True, 'EnableServerOnClient': False,
                'UseTestClient': False, 'UseNPTicket': False}
    if any(type(values[key]) is not type(want) or values[key] != want for key, want in expected.items()):
        raise ValueError('Probe settings must disable tickets and local server modes')
    if values['CheckEntitlements'] is not False:
        raise ValueError('2.12 settings must grant every entitlement (CheckEntitlements = false)')
    for field in ('MAPSServerTCPPort', 'MAPSServerUDPPort'):
        if type(values[field]) is not int or not 1 <= values[field] <= 65535:
            raise ValueError('Invalid literal connection port')
    return values


def grant_entitlements(text):
    """Return reviewed literal settings whose final CheckEntitlements is false.

    Appends one literal override when the text does not already end that way, then
    checks the result with the same strict parser every 2.12 probe uses.
    """
    try:
        if parse_literal_settings(text)['CheckEntitlements'] is False:
            return text
    except ValueError:
        pass
    granted = text + ('' if text.endswith('\n') else '\n') + ENTITLEMENT_GRANT
    parse_literal_settings(granted)
    return granted


def parse_loopback_settings(text):
    values = parse_literal_settings(text)
    if (values['MAPSServerAddr'] != '127.0.0.1' or
            values.get('PlayerName', 'Port212Test') != 'Port212Test'):
        raise ValueError('Probe settings must use literal loopback with no ticket or local server')
    return values


def validate_archive_settings(hdd_root, receipt_path):
    """Pure authoritative-archive and literal-member checks shared by probes.

    Endpoint policy belongs to each caller. This helper opens no sockets and
    does not authorize a connection or change the offline CLI's reservations.
    """
    receipt = json.loads(receipt_path.read_text())
    if receipt.get('archive') != ARCHIVE:
        raise ValueError('Offline settings proof must name the authoritative HDD tpps archive')
    archive = hdd_root / ARCHIVE
    verify_hash(archive, receipt['output_sha256'])
    if receipt.get('member') != MEMBER:
        raise ValueError('Offline settings receipt names another archive member')
    entries, names, extract, *_ = parse_psarc(archive.read_bytes())
    if names.count(MEMBER) != 1:
        raise ValueError('Offline settings member must occur exactly once')
    payload = extract(names.index(MEMBER) + 1)
    import hashlib
    if hashlib.sha256(payload).hexdigest() != receipt['after_member_sha256']:
        raise ValueError('Offline settings member identity changed')
    values = parse_literal_settings(payload.decode('utf-8'))
    if (receipt.get('members_verified') != len(entries) or
            receipt.get('unrelated_members_unchanged') != len(entries) - 1):
        raise ValueError('Offline settings proof does not match its archive or endpoint metadata')
    return (dict(archive=str(archive), archive_sha256=receipt['output_sha256'],
                 member_sha256=receipt['after_member_sha256'], receipt_sha256=sha256_file(receipt_path), values=values), receipt)


def validate_settings(hdd_root, receipt_path):
    proof, receipt = validate_archive_settings(hdd_root, receipt_path)
    values = proof['values']
    if (values['MAPSServerAddr'] != '127.0.0.1' or
            values.get('PlayerName', 'Port212Test') != 'Port212Test' or
            values['MAPSServerTCPPort'] != receipt.get('loopback_tcp') or
            values['MAPSServerUDPPort'] != receipt.get('loopback_udp')):
        raise ValueError('Offline settings proof does not match literal closed loopback endpoints')
    return proof


class ClosedLoopback:
    """Keep TCP non-listening and UDP non-serving, preventing another bind."""
    def __init__(self, tcp_port, udp_port):
        self.tcp_port, self.udp_port = tcp_port, udp_port
        self.sockets = []

    def __enter__(self):
        try:
            for kind, field in ((socket.SOCK_STREAM, 'tcp_port'), (socket.SOCK_DGRAM, 'udp_port')):
                held = socket.socket(socket.AF_INET, kind)
                self.sockets.append(held)
                held.bind(('127.0.0.1', getattr(self, field)))
                setattr(self, field, held.getsockname()[1])
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def proof(self):
        return dict(host='127.0.0.1', tcp_port=self.tcp_port, udp_port=self.udp_port,
                    tcp_bound_without_listen=True, udp_bound_without_service=True)

    def __exit__(self, *unused):
        for held in self.sockets:
            held.close()
        self.sockets.clear()


def clean_environment(source, disc_root, hdd_root, output, loopback_sockets=False, image='EBOOT', latest_frame=False, movies=False):
    # Keep basic locale/user lookup only. No inherited game, loader, input,
    # network proxy, ticket, scripting, automation or rendering variables.
    env = {key: value for key, value in source.items() if key in
           ('HOME', 'USER', 'LOGNAME', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TZ')}
    guest_paths = {'EBOOT': '/dev_hdd0/game/BCUS98110/USRDIR/EBOOT.BIN',
                   'mage_g': '/dev_hdd0/game/BCUS98110/USRDIR/bin/mage_g.self'}
    if image not in guest_paths:
        raise ValueError('Unknown 2.12 boot image')
    if type(movies) is not bool or (movies and image != 'mage_g'):
        raise ValueError('Movie probe mode requires an explicit engine selection')
    env.update(PS3_BOOT_PATH=guest_paths[image], PATH=os.defpath, TMPDIR=str(output / 'tmp'), XDG_CACHE_HOME=str(output / 'cache'),
               PS3_VFS_ROOT=str(disc_root), PS3_HDD0_ROOT=str(hdd_root),
               PS3RECOMP_METAL_HEADLESS='1',
               PS3RECOMP_METAL_FRAME_DUMP=str(output / 'frame.ppm'),
               PS3RECOMP_METAL_FRAME_DUMP_FIRST_NONBLACK='1',
               SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy',
               PS3_MUTE='1', PAD_NO_KEYBOARD='1', SDL_JOYSTICK_HIDAPI='0',
               SDL_JOYSTICK_IOKIT='0', SDL_JOYSTICK_MFI='0',
               SDL_GAMECONTROLLER_IGNORE_DEVICES_EXCEPT='0xFFFF/0xFFFF',
               SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS='0',
               MAG_LOCAL_ACCOUNT_NAME='Port212Test', MAG_LOCAL_NO_TICKET='1',
               MAG_NATIVE_CONSUMER='0', PS3_HLE_UNRESOLVED='halt', PS3_SYSCALL_UNRESOLVED='halt')
    if latest_frame:
        env['PS3RECOMP_METAL_FRAME_DUMP_FIRST_NONBLACK'] = '0'
    if loopback_sockets:
        env['PS3_NET_ONLINE'] = '1'
        env['PS3_NETCTL_IPV4_OVERRIDE'] = '127.0.0.1'
    if movies:
        env.update(PS3RECOMP_SAIL_TIMED_THX='1', PS3RECOMP_SAIL_ATRAC_AUDIO='1',
                   PS3RECOMP_GCM_CHECKED_REF='1')
    return env


def validate_runtime_receipt(receipt):
    framework, framework_path = load_framework()
    return validate_runtime_record(receipt, framework, framework_path, TARGET)


def validate_build_inputs(binary, elf, image, disc_root, hdd_root):
    """Pure target, source, runtime, executable pair and mount validation."""
    definition = get_target(TARGET)
    profile_path = data_path(definition.profile)
    manifest = json.loads(profile_path.read_text())
    validate_target_profile(manifest, TARGET)
    expected = manifest['images'][image]['elf_sha256']
    verify_hash(elf, expected)
    receipt = validate_receipt(binary, expected, target=TARGET)
    framework = load_framework()[0]
    lift = receipt.get('lift_provenance', {})
    runtime = validate_runtime_receipt(receipt)
    if (receipt.get('image_name') != image or
            lift.get('target') != TARGET or lift.get('lifter_role') != 'lifter-ppu-v212' or
            lift.get('sdk_revision') != framework['ps3recomp']['lifter-ppu-v212']['commit']):
        raise ValueError('Probe requires the exact selected 2.12 image and reviewed build receipt')
    validate_v212_lift_extensions(lift, expected, require_nonlocal=(image == 'mage_g'))
    if (disc_root == hdd_root or disc_root.is_relative_to(hdd_root) or hdd_root.is_relative_to(disc_root) or
            not (disc_root / 'PS3_GAME').is_dir() or
            not (hdd_root / 'game/BCUS98110/PARAM.SFO').is_file()):
        raise ValueError('Probe requires explicit separate disc and installed HDD roots')
    # Bind both original copied update executables, not just their directory name.
    for relative, (source_hash, _) in definition.executables.items():
        verify_hash(hdd_root / 'game/BCUS98110/USRDIR' / relative, source_hash)
    return dict(target=TARGET, image=image, binary=str(binary), elf=str(elf),
                binary_sha256=receipt['binary_sha256'], elf_sha256=expected,
                build_receipt_sha256=sha256_file(binary.with_suffix('.receipt.json')),
                profile_sha256=sha256_file(profile_path), disc_root=str(disc_root), hdd_root=str(hdd_root),
                runtime_validation=runtime, movie_playback_available=receipt.get('movie_playback') is True,
                not_runtime_verified=True)


def validate_inputs(binary, elf, image, disc_root, hdd_root, settings_receipt):
    identity = validate_build_inputs(binary, elf, image, disc_root, hdd_root)
    identity['settings'] = validate_settings(hdd_root, settings_receipt)
    return identity


def long_connected_identity(identity):
    """An extended cap belongs only to an explicit owned connected session."""
    if not isinstance(identity,dict):return False
    seconds=identity.get('functional_budget_seconds')
    return (identity.get('scope')=='retail-v2.12-connected-character' and
        identity.get('target')==TARGET and identity.get('image')=='mage_g' and
        identity.get('actor')=='v212probe' and identity.get('auth_only') is False and
        identity.get('offline') is not True and type(seconds) in (int,float) and
        math.isfinite(seconds) and 180<seconds<=360 and
        isinstance(identity.get('owner_readiness_sha256'),str) and
        re.fullmatch('[0-9a-f]{64}',identity['owner_readiness_sha256']) is not None and
        isinstance(identity.get('interactive_nonce',identity.get('nonce')),str) and
        re.fullmatch('[0-9a-f]{32}',identity.get('interactive_nonce',identity.get('nonce'))) is not None)


def run_owned(command, environment, output, seconds, identity=None, log_limit=MAX_LOG_BYTES, *,
              headless=True, input_mode='none', max_seconds=60, cancel_event=None):
    if cancel_event is not None and not isinstance(cancel_event, threading.Event):
        raise ValueError('Owned cancellation requires an explicit threading.Event')
    if (type(headless) is not bool or type(input_mode) is not str or
            input_mode not in ('none','focus_checked_keyboard','focus_checked_mailbox') or
            (headless and input_mode != 'none')):
        raise ValueError('Owned lifecycle requires an explicit supported headless/input mode')
    if (type(max_seconds) is not int or not 1 <= max_seconds <= 360 or
            (max_seconds>180 and (headless or input_mode!='focus_checked_mailbox' or
                not long_connected_identity(identity) or identity['functional_budget_seconds']>max_seconds or
                (isinstance(seconds,(int,float)) and seconds>identity['functional_budget_seconds']))) or
            isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or
            not math.isfinite(seconds) or not 1 <= seconds <= max_seconds or
            type(log_limit) is not int or not 1 <= log_limit <= MAX_LOG_BYTES):
        raise ValueError('Probe deadline must fit its explicit cap (default 60, maximum 180; connected mailbox session maximum 360 seconds) and bounded logs')
    if os.name != 'posix' or not hasattr(os, 'waitid') or not hasattr(os, 'WNOWAIT'):
        raise ValueError('Owned bootstrap lifecycle currently requires POSIX waitid/WNOWAIT')
    output = fresh_output(output)
    for name in ('tmp', 'cache'):
        (output / name).mkdir(mode=0o700)
    result = dict(identity or {}, command=[str(x) for x in command], owner_pid=os.getpid(),
                  deadline_seconds=seconds, headless=headless, visible=not headless,
                  input=input_mode, automated_input=(input_mode == 'focus_checked_mailbox'),
                  started_utc=datetime.now(timezone.utc).isoformat(),
                  pid=None, owned_process_group=None, ownership_verified=False,
                  timed_out=False, log_limit_reached=False, cancel_requested=False, term_sent=False, kill_sent=False,
                  exit_code=None, reaped=False, errors=[])
    child, selector, written = None, selectors.DefaultSelector(), 0
    start = time.monotonic()

    def status_without_reap():
        return os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)

    def live_group_members(timeout=2):
        # Read only PID/group/state metadata, retaining only this proven group.
        rows = subprocess.check_output(['/bin/ps', '-axo', 'pid=,pgid=,stat='],
                                       text=True, timeout=timeout, env={'PATH': os.defpath, 'LC_ALL': 'C'})
        members = []
        for line in rows.splitlines():
            fields = line.split()
            if len(fields) == 3 and int(fields[1]) == result['owned_process_group'] and not fields[2].startswith('Z'):
                members.append(int(fields[0]))
        return members

    def group_signal(kind):
        # The unreaped session leader reserves its PID/PGID throughout cleanup.
        if not result['ownership_verified'] or result['owned_process_group'] in (None, os.getpgrp()):
            raise ValueError('Owned process group proof is missing')
        try:
            os.killpg(result['owned_process_group'], kind)
            result['term_sent' if kind == signal.SIGTERM else 'kill_sent'] = True
        except ProcessLookupError:
            pass

    with (output / 'console.log').open('xb') as log:
        def drain(wait=0):
            nonlocal written
            for key, _ in selector.select(wait):
                try:
                    chunk = os.read(key.fd, 65536)
                except BlockingIOError:
                    continue
                if not chunk:
                    selector.unregister(key.fd)
                    continue
                available = log_limit - written
                log.write(chunk[:available])
                log.flush()
                written += min(available, len(chunk))
                if written >= log_limit:
                    result['log_limit_reached'] = True
        try:
            child = subprocess.Popen(command, env=environment, cwd=output,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, close_fds=True, start_new_session=True)
            result.update(pid=child.pid, owned_process_group=os.getpgid(child.pid), session_id=os.getsid(child.pid))
            if result['owned_process_group'] != child.pid or result['session_id'] != child.pid:
                raise ValueError('Child did not establish its exclusive process group/session')
            result['ownership_verified'] = True
            (output / 'ownership.json').write_text(json.dumps(result, indent=2) + '\n')
            os.set_blocking(child.stdout.fileno(), False)
            selector.register(child.stdout.fileno(), selectors.EVENT_READ)
            deadline = time.monotonic() + seconds
            while True:
                drain()
                if status_without_reap() is not None:
                    result['leader_exited_before_cleanup'] = True
                    break
                if cancel_event is not None and cancel_event.is_set():
                    result['cancel_requested'] = True
                    break
                if result['log_limit_reached']:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    result['timed_out'] = True
                    break
                drain(min(0.05, remaining))
        except (Exception, KeyboardInterrupt) as error:
            result['errors'].append(type(error).__name__ + ': ' + str(error))
        finally:
            if child is not None:
                try:
                    if result['ownership_verified']:
                        members = live_group_members()
                        result['live_group_before_cleanup'] = members
                        if members:
                            group_signal(signal.SIGTERM)
                            grace = time.monotonic() + 0.2
                            while time.monotonic() < grace:
                                drain(min(0.02, max(0, grace - time.monotonic())))
                        if live_group_members():
                            group_signal(signal.SIGKILL)
                            # Preserve the unreaped leader's PID/PGID reservation
                            # until bounded process-teardown observation finishes.
                            # A just-killed native process may remain live in ps
                            # while the kernel tears down its resources.
                            teardown_deadline = time.monotonic() + 2
                            members = live_group_members(timeout=2)
                            while members:
                                remaining = teardown_deadline - time.monotonic()
                                if remaining <= 0:
                                    break
                                drain(min(0.05, remaining))
                                remaining = teardown_deadline - time.monotonic()
                                if remaining <= 0:
                                    break
                                members = live_group_members(timeout=min(2, remaining))
                            result['live_group_after_cleanup'] = members
                        else:
                            result['live_group_after_cleanup'] = []
                        result['group_cleanup_verified'] = not result['live_group_after_cleanup']
                    else:
                        child.kill()
                        result['group_cleanup_verified'] = False
                except Exception as error:
                    result['errors'].append('cleanup: ' + type(error).__name__ + ': ' + str(error))
                    result['group_cleanup_verified'] = False
                    # Even a denied group operation cannot skip direct-child reap.
                    child.kill()
                finally:
                    result['exit_code'] = child.wait(timeout=2)
                    result['reaped'] = True
                    drain()
                    child.stdout.close()
            selector.close()
    result.update(elapsed_seconds=round(time.monotonic() - start, 3), log_bytes=written,
                  console_sha256=sha256_file(output / 'console.log'),
                  cleanup=('owned group verified stopped; direct child reaped'
                           if result.get('group_cleanup_verified') and result['reaped']
                           else 'cleanup incomplete; inspect retained ownership and errors'))
    (output / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    return result


def probe(binary, elf, image, disc_root, hdd_root, settings_receipt, output, seconds=None, loopback_sockets=False, latest_frame=False, movies=False, *, full_intro=False):
    if type(full_intro) is not bool or (full_intro and (image != 'mage_g' or movies is not True)):
        raise ValueError('Full-intro mode requires explicit engine movies with no input')
    if type(movies) is not bool or (movies and image != 'mage_g'):
        raise ValueError('Movie probe mode requires an explicit engine selection')
    if full_intro:
        if seconds is not None and (type(seconds) not in (int, float) or seconds != 120):
            raise ValueError('Full-intro mode has a fixed 120-second deadline')
        seconds = 120
    else:
        seconds = 15 if seconds is None else seconds
        if (type(seconds) not in (int, float) or not math.isfinite(seconds) or not 1 <= seconds <= 60):
            raise ValueError('Ordinary offline probe deadline must be 1-60 seconds')
    binary, elf = binary.resolve(strict=True), elf.resolve(strict=True)
    disc_root, hdd_root = disc_root.resolve(strict=True), hdd_root.resolve(strict=True)
    identity = validate_inputs(binary, elf, image, disc_root, hdd_root, settings_receipt)
    if movies and identity.get('movie_playback_available') is not True:
        raise ValueError('Movie probe requires a verified movie_playback=true build receipt')
    identity.update(movies=movies, full_intro=full_intro)
    settings = identity['settings']['values']
    retained_inputs = {str(path): sha256_file(path) for path in
                       (binary, elf, binary.with_suffix('.receipt.json'), settings_receipt,
                        hdd_root / ARCHIVE, hdd_root / 'game/BCUS98110/PARAM.SFO',
                        data_path(get_target(TARGET).profile))}
    with ClosedLoopback(settings['MAPSServerTCPPort'], settings['MAPSServerUDPPort']) as held:
        identity['loopback_reservations'] = held.proof()
        identity['loopback_sockets'] = loopback_sockets
        identity['frame_capture_mode'] = 'periodic_latest' if latest_frame else 'first_nonblack'
        identity['network_scope'] = 'verified loopback settings; non-serving reservations; no OS egress sandbox'
        verify_hash(binary, identity['binary_sha256'])
        verify_hash(elf, identity['elf_sha256'])
        env = clean_environment(os.environ, disc_root, hdd_root, output.resolve(), loopback_sockets, image, latest_frame, movies)
        duration_options = {'max_seconds': 120} if full_intro else {}
        result = run_owned([str(binary), str(elf)], env, output, seconds, identity, **duration_options)
    result['reservations_released'] = True
    result['input_changes_after_run'] = [path for path, expected in retained_inputs.items()
                                         if not Path(path).is_file() or sha256_file(Path(path)) != expected]
    if result['input_changes_after_run']:
        result['errors'].append('Validated inputs changed during the bounded probe')
    (output / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', type=Path, required=True)
    parser.add_argument('--elf', type=Path, required=True)
    parser.add_argument('--image', choices=('EBOOT', 'mage_g'), default='EBOOT')
    parser.add_argument('--disc-root', type=Path, required=True)
    parser.add_argument('--hdd-root', type=Path, required=True)
    parser.add_argument('--settings-receipt', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True, help='fresh private ignored evidence directory')
    parser.add_argument('--seconds', type=int, help='ordinary deadline, default 15 and maximum 60; full-intro is fixed at 120')
    parser.add_argument('--latest-frame', action='store_true', help='overwrite the owned frame.ppm every 120 SDK capture calls instead of first-nonblack capture')
    parser.add_argument('--loopback-sockets', action='store_true', help='enable native host sockets only with the proven reserved loopback settings')
    parser.add_argument('--movies', action='store_true', help='enable the three movie switches together; requires mage_g and a verified movie_playback=true build receipt')
    parser.add_argument('--full-intro', action='store_true', help='fixed 120-second headless/no-input offline movie diagnostic; requires --image mage_g --movies')
    args = parser.parse_args()
    result = probe(args.binary, args.elf, args.image, args.disc_root, args.hdd_root,
                   args.settings_receipt, args.output, args.seconds, args.loopback_sockets, args.latest_frame, args.movies,
                   full_intro=args.full_intro)
    print(json.dumps({key: result[key] for key in ('pid', 'owned_process_group', 'exit_code', 'timed_out',
                                                  'log_limit_reached', 'reaped', 'elapsed_seconds', 'errors')}, indent=2))
    return 0 if result['exit_code'] == 0 and not result['errors'] and not result['timed_out'] and not result['log_limit_reached'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
