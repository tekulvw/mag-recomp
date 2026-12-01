#!/usr/bin/env python3
"""Prepare a source-bound Windows 2.12 functional session; never launch or send input.

This command has no legacy driver, navigation, sampler, loopback or account
operation. A prepared plan does not qualify startup, input, capture or cleanup.
"""
import argparse
import hashlib
import ipaddress
import json
import math
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'installer') not in sys.path:
    sys.path.insert(0, str(ROOT / 'installer'))
from mag_installer.model import InstallerError
from mag_installer.native_build import _ordinary
from mag_installer.native_package import package_receipt
from mag_installer.native_package_target import (
    HDD_USRDIR, INSTALLATION_RECEIPT, PACE_PRX, load_package_inputs,
)
from mag_installer.safety import Cancellation, contained

TARGET = 'retail-v2.12'


def sha256(path):
    path = _ordinary(path, False)
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _json(path):
    with _ordinary(path, False).open(encoding='utf-8') as stream:
        return json.load(stream)


def _endpoint(server, tcp_port, player_name, seconds):
    if not isinstance(server, str) or not server or len(server) > 253:
        raise ValueError('An explicit server hostname or IPv4 is required')
    labels = server.split('.')
    if any(not re.fullmatch(r'[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?', p) for p in labels):
        raise ValueError('Server must be a hostname or IPv4 without a scheme, port or path')
    if all(part.isdigit() for part in labels):
        ipaddress.IPv4Address(server)
    if type(tcp_port) is not int or not 1 <= tcp_port <= 65535:
        raise ValueError('Explicit MAPS TCP port must be 1 through 65535')
    if not isinstance(player_name, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{2,14}', player_name):
        raise ValueError('Explicit development identity must be 3–15 lowercase ASCII characters')
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 30 <= seconds <= 900:
        raise ValueError('Functional session duration must be 30 through 900 seconds')


def prepare(config, workspace, package, supervisor_sha256, *, server, tcp_port, player_name, seconds):
    """Read normal package/build contracts; no processes, settings or accounts change."""
    _endpoint(server, tcp_port, player_name, seconds)
    if config.get('retail_target') != TARGET or 'msvc' not in config:
        raise ValueError('Preparation requires an explicit Windows retail 2.12 recipe')
    workspace, package = _ordinary(workspace, True), _ordinary(package, True)
    framework = workspace / 'profiles/framework.json'
    if sha256(framework) != sha256(ROOT / 'profiles/framework.json'):
        raise ValueError('Workspace framework differs from the selected source framework')
    resources = package / 'resources'
    runtime = _json(resources / 'runtime.json')
    if (runtime.get('retail_target') != TARGET or runtime.get('content_profile') != TARGET
            or runtime.get('experimental') is not True
            or runtime.get('game') != '../game'
            or runtime.get('launcher') != 'bin/MagRecomp.exe'
            or runtime.get('engine') != 'bin/MagEngine.exe'):
        raise ValueError('Package layout or content target is not the normal Windows 2.12 layout')
    token = Cancellation()
    try:
        inputs = load_package_inputs(config, workspace, 'MagRecomp.exe', token)
    except InstallerError as exc:
        raise ValueError(str(exc)) from exc
    supervisor = package / 'MAG.exe'
    if (not isinstance(supervisor_sha256, str) or not re.fullmatch('[0-9a-f]{64}', supervisor_sha256)
            or sha256(supervisor) != supervisor_sha256):
        raise ValueError('Selected supervisor binary identity does not match its explicit build digest')
    images = {}
    for role, name in [('launcher', 'MagRecomp.exe'), ('engine', 'MagEngine.exe')]:
        binary = package / 'bin' / name
        record = inputs.records[role]
        if sha256(binary) != record['binary_sha256']:
            raise ValueError(role + ' packaged binary identity differs from the verified build')
        receipt_path = resources / 'package-receipts' / (role + '.json')
        expected = package_receipt(record, binary, inputs.originals[role][1], token, inputs)
        if _json(receipt_path) != expected:
            raise ValueError(role + ' package receipt differs from the verified build receipt')
        images[role] = dict(path=str(binary), sha256=record['binary_sha256'],
                            receipt_sha256=sha256(receipt_path), elf_sha256=record['elf_sha256'])
    if runtime.get('content_profile_sha256') != inputs.profile_sha256:
        raise ValueError('Package metadata differs from the verified 2.12 content profile')
    if runtime.get('optional_dlc', {}) != inputs.dlc_metadata:
        raise ValueError('Package optional DLC selection differs from the verified recipe')
    if inputs.dlc_metadata and sha256(workspace / 'profiles/retail-v2.12-dlc.json') != sha256(ROOT / 'profiles/retail-v2.12-dlc.json'):
        raise ValueError('Workspace DLC profile differs from the selected source profile')
    game = _ordinary(package.parent / 'game', True)
    expected_files = dict(inputs.installed_files)
    expected_files.update(inputs.dlc_files)
    for role, name in [('launcher', 'EBOOT.elf'), ('engine', 'bin/mage_g.elf')]:
        expected_files[HDD_USRDIR + '/' + name] = {'sha256': inputs.records[role]['elf_sha256']}
    expected_files[INSTALLATION_RECEIPT] = {'sha256': inputs.installation_receipt_sha256}
    expected_files[HDD_USRDIR + '/' + PACE_PRX] = {'sha256': inputs.pace_sha256}
    for relative, row in expected_files.items():
        path = _ordinary(contained(game, relative), False)
        if ('size' in row and path.stat().st_size != row['size']) or sha256(path) != row['sha256']:
            raise ValueError('Packaged 2.12 data identity differs: ' + relative)
    return dict(schema_version=1, target=TARGET, mode='source-preparation-only',
        framework_sha256=sha256(framework), sdk_revision=inputs.records['engine']['sdk_revision'],
        package=dict(supervisor=dict(path=str(supervisor), sha256=supervisor_sha256), **images),
        data=dict(root=str(game), file_count=len(expected_files),
                  content_profile_sha256=inputs.profile_sha256,
                  installation_receipt_sha256=inputs.installation_receipt_sha256,
                  optional_dlc=inputs.dlc_metadata),
        command=[str(supervisor), '--mute', '--no-prompt'], seconds=seconds,
        server=dict(host=server.lower(), tcp_port=tcp_port, player_name=player_name, ticket_mode='off'),
        server_ready=False, runtime_qualified=False, verified_capabilities=[])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--config', type=Path, required=True, help='Normal trusted native recipe JSON')
    parser.add_argument('--workspace', type=Path, required=True, help='Finished source-bound build workspace')
    parser.add_argument('--package', type=Path, required=True, help='Normal Windows MAG folder')
    parser.add_argument('--supervisor-sha256', required=True, help='Explicit digest from the supervisor build')
    parser.add_argument('--server', required=True)
    parser.add_argument('--tcp-port', type=int, required=True)
    parser.add_argument('--player-name', required=True)
    parser.add_argument('--seconds', type=float, default=600)
    parser.add_argument('--output', type=Path, required=True, help='New private plan JSON; never committed')
    args = parser.parse_args(argv)
    from mag_installer.native_recipe import load_config
    try:
        plan = prepare(load_config(args.config), args.workspace, args.package, args.supervisor_sha256,
                       server=args.server, tcp_port=args.tcp_port, player_name=args.player_name, seconds=args.seconds)
        _ordinary(args.output.parent, True)
        with args.output.open('x', encoding='utf-8') as stream:
            json.dump(plan, stream, indent=2)
            stream.write('\n')
    except (OSError, ValueError, InstallerError) as exc:
        parser.exit(1, '2.12 session preparation failed: ' + str(exc) + '\n')
    print('Prepared source-only 2.12 plan. No game launched; Windows session capabilities remain unverified.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
