"""Resolve and verify the common desktop package ingredients for one retail target."""
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re

from .model import InstallerError
from .safety import contained, file_digest

DEFAULT_TARGET = 'retail-v1.0'
UPDATE_TARGET = 'retail-v2.12'
DISC_DATA = 'local/retail-v1.0'
UPDATE_DATA = 'local/retail-v2.12-install'
HDD_USRDIR = 'dev_hdd0/game/BCUS98110/USRDIR'
INSTALLATION_RECEIPT = 'installation-receipt.json'
PACE_PRX = 'bin/libpace_g.prx'
PACE_SELF = 'bin/libpace_g.sprx'
IMAGES = (
    ('launcher', 'build', 'EBOOT', 'EBOOT.elf', 'EBOOT.BIN'),
    ('engine', 'build-engine', 'mage_g', 'bin/mage_g.elf', 'bin/mage_g.self'),
)


@dataclass
class PackageInputs:
    target: str
    manifest: dict
    records: dict = field(default_factory=dict)
    originals: dict = field(default_factory=dict)
    elfs: dict = field(default_factory=dict)
    installation: Path = None
    installed_files: dict = field(default_factory=dict)
    dlc_files: dict = field(default_factory=dict)
    dlc_metadata: dict = field(default_factory=dict)
    package_files: dict = field(default_factory=dict)
    package_metadata: dict = field(default_factory=dict)
    pace_prx: Path = None
    pace_sha256: str = ''
    installation_receipt_sha256: str = ''
    profile_sha256: str = ''
    key_address: int = 0
    key_sha256: str = ''

    @property
    def runtime_metadata(self):
        if self.target == DEFAULT_TARGET:
            return {}
        result = dict(retail_target=self.target, content_profile=self.target,
                    content_profile_sha256=self.profile_sha256, experimental=True,
                    launcher_self_sha256=self.manifest['images']['EBOOT']['source_sha256'],
                    installation_receipt_sha256=self.installation_receipt_sha256,
                    pace_prx_sha256=self.pace_sha256)
        if self.dlc_metadata:
            result['optional_dlc'] = self.dlc_metadata
        if self.package_metadata:
            result['additional_packages'] = self.package_metadata['packages']
            result['package_overlay_sha256'] = hashlib.sha256(
                (json.dumps(self.package_metadata, indent=2) + '\n').encode()).hexdigest()
        return result

    def supervisor_config(self, wide_literal=None):
        """Render constants for a compiled supervisor and its platform-native path syntax."""
        if self.target == DEFAULT_TARGET:
            return ''
        path_literal = json.dumps if wide_literal is None else lambda value: wide_literal(value.replace('/', '\\'))
        guest_launcher = '/' + HDD_USRDIR + '/EBOOT.BIN'
        guest_engine = '/' + HDD_USRDIR + '/bin/mage_g.self'
        paths = {
            'MAG_TARGET_DISC': 'disc',
            'MAG_TARGET_HDD': 'dev_hdd0',
            'MAG_TARGET_LAUNCHER_ELF': HDD_USRDIR + '/EBOOT.elf',
            'MAG_TARGET_LAUNCHER_SELF': HDD_USRDIR + '/EBOOT.BIN',
            'MAG_TARGET_ENGINE_ELF': HDD_USRDIR + '/bin/mage_g.elf',
            'MAG_TARGET_ENGINE_SELF': HDD_USRDIR + '/bin/mage_g.self',
            'MAG_TARGET_INSTALLATION_RECEIPT': INSTALLATION_RECEIPT,
            'MAG_TARGET_PACE_PRX': HDD_USRDIR + '/' + PACE_PRX,
        }
        literals = {name: path_literal(value) for name, value in paths.items()}
        literals.update(MAG_TARGET_V212='1', MAG_TARGET_KEY_ADDRESS=str(self.key_address),
                        MAG_TARGET_KEY_SHA256=json.dumps(self.key_sha256),
                        MAG_TARGET_PROFILE_SHA256=json.dumps(self.profile_sha256),
                        MAG_TARGET_INSTALLATION_RECEIPT_SHA256=json.dumps(self.installation_receipt_sha256),
                        MAG_TARGET_PACE_PRX_SHA256=json.dumps(self.pace_sha256),
                        MAG_TARGET_NAME=json.dumps(self.target),
                        # The player's settings folder under the v1.0 one (docs/player-settings.md).
                        MAG_TARGET_SETTINGS_FOLDER=json.dumps(self.target),
                        MAG_TARGET_LAUNCHER_SELF_SHA256=json.dumps(self.manifest['images']['EBOOT']['source_sha256']),
                        MAG_TARGET_LAUNCHER_GUEST=json.dumps(guest_launcher),
                        MAG_TARGET_ENGINE_GUEST=json.dumps(guest_engine))
        if wide_literal is not None:
            literals.update(MAG_TARGET_SETTINGS_FOLDER_WIDE=wide_literal(self.target),
                            MAG_TARGET_LAUNCHER_GUEST_WIDE=wide_literal(guest_launcher),
                            MAG_TARGET_ENGINE_GUEST_WIDE=wide_literal(guest_engine))
        return ''.join(f'#define {name} {literal}\n' for name, literal in literals.items())


