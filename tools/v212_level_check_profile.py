"""Exact-image profile for the retail 2.12 level check (docs/retail-v2.12-branch.md, "Level check").

The profile holds guest addresses, offsets and code-span identities (SHA-256 and FNV-1a 64). It
holds no original bytes. `verify_engine` checks it against the 2.12 engine ELF; `--header` writes
the guard and layout header the check compiles in.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys
if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.v212_launcher_profile import virtual_bytes, verify_guard_spans

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / 'profiles/retail-v2.12-level-check.json'
ELF_SHA256 = '705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3'
# The level's block manager, and the word in it that points to the level's physics block.
MANAGER, POINTER_OFFSET, TOC_CELL = 0x1784ed0, 104, 0x15f2734
# The world's collision grid, and the local character's position as the game's own check takes it:
# the object manager's local actor handle, the handle table, the actor, its physics body.
WORLD, OBJECT_MANAGER, HANDLE_TABLE = 0x17830d0, 0x1784290, 0x1680370
ACTOR_VTABLES = (0x01539278, 0x01560cb0)  # as src/game_controls/mag_game_controls_layout_v212.h
# Spans whose instructions establish the state the check reads.
SPANS = (
    # The local character's move step runs only when this says the ground under it is ready.
    ('ready_check', 0x262dd4, 328, '725dfead3e669a2c56f88991b9ca3102aa83c5ada9de97758682f3d8c5cc00af', 'b3d8341deb9f9b4d'),
    ('block_test', 0x27ab50, 68, '38d189b103cbcb8e1013a88756ab3e53cfede4c75bab1eab95392a486777c1bf', '99e731ab5de2164e'),
    ('loaded_flag', 0xe23a8, 124, '496ea0be6a27d4eab9db84b27210760ffe1afd00013c956dedf79347d615e9d5', '3992589c651b54eb'),
    ('pending_flag', 0xe2118, 160, 'bea444f18c568c63ad131a515ab7e1df48ba42bea428b594d9e8722afbc3fd38', '653487c8b6b41002'),
    # The one request for the physics block, whose failure the retail build does not report.
    ('physics_request', 0x29769c, 120, '91904acd6585482d089725df122ad5b53bd78fae19779f9a6844d191e0109283', '545c9d7e8bde9485'),
    ('manager_toc_cell', TOC_CELL, 4, '3e7cd16c632543148fc44c77ddbf4337c4f3d9f6c3d4e925b7ce9106cdbac92f', '085e36780c7537d2'),
    # The character update's call of ready_check, and where it takes the position from.
    ('gate_call', 0x5760dc, 84, 'e96224e86f1c49a809a04e40de02e4ddf7da41566ecc7de4e419d1bacd070629', '73bd776a672555db'),
    ('gate_position', 0xb3c4ac, 72, '838156381946c4b5bdde758b804c7f1aac494c8b7955e4275d4db15a7b3b0409', '5955b1946dad2218'),
    ('handle_lookup', 0x190b08, 88, '8e0aa4962972358f056eaf3ba58c0750f3637b8cb295e205499ccbfc77d001fe', '3b0857177ff3771b'),
    # What a request leaves behind, and how the grid follows the camera.
    ('request', 0x28b560, 696, 'f1b0d3b9137c21ce4311ffafaaae103a124f4fdd913bb86b723cfcd6af0174e5', 'a77b4baa5992294a'),
    ('grid_create', 0x2642a4, 60, '159a02927434b8bcd252923a9b7990591c64e235cb737eddbacfea928ebbbb69', '77cb51f89d791aca'),
    ('grid_camera_compare', 0x2688f8, 56, '5174d355c8a2d5a7f07e0aa16f2f177051674a164f907e8ad8b3fddf036c3085', '5cb947b0e88c976e'),
    ('grid_camera_store', 0x268f1c, 24, '807b7cd031d1f93af15a1b80a4877a13071515ffcc96aea60eff56708043f5c7', 'f3bc67ea51d562af'),
    ('world_toc_cell', 0x1602f10, 4, '3386e8799d0ae2581c7e5459eb0699150aa6cd4880c1c8fd01e57f43fef52ec6', '070232780b4c5f5c'),
    ('object_manager_toc_cell', 0x15e70c8, 4, '4a5facb99a8a2da77bf104c6842a78765f8ed943afc0aa006a5c72e359cf8a0a', '0885be780c95bdfe'),
    ('handle_table_toc_cell', 0x15edf04, 4, '3ea612d74c9a8b6cede9be794fd35e5618ab3abe169bb16e265f38fe133196c6', '7d181477bd602297'))
TOC_CELLS = {TOC_CELL: MANAGER, 0x1602f10: WORLD, 0x15e70c8: OBJECT_MANAGER, 0x15edf04: HANDLE_TABLE}


def expected_profile():
    return dict(schema_version=1, target='retail-v2.12', image='mage_g', elf_sha256=ELF_SHA256,
                manager=dict(ea=MANAGER, toc_cell=TOC_CELL, block_pointer_offset=POINTER_OFFSET),
                block=dict(status_offset=92, loaded_mask=1, pending_mask=8),
                request=dict(accepted_offset=116, count_offset=112, budget_used_offset=128, budget_limit_offset=140),
                grid=dict(pointer_ea=WORLD + 204, camera_x_offset=24, camera_z_offset=28, started_offset=36,
                          origin_x_offset=0, origin_z_offset=4, cell_size_offset=8, side_offset=12,
                          cells_offset=40, cell_stride=24, cell_active_offset=20),
                actor=dict(handle_ea=OBJECT_MANAGER + 68, table_ea=HANDLE_TABLE, table_entries_offset=40,
                           vtables=list(ACTOR_VTABLES), body_offset=1432, body_path=[48, 24], position_offset=48),
                guard_spans=[dict(name=n, address=a, length=l, sha256=s, fnv64=f) for n, a, l, s, f in SPANS],
                semantics=dict(read_only=True, guest_writes=False, guest_calls=False, blocks_guest=False,
                               null_pointer='the block was never found',
                               neither_flag='the request was refused or the read failed; the game does not retry',
                               request_count='a request made while the count is not 0 only raises it: nothing is loaded',
                               request_refused='accepted byte 0: the budget, an allocation or the start of the read',
                               camera_nan='no later camera position differs from NaN by the game\'s comparison, so a '
                                          'started grid never follows the camera again',
                               null_grid='the game then asks only whether the block is loaded',
                               inactive_cell='a zero word at cell_active_offset of the cell under the character'),
                runtime_accepted=False)


def validate_profile(profile):
    if json.dumps(profile, sort_keys=True) != json.dumps(expected_profile(), sort_keys=True):
        raise ValueError('level check profile identity mismatch')
    return profile


def load_profile(path=PROFILE):
    return validate_profile(json.loads(Path(path).read_text(encoding='utf-8')))


def fnv64(data):
    h = 14695981039346656037
    for b in data:
        h = ((h ^ b) * 1099511628211) & ((1 << 64) - 1)
    return h


def guard_header(profile):
    validate_profile(profile)
    m, b, r, g, a = (profile[key] for key in ('manager', 'block', 'request', 'grid', 'actor'))
    return '\n'.join([
        '/* Generated by tools/v212_level_check_profile.py: identities and offsets only, no original bytes. */',
        '#pragma once',
        'static constexpr mag::V212LevelGuard level_guards[] = {',
        *(f"    {{0x{s['address']:08x}u, {s['length']}u, 0x{s['fnv64']}ULL}}," for s in profile['guard_spans']),
        '};',
        f"static constexpr mag::V212LevelLayout level_layout = {{0x{m['ea'] + m['block_pointer_offset']:08x}u, "
        f"{b['status_offset']}u, {b['loaded_mask']}u, {b['pending_mask']}u,",
        '    ' + ', '.join(f"0x{m['ea'] + r[key + '_offset']:08x}u" for key in ('accepted', 'count', 'budget_used', 'budget_limit')) + ',',
        f"    0x{g['pointer_ea']:08x}u, {g['camera_x_offset']}u, {g['camera_z_offset']}u, {g['started_offset']}u,",
        f"    {g['origin_x_offset']}u, {g['origin_z_offset']}u, {g['cell_size_offset']}u, "
        f"{g['side_offset']}u, {g['cells_offset']}u, {g['cell_stride']}u, {g['cell_active_offset']}u,",
        f"    0x{a['handle_ea']:08x}u, 0x{a['table_ea']:08x}u, {a['table_entries_offset']}u, "
        f"{{0x{a['vtables'][0]:08x}u, 0x{a['vtables'][1]:08x}u}},",
        f"    {a['body_offset']}u, {{{a['body_path'][0]}u, {a['body_path'][1]}u}}, {a['position_offset']}u}};", ''])


def verify_engine(path, profile=None):
    profile = profile or load_profile()
    data = Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest() != ELF_SHA256:
        raise ValueError('level check engine ELF identity mismatch')
    verify_guard_spans(data, profile['guard_spans'])
    for span in profile['guard_spans']:
        if f"{fnv64(virtual_bytes(data, span['address'], span['length'])):016x}" != span['fnv64']:
            raise ValueError('level check loaded-image guard identity mismatch: ' + span['name'])
    for cell, address in TOC_CELLS.items():
        if struct.unpack('>I', virtual_bytes(data, cell, 4))[0] != address:
            raise ValueError(f'level check TOC cell 0x{cell:x} does not name the profiled object')
    return dict(target='retail-v2.12', image='mage_g', elf_sha256=ELF_SHA256,
                guards_verified=len(profile['guard_spans']), runtime_accepted=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('elf', type=Path)
    parser.add_argument('--header', type=Path)
    args = parser.parse_args()
    try:
        result = verify_engine(args.elf)
    except (OSError, ValueError) as error:
        parser.exit(1, f'{error}\n')
    if args.header:
        args.header.write_bytes(guard_header(load_profile()).encode('ascii'))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
