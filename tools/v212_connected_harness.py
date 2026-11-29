#!/usr/bin/env python3
"""Owner-GO-gated 2.12 launcher handoff to a visible native D1 engine.

The owner supplies full engine/character GO; auth-only launcher readiness is
insufficient. One 180-second/8MiB budget covers both owned process groups.
No network preflight, service activation, desktop events or identity inheritance.
"""
import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import re
import signal
import sys
import threading
import time
import uuid

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.handoff import GUEST_ENGINE_V212, checked_hash, provision_handoff, validate_mapping, regular_file
from tools.boot import classify_boot
from tools.prepare_inputs import ROOT, data_path, sha256_file
from tools.targets import get_target
from tools.v212_boot_probe import ARCHIVE, MAX_LOG_BYTES, TARGET, run_owned
from tools.v212_connected_probe import ACCOUNT, clean_environment
from tools.v212_interactive_harness import (BUTTONS, D1Channel, OskLifecycle, ensure_bundle, publish, read_json,
    rpc_request, sdk_clock_ms, supervise, validate_capability)
from tools.v212_session_probe import (_healthy, _pair_inputs, _read_readiness,
    _verify_inputs, read_request)
from tools.verified_spu_jobs import fresh_output
from tools.v212_wws_fence_profile import validate_capability as validate_fence_capability
from tools.v212_renderer_atomics import validate_capability as validate_renderer_atomic_capability

SCOPE = 'retail-v2.12-connected-character'
# Qualified separately from controller support: this guard must stop before HTTP DNS/connect.
HTTP_CAPTURE_SOURCES = {
    'libs/network/cellHttp.c': '25dafb747f67b53a6affd66aa0709ced5e3e5a3ea181bce7f29c3f32cf3636ca'}


def validate_http_capture_capability(runtime):
    sdk=Path(runtime['sdk_path'])
    for relative,digest in HTTP_CAPTURE_SOURCES.items():
        if not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest):
            raise ValueError('HTTP capture source capability is not qualified')
        try: checked_hash(sdk/relative,digest)
        except OSError as error:
            raise ValueError('Required HTTP capture source capability is missing: '+relative) from error
    return dict(mode='capture_only',source_sha256=dict(HTTP_CAPTURE_SOURCES),
        source_revision=runtime['sdk_revision'],stop_exit_code=85,
        environment='PS3RECOMP_HTTP_CAPTURE_ONLY=1',network_qualified=False)


def classify_runtime_capture(text, capture, *, expected_exit_codes=(0,)):
    """Separate known strict runtime halts from successful bounded cleanup.

    Outcome names follow boot.classify_boot. Only actual strict diagnostic
    prefixes classify an import/syscall/lift failure; ordinary unknown messages
    and nonhalting compatibility diagnostics do not establish a strict halt.
    """
    if not isinstance(text,str) or len(text.encode('utf-8')) > MAX_LOG_BYTES:
        raise ValueError('Runtime classification requires a bounded console')
    text=text.replace('\r\n','\n')
    if capture.get('exit_code')==85:
        marker=re.search(r'^\[cellHttp\] DIAGNOSTIC STOP before network(?: [^\r\n]*)?$',text,re.MULTILINE)
        if marker:
            return dict(outcome='http_endpoint_unqualified',acceptance_failure=True,acceptance_verified=False,
                exit_code=85,failure_detail=marker[0][:2048])
    markers=(
        ('unresolved_import',r'^\[hle\] UNRESOLVED NID 0x[0-9A-Fa-f]{8}\b[^\r\n]*; halting$'),
        ('unresolved_syscall',r'^\[ppu\] UNRESOLVED syscall [0-9]+ lr=0x[0-9A-Fa-f]+\b[^\r\n]*$'),
        ('unsupported_lift',r'^\[mag\] unsupported (?:lifted code|retail SPU )[^\r\n]*$'))
    for outcome,pattern in markers:
        match=re.search(pattern,text,re.MULTILINE)
        if match:
            return dict(outcome=outcome,acceptance_failure=True,acceptance_verified=False,
                exit_code=capture.get('exit_code'),failure_detail=match[0][:2048])
    code=capture.get('exit_code')
    planned=bool(capture.get('timed_out') or capture.get('cancel_requested'))
    base=classify_boot('',code,bool(capture.get('timed_out')))
    outcome='cancelled' if capture.get('cancel_requested') and not capture.get('timed_out') else base['outcome']
    failure=not planned and code is not None and code not in expected_exit_codes
    if failure and code in (86,87,88): outcome='strict_runtime_exit'
    return dict(outcome=outcome,acceptance_failure=failure,acceptance_verified=False,exit_code=code)