def supervisor_definitions(config_text):
    """Preprocessor definitions for every source a supervisor compiles, from its rendered
    supervisor_config.h. A 2.12 supervisor's shared sources (the settings, portal and report code)
    build as the 2.12 engine's do, with MAG_RETAIL_V212, so they name the 2.12 world's server
    (src/player_servers.h); a v1.0 supervisor gets none, as before."""
    return ('MAG_RETAIL_V212=1',) if '#define MAG_TARGET_V212 ' in config_text else ()


def _installation(inputs, workspace, token):
    from .native_package import _ordinary, _digest
    from .native_v212 import validate_installation_receipt

    source = contained(workspace, UPDATE_DATA)
    marker = _ordinary(contained(source, INSTALLATION_RECEIPT))
    binding = inputs.manifest['installation']
    if Path(binding['root']).resolve() != source.resolve() or binding['receipt_sha256'] != _digest(marker, token):
        raise InstallerError('The 2.12 workspace installation receipt does not match the content profile')
    receipt = validate_installation_receipt(workspace, source)
    files = receipt['files']
    images = inputs.manifest['images']
    if not any(name.startswith('disc/PS3_GAME/') for name in files):
        raise InstallerError('The 2.12 installation receipt omits the original disc')
    for _, _, image, _, self_name in IMAGES:
        if files[HDD_USRDIR + '/' + self_name]['sha256'] != images[image]['source_sha256']:
            raise InstallerError('The 2.12 installation receipt has a mismatched HDD executable')
    return source, files, binding['receipt_sha256']


def _pace_package_input(workspace, installed_files, token):
    from .native_package import _ordinary, _digest

    profile = _ordinary(contained(workspace, 'profiles/retail-v2.12-pace.json'))
    record = json.loads(profile.read_text(encoding='utf-8'))
    primary = record['variants']['libpace_g']
    original = HDD_USRDIR + '/' + PACE_SELF
    if (record['target'] != UPDATE_TARGET or record['lifter_role'] != 'lifter-ppu-v212'
            or primary['runtime_path_proven'] is not True or primary['guest_path'] != '/' + original
            or primary['self_sha256'] != installed_files[original]['sha256']):
        raise InstallerError('The verified 2.12 installation does not contain the reviewed primary PACE module')
    prx = _ordinary(contained(workspace, f'local/{UPDATE_TARGET}/{HDD_USRDIR}/{PACE_PRX}'))
    expected = primary['elf_sha256']
    if _digest(prx, token) != expected:
        raise InstallerError('2.12 decrypted primary PACE module identity mismatch')
    return prx, expected, _digest(profile, token)


def _update_runtime_pin(framework):
    pin = framework['ps3recomp'].get('runtime-v212')
    if (not isinstance(pin, dict) or set(pin) != {'commit', 'path', 'optional'}
            or pin['optional'] is not True or not isinstance(pin['commit'], str)
            or re.fullmatch(r'[0-9a-f]{40}', pin['commit']) is None
            or pin['path'] != 'local/ps3recomp-runtime-v212'):
        raise InstallerError('The 2.12 package requires a reviewed commit-only runtime-v212 pin '
                             'at local/ps3recomp-runtime-v212.')
    return pin['commit']


