#!/usr/bin/env python3
"""Exact, bounded 2.12 launcher-to-engine headless session supervisor.

Requires a separate owner GO record: the normal source440/image/data/pod/service
contract plus auth_only=false, engine=true, character_actions=true and actor
v212probe. The auth-only launcher runner cannot select this scope. No network
preflight, service activation, input injection or implicit identity inheritance.
All requests, mappings, traces and results remain in fresh private evidence.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import time

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.handoff import (GUEST_ENGINE_V212, checked_hash, provision_handoff,
                          regular_file, validate_mapping)
from tools.prepare_inputs import data_path, sha256_file
from tools.targets import get_target
from tools.v212_boot_probe import ARCHIVE, MAX_LOG_BYTES, TARGET, run_owned, validate_build_inputs
from tools.v212_connected_probe import (ACCOUNT, _unique_object, clean_environment,
    validate_readiness_record, validate_settings)
from tools.verified_spu_jobs import fresh_output


def _read_readiness(path):
    with regular_file(Path(path)) as stream:
        payload = stream.read(65537)
    if len(payload) > 65536:
        raise ValueError('Session readiness exceeds its bounded size')
    record = json.loads(payload, object_pairs_hook=_unique_object)
    validate_readiness_record(record, auth_only=False)
    for field in ('engine', 'character_actions'):
        if record.get(field) is not True:
            raise ValueError('Session readiness requires explicit GO: '+field)
    if record.get('actor') != ACCOUNT:
        raise ValueError('Session readiness names another actor')
    return record, hashlib.sha256(payload).hexdigest()


def load_readiness(path):
    return _read_readiness(path)[0]


def read_request(mapping):
    with regular_file(Path(mapping['request'])) as stream:
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise ValueError('Handoff request exceeds its bounded size')
    record = json.loads(raw, object_pairs_hook=_unique_object)
    expected = dict(version=1, token=mapping['token'], guest_path=GUEST_ENGINE_V212, kind='mage_g')
    if not isinstance(record, dict) or type(record.get('version')) is not int or record != expected:
        raise ValueError('Handoff request identity or contract mismatch')
    return record, hashlib.sha256(raw).hexdigest()


def _pair_inputs(launcher, launcher_elf, engine, engine_elf, disc, hdd, settings, ready, movies):
    first = validate_build_inputs(launcher, launcher_elf, 'EBOOT', disc, hdd)
    second = validate_build_inputs(engine, engine_elf, 'mage_g', disc, hdd)
    proof = validate_settings(hdd, settings, ready['endpoint']['host'])
    if proof['values'].get('PlayerName') != ACCOUNT:
        raise ValueError('A fresh engine session requires the qualified character PlayerName')
    if movies and second.get('movie_playback_available') is not True:
        raise ValueError('Session movies require a verified engine movie_playback=true receipt')
    return first, second, proof


def _verify_inputs(retained):
    for path, digest in retained.items():
        checked_hash(Path(path), digest)


def _healthy(capture):
    return (capture.get('ownership_verified') is True and capture.get('reaped') is True and
            capture.get('group_cleanup_verified') is True and not capture.get('errors') and
            not capture.get('timed_out') and not capture.get('log_limit_reached'))


def probe(launcher_binary, launcher_elf, engine_binary, engine_elf, disc_root, hdd_root,
          settings_receipt, readiness_path, output, seconds=60, movies=False, log_limit=MAX_LOG_BYTES):
    if (type(seconds) not in (int, float) or not math.isfinite(seconds) or not 1 <= seconds <= 60 or
            type(log_limit) is not int or not 1 <= log_limit <= MAX_LOG_BYTES or type(movies) is not bool):
        raise ValueError('Session requires 1-60 seconds, bounded shared logs and an explicit movie mode')
    readiness_path = Path(readiness_path)
    ready, ready_hash = _read_readiness(readiness_path)
    checked_hash(readiness_path, ready_hash)
    launcher, launcher_elf, engine, engine_elf, disc, hdd, settings = (
        Path(path).resolve(strict=True) for path in (launcher_binary, launcher_elf, engine_binary,
            engine_elf, disc_root, hdd_root, settings_receipt))
    output = Path(output).resolve()
    first_identity, second_identity, proof = _pair_inputs(
        launcher, launcher_elf, engine, engine_elf, disc, hdd, settings, ready, movies)
    mapping, handoff_env = provision_handoff(disc, output, engine, target=TARGET, hdd0_root=hdd)
    if (Path(mapping['elf']).resolve() != engine_elf or
            Path(mapping['launcher_elf']).resolve() != launcher_elf or
            mapping.get('target') != TARGET or mapping['guest_path'] != GUEST_ENGINE_V212 or
            not re.fullmatch('[0-9a-f]{32}', mapping['token']) or
            Path(mapping['request']) != output/'handoff-request.json'):
        raise ValueError('Prepared handoff mapping differs from the exact selected session inputs')
    retained = {str(readiness_path): ready_hash, str(settings): proof['receipt_sha256'],
        str(hdd/ARCHIVE): proof['archive_sha256'],
        str(hdd/'game/BCUS98110/PARAM.SFO'): sha256_file(hdd/'game/BCUS98110/PARAM.SFO'),
        str(data_path(get_target(TARGET).profile)): first_identity['profile_sha256']}
    for identity, binary, elf in ((first_identity, launcher, launcher_elf), (second_identity, engine, engine_elf)):
        retained.update({str(binary): identity['binary_sha256'], str(elf): identity['elf_sha256'],
            str(binary.with_suffix('.receipt.json')): identity['build_receipt_sha256']})
    for relative, (digest, _) in get_target(TARGET).executables.items():
        retained[str(hdd/'game/BCUS98110/USRDIR'/relative)] = digest
    _verify_inputs(retained)
    fresh_output(output)
    mapping_path = output/'handoff-mapping.json'
    mapping_path.write_text(json.dumps(mapping, indent=2)+'\n')
    retained[str(mapping_path)] = sha256_file(mapping_path)
    result = dict(target=TARGET, actor=ACCOUNT, auth_only=False, headless=True, input='none',
        movies=movies, deadline_seconds=seconds, shared_log_limit=log_limit,
        owner_readiness=ready, owner_readiness_sha256=ready_hash, settings=proof,
        launcher_identity=first_identity, engine_identity=second_identity,
        mapping=str(mapping_path), mapping_sha256=retained[str(mapping_path)],
        launcher_spawn_requested=False, engine_process_started=False, errors=[], stop_reason=None,
        exit_code=None, log_bytes_total=0)
    started = time.monotonic()
    try:
        launcher_out = output/'launcher'
        launcher_env = clean_environment(os.environ, disc, hdd, launcher_out)
        launcher_env.update(handoff_env)
        first = run_owned([str(launcher), str(launcher_elf)], launcher_env, launcher_out,
                          seconds, dict(first_identity, phase='launcher'), log_limit)
        result.update(launcher_capture=first, exit_code=first['exit_code'], log_bytes_total=first['log_bytes'])
        if not _healthy(first):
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
            remaining = seconds-(time.monotonic()-started)
            budget = log_limit-first['log_bytes']
            if remaining < 1:
                result['stop_reason'] = 'deadline_budget'
            elif budget < 1:
                result['stop_reason'] = 'log_budget'
            else:
                engine_out = output/'engine'
                # Construct from the original allowlisted host environment,
                # never from the launcher's handoff/account/argument envelope.
                engine_env = clean_environment(os.environ, disc, hdd, engine_out,
                                               image='mage_g', movies=movies)
                child = run_owned(mapping['command'], engine_env, engine_out, remaining,
                                  dict(second_identity, phase='engine', movies=movies), budget)
                result.update(engine_process_started=True, engine_capture=child, exit_code=child['exit_code'],
                              log_bytes_total=first['log_bytes']+child['log_bytes'])
                if not _healthy(child):
                    result['stop_reason'] = 'engine_capture_stopped'
    except (OSError, ValueError, KeyError) as error:
        result['errors'].append(type(error).__name__+': '+str(error))
        result['stop_reason'] = 'handoff_rejected'
    finally:
        result['elapsed_seconds'] = round(time.monotonic()-started, 3)
        changed = []
        for path, digest in retained.items():
            try:
                checked_hash(Path(path), digest)
            except (OSError, ValueError):
                changed.append(path)
        result['input_changes_after_run'] = changed
        if changed:
            result['errors'].append('Validated session inputs or readiness changed during the probe')
        (output/'result.json').write_text(json.dumps(result, indent=2)+'\n')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('launcher-binary', 'launcher-elf', 'engine-binary', 'engine-elf', 'disc-root',
                 'hdd-root', 'settings-receipt', 'owner-readiness', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--seconds', type=float, default=60)
    parser.add_argument('--movies', action='store_true')
    args = parser.parse_args()
    result = probe(args.launcher_binary, args.launcher_elf, args.engine_binary, args.engine_elf,
        args.disc_root, args.hdd_root, args.settings_receipt, args.owner_readiness, args.output,
        args.seconds, args.movies)
    print(json.dumps(result, indent=2))
    return 0 if result['engine_process_started'] and result['exit_code'] == 0 and not result['errors'] and result['stop_reason'] is None else 1


if __name__ == '__main__':
    raise SystemExit(main())
