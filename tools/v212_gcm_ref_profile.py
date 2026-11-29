"""Exact-image metadata for the optional read-only GCM reference-wait observer."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
if __package__ in (None,''):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools.prepare_inputs import ROOT,sha256_file
from tools.v212_launcher_profile import virtual_bytes,verify_guard_spans

ELF_SHA256='705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3'
SPANS=(
    ('frame_wait',0x1b2624,1192,'9c4ba8a468d0fc4e4c4261fb1962d22b37b95fccc88e8150700c91075850e34f','cd768388e161bbe0'),
    ('control_slot_toc',0x15ee7b4,4,'947b3fb4f628ff2f955b292642a7156c007760f6420e4222e06e9182f145df90','6764c17842344f5c'))
SOURCES={
    'v212-gcm-ref-adapter':'src/v212_gcm_ref_observer.cpp',
    'v212-gcm-ref-header':'src/v212_gcm_ref_observer.h',
    'v212-gcm-ref-profile':'profiles/retail-v2.12-gcm-ref.json',
    'v212-gcm-ref-tool':'tools/v212_gcm_ref_profile.py'}
# Published semantic component; actual whole runtime identity remains independent.
SDK_SOURCES={
    'libs/video/gcm_read_snapshot.h':'8c334f8e374f42962b8600688f92788102a5d3ad3319d94c0bacfdc456f1581c',
    'libs/video/cellGcmSys.c':'eb77911a3f416e2d8414ffd67907d3932cf81b14fe34782217efc19406eb69fc'}
SDK_COMPONENT=dict(source_pr='https://github.com/tekulvw/ps3recomp/pull/204',
    source_revision='f066b60ca98fbb2ed8260878ef03fe5d06f4e389',api_version=1)


def expected_profile():
    return dict(schema_version=1,target='retail-v2.12',image='mage_g',elf_sha256=ELF_SHA256,
        wait=dict(syscall=141,sleep_us=10,guest_sc=0x1b29c8,admission_lr=0x1b299c,
            toc=0x15eca10,control_slot=0x173fd84,target_register=30,renderer_register=31,control_slot_register=28),
        guard_spans=[dict(name=name,address=a,length=n,sha256=sha,fnv64=fnv) for name,a,n,sha,fnv in SPANS],
        limits=dict(minimum_wait_us=250000,interval_us=1000000,records=8),
        semantics=dict(original_handler_once=True,preserve_context_result_errno=True,
            read_only=True,current_racy=True,guest_writes=False,kick=False,decode=False,flush=False,
            hot_tracking=False,vm_helpers=False,busy='decline SDK metadata; retain bounded numeric status',
            predicate='signed32(control.reference - captured target) < 0; observer never changes the predicate'),
        snapshot_api_version=1,runtime_accepted=False)


def validate_profile(profile):
    if json.dumps(profile,sort_keys=True)!=json.dumps(expected_profile(),sort_keys=True):
        raise ValueError('GCM reference source profile identity mismatch')
    return profile


def load_profile():
    return validate_profile(json.loads((ROOT/'profiles/retail-v2.12-gcm-ref.json').read_text()))


def guard_header(profile):
    validate_profile(profile)
    return ('/* Exact image identities only; no original instructions. */\n#pragma once\n'
        'static constexpr RefGuard ref_guards[] = {\n'+
        ''.join(f"    {{0x{s['address']:08x}, {s['length']}, 0x{s['fnv64']}ULL}},\n" for s in profile['guard_spans'])+'};\n')


def verify_engine(path):
    profile=load_profile();data=Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest()!=ELF_SHA256:raise ValueError('GCM reference engine ELF identity mismatch')
    verify_guard_spans(data,profile['guard_spans'])
    for span in profile['guard_spans']:
        h=14695981039346656037
        for b in virtual_bytes(data,span['address'],span['length']):h=((h^b)*1099511628211)&((1<<64)-1)
        if f'{h:016x}'!=span['fnv64']:raise ValueError('GCM reference loaded-image guard identity mismatch')
    return dict(target='retail-v2.12',image='mage_g',elf_sha256=ELF_SHA256,guards_verified=2,runtime_accepted=False)


def validate_capability(binary,runtime):
    if not SDK_SOURCES or not SDK_COMPONENT:raise ValueError('GCM reference SDK query source is not qualified')
    extensions=json.loads(Path(binary).with_suffix('.receipt.json').read_text()).get('extensions',{})
    native={}
    for name,relative in SOURCES.items():
        digest=sha256_file(ROOT/relative)
        if extensions.get(name,{}).get('sha256')!=digest:
            raise ValueError('GCM reference native capability missing or changed: '+name)
        native[relative]=digest
    guard=hashlib.sha256(guard_header(load_profile()).encode()).hexdigest()
    if extensions.get('v212-gcm-ref-guard',{}).get('sha256')!=guard:
        raise ValueError('GCM reference generated guard capability missing or changed')
    sdk=Path(runtime['sdk_path'])
    for relative,digest in SDK_SOURCES.items():
        if not (sdk/relative).is_file() or sha256_file(sdk/relative)!=digest:
            raise ValueError('GCM reference SDK source missing or changed: '+relative)
    api=SDK_SOURCES.get('libs/video/gcm_read_snapshot.h')
    if not api or extensions.get('v212-gcm-ref-sdk-api',{}).get('sha256')!=api:
        raise ValueError('GCM reference build lacks the qualified SDK query API')
    return dict(mode='gcm_reference_wait',flag='MAG_V212_GCM_REF_TRACE=1',
        native_source_sha256=native,sdk_source_sha256=dict(SDK_SOURCES),guard_sha256=guard,
        component=dict(SDK_COMPONENT),source_revision=runtime['sdk_revision'],api_version=1,
        wait=dict(load_profile()['wait']),limits=dict(load_profile()['limits']),
        current_racy=True,guest_writes=False,hot_tracking=False,vm_helpers=False,
        busy='bounded numeric query status only; no unavailable metadata',runtime_accepted=False)


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('elf',type=Path)
    parser.add_argument('--header',type=Path);args=parser.parse_args();result=verify_engine(args.elf)
    if args.header:args.header.write_bytes(guard_header(load_profile()).encode('ascii'))
    print(json.dumps(result,indent=2))

if __name__=='__main__':main()
