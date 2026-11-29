#!/usr/bin/env python3
"""Owner-GO-gated 2.12 launcher handoff to a visible native D1 engine.

The owner supplies full engine/character GO; auth-only launcher readiness is
insufficient. The default180-second/8MiB budget covers both owned groups; explicit owner-bound functional sessions may select up to360 seconds.
No network preflight, service activation, desktop events or identity inheritance.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime,timezone
import json
import ipaddress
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
from tools.v212_gcm_ref_profile import validate_capability as validate_gcm_ref_capability

from tools.v212_player_environment import capability as player_capability, environment as player_environment

SCOPE = 'retail-v2.12-connected-character'
# Qualified separately from controller support: this guard must stop before HTTP DNS/connect.
HTTP_CAPTURE_SOURCES = {
    'libs/network/cellHttp.c': '25dafb747f67b53a6affd66aa0709ced5e3e5a3ea181bce7f29c3f32cf3636ca'}


# Exact published SDK semantic component; the whole runtime remains independently validated.
HTTP_LOCAL_SOURCES = {
    'libs/network/cellHttp.c':'b2605fea5a852dab2cebe923ba63e95b064b7b3d8ddefd88015024b62f582211',
    'libs/network/cellHttp_local_policy.h':'056ea2c74dafb0d64104c051b3798936995ffcb5d914020420d9ed9808e09070',
    'libs/network/cellHttpUtil.c':'234e6623bcac24a22525cdb2e643b057b2d4eebeb301cd874fe39e44f6042ed6'}
HTTP_LOCAL_COMPONENT = dict(source_pr='https://github.com/tekulvw/ps3recomp/pull/202',
    source_revision='20b5d47b7bedfacaad24aa2cd6612abe40e4d4e7',policy_version=1)


# Existing SDK scalar-store implementation, qualified independently of the
# whole runtime candidate. Zero selects the ordinary path without a watch EA.
PPU_STORE_FALLBACK_SOURCES={
    'runtime/ppu/ppu_loader.cpp':'b873b7feec07b5fea28dce3458fd1b93e78cd8647b9dfd766221269364047fc3',
    'runtime/ppu/ppu_memory.h':'bf017906e7e87af21685a8392299f08a54ed8e138e817f96dbbf3b88b94b92fb'}


def validate_ppu_store_fallback_capability(runtime):
    sdk=Path(runtime['sdk_path'])
    for relative,digest in PPU_STORE_FALLBACK_SOURCES.items():
        try: checked_hash(sdk/relative,digest)
        except OSError as error:
            raise ValueError('Required ordinary PPU store source is missing: '+relative) from error
    if not PPU_STORE_FALLBACK_SOURCES:raise ValueError('Ordinary PPU store sources are not qualified')
    return dict(mode='ppu_store_fallback',environment={'PPU_WWATCH':'0'},scope='engine_only',
        source_sha256=dict(PPU_STORE_FALLBACK_SOURCES),source_revision=runtime['sdk_revision'],
        component=dict(source_pr='https://github.com/tekulvw/ps3recomp/pull/201',
            source_revision='e47861c2171d6803ca675a1cf6deb88ddf697d2e'),
        watched_address=None,target_logging=False,guest_value_override=False,
        page_guards=False,coherence_scheme_changed=False,
        path='ordinary scalar vm_write accessors; inline bypass disabled where gated; raw vector stores unchanged',
        limits='Existing slow diagnostic checks change timing; no fault or freeze-causality proof; selected connected total/8MiB limit')


LONG_RUN_QUIET_SOURCES={
    'runtime/ps3_log.h':'83b730c74756735380481ee825f94a858e2e2abf1417bd41aac33c1b621c60fe',
    'runtime/syscalls/sys_event.c':'3c2e81cf765145b95f7918487677dd10817e1c02ec3b902c93e70dd785d5f631',
    'runtime/spu/spu_workload.c':'3b5eb3b7b8f09e834c9811e9ae4e2ab2f8ef5414867f97a3fc7783a9f2178880'}


def validate_long_run_quiet_capability(runtime):
    sdk=Path(runtime['sdk_path'])
    if not LONG_RUN_QUIET_SOURCES:raise ValueError('Quiet logging sources are not qualified')
    for relative,digest in LONG_RUN_QUIET_SOURCES.items():
        try:checked_hash(sdk/relative,digest)
        except OSError as error:raise ValueError('Required quiet logging source is missing: '+relative) from error
    return dict(environment={'PS3_VERBOSE':'0'},source_sha256=dict(LONG_RUN_QUIET_SOURCES),
        source_revision=runtime['sdk_revision'],scope='engine_only',
        coverage='logging gate and dominant event/SPU reporters; whole SDK authority independently validates other callers',
        strict_failures_retained=True,network_outcomes_retained=True,simulation_operations_changed=False)


def validate_functional_budget(seconds,ready,*,starting=True):
    if type(seconds) not in (int,float) or not math.isfinite(seconds) or not 1<=seconds<=360:
        raise ValueError('Connected total must be finite and bounded by360 seconds')
    result=dict(selected_seconds=seconds,maximum_total_seconds=180,shared_log_bytes=MAX_LOG_BYTES,
        quiet_high_volume_logs=False)
    if seconds<=180:return result
    if (type(ready.get('max_total_seconds')) not in (int,float) or
            ready['max_total_seconds']!=seconds or ready.get('single_run') is not True or
            type(ready.get('shared_client_log_bytes')) is not int or ready['shared_client_log_bytes']!=MAX_LOG_BYTES):
        raise ValueError('Extended functional budget must exactly match fresh owner GO and shared logs')
    try:
        issued,latest,expiry=(datetime.fromisoformat(ready[key]) for key in
            ('issued_at_utc','latest_start_utc','capture_expires_at_utc'))
        if any(t.tzinfo is None for t in (issued,latest,expiry)):raise ValueError('timezone required')
    except (KeyError,TypeError,ValueError) as error:
        raise ValueError('Extended functional GO requires explicit UTC start/capture windows') from error
    now=datetime.now(timezone.utc)
    if (not issued<=latest or (expiry-latest).total_seconds()<seconds+10 or
            now>=expiry or (starting and not issued<=now<=latest)):
        raise ValueError('Extended functional GO is expired or lacks full start/run/cleanup coverage')
    return dict(result,maximum_total_seconds=360,quiet_high_volume_logs=True,capture_cleanup_margin_seconds=10,
        owner_capture_expires_at_utc=ready['capture_expires_at_utc'])


def _http_sources(runtime, sources):
    if not sources: raise ValueError('HTTP source capability is not qualified')
    sdk=Path(runtime['sdk_path'])
    for relative,digest in sources.items():
        if not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest):
            raise ValueError('HTTP source capability is not qualified')
        try: checked_hash(sdk/relative,digest)
        except OSError as error: raise ValueError('Required HTTP source capability is missing: '+relative) from error
    return dict(sources)


def validate_http_capture_capability(runtime):
    # The new local-policy component preserves exact capture1 precedence. All
    # three production files must match even when only capture mode is selected.
    for sources in (HTTP_CAPTURE_SOURCES, HTTP_LOCAL_SOURCES):
        try: qualified=_http_sources(runtime,sources)
        except ValueError: continue
        return dict(mode='capture_only',source_sha256=qualified,
            source_revision=runtime['sdk_revision'],stop_exit_code=85,
            environment='PS3RECOMP_HTTP_CAPTURE_ONLY=1',network_qualified=False,
            local_policy_component=dict(HTTP_LOCAL_COMPONENT) if sources is HTTP_LOCAL_SOURCES else None)
    raise ValueError('Required HTTP capture source capability is missing or changed')


def validate_http_local_route(route):
    if not isinstance(route,dict) or set(route)!={'method','scheme','host','port','path'}:
        raise ValueError('Local news HTTP requires an explicit complete owner route')
    if route['method']!='GET' or route['scheme']!='http':
        raise ValueError('Local news HTTP requires GET over http')
    try: address=ipaddress.IPv4Address(route['host'])
    except (ipaddress.AddressValueError,TypeError) as error:
        raise ValueError('Local news HTTP requires a canonical private IPv4 literal') from error
    if (str(address)!=route['host'] or not any(address in ipaddress.IPv4Network(network)
            for network in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','127.0.0.0/8'))):
        raise ValueError('Local news HTTP requires RFC1918 or loopback IPv4')
    if type(route['port']) is not int or not 1<=route['port']<=65535:
        raise ValueError('Local news HTTP requires a canonical integer port')
    path=route['path']
    if (not isinstance(path,str) or not path.startswith('/') or not path.endswith('/index.xml') or
            any(ord(c)<33 or ord(c)>126 or c in '?#\\' for c in path)):
        raise ValueError('Local news HTTP requires an exact news path without query or fragment')
    return dict(route)


def validate_http_local_capability(runtime,route):
    qualified=_http_sources(runtime,HTTP_LOCAL_SOURCES)
    return dict(mode='local_route_only',source_sha256=qualified,
        source_revision=runtime['sdk_revision'],component=dict(HTTP_LOCAL_COMPONENT),route=validate_http_local_route(route),
        stop_exit_code=85,parse_uri_fragment_error=0x80711005,
        dns=False,request_body_bytes=0,redirects=False)


def validate_prepared_news(hdd,settings,receipt):
    try:
        from tools.v212_news_bootstrap import validate_prepared_news as validate
    except ImportError as error:
        raise ValueError('Prepared news validator is unavailable') from error
    return validate(hdd,settings,receipt)


def _local_news_inputs(hdd,settings,receipt,ready):
    route=validate_http_local_route(ready.get('http_local_route'))
    proof=validate_prepared_news(hdd,settings,receipt)
    if proof.get('http_route')!=route:
        raise ValueError('Prepared NewsURL differs from the explicit owner HTTP route')
    return route,proof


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
    budget=session.get('functional_budget_seconds',180)
    if type(budget) not in (int,float) or not math.isfinite(budget) or not 1<=budget<=360:
        raise ValueError('Connected companion budget is invalid')
    if budget>180 and kind!='stop':
        ready,_=_read_readiness(session['owner_readiness_path'])
        validate_functional_budget(budget,ready,starting=False)
    return rpc_request(output, kind, button=button, reports=reports, timeout_ms=timeout_ms,
        max_seconds=360 if budget>180 else 180)


def probe(launcher_binary, launcher_elf, engine_binary, engine_elf, disc_root, hdd_root,
          settings_receipt, readiness_path, output, seconds=180, movies=True,
          log_limit=MAX_LOG_BYTES, *, osk_initial_text=None, trace_renderer_producer_atomics=False,
          local_news_http=False, news_receipt=None, trace_gcm_ref_wait=False, ppu_store_fallback=False, player_baseline=False):
    if (type(seconds) not in (int, float) or not math.isfinite(seconds) or not 1 <= seconds <= 360 or
            type(log_limit) is not int or not 1 <= log_limit <= MAX_LOG_BYTES or type(movies) is not bool):
        raise ValueError('Connected harness requires 1-360 seconds, bounded shared logs and explicit movies')
    if type(player_baseline) is not bool or (player_baseline and (not movies or trace_renderer_producer_atomics or trace_gcm_ref_wait or ppu_store_fallback)):
        raise ValueError('Player baseline excludes diagnostic observer/store/movie overrides')
    if type(local_news_http) is not bool or (local_news_http != (news_receipt is not None)):
        raise ValueError('Local news HTTP requires explicit selection and its prepared news receipt')
    if type(ppu_store_fallback) is not bool:
        raise ValueError('Connected ordinary PPU store selection requires an explicit boolean')
    if type(trace_gcm_ref_wait) is not bool:
        raise ValueError('Connected GCM reference observer requires an explicit boolean selection')
    if type(trace_renderer_producer_atomics) is not bool:
        raise ValueError('Connected renderer recording requires an explicit boolean selection')
    if osk_initial_text is not None and (not isinstance(osk_initial_text, str) or
            not re.fullmatch('[A-Za-z][A-Za-z0-9_-]{2,14}', osk_initial_text)):
        raise ValueError('Initial OSK test name must be 3-15 ASCII characters starting with a letter')
    readiness_path = Path(readiness_path).absolute()
    ready, ready_hash = _read_readiness(readiness_path)
    checked_hash(readiness_path, ready_hash)
    functional_budget=validate_functional_budget(seconds,ready)
    long_run=seconds>180
    if sys.platform != 'darwin':
        raise ValueError('Connected native focus harness currently requires macOS')
    launcher, launcher_elf, engine, engine_elf, disc, hdd, settings = (
        Path(path).resolve(strict=True) for path in (launcher_binary, launcher_elf, engine_binary,
            engine_elf, disc_root, hdd_root, settings_receipt))
    output = Path(output).resolve()
    first_identity, second_identity, proof = _pair_inputs(
        launcher, launcher_elf, engine, engine_elf, disc, hdd, settings, ready, movies)
    first_http=validate_http_capture_capability(first_identity['runtime_validation'])
    route=news_proof=None
    if local_news_http:
        news_receipt=Path(news_receipt).resolve(strict=True)
        route,news_proof=_local_news_inputs(hdd,settings,news_receipt,ready)
        second_http=validate_http_local_capability(second_identity['runtime_validation'],route)
    else:
        second_http=validate_http_capture_capability(second_identity['runtime_validation'])
    first_identity=dict(first_identity,http_capture_only=True,http_capture_capability=first_http)
    second_identity=dict(second_identity,http_capture_only=not local_news_http,http_capture_capability=second_http)
    capability = validate_capability(second_identity['runtime_validation'])
    fence_capability=validate_fence_capability(engine) if trace_renderer_producer_atomics else None
    atomic_capability=(validate_renderer_atomic_capability(engine,second_identity['runtime_validation'])
        if trace_renderer_producer_atomics else None)
    ref_capability=(validate_gcm_ref_capability(engine,second_identity['runtime_validation'])
        if trace_gcm_ref_wait else None)
    store_capability=(validate_ppu_store_fallback_capability(second_identity['runtime_validation'])
        if ppu_store_fallback else None)
    quiet_capability=(validate_long_run_quiet_capability(second_identity['runtime_validation']) if long_run and not player_baseline else None)
    baseline=player_capability(launcher,engine) if player_baseline else None
    player_records=dict(launcher=dict(movie_playback=first_identity.get('movie_playback_available') is True),
        engine=dict(movie_playback=second_identity.get('movie_playback_available') is True))
    diagnostics=dict(player_baseline=player_baseline,player_baseline_capability=baseline,functional_budget_seconds=seconds,functional_budget=functional_budget,
        quiet_high_volume_capability=quiet_capability,ppu_store_fallback=ppu_store_fallback,ppu_store_fallback_capability=store_capability,
        trace_gcm_ref_wait=trace_gcm_ref_wait,gcm_ref_observer=ref_capability,
        trace_renderer_producer_atomics=trace_renderer_producer_atomics,
        trace_wws_fence=trace_renderer_producer_atomics,
        fence_implied_by_renderer_producer_atomics=trace_renderer_producer_atomics,
        wws_fence_observer=fence_capability,renderer_producer_atomic_observer=atomic_capability,
        diagnostic_limits=(dict(scope='engine_only',total_deadline_seconds=seconds,shared_log_limit=log_limit)
            if (trace_renderer_producer_atomics or trace_gcm_ref_wait or ppu_store_fallback) else None))
    http_policy=dict(local_news_http=local_news_http,http_mode='local_news_only' if local_news_http else 'capture_only',
        http_capture_only=not local_news_http,http_capture_only_by_phase=dict(launcher=True,engine=not local_news_http),
        http_local_route=route,prepared_news=news_proof)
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
    if news_proof:
        retained[str(news_receipt)]=news_proof['news_receipt_sha256']
    if baseline:
        for relative,digest in baseline['source_sha256'].items():retained[str(ROOT/relative)]=digest
    if quiet_capability:
        for relative,digest in quiet_capability['source_sha256'].items():
            retained[str(Path(second_identity['runtime_validation']['sdk_path'])/relative)]=digest
    if store_capability:
        for relative,digest in store_capability['source_sha256'].items():
            retained[str(Path(second_identity['runtime_validation']['sdk_path'])/relative)]=digest
    if ref_capability:
        for relative,digest in ref_capability['sdk_source_sha256'].items():
            retained[str(Path(second_identity['runtime_validation']['sdk_path'])/relative)]=digest
        for relative,digest in ref_capability['native_source_sha256'].items():
            retained[str(ROOT/relative)]=digest
    if atomic_capability:
        for relative,digest in atomic_capability['sdk_source_sha256'].items():
            retained[str(Path(second_identity['runtime_validation']['sdk_path'])/relative)]=digest
        for relative,digest in dict(fence_capability['source_sha256'],**atomic_capability['native_source_sha256']).items():
            retained[str(ROOT/relative)]=digest
    for relative, (digest, _) in get_target(TARGET).executables.items():
        retained[str(hdd/'game/BCUS98110/USRDIR'/relative)] = digest
    _verify_inputs(retained)
    fresh_output(output)
    userdata=output/'userdata'
    if player_baseline:(userdata/'home/gamedata').mkdir(parents=True,mode=0o700)
    mapping_path = output/'handoff-mapping.json'
    publish(mapping_path, (json.dumps(mapping, indent=2)+'\n').encode())
    retained[str(mapping_path)] = sha256_file(mapping_path)
    result = dict(diagnostics,**http_policy,target=TARGET, actor=ACCOUNT, auth_only=False, scope=SCOPE, movies=movies,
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
            launcher_env = (player_environment(disc,hdd,launcher_out,userdata,image='EBOOT',records=player_records)
                if player_baseline else clean_environment(os.environ, disc, hdd, launcher_out))
            launcher_env.update(handoff_env)
            launcher_env['PS3RECOMP_HTTP_CAPTURE_ONLY']='1'
            if long_run:
                checked_hash(readiness_path,ready_hash)
                validate_functional_budget(seconds,ready)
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
                if local_news_http:
                    if (_local_news_inputs(hdd,settings,news_receipt,ready)!=(route,news_proof) or
                            validate_http_local_capability(second_identity['runtime_validation'],route)!=second_http):
                        raise ValueError('Local news HTTP qualification changed before engine launch')
                else:
                    validate_http_capture_capability(second_identity['runtime_validation'])
                if trace_renderer_producer_atomics:
                    if (validate_fence_capability(engine)!=fence_capability or
                            validate_renderer_atomic_capability(engine,second_identity['runtime_validation'])!=atomic_capability):
                        raise ValueError('Connected renderer diagnostic capability changed before engine launch')
                if trace_gcm_ref_wait:
                    if validate_gcm_ref_capability(engine,second_identity['runtime_validation'])!=ref_capability:
                        raise ValueError('Connected GCM query capability changed before engine launch')
                if ppu_store_fallback:
                    if validate_ppu_store_fallback_capability(second_identity['runtime_validation'])!=store_capability:
                        raise ValueError('Ordinary PPU store qualification changed before engine launch')
                if long_run:
                    validate_functional_budget(seconds,ready,starting=False)
                    if not player_baseline and validate_long_run_quiet_capability(second_identity['runtime_validation'])!=quiet_capability:
                        raise ValueError('Quiet logging qualification changed before engine launch')
                if player_baseline and player_capability(launcher,engine)!=baseline:
                    raise ValueError('Player baseline receipts changed before engine launch')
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
                    session = dict(diagnostics,**http_policy,schema_version=1, target=TARGET, image='mage_g', offline=False,
                        scope=SCOPE, actor=ACCOUNT, auth_only=False,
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
                    engine_identity = dict(second_identity, scope=SCOPE,phase='engine', actor=ACCOUNT, account_name=ACCOUNT,
                        auth_only=False, movies=movies, bundle=bundle, interactive_harness=capability,
                        interactive_nonce=session['nonce'], owner_readiness=ready,
                        owner_readiness_sha256=ready_hash, settings=proof)
                    # Build from the clean connected context; never reuse the
                    # launcher's handoff/argv or the offline harness's actor.
                    engine_env = (player_environment(disc,hdd,child_out,userdata,image='mage_g',records=player_records)
                        if player_baseline else clean_environment(os.environ, disc, hdd, child_out, image='mage_g', movies=movies))
                    if long_run and not player_baseline:engine_env['PS3_VERBOSE']='0'
                    engine_env['PS3RECOMP_HTTP_CAPTURE_ONLY']='0' if local_news_http else '1'
                    if local_news_http:
                        engine_env.update(PS3RECOMP_HTTP_LOCAL_ONLY='1',PS3RECOMP_HTTP_LOCAL_METHOD=route['method'],
                            PS3RECOMP_HTTP_LOCAL_HOST=route['host'],PS3RECOMP_HTTP_LOCAL_PORT=str(route['port']),
                            PS3RECOMP_HTTP_LOCAL_PATH=route['path'])
                    if trace_renderer_producer_atomics:
                        engine_env.update(MAG_V212_WWS_FENCE_TRACE='1',MAG_V212_RENDERER_PRODUCER_ATOMICS='1')
                    if trace_gcm_ref_wait:
                        engine_env['MAG_V212_GCM_REF_TRACE']='1'
                    if ppu_store_fallback:
                        engine_env['PPU_WWATCH']='0'
                    engine_env.pop('PS3RECOMP_METAL_HEADLESS', None)
                    engine_env.pop('SDL_VIDEODRIVER', None)
                    if not player_baseline:engine_env['PS3RECOMP_METAL_FRAME_DUMP_FIRST_NONBLACK'] = '0'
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
                            remaining, engine_identity, session, max_seconds=360 if long_run else 180, log_limit=budget)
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
    launch.add_argument('--seconds', type=float, default=180,help='default180; explicit owner-bound functional total up to360 seconds')
    launch.add_argument('--no-movies', action='store_true')
    launch.add_argument('--player-baseline',action='store_true',help='shared compiled player defaults and receipt-selected movies; no diagnostic rendering/store overrides')
    launch.add_argument('--osk-initial-text')
    launch.add_argument('--local-news-http',action='store_true',help='allow only the new owner-approved prepared news route in the engine')
    launch.add_argument('--news-receipt',type=Path,help='guarded prepared news/settings-chain receipt required by --local-news-http')
    launch.add_argument('--ppu-store-fallback',action='store_true',
        help='engine-only qualified ordinary scalar-store path without a watched address; explicit functional compatibility mode')
    launch.add_argument('--trace-gcm-ref-wait',action='store_true',
        help='engine-only bounded read-only GCM reference wait TRY snapshots; no FIFO progress changes')
    launch.add_argument('--trace-renderer-producer-atomics',action='store_true',
        help='engine-only qualified recorder and implied fence trace within the selected shared functional total/8MiB budget')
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
                trace_renderer_producer_atomics=args.trace_renderer_producer_atomics,trace_gcm_ref_wait=args.trace_gcm_ref_wait,ppu_store_fallback=args.ppu_store_fallback,
                local_news_http=args.local_news_http,news_receipt=args.news_receipt,player_baseline=args.player_baseline)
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