def _update_receipt_matches(record, framework, framework_hash, runtime, inputs, pace_profile_hash):
    lift = record.get('lift_provenance', {})
    spu = record.get('spu_provenance', {})
    pace = record.get('pace_provenance', {})
    pins = framework['ps3recomp']
    spu_generator = pins['runtime-v212']['commit']   # tools/v212_spu_prepare.py SDK_ROLE
    lifter = pins['lifter-ppu-v212']['commit']
    return (
        record.get('target') == UPDATE_TARGET
        and record.get('experimental') is True
        and record.get('not_runtime_verified') is True
        and 'runtime_candidate' not in record
        and record.get('sdk_role') == 'runtime-v212'
        and record.get('sdk_revision') == runtime
        and record.get('framework', {}).get('sha256') == framework_hash
        and spu.get('target') == UPDATE_TARGET
        and spu.get('profile_sha256') == inputs.profile_sha256
        and spu.get('framework_sha256') == framework_hash
        and spu.get('sdk_revision') == spu_generator
        and pace.get('target') == UPDATE_TARGET
        and pace.get('variant') == 'libpace_g'
        and pace.get('framework_sha256') == framework_hash
        and pace.get('profile_sha256') == pace_profile_hash
        and pace.get('elf_sha256') == inputs.pace_sha256
        and pace.get('sdk_revision') == lifter
        and pace.get('lifter_role') == 'lifter-ppu-v212'
        and lift.get('target') == UPDATE_TARGET
        and lift.get('elf_sha256') == record.get('elf_sha256')
        and lift.get('lifter_role') == 'lifter-ppu-v212'
        and lift.get('sdk_revision') == lifter
    )


def load_package_inputs(config, workspace, binary_name, token):
    from .native_package import _ordinary, _digest
    target = config.get('retail_target', DEFAULT_TARGET)
    if target not in (DEFAULT_TARGET, UPDATE_TARGET):
        raise InstallerError(f'Unsupported retail package target: {target!r}')
    if ('dlc' in config or 'package_folder' in config) and target != UPDATE_TARGET:
        raise InstallerError('Optional DLC requires retail-v2.12')
    try:
        manifest_file = _ordinary(contained(workspace, f'profiles/{target}.json'))
        framework_file = _ordinary(contained(workspace, 'profiles/framework.json'))
        manifest = json.loads(manifest_file.read_text(encoding='utf-8'))
        framework = json.loads(framework_file.read_text(encoding='utf-8'))
        if manifest.get('target', DEFAULT_TARGET) != target:
            raise InstallerError('Native content profile belongs to another retail target')
        inputs = PackageInputs(target, manifest)
        if target == UPDATE_TARGET:
            if manifest.get('title_id') != 'BCUS98110' or manifest.get('app_version') != '02.12':
                raise InstallerError('Native content profile does not identify retail 2.12')
            runtime = _update_runtime_pin(framework)
            inputs.profile_sha256 = _digest(manifest_file, token)
            framework_hash = _digest(framework_file, token)
            inputs.installation, inputs.installed_files, inputs.installation_receipt_sha256 = _installation(
                inputs, workspace, token)
            inputs.pace_prx, inputs.pace_sha256, pace_profile_hash = _pace_package_input(
                workspace, inputs.installed_files, token)
            launcher = json.loads(_ordinary(contained(workspace, 'profiles/retail-v2.12-launcher.json')).read_text(encoding='utf-8'))
            key = launcher['handoff']['key_source']
            if (launcher['target'] != target or type(key['address']) is not int
                    or not 0 < key['address'] < 2**32 or not re.fullmatch(r'[\da-f]{64}', key['sha256'])):
                raise InstallerError('Invalid retail 2.12 launcher handoff profile')
            inputs.key_address, inputs.key_sha256 = key['address'], key['sha256']
        else:
            strict = set(framework['strict_runtime_revisions']) & set(framework['strict_hle_runtime_revisions'])
        for role, folder, image, elf_name, _ in IMAGES:
            binary = _ordinary(contained(workspace, f'{folder}/{binary_name}'))
            receipt = _ordinary(contained(workspace, f'{folder}/{binary.with_suffix(".receipt.json").name}'))
            record = json.loads(receipt.read_text(encoding='utf-8'))
            expected = manifest['images'][image]
            if (record.get('binary_sha256') != _digest(binary, token)
                    or record.get('elf_sha256') != expected['elf_sha256']
                    or record.get('image_name') != image
                    or record.get('target', DEFAULT_TARGET) != target):
                raise InstallerError(f'Native source receipt mismatch: {receipt}')
            if target == UPDATE_TARGET:
                if not _update_receipt_matches(record, framework, framework_hash, runtime, inputs, pace_profile_hash):
                    raise InstallerError(f'Native source receipt does not bind the exact 2.12 target, profile and pins: {receipt}')
                from .native_v212 import validate_recipe_receipt
                validate_recipe_receipt(workspace, record, config)
            elif record.get('sdk_revision') not in strict:
                raise InstallerError('Packaged runtime must support strict syscall/HLE policies')
            base = f'local/{target}/{HDD_USRDIR}' if target == UPDATE_TARGET else f'{DISC_DATA}/PS3_GAME/USRDIR'
            elf = _ordinary(contained(workspace, base + '/' + elf_name))
            if _digest(elf, token) != expected['elf_sha256']:
                raise InstallerError(f'Native runtime ELF identity mismatch: {elf}')
            inputs.elfs[role] = elf
            inputs.records[role], inputs.originals[role] = record, (binary, receipt)
        from . import native_dlc
        inputs.dlc_files, inputs.dlc_metadata = native_dlc.load(config, workspace, inputs.installed_files, token)
        from . import pkg_import
        inputs.package_files, inputs.package_metadata = pkg_import.load(
            config, workspace, {**inputs.installed_files, **inputs.dlc_files}, token)
        return inputs
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise InstallerError(f'Invalid package profile or receipt for {target}: {exc}') from exc


