"""Exact-image metadata and immutable guards for a read-only WWS fence observer."""
import argparse
import hashlib
import json
from pathlib import Path
from tools.prepare_inputs import sha256_file
from tools.v212_launcher_profile import virtual_bytes, verify_guard_spans

ROOT=Path(__file__).resolve().parents[1]
ELF_SHA256='705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3'
SPANS=(
    (0x1a5ba8,204,'d9691db14a9724d46dd5a49e0c438219172d0c47c75e9c294d8b5f1d211ffffe','7f26d435e7839e13'),
    (0x7ffd40,156,'27498f4ec47dc327177c7333e21f2a48cadd955e640e29a9e5a060702af36ac5','2bfd20da78aab846'),
    (0xb7f814,16,'ec1f53141ed0e5c5ec1e40e6850f444d4f3d365fbe3c39da594ec72e0c6a0d68','52849b46236f3a79'))
POLICY=dict(address=0x14d1680,length=12032,ls_base=0xa00,
    sha256='6a3af90518af72ed790b36b2081ab2040237d378bf3644d4461356b44bcfc58a',
    spans=[dict(name=name,ls_start=start,ls_end_exclusive=end,sha256=digest) for name,start,end,digest in (
        ('claim',0x2398,0x254c,'06a3b69acdb0bf4a9088ab00167fcbdf072b890a0aaf2771ec47250f47751840'),
        ('selector_addressing',0x23c8,0x23f0,'444d9d1a1b1645a86f562a569fced6c9c87707291ed50c8955806f21c76fdf1c'),
        ('dependency_counter',0x2550,0x25dc,'a2ccd8cb7172e6db6ab9ba526aff1ac8ff62f910d2f12381584d9e834e0a64af'))],
    selector_qualification='PM rotates full shared+8 word; LQD LS addressing and rotqby discard upper-half address contribution for snapshot lowBE16 values0..3; no explicit PM u16 extraction claimed')
ENTRY_OBSERVATION=dict(selector_raw_be32_offset=8,selector_snapshot_be16_offset=10,selector_max=3,
    array_vector_be32_offset=0x30,marker_offset=0x40,marker_stride=16,next_be16_offset=2,
    entry_stride=8,entry_bytes=8,entry_type_be16_offset=2,
    address_arithmetic='u64 arrayEA+8*N; reject null,guest32 overflow,out-of-bounds; no modulo or capacity mask',
    counter_types=[2,5],counter_pointer_entry_be32_offset=4,counter_bytes=4,
    counter_count_be16_offset=0,counter_wid_u8_offset=2,counter_ready_u8_offset=3,
    invalid_metadata='decline only affected entry/counter; preserve primary snapshot and original timer')
CAPABILITY_SOURCES={
    'v212-wws-fence-adapter':'src/v212_wws_fence_observer.cpp',
    'v212-wws-fence-header':'src/v212_wws_fence_observer.h',
    'v212-wws-fence-profile':'profiles/retail-v2.12-wws-fence.json',
    'v212-wws-fence-tool':'tools/v212_wws_fence_profile.py'}


def validate_profile(profile):
    expected=dict(schema_version=1,target='retail-v2.12',image='mage_g',elf_sha256=ELF_SHA256,policy=POLICY,
        sleep_lrs=[0x1a5bfc,0x1a5c44],guard_spans=[dict(name=name,address=a,length=n,sha256=sha,fnv64=fnv)
            for name,(a,n,sha,fnv) in zip(('wait','marker_predicate','marker_veneer'),SPANS)],
        semantics=dict(job_register=28,token_register=30,token_offset=0x2a0,handle_offset=0x2a4,
            module_pointer_offset=0x288,handle_shared_word_offset=0,channel=3,channel_offset=0x70,
            marker_fields_be16=8,opaque_shared_be32_range=[0,0x6c],
            observed_clock='existing ps3_qpc_us admission sample',entry_observation=ENTRY_OBSERVATION,
            predicate='unsigned min(fields[1:8]) >= token; field0 excluded; no wrap arithmetic',
            sleep_us=10,countdown_register=31,read_only=True,whole_line_atomic=False),
        runtime_accepted=False)
    # Canonical JSON also distinguishes booleans from integer metadata and
    # rejects extra fields rather than quietly accepting an altered review.
    if json.dumps(profile,sort_keys=True)!=json.dumps(expected,sort_keys=True):
        raise ValueError('WWS fence source profile identity mismatch')
    return profile


def load_profile():
    return validate_profile(json.loads((ROOT/'profiles/retail-v2.12-wws-fence.json').read_text()))


def guard_header(profile):
    validate_profile(profile)
    return ('/* Generated metadata only; exact loaded-image guard identities. */\n#pragma once\n'
            'static constexpr FenceGuard fence_guards[] = {\n'+
            ''.join(f"    {{0x{s['address']:08x}, {s['length']}, 0x{s['fnv64']}ULL}},\n"
                    for s in profile['guard_spans'])+'};\n')


def verify_engine(path):
    profile=load_profile();data=Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest()!=ELF_SHA256:
        raise ValueError('WWS fence engine ELF identity mismatch')
    verify_guard_spans(data,profile['guard_spans'])
    for span in profile['guard_spans']:
        h=14695981039346656037
        for byte in virtual_bytes(data,span['address'],span['length']):
            h=((h^byte)*1099511628211)&((1<<64)-1)
        if f'{h:016x}'!=span['fnv64']:
            raise ValueError('WWS fence loaded-image guard mismatch')
    policy=profile['policy']
    image=virtual_bytes(data,policy['address'],policy['length'])
    if hashlib.sha256(image).hexdigest()!=policy['sha256']:
        raise ValueError('WWS next-entry policy identity mismatch')
    for span in policy['spans']:
        start=span['ls_start']-policy['ls_base'];end=span['ls_end_exclusive']-policy['ls_base']
        if not 0<=start<end<=len(image) or hashlib.sha256(image[start:end]).hexdigest()!=span['sha256']:
            raise ValueError('WWS next-entry policy span mismatch')
    return dict(target='retail-v2.12',image='mage_g',elf_sha256=ELF_SHA256,
                guard_spans_verified=len(SPANS),policy_sha256=policy['sha256'],
                policy_spans_verified=len(policy['spans']),runtime_accepted=False)


def validate_capability(binary):
    receipt=json.loads(Path(binary).with_suffix('.receipt.json').read_text())
    extensions=receipt.get('extensions',{})
    sources={}
    for name,relative in CAPABILITY_SOURCES.items():
        digest=sha256_file(ROOT/relative)
        if extensions.get(name,{}).get('sha256')!=digest:
            raise ValueError('WWS fence capability source is missing or changed: '+name)
        sources[relative]=digest
    header_digest=hashlib.sha256(guard_header(load_profile()).encode()).hexdigest()
    if extensions.get('v212-wws-fence-guard',{}).get('sha256')!=header_digest:
        raise ValueError('WWS fence generated guard capability is missing or changed')
    return dict(source_sha256=sources,guard_sha256=header_digest,snapshot_limit=8,
                interval_us=1000000,minimum_wait_us=250000,guest_writes=False,
                flag='MAG_V212_WWS_FENCE_TRACE=1',runtime_accepted=False)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('elf',type=Path)
    parser.add_argument('--header',type=Path)
    args=parser.parse_args()
    result=verify_engine(args.elf)
    if args.header:args.header.write_bytes(guard_header(load_profile()).encode('ascii'))
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
