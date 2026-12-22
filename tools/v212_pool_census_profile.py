"""Exact-image profile for the lab-only retail 2.12 entity pool census (docs/v212-pool-census.md).

The profile holds guest addresses, layout offsets and code-span identities (SHA-256 and FNV-1a 64).
It holds no original bytes. `verify_engine` checks it against the 2.12 engine ELF; `--header`
writes the guard and layout header the observer compiles in.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys
if __package__ in (None,''):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools.v212_launcher_profile import virtual_bytes,verify_guard_spans

ROOT=Path(__file__).resolve().parents[1]
PROFILE=ROOT/'profiles/retail-v2.12-pool-census.json'
ELF_SHA256='705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3'
# Spans whose instructions establish the manager address, the record layout and the element identity block.
SPANS=(
    ('type_registration',0x5670c,156,'e377e6b581f2c07a3f1df103bd9604637f2fbc2e62a75d95ad2a5a9eecaadd4b','3b7a7300a37bbdb0'),
    ('family_iteration',0x25f9d0,260,'dc917bd51712e43452413e284185f0b40fe7b153ecc345b5bf3198074e1322d9','9fc1a8fd9c3aa622'),
    ('create_entity',0x25ebb0,468,'c69e32f6a5e3dd37f95b4bb0f74d756ba216b6850a76a3ffc87e6473a13b4c39','13ffa0cc165671a4'),
    ('family_configure',0x260158,412,'1ae673985238bb37589242eadc43aa1ee31315f076e822191f71679ca0f0554a','7a26f484912342f4'),
    ('manager_toc_cells',0x15e70c4,8,'50d3f64a2f55c0a4b80c68d9a0e217429dedd7538f07556e703df8c53cdee3e5','a00cc6afd99c3655'),
    # Spans whose instructions establish the decoded element fields (FIELDS).
    ('spawn_point_active',0xa8da0,284,'0b826743ad91866a832df4e4a58262dd13a21a4ad46b997b963e8f4030cb51fb','2093b285b28fd431'),
    ('objective_fsp_toggle',0x4f99f8,184,'0c9d7fa2557a287864b35980c4f19b3c3c25be44cc33c829506b5e819e8b3c07','78ed528eea45a256'),
    ('objective_map_status',0xbf640,336,'657500fe20ba55c661800b4f7644711b8cd2d06be0dc5d1fe28f51f808d89cfb','9efde65ec450cc08'),
    ('handle_lookup',0x190b08,168,'c57de0cf92c789fec9fdf5b795f700a7cfc27c267d7f040278c5bed95373ce6b','c0c14189f958151c'),
    ('spawn_selection',0x4c2970,416,'a11dc9a27d618c26058cf4d639bfbc70ffdce6b804798ba5aa68ca1b1bbe1afe','5b706838639aac83'),
    # Position (FIELDS position_*) and the objective trigger scan (TRIGGER_SCAN).
    ('gameobject_position',0xba5120,8,'77723566c4d502cc291b62beba24ac50c1a5675d4847de8bff6bed3e81f2b72e','8307f14ec3f4998a'),
    ('gameobject_set_position',0x25db94,28,'82a5f1d0ec82be033c4a5ba9a3b2c704314a0c2f625f486a5134120b44ba3739','9aade8154c87a1a0'),
    ('objective_trigger_ctor',0x61a1c8,340,'887f90bd4ffb2d0bfc85f770d1fd53801727739eb9295abe4bc4c226f6ef8b96','488b85c27959b8cb'),
    # The objective's trigger array (TRIGGER_SCAN array_offset).
    ('objective_trigger_array_init',0x4fde44,36,'1aeeaa42f6c0cf4b8736d885ce63c6116cc4d9cdc2d9b1627eb4b40f1c181e8e','310c29fbf0643ee7'),
    ('objective_trigger_append',0x4fa658,460,'de8ee56ce09eae23b75b38b8185f99c0c163edc3f342af0579517e0b6e4af450','8433d002a771c044'),
    ('objective_trigger_count',0x4fdfe8,28,'e0ed0f5393e1a982790cfdbbaddce170e9fbf914ae3e5f625ceb260e55b39a77','8958e1cf64259b67'),
    ('objective_trigger_attach',0x61c534,128,'aa8da51ef95e6818b8c3964bef0d16b32d0e27a955de968d21dcc0c176cf2d38','7022efbe9e655acf'),
    ('objective_trigger_vtable_cell',0x1606798,4,'b7ac88e9c0f034ae1456c4b813a7291cbe0b4af682b29fdbf4f2f8d6f729fd25','506e4478c5f5a7fa'),
    ('handle_table_toc_cell',0x15edf04,4,'3ea612d74c9a8b6cede9be794fd35e5618ab3abe169bb16e265f38fe133196c6','7d181477bd602297'),
    ('spawn_property_copy',0x5aa500,48,'2e64b52c84866f61bfb6162cd2dcf2068490a04c76bd0b0ef12bb6272b4fd19e','045d9ac166cf5bd5'),
    ('handle_allocate',0x190c6c,96,'2751bf08da533e418587d3082c39c43dc984dbd5b1d4cd07dfc15c016d070bfd','1fecd4d3bd1729f8'))
ALL=0xffffffff
# Decoded element fields, IDs and flags only: (family or ALL, name, offset, width, evidence).
FIELDS=(
    (ALL,'handle',4,4,'own handle: u16 index at +4, u16 salt at +6 (handle_lookup reads +6, release reads +4)'),
    (13,'state',124,4,'objective state index 0..13 (objective_map_status jump on +124)'),
    (13,'fsp_type',180,4,'forward-spawn type (objective_fsp_toggle reads +180)'),
    (13,'owner_team',184,2,'owner team (objective_map_status: lhz 64 from objective+120)'),
    (13,'forward_spawn_handle',464,4,'forward spawn point handle, u16 index and u16 salt (objective_fsp_toggle)'),
    (39,'active',124,1,'authored Active flag (spawn_property_copy: properties +60 to +124)'),
    (39,'team',128,4,'authored team (spawn_property_copy: properties +56 to +128)'),
    (39,'user_class',136,4,'authored user class (spawn_property_copy: properties +72 to +136)'),
    (39,'category',140,4,'authored category (spawn_property_copy: properties +76 to +140)'),
    (39,'fsp_enabled',125,1,'forward-spawn enable byte: 0 until an objective toggle sets it; read only for '
     'entity-linked types 4..9 without a linked entity (spawn_point_active)'),
    (39,'spawn_type',132,4,'spawn type; 4..9 are entity-linked (spawn_point_active)'),
    (39,'linked_handle',144,4,'gating vehicle/emplacement handle, u16 index and u16 salt (spawn_point_active)'),
    *((fam,f'position_{axis}',32+4*i,4,'GameObject position float bits (gameobject_position: vslot 19 loads the '
       'vector at +32, not overridden by this family; gameobject_set_position stores it)')
      for fam in (13,39,45) for i,axis in enumerate('xyz')))
# Objective trigger objects are heap objects (224 bytes, factory at 0xdb478c), not pooled entities. Each objective
# holds its own in an array of u32 pointers: begin at +404, end at +408, end of storage at +412. The constructor
# zeroes the three words (objective_trigger_array_init), a trigger appends itself at the end when it attaches to
# its objective (objective_trigger_attach, objective_trigger_append), and readers take (end - begin) / 4 as the
# count (objective_trigger_count). Attaching also stores the objective's ObjectID in the trigger at +172. Entries are checked against the ClientObjectiveTrigger vtable (cell 0x1606798).
TRIGGER_SCAN=dict(families=[13],vtables=[0x1567ce8],array_offset=404,max_entries=64,object_bytes=224,owner_offset=172,
    # The global handle table (handle_lookup/handle_allocate): the word at 0x1680370 (TOC cell 0x15edf04) points to
    # it; entry i (1..65535) is the u32 at base + 40 + 4*i, an object pointer when live (else a free-list index).
    # Every live entry whose object has a scanned vtable is listed, in handle-index order.
    handle_table_global=0x1680370,handle_entries_offset=40,max_handles=65535,max_objects=512)
SETTLE_TYPES=(13,39,45,14)


def expected_profile():
    return dict(schema_version=1,target='retail-v2.12',image='mage_g',elf_sha256=ELF_SHA256,
        manager=dict(ea=0x1784290,state_ea=0x1784280,ready_value=2,toc=0x15eca10,
            state_toc_cell=0x15e70c4,manager_toc_cell=0x15e70c8,type_count_offset=40,records_offset=48),
        record=dict(size=160,stride_offset=12,capacity_offset=16,type_offset=20,bitmap_offset=24,
            bitmap_words=32,count_offset=152,storage_offset=156),
        element=dict(token_offset=20,object_id_offset=24,object_id_tag=0x800000),
        settle=dict(types=list(SETTLE_TYPES),stable_polls=10,require_type=13),
        limits=dict(max_types=256,max_snapshots=256,max_raw_read_bytes=16*1024*1024,
            default_poll_ms=500,min_poll_ms=50,max_poll_ms=5000,min_raw_bytes=32,max_raw_bytes=512),
        guard_spans=[dict(name=n,address=a,length=l,sha256=s,fnv64=f) for n,a,l,s,f in SPANS],
        fields=[dict(family=None if fam==ALL else fam,name=n,offset=o,width=w,evidence=e) for fam,n,o,w,e in FIELDS],
        trigger_scan=dict(TRIGGER_SCAN),
        # Turrets (21) are scanned for words pointing at the start of another pooled element (their parent
        # vehicle or emplacement), within the first ref_bytes of the element.
        element_refs=dict(families=[21],ref_bytes=512),
        spawn_selection=dict(message='CharacterSpawnSelection 0x022B u16',value='family 39 pool slot',
            evidence='spawn_selection: the u16 forms 0x27800000|slot and is checked against the family 39 bitmap'),
        semantics=dict(read_only=True,guest_writes=False,guest_calls=False,blocks_guest=False,
            concurrent_best_effort=True,default_output='identities and IDs only'),
        runtime_accepted=False)


def validate_profile(profile):
    if json.dumps(profile,sort_keys=True)!=json.dumps(expected_profile(),sort_keys=True):
        raise ValueError('pool census profile identity mismatch')
    return profile


def load_profile(path=PROFILE):
    return validate_profile(json.loads(Path(path).read_text()))


def fnv64(data):
    h=14695981039346656037
    for b in data:h=((h^b)*1099511628211)&((1<<64)-1)
    return h


def guard_header(profile):
    validate_profile(profile)
    m,r,e,s=profile['manager'],profile['record'],profile['element'],profile['settle']
    lines=['/* Generated by tools/v212_pool_census_profile.py: identities and offsets only, no original bytes. */',
        '#pragma once',
        'static constexpr CensusGuard census_guards[] = {']
    lines+=[f"    {{0x{g['address']:08x}u, {g['length']}u, 0x{g['fnv64']}ULL}}," for g in profile['guard_spans']]
    lines+=['};',
        f"static constexpr CensusLayout census_layout = {{0x{m['ea']:08x}u, 0x{m['state_ea']:08x}u, {m['ready_value']}u,",
        f"    {m['type_count_offset']}u, {m['records_offset']}u, {r['size']}u, {r['stride_offset']}u, {r['capacity_offset']}u,",
        f"    {r['type_offset']}u, {r['bitmap_offset']}u, {r['bitmap_words']}u, {r['count_offset']}u, {r['storage_offset']}u,",
        f"    {e['token_offset']}u, {e['object_id_offset']}u, 0x{e['object_id_tag']:06x}u}};",
        'static constexpr uint32_t census_settle_types[] = {'+', '.join(f'{t}u' for t in s['types'])+'};',
        f"static constexpr unsigned census_stable_polls = {s['stable_polls']}u;",
        f"static constexpr uint32_t census_settle_require_type = {s['require_type']}u;",
        'static constexpr CensusField census_fields[] = {']
    lines+=[f"    {{0x{(0xffffffff if f['family'] is None else f['family']):08x}u, {f['offset']}u, {f['width']}u, \"{f['name']}\"}},"
            for f in profile['fields']]
    lines+=['};']
    t=profile['trigger_scan']
    lines+=['static constexpr uint32_t census_trigger_vtables[] = {'+', '.join(f'0x{v:08x}u' for v in t['vtables'])+'};',
        'static constexpr uint32_t census_trigger_families[] = {'+', '.join(f'{v}u' for v in t['families'])+'};',
        f"static constexpr CensusTriggerScan census_trigger_scan = {{{t['array_offset']}u, "
        f"{t['max_entries']}u, {t['object_bytes']}u, 0x{t['handle_table_global']:08x}u, {t['handle_entries_offset']}u, "
        f"{t['max_handles']}u, {t['max_objects']}u}};"]
    r=profile['element_refs']
    lines+=['static constexpr uint32_t census_ref_families[] = {'+', '.join(f'{v}u' for v in r['families'])+'};',
        f"static constexpr uint32_t census_ref_bytes = {r['ref_bytes']}u;",'']
    return '\n'.join(lines)


def verify_engine(path,profile=None):
    profile=profile or load_profile();data=Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest()!=ELF_SHA256:raise ValueError('pool census engine ELF identity mismatch')
    verify_guard_spans(data,profile['guard_spans'])
    for span in profile['guard_spans']:
        if f"{fnv64(virtual_bytes(data,span['address'],span['length'])):016x}"!=span['fnv64']:
            raise ValueError('pool census loaded-image guard identity mismatch: '+span['name'])
    m=profile['manager']
    cells=struct.unpack('>II',virtual_bytes(data,m['state_toc_cell'],8))
    if cells!=(m['state_ea'],m['ea']) or m['manager_toc_cell']!=m['state_toc_cell']+4:
        raise ValueError('pool census manager TOC cells do not name the profiled manager')
    return dict(target='retail-v2.12',image='mage_g',elf_sha256=ELF_SHA256,
        guards_verified=len(profile['guard_spans']),runtime_accepted=False)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('elf',type=Path);parser.add_argument('--header',type=Path)
    args=parser.parse_args()
    try:result=verify_engine(args.elf)
    except (OSError,ValueError) as error:parser.exit(1,f'{error}\n')
    if args.header:args.header.write_bytes(guard_header(load_profile()).encode('ascii'))
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