def native_input_observation(session,capture,lines):
    """Retain metadata from the exact owned D1 record; never authorize input."""
    record=dict(identity_verified=False,historical=True,live_proof=False,
        awaiting_native_osk_at_last_observation=None)
    lifecycle=OskLifecycle()
    for line in lines: lifecycle.observe(line)
    record['last_console_osk_ready_token']=lifecycle.ready_token
    try:
        if capture.get('ownership_verified') is not True:
            raise ValueError('Native process ownership was not verified')
        state=read_json(session['pad_file']+'.state',4096)
        channel=D1Channel(session['pad_file'],session['nonce'],capture['pid'],state.get('window_id'))
        channel._identity(state)
        for field in ('focused','osk_active','osk_focused'):
            if type(state.get(field)) is not bool: raise ValueError('Invalid native focus metadata')
        if type(state.get('focus_generation')) is not int or state['focus_generation']<=0:
            raise ValueError('Invalid native focus generation')
        for field in ('clock_ms','osk_token'):
            if type(state.get(field)) is not int or state[field]<0: raise ValueError('Invalid native state counter')
        age=sdk_clock_ms()-state['clock_ms']
        if age<0: raise ValueError('Native state has a foreign clock')
        retained={key:state[key] for key in ('pid','window_id','focus_generation','focused',
            'osk_active','osk_focused','osk_token','clock_ms')}
        # The worker has ended. Even a recent record is historical evidence,
        # never live focus/admission proof and never permission for another input.
        record.update(identity_verified=True,state=retained,age_ms=age,stale=age>250,
            last_observed_osk_active=state['osk_active'],
            awaiting_native_osk_at_last_observation=bool(state['osk_active'] and
                lifecycle.ready_token is not None and lifecycle.ready_token==state['osk_token']))
    except (OSError,ValueError,KeyError,TypeError) as error:
        record['observation_error']=type(error).__name__+': '+str(error)
    return record


@contextmanager
def launcher_signals(cancel):
    previous = {}
    if threading.current_thread() is threading.main_thread():
        for number in (signal.SIGTERM, signal.SIGINT):
            previous[number] = signal.signal(number, lambda number, frame: cancel.set())
    try:
        yield
    finally:
        for number, handler in previous.items(): signal.signal(number, handler)


def request(output, kind, *, button=None, reports=2, timeout_ms=1000):
    """Connected file-only companion; every action rechecks the current GO."""
    output = Path(output).resolve(strict=True)
    session = read_json(output/'session.json')
    if (session.get('offline') is not False or session.get('scope') != SCOPE or
            session.get('actor') != ACCOUNT or session.get('auth_only') is not False or session.get('image') != 'mage_g' or
            (output/'result.json').exists()):
        raise ValueError('No current owned full-GO connected engine session')
    for field in ('owner_readiness', 'mapping', 'handoff_request'):
        if (not isinstance(session.get(field+'_path'), str) or
                not isinstance(session.get(field+'_sha256'), str) or
                not re.fullmatch('[0-9a-f]{64}', session[field+'_sha256'])):
            raise ValueError('Connected session requires exact bound phase proof identities')
    for field, name in (('mapping','handoff-mapping.json'), ('handoff_request','handoff-request.json')):
        if Path(session[field+'_path']) != output/name:
            raise ValueError('Connected phase proofs belong to another run')
        checked_hash(Path(session[field+'_path']), session[field+'_sha256'])
    # Cleanup stays available after GO revocation; the supervisor still proves
    # exact nonce/PID/start/hash ownership before stopping its own process.
    if kind != 'stop':
        checked_hash(Path(session['owner_readiness_path']), session['owner_readiness_sha256'])
        _read_readiness(session['owner_readiness_path'])
    return rpc_request(output, kind, button=button, reports=reports, timeout_ms=timeout_ms, max_seconds=180)


