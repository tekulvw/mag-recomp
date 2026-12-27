"""Controls hook stage for the retail 2.12 engine (docs/native-controls.md, section 3.1).

    python3 tools/v212_controls_hooks.py --base generated/retail-v2.12/mage_g \\
        --output generated/retail-v2.12/mage_g-controls

The 2.12 engine is lifted by its own PPU lifter (`lifter-ppu-v212`), so every
seam of the v1.0 `controls` stage (tools/render_hooks/controls.py) is named
again here, by 2.12 address and register, in that lifter's output form, and
every instrumented function is pinned to the SHA-256 of its complete 2.12
lifted body. The adapter's events and their meaning are unchanged.

This stage covers on-foot gameplay (the update tick, the input poll, handler
updates and lifecycle, the actor update, the mouse look consumers and aim
assist), the localized text the movies ask for and the button pictures they
draw as shapes.

The base lift is left untouched and must be the complete, unprepared lift of
the exact 2.12 engine by the pinned lifter. The output directory must be new.
Its provenance.json keeps every base field, updates the hashes of the
rewritten sources and adds a `v212_controls_hooks` record that the CMake option
MAG_GAME_CONTROLS checks on a 2.12 build. Hooks only add guarded lines:
removing them restores every original body, and a prepared lift compiled
without MAG_GAME_CONTROLS_HOOKS is the original program.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.render_hooks import common
from tools.render_hooks.common import HookError
from tools.v212_movie_picture_hooks import INCLUDE as MOVIE_INCLUDE
from tools.render_hooks.controls import call, label, load_single, multiply_single, store_word

ROOT = Path(__file__).resolve().parents[1]
ELF_SHA256 = '705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3'
TARGET = 'retail-v2.12'
LIFTER_ROLE = 'lifter-ppu-v212'
LIFTER_REVISION = 'e01945ed11bb63989066e0be9e711b4d33621013'
KEY = 'v212_controls_hooks'
SCHEMA_VERSION = 1

NAME = 'controls'
SHARED = {'00474954'}
GUARD = 'defined(MAG_GAME_CONTROLS_HOOKS) && MAG_GAME_CONTROLS_HOOKS'
# The movie picture stage of the base lift checks that its include is the file's first line.
LEADING = MOVIE_INCLUDE
INCLUDE = '#if ' + GUARD + '\n#include "mag_game_controls_hooks.h"\n#endif\n'

# Function -> (entry event, exit event) of a whole-function scope.
SCOPES = {
    '000190D4': ('OuterEnter', 'OuterExit'),
    # The poll's body after its prologue: the lifter enters it once per poll.
    '0032C670': ('PollEnter', 'PollExit'),
    '00325268': ('HandlerEnter', 'HandlerExit'),
    '00322FAC': ('HandlerRemove', 'HandlerRemoveExit'),
    '0032B308': ('HandlerDestroy', 'HandlerDestroyed'),
    '0032D51C': ('HandlerDestroy', 'HandlerDestroyed'),
    '003272F8': ('HandlerConstruct', 'HandlerConstructed'),
    '00322248': ('HandlerAdd', 'HandlerAdded'),
    '00325834': ('HandlerRefresh', 'HandlerRefreshed'),
    '00575DA4': ('ActorEnter', 'ActorExit'),
    '00575320': ('YawRateEnter', 'YawRateExit'),
    '00525474': ('SprintPitchRateEnter', 'SprintPitchRateExit'),
    # The camera's assist update after its prologue (as on v1.0): r3 the assist record, r4 the camera.
    '00474954': ('AssistCleanupEnter', 'AssistCleanupExit'),
}
# Function -> event whose true answer returns from the function at once.
EARLY = {
    '004633D8': 'AssistEligibility', '00472710': 'AssistAdhesion',
    # The movie system draws one shape (docs/native-controls.md, section 12.7): r3 the shape, r4 the
    # draw parameters. It returns nothing.
    '008EF09C': 'MovieShape',
}
# Function -> [(event, placement, statement, continuation label or None)].
POINTS = {
    # Every path out of the pad reading joins at this label before the handlers are processed.
    '0032C670': [('SampleSeal', 'after', label('0032CAF8'), None)],
    '00325268': [
        ('ControlLoop', 'after', label('00325314'), None),
        ('ControlRecognize', 'before', call('00325384', '00321560'), '0032543C'),
        ('ControlCallback', 'before', store_word(29, 0x18, 0), None),
    ],
    '00575DA4': [('Prepare', 'after', call('00575F68', '005737D8'), None)],
    # The consumer reads the yaw request first into f13 at its entry, r3 the actor.
    '0056BEF8': [
        ('BasicYaw', 'before', load_single(13, 3, 0x188), None),
        ('BasicPitch', 'before', '        ctx->fpr[0] = fabs(ctx->fpr[31]);', None),
    ],
    '0059C684': [
        ('SprintPitch', 'before', call('0059C724', '00568F64'), None),
        ('SprintYaw', 'before', call('0059C744', '005225E0'), None),
    ],
    # The damage multiplier returned in f1, just before the rate is scaled by it.
    '00575320': [('YawDamage', 'before', multiply_single(31, 31, 1), None)],
    '00525474': [('SprintPitchDamage', 'before', multiply_single(31, 31, 1), None)],
    # The look rate of the camera in r3 is about to be scaled by the friction in f1. 2.12 has a pair for
    # the controller's stick and one, new on 2.12, for a PlayStation Move controller.
    '00461CC4': [('AssistFrictionYaw', 'before', multiply_single(1, 0, 1), None)],
    '00461BFC': [('AssistFrictionPitch', 'before', multiply_single(1, 0, 1), None)],
    '00461C64': [('AssistFrictionYaw', 'before', multiply_single(1, 0, 1), None)],
    '0046178C': [('AssistFrictionPitch', 'before', multiply_single(1, 0, 1), None)],
    # The localized text handed to a movie: every path joins at this call, r3 the value record
    # (docs/native-controls.md, section 12.1).
    '004D3C78': [
        ('PromptText', 'before', call('004D3CC4', '003431AC'), None),
        ('PromptTextDone', 'after', call('004D3CC4', '003431AC'), None),
    ],
}
PINS = {
    '000190D4': {'sha256': '2a3ad66fc0fcbc2e4ff23acf5e104e02e9504d87ce437c1c0d5bed068e675d08', 'file': 'ppu_recomp_000.cpp'},
    '00322248': {'sha256': 'b646c824ac30a031e2ef9ac725086d9a0ed57bbfdaff826feeb5fa5d5431f5c4', 'file': 'ppu_recomp_001.cpp'},
    '00322FAC': {'sha256': 'a7924f02927a9d7bf7ec722df54d34fa75a9fa7db198f88aacf119dbb156c741', 'file': 'ppu_recomp_001.cpp'},
    '00325268': {'sha256': 'd209b5b5004bdc0510a9915f0025bdbd87736b3b042812bc237c7e75e9a8ed52', 'file': 'ppu_recomp_001.cpp'},
    '00325834': {'sha256': '9a57e1936aecd88d56184ebb8f5bf7d50b3bc8e2159816c2795c4604c413d9e8', 'file': 'ppu_recomp_001.cpp'},
    '003272F8': {'sha256': '5936ce94d35c1a2a71c127340c937978c390bcae3e9ba2aff3c7c2d174dab313', 'file': 'ppu_recomp_001.cpp'},
    '0032B308': {'sha256': '6090138b2bdc93f0dbcce54f027e0308635203858a1a7b86f7de5a26bf7994b3', 'file': 'ppu_recomp_001.cpp'},
    '0032C670': {'sha256': 'f95f2720e44b0433e581faabfd536c167fad4076807c5de7988bec15dc177741', 'file': 'ppu_recomp_001.cpp'},
    '0032D51C': {'sha256': '5180e9a62b75b6e6dd1ddc526ae7e7219c0772041382ed84330945f3a8ad587e', 'file': 'ppu_recomp_001.cpp'},
    '0046178C': {'sha256': 'ce9b4ddc6774c0299006b5278e5113922ea7583b2d00bd52d8f3929d3a4db523', 'file': 'ppu_recomp_001.cpp'},
    '00461BFC': {'sha256': '70756bd5c192f6a8fa0cdc0f135eac64a2396f1606fce27ffb325a0b0b44cc47', 'file': 'ppu_recomp_001.cpp'},
    '00461C64': {'sha256': '349f23b60ef3b4ca94cbe666ee4815e83c2116575b69b0535854ab11da2033f9', 'file': 'ppu_recomp_001.cpp'},
    '00461CC4': {'sha256': 'a8b4c6f61bd7d7f89a562530e6014726db0e940485b2f0715081d65fda1d58a2', 'file': 'ppu_recomp_001.cpp'},
    '004633D8': {'sha256': '045802fc7eb4690e670266414a48bd1945805ff619379efbea9bdf15c7beee3a', 'file': 'ppu_recomp_001.cpp'},
    '00472710': {'sha256': 'c5f5ca88a877c3b9a8fbb964e77a459fd2fccc3440c9dec98f1e1ded027453e8', 'file': 'ppu_recomp_001.cpp'},
    '00474954': {'sha256': '4c42ac945a80d47d5689062f5922834f185110f36e8fcd68807ebdcd18dc2392', 'file': 'ppu_recomp_001.cpp'},
    '004D3C78': {'sha256': '7618c33af7df3797c784dc6d5edf54688e478e71a65875198e6a7598b8e4a5de', 'file': 'ppu_recomp_002.cpp'},
    '00525474': {'sha256': 'd5ae5a7230d1f0147da26590d649f725d6c84f552cdeb34e5ef8a53571355183', 'file': 'ppu_recomp_002.cpp'},
    '0056BEF8': {'sha256': '924d964fc0e2362ef17565fd4d94de972699ff716e4ff340c86ef7eb994755a8', 'file': 'ppu_recomp_002.cpp'},
    '00575320': {'sha256': '5d38973e4b04b436c7380832e9c896c14d37e1f0d49f107e0eaf7bdc54ed9a2d', 'file': 'ppu_recomp_002.cpp'},
    '00575DA4': {'sha256': '8864f0235711479e0c9a2747bd60a0f9f2b8652a8f4a393ea0e7d9b3b5ef208d', 'file': 'ppu_recomp_002.cpp'},
    '0059C684': {'sha256': '5e624d4db438db5ed369d0b320512d7e108b71dba411b7f526bfd16d49f95687', 'file': 'ppu_recomp_002.cpp'},
    '008EF09C': {'sha256': 'dde216de0d37be735c0db622709647749f29f2a701451f7ac26d28367ecc2a50', 'file': 'ppu_recomp_003.cpp'},
}
DEPENDENCIES = {}


def _guarded(text):
    return common.guarded(GUARD, text)


def _hook(event):
    return f'mag_game_controls_hook(MagControlsHook::{event}, ctx)'


def patches(name):
    entry = common.signature(name)
    result = []
    if name in SCOPES:
        enter, leave = SCOPES[name]
        result.append((entry, entry + _guarded(
            f'        MagGameControlsHookScope mag_game_controls_scope(MagControlsHook::{enter}, MagControlsHook::{leave}, ctx);')))
    if name in EARLY:
        result.append((entry, entry + _guarded(f'        if ({_hook(EARLY[name])}) return;')))
    for event, placement, statement, continuation in POINTS.get(name, []):
        line = (f'        if ({_hook(event)}) goto loc_{continuation};' if continuation
                else f'        (void){_hook(event)};')
        result.append((statement, _guarded(line) + statement if placement == 'before' else statement + _guarded(line)))
    return result


def strip_body(body, name):
    return common.remove_patches(body, patches(name))


def required(name):
    """Lines that must appear exactly once in `name` without being changed: continuation labels."""
    return [label(continuation) for _, _, _, continuation in POINTS.get(name, []) if continuation]


def instrument_body(body, name):
    for line in required(name):
        if body.count(f'\n{line}\n') != 1:
            raise HookError(f'{NAME} {name}: continuation {line} is not unique')
    return common.apply_patches(body, patches(name), f'{NAME} {name}')


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tool_files():
    """Repository-relative paths of every file whose code shapes these hooks."""
    return ['tools/render_hooks/common.py', 'tools/render_hooks/controls.py', 'tools/v212_controls_hooks.py']


def check_base(base):
    from tools.provenance import validate_lift
    record = validate_lift(base, ELF_SHA256, TARGET)
    if record.get('lifter_role') != LIFTER_ROLE or record.get('sdk_revision') != LIFTER_REVISION:
        raise HookError(f'2.12 controls pins are for PPU lifter {LIFTER_REVISION}, not {record.get("sdk_revision")}; '
                        'regenerate them with --print-pins')
    if KEY in record:
        raise HookError('base lift already has the 2.12 controls hooks; start from an unprepared lift')
    if any(path.is_symlink() for path in base.iterdir()):
        raise HookError('base lift must not contain symbolic links')
    return record


def review_record(base_provenance_sha256, changed):
    return {
        'schema_version': SCHEMA_VERSION,
        'stages': [NAME],
        'target': TARGET,
        'elf_sha256': ELF_SHA256,
        'lifter_revision': LIFTER_REVISION,
        'base_provenance_sha256': base_provenance_sha256,
        'tools': {name: sha256_file(ROOT / name) for name in tool_files()},
        'functions': {NAME: sorted(PINS)},
        'dependencies': {NAME: sorted(DEPENDENCIES)},
        'changed_outputs': sorted(changed),
        'meaning': 'Guarded observer hooks only; removing them restores every original body',
    }


def validate_record(record, elf_hash):
    """The record a prepared 2.12 lift carries: this tool's exact shape for the exact engine."""
    if (not isinstance(record, dict) or elf_hash != ELF_SHA256 or record.get('schema_version') != SCHEMA_VERSION or
            record.get('elf_sha256') != ELF_SHA256 or record.get('lifter_revision') != LIFTER_REVISION or
            record.get('stages') != [NAME] or record.get('target') != TARGET):
        raise ValueError('2.12 controls hook record identity mismatch')
    return record