def stage_update(inputs, game, token, events=None):
    from .native_build import _copy_file
    from .native_package import _ordinary, _digest
    copied = 0
    for name, row in inputs.installed_files.items():
        if not name.startswith(('disc/PS3_GAME/', 'disc/PS3_UPDATE/', 'dev_hdd0/game/BCUS98110/')) and name != 'disc/PS3_DISC.SFB':
            raise InstallerError(f'Unexpected path in the 2.12 installation receipt: {name}')
        source = _ordinary(contained(inputs.installation, name))
        destination = contained(game, name)
        _copy_file(source, destination, token)
        size, sha256 = file_digest(destination, token, expected_size=row['size'])
        if sha256 != row['sha256'] or size != row['size']:
            raise InstallerError(f'2.12 package data identity mismatch: {name}')
        copied += 1
    for role, _, _, elf_name, _ in IMAGES:
        destination = contained(game, HDD_USRDIR + '/' + elf_name)
        _copy_file(inputs.elfs[role], destination, token)
        if _digest(destination, token) != inputs.records[role]['elf_sha256']:
            raise InstallerError(f'2.12 runtime ELF identity mismatch after copying: {elf_name}')
        copied += 1
    # The offline receipt still describes only the original disc/HDD subset. Keeping it
    # beside the decrypted local inputs lets the next installer stage that exact subset.
    rebuild_inputs = (
        (contained(inputs.installation, INSTALLATION_RECEIPT), INSTALLATION_RECEIPT,
         inputs.installation_receipt_sha256),
        (inputs.pace_prx, HDD_USRDIR + '/' + PACE_PRX, inputs.pace_sha256),
    )
    for source, name, expected in rebuild_inputs:
        destination = contained(game, name)
        _copy_file(source, destination, token)
        if _digest(destination, token) != expected:
            raise InstallerError(f'2.12 package rebuild input identity mismatch: {name}')
        copied += 1
    from . import native_dlc
    copied += native_dlc.stage(inputs.dlc_files, game, token)
    from . import pkg_import
    copied += pkg_import.stage(inputs.package_files, inputs.package_metadata, game, token, events)
    return {'copied': copied, 'linked': 0}