def probe(launcher_binary, launcher_elf, engine_binary, engine_elf, disc_root, hdd_root,
          settings_receipt, readiness_path, output, seconds=180, movies=True,
          log_limit=MAX_LOG_BYTES, *, osk_initial_text=None, trace_renderer_producer_atomics=False):
    if (type(seconds) not in (int, float) or not math.isfinite(seconds) or not 1 <= seconds <= 180 or
            type(log_limit) is not int or not 1 <= log_limit <= MAX_LOG_BYTES or type(movies) is not bool):
        raise ValueError('Connected harness requires 1-180 seconds, bounded shared logs and explicit movies')
    if type(trace_renderer_producer_atomics) is not bool:
        raise ValueError('Connected renderer recording requires an explicit boolean selection')
    if osk_initial_text is not None and (not isinstance(osk_initial_text, str) or
            not re.fullmatch('[A-Za-z][A-Za-z0-9_-]{2,14}', osk_initial_text)):
        raise ValueError('Initial OSK test name must be 3-15 ASCII characters starting with a letter')
    readiness_path = Path(readiness_path).absolute()
    ready, ready_hash = _read_readiness(readiness_path)
    checked_hash(readiness_path, ready_hash)
    if sys.platform != 'darwin':
        raise ValueError('Connected native focus harness currently requires macOS')
    launcher, launcher_elf, engine, engine_elf, disc, hdd, settings = (
        Path(path).resolve(strict=True) for path in (launcher_binary, launcher_elf, engine_binary,
            engine_elf, disc_root, hdd_root, settings_receipt))
    output = Path(output).resolve()
    first_identity, second_identity, proof = _pair_inputs(
        launcher, launcher_elf, engine, engine_elf, disc, hdd, settings, ready, movies)
    first_http=validate_http_capture_capability(first_identity['runtime_validation'])
    second_http=validate_http_capture_capability(second_identity['runtime_validation'])
    first_identity=dict(first_identity,http_capture_only=True,http_capture_capability=first_http)
    second_identity=dict(second_identity,http_capture_only=True,http_capture_capability=second_http)
    capability = validate_capability(second_identity['runtime_validation'])
    fence_capability=validate_fence_capability(engine) if trace_renderer_producer_atomics else None
    atomic_capability=(validate_renderer_atomic_capability(engine,second_identity['runtime_validation'])
        if trace_renderer_producer_atomics else None)
    diagnostics=dict(trace_renderer_producer_atomics=trace_renderer_producer_atomics,
        trace_wws_fence=trace_renderer_producer_atomics,
        fence_implied_by_renderer_producer_atomics=trace_renderer_producer_atomics,
        wws_fence_observer=fence_capability,renderer_producer_atomic_observer=atomic_capability,
        diagnostic_limits=(dict(scope='engine_only',total_deadline_seconds=seconds,shared_log_limit=log_limit)
            if trace_renderer_producer_atomics else None))
    second_identity.update(diagnostics)
    mapping, handoff_env = provision_handoff(disc, output, engine, target=TARGET, hdd0_root=hdd)
    if (Path(mapping['elf']).resolve() != engine_elf or Path(mapping['launcher_elf']).resolve() != launcher_elf or
            mapping.get('target') != TARGET or mapping['guest_path'] != GUEST_ENGINE_V212 or
            not re.fullmatch('[0-9a-f]{32}', mapping['token']) or
            Path(mapping['request']) != output/'handoff-request.json'):
        raise ValueError('Handoff mapping differs from the selected canonical images')
    retained = {str(readiness_path): ready_hash, str(settings): proof['receipt_sha256'],
        str(hdd/ARCHIVE): proof['archive_sha256'],
        str(hdd/'game/BCUS98110/PARAM.SFO'): sha256_file(hdd/'game/BCUS98110/PARAM.SFO'),
        str(data_path(get_target(TARGET).profile)): first_identity['profile_sha256']}
    for identity, binary, elf in ((first_identity, launcher, launcher_elf), (second_identity, engine, engine_elf)):
        retained.update({str(binary): identity['binary_sha256'], str(elf): identity['elf_sha256'],
            str(binary.with_suffix('.receipt.json')): identity['build_receipt_sha256']})
        for relative,digest in identity['http_capture_capability']['source_sha256'].items():
            retained[str(Path(identity['runtime_validation']['sdk_path'])/relative)]=digest
    if atomic_capability:
        for relative,digest in atomic_capability['sdk_source_sha256'].items():
            retained[str(Path(second_identity['runtime_validation']['sdk_path'])/relative)]=digest
        for relative,digest in dict(fence_capability['source_sha256'],**atomic_capability['native_source_sha256']).items():
            retained[str(ROOT/relative)]=digest
    for relative, (digest, _) in get_target(TARGET).executables.items():
        retained[str(hdd/'game/BCUS98110/USRDIR'/relative)] = digest
    _verify_inputs(retained)
    fresh_output(output)
    mapping_path = output/'handoff-mapping.json'
    publish(mapping_path, (json.dumps(mapping, indent=2)+'\n').encode())
    retained[str(mapping_path)] = sha256_file(mapping_path)
    result = dict(diagnostics,target=TARGET, actor=ACCOUNT, auth_only=False, scope=SCOPE, movies=movies,
        http_capture_only=True,http_mode='capture_only',
        deadline_seconds=seconds, shared_log_limit=log_limit, owner_readiness=ready,
        owner_readiness_sha256=ready_hash, settings=proof, launcher_identity=first_identity,
        engine_identity=second_identity, launcher_spawn_requested=False, engine_process_started=False,
        errors=[], stop_reason=None, exit_code=None, log_bytes_total=0,
        acceptance_failure=False, acceptance_verified=False)
    started = time.monotonic()
    cancel = threading.Event()
    session = None
    try:
        with launcher_signals(cancel):
            launcher_out = output/'launcher'
            launcher_env = clean_environment(os.environ, disc, hdd, launcher_out)
            launcher_env.update(handoff_env)
            launcher_env['PS3RECOMP_HTTP_CAPTURE_ONLY']='1'
            first = run_owned([str(launcher), str(launcher_elf)], launcher_env, launcher_out,
                min(60, seconds), dict(first_identity, phase='launcher'), log_limit, cancel_event=cancel)
            result.update(launcher_capture=first, exit_code=first['exit_code'], log_bytes_total=first['log_bytes'])
            if cancel.is_set() or not _healthy(first):
                result['stop_reason'] = 'launcher_capture_stopped'
            elif first['exit_code'] != 90:
                result['stop_reason'] = 'launcher_exit_without_handoff'
            else:
                record, request_hash = read_request(mapping)
                retained[mapping['request']] = request_hash
                result.update(launcher_spawn_requested=True, handoff_request=record, handoff_request_sha256=request_hash)
                _verify_inputs(retained)
                _pair_inputs(launcher, launcher_elf, engine, engine_elf, disc, hdd, settings, ready, movies)
                validate_mapping(mapping)
                validate_capability(second_identity['runtime_validation'])
                validate_http_capture_capability(second_identity['runtime_validation'])
                if trace_renderer_producer_atomics:
                    if (validate_fence_capability(engine)!=fence_capability or
                            validate_renderer_atomic_capability(engine,second_identity['runtime_validation'])!=atomic_capability):
                        raise ValueError('Connected renderer diagnostic capability changed before engine launch')
                executable, bundle = ensure_bundle(engine, mapping['binary_sha256'])
                # The mapping and receipt keep the canonical artifact. Only the
                # exact verified bundle copy is substituted at the OS launch.
                checked_hash(executable, mapping['binary_sha256'])
                for path in (executable, executable.parents[1]/'Info.plist',
                             executable.parents[1]/'Resources/v212-probe-bundle.json'):
                    retained[str(path)] = sha256_file(path)
                remaining = seconds-(time.monotonic()-started)
                budget = log_limit-first['log_bytes']
                if cancel.is_set() or remaining < 1:
                    result['stop_reason'] = 'deadline_budget'
                elif budget < 1:
                    result['stop_reason'] = 'log_budget'
                else:
                    controls = output/'controls'; controls.mkdir(mode=0o700)
                    (controls/'replies').mkdir(mode=0o700)
                    pad = controls/'pad'; publish(pad, b'')
                    child_out = output/'engine'
                    session = dict(diagnostics,schema_version=1, target=TARGET, image='mage_g', offline=False,
                        scope=SCOPE, actor=ACCOUNT, auth_only=False, http_capture_only=True,
                        http_capture_capability=second_http,supervisor_pid=os.getpid(), nonce=uuid.uuid4().hex,
                        ownership=str(child_out/'ownership.json'), executable=str(executable), elf=str(engine_elf),
                        binary_sha256=second_identity['binary_sha256'], console=str(child_out/'console.log'),
                        pad_file=str(pad), osk_control_file=str(controls/'osk'),
                        deadline_ms=sdk_clock_ms()+int(remaining*1000), capability=capability,
                        owner_readiness_path=str(readiness_path), owner_readiness_sha256=ready_hash,
                        mapping_path=str(mapping_path), mapping_sha256=retained[str(mapping_path)],
                        handoff_request_path=mapping['request'], handoff_request_sha256=request_hash)
                    publish(output/'session.json', (json.dumps(session, indent=2)+'\n').encode())
                    retained[str(output/'session.json')] = sha256_file(output/'session.json')
                    engine_identity = dict(second_identity, phase='engine', actor=ACCOUNT, account_name=ACCOUNT,
                        auth_only=False, movies=movies, bundle=bundle, interactive_harness=capability,
                        interactive_nonce=session['nonce'], owner_readiness=ready,
                        owner_readiness_sha256=ready_hash, settings=proof)
                    # Build from the clean connected context; never reuse the
                    # launcher's handoff/argv or the offline harness's actor.
                    engine_env = clean_environment(os.environ, disc, hdd, child_out, image='mage_g', movies=movies)
                    engine_env['PS3RECOMP_HTTP_CAPTURE_ONLY']='1'
                    if trace_renderer_producer_atomics:
                        engine_env.update(MAG_V212_WWS_FENCE_TRACE='1',MAG_V212_RENDERER_PRODUCER_ATOMICS='1')
                    engine_env.pop('PS3RECOMP_METAL_HEADLESS', None)
                    engine_env.pop('SDL_VIDEODRIVER', None)
                    engine_env['PS3RECOMP_METAL_FRAME_DUMP_FIRST_NONBLACK'] = '0'
                    engine_env.update(PAD_FILE_PROTOCOL='D1', PAD_FILE_REQUIRE_FOCUS='1',
                        PAD_FILE_ANALOG_NONCE=session['nonce'], PAD_FILE=str(pad),
                        OSK_NATIVE_CONTROL_FILE=session['osk_control_file'])
                    if osk_initial_text is not None:
                        engine_env['PS3RECOMP_OSK_INITIAL_TEXT'] = osk_initial_text
                        engine_identity['osk_initial_text'] = osk_initial_text
                    _verify_inputs(retained)
                    remaining = seconds-(time.monotonic()-started)
                    if cancel.is_set() or remaining < 1:
                        result['stop_reason'] = 'deadline_budget'
                    else:
                        child = supervise([str(executable), mapping['elf']], engine_env, child_out,
                            remaining, engine_identity, session, max_seconds=180, log_limit=budget)
                        result.update(engine_process_started=child.get('ownership_verified') is True,
                            engine_capture=child, exit_code=child.get('exit_code'),
                            log_bytes_total=first['log_bytes']+child.get('log_bytes', 0))
                        if not _healthy(child): result['stop_reason'] = 'engine_capture_stopped'
    except (OSError, ValueError, KeyError) as error:
        result['errors'].append(type(error).__name__+': '+str(error))
        result['stop_reason'] = 'handoff_rejected'
    finally:
        result['elapsed_seconds'] = round(time.monotonic()-started, 3)
        phase='engine' if 'engine_capture' in result else 'launcher'
        capture=result.get(phase+'_capture')
        if capture is not None:
            try:
                with regular_file(output/phase/'console.log') as stream:
                    raw=stream.read(MAX_LOG_BYTES+1)
                if len(raw)>MAX_LOG_BYTES: raise ValueError('Console exceeds runtime classification budget')
                text=raw.decode('utf-8',errors='replace')
                outcome=classify_runtime_capture(text,capture,
                    expected_exit_codes=(0,) if phase=='engine' else (0,90))
                result['functional_outcome']=dict(outcome,phase=phase)
                result['acceptance_failure']=outcome['acceptance_failure']
                if outcome['acceptance_failure']:
                    result['errors'].append(phase+' runtime failure: '+outcome['outcome']+
                        ' (exit '+str(capture.get('exit_code'))+')')
                    if result['stop_reason'] in (None,'launcher_exit_without_handoff','engine_capture_stopped'):
                        result['stop_reason']=outcome['outcome']
                if phase=='engine' and session is not None:
                    result['native_input_observation']=native_input_observation(session,capture,text.splitlines())
            except (OSError,ValueError) as error:
                result['errors'].append('Runtime report: '+type(error).__name__+': '+str(error))
        changed = []
        for path, digest in retained.items():
            try: checked_hash(Path(path), digest)
            except (OSError, ValueError): changed.append(path)
        result['input_changes_after_run'] = changed
        if changed: result['errors'].append('Validated connected session inputs or owner GO changed during the run')
        (output/'result.json').write_text(json.dumps(result, indent=2)+'\n')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='kind', required=True)
    launch = commands.add_parser('run')
    for name in ('launcher-binary','launcher-elf','engine-binary','engine-elf','disc-root',
                 'hdd-root','settings-receipt','owner-readiness','output'):
        launch.add_argument('--'+name, type=Path, required=True)
    launch.add_argument('--seconds', type=float, default=180)
    launch.add_argument('--no-movies', action='store_true')
    launch.add_argument('--osk-initial-text')
    launch.add_argument('--trace-renderer-producer-atomics',action='store_true',
        help='engine-only qualified recorder and implied fence trace within the shared 180-second/8MiB budget')
    for kind in ('status','press','osk-confirm','stop'):
        command = commands.add_parser(kind)
        command.add_argument('--output', type=Path, required=True)
        if kind == 'press':
            command.add_argument('--button', choices=tuple(BUTTONS), required=True)
            command.add_argument('--reports', type=int, default=2)
            command.add_argument('--timeout-ms', type=int, default=1000)
    args = parser.parse_args()
    try:
        if args.kind == 'run':
            result = probe(args.launcher_binary,args.launcher_elf,args.engine_binary,args.engine_elf,
                args.disc_root,args.hdd_root,args.settings_receipt,args.owner_readiness,args.output,
                args.seconds,movies=not args.no_movies,osk_initial_text=args.osk_initial_text,
                trace_renderer_producer_atomics=args.trace_renderer_producer_atomics)
            child = result.get('engine_capture', {})
            success = child.get('reaped') and child.get('group_cleanup_verified') and not result['errors'] and not result.get('acceptance_failure')
        else:
            result = request(args.output,args.kind,button=getattr(args,'button',None),
                reports=getattr(args,'reports',2),timeout_ms=getattr(args,'timeout_ms',1000))
            success = result.get('ok') is True
        print(json.dumps(result, indent=2))
        return 0 if success else 1
    except (OSError,ValueError,KeyError) as error:
        print(json.dumps(dict(ok=False,error=str(error))))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