def carried_scopes(record):
    from tools import v212_wide_hooks as wide
    return (wide,) if wide.KEY in record else ()


def prepare(base, output):
    base, output = Path(base).resolve(), Path(output).resolve()
    common.check_pins(sys.modules[__name__])
    record = check_base(base)
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise HookError(f'use a fresh output directory: {output}')
    partial = output.with_name(output.name + '.partial')
    if partial.exists():
        raise HookError(f'remove the stale partial output first: {partial}')
    others = carried_scopes(record)
    stage = sys.modules[__name__]
    shutil.copytree(base, partial)
    try:
        changed = set()
        for filename in common.locate(partial, stage):
            path = partial / filename
            source = path.read_text()
            result = common.instrument_source(source, stage, others=others)
            if common.instrument_source(result, stage, others=others) != result:
                raise HookError(f'{NAME}: hooks are not idempotent in {filename}')
            if result != source:
                path.write_text(result)
                changed.add(filename)
        for filename in sorted(changed):
            record['outputs'][filename] = sha256_file(partial / filename)
        record[KEY] = review_record(sha256_file(base / 'provenance.json'), changed)
        (partial / 'provenance.json').write_text(json.dumps(record, indent=2) + '\n')
        from tools.provenance import validate_lift
        validate_lift(partial, ELF_SHA256, TARGET)
        if output.exists():
            output.rmdir()
        os.replace(partial, output)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    return record


def print_pins(directory):
    directory = Path(directory)
    from tools.v212_render_hooks import current_pins
    record = json.loads((directory / 'provenance.json').read_text())
    if KEY in record:
        raise HookError('print pins from an unprepared lift')
    print(json.dumps({'functions': current_pins(directory, PINS, carried_scopes(record)),
                      'dependencies': common.current_pins(directory, DEPENDENCIES)}, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--base', type=Path, help='complete unprepared 2.12 engine lift')
    parser.add_argument('--output', type=Path, help='new directory for the prepared copy')
    parser.add_argument('--print-pins', type=Path, metavar='DIRECTORY',
                        help='print the pin table computed from a lift instead of preparing')
    args = parser.parse_args(argv)
    try:
        if args.print_pins:
            print_pins(args.print_pins)
            return 0
        if not args.base or not args.output:
            parser.error('--base and --output are required')
        prepare(args.base, args.output)
    except ValueError as error:
        print(f'2.12 controls hooks refused: {error}', file=sys.stderr)
        return 1
    print(f'Prepared {args.output} with the 2.12 controls hooks')
    return 0


if __name__ == '__main__':
    sys.exit(main())
