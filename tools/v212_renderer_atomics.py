"""Exact-image qualification for the optional deferred producer recorder."""
import argparse
import hashlib
import json
from pathlib import Path
from tools.prepare_inputs import ROOT,sha256_file
from tools.v212_launcher_profile import virtual_bytes

ELF_SHA256='705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3'
MODULES=[
    dict(address=0x141af80,length=2992,code_image_id=308268075,
         sha256='25fcc2bfde6a6825a737c942bd36db0b62a66346d539d048150ee59774c314aa',fnv64='45d72db64030883c'),
    dict(address=0x13e0900,length=15296,code_image_id=407581476,
         sha256='84b3324dc89e348d24d53fb172c79e3f08cdb4118dc453bcdc2b5c12042ef29d',fnv64='ee5716a2f30c18db'),
    dict(address=0x14d1680,length=12032,context_image_id=379826064,
         sha256='6a3af90518af72ed790b36b2081ab2040237d378bf3644d4461356b44bcfc58a',fnv64='89be35d279e17656')]
PRODUCER_SPANS=[{'name': 'constructor',
  'address': 11644764,
  'length': 76,
  'sha256': '3ca37ace0214039dd493cf25eeb73839fe9854cd13c6a9bf14b788ad6081dccf'},
 {'name': 'configuration_fields',
  'address': 11768732,
  'length': 296,
  'sha256': '589e5299e094c2fd7834579977287251e05e82e1d39604fcfffb237eb6a4ac2f'},
 {'name': 'gather_prefix_branch',
  'address': 11770632,
  'length': 208,
  'sha256': '8e412844e994ebb4e0f67a6871a020b7d39a5533ddca5902f015a1631124c2be'},
 {'name': 'append_gather_pair',
  'address': 11766552,
  'length': 224,
  'sha256': '88151c5a85217cf2646f8f3fa01c8598200f65069e58e8251c17b22f66e9c101'},
 {'name': 'build_record_and_list',
  'address': 11769960,
  'length': 536,
  'sha256': 'ffd9f5c145776e4376cd976035a88ccec87aedeebe42124ecc92671224e8863b'},
 {'name': 'finalize_header',
  'address': 11768316,
  'length': 416,
  'sha256': '8f6e7b6a94ab1f74017fdf27c6a72cc8d5531e43de56a844ba5faa821ba66b6c'},
 {'name': 'producer_submit_gate',
  'address': 1783644,
  'length': 200,
  'sha256': '0478eb3ce147a78acdc79be2f11052d36df4f6c46b21538149d4d1759f5bc6a3'},
 {'name': 'frame_rearm',
  'address': 1779328,
  'length': 84,
  'sha256': 'f87bd71d0a8ecc3d4ee4f86a6e11eaf50ee13600683fb027311208b9876c5561'},
 {'name': 'type1_publish_coordinates',
  'address': 8400952,
  'length': 68,
  'sha256': '7c37fca66227f7e19000dfaab3e175dca1cfe83fba508b29af902f74af8e5605'},
 {'name': 'type2_publish_coordinates',
  'address': 8398472,
  'length': 52,
  'sha256': 'cd76f603d7bec8ba7148a070ad390f7fd6fc2401e8f4d11f8acb045bac372aac'},
 {'name': 'type1_header_CAS',
  'address': 8395512,
  'length': 168,
  'sha256': 'b9782aeaf933ef5e2119eabc16c43d3df2d8ebf66c92238a3543d4cfd8b7fe13'},
 {'name': 'type2_header_CAS',
  'address': 8396104,
  'length': 208,
  'sha256': '2119f60eec10e0c10282cef237735b283c735300550d77b5717084cc215b72cc'}]
OBSERVATION={'current_racy': True,
 'slot_reuse_possible': True,
 'descriptor_ea': 24545552,
 'descriptor_bytes': 16,
 'descriptor_admission': 'actual next gate counter is exactly01768914',
 'header_stride': 8,
 'type_be16_offset': 2,
 'type1_record_word': 1,
 'encoded_bytes_mask': 511,
 'encoded_bytes_max': 256,
 'jobslot_alignment': 16,
 'jobslot_bytes': 688,
 'numeric_fields': [640, 648, 652, 656, 672, 676],
 'qualified_builder': 24552496,
 'require_self_equals_record': True,
 'gather_bytes': [256, 16],
 'prefix_bytes': [384, 4],
 'userdata_bytes': 8,
 'userdata_admission': 'inside recordEA..recordEA+encoded_bytes',
 'mapping': 'read-only VirtualQuery committed readable regions; no commits,guards,bitmap writes',
 'qualifications': 'current numeric memory only; no admission/completion/generation/historical K proof; '
                   'unknown metadata declines affected entry',
 'raw_header_cap': 32,
 'type1_metadata_indices': [0, 1, 2],
 'raw_header_count': 'min(observed BE16shared+70,32); explicit truncation; require same admitted '
                     'selection',
 'queue_writer_array_be32_offset': 32,
 'queue_before_after': ['submitted_BE16shared+70',
                        'next_BE16shared+72',
                        'selector_word',
                        'selected_array'],
 'queue_admission': 'validated handle; individually mapped read-only ranges; changes raw,unchanged not '
                    'atomic proof'}
# Frozen generic API and its complete implementation/MFC integration.
SDK_SOURCES={
    'runtime/spu/spu_atomic_record.h':'02a475d862d3a1a89895db41b4a24ce7507a0c54e264d32c9d188c4b19600ae8',
    'runtime/spu/spu_channels.c':'8ea0738734f493c2fc425af913afc4a06aa4672da5ddccfbe771eef714b782a6'}
# Reviewed203 changes only the default-lock GETLLAR publication boundary;
# recorder ABI/semantics stay unchanged. Bind complete semantic file pairs,
# independently of the whole runtime candidate revision/tree authority.
SDK_SOURCES_203=dict(SDK_SOURCES,**{
    'runtime/spu/spu_channels.c':'b504e9b161ffa35ba8ff4ff1bcaba17e19c28128b8c921772176a0b0216da521'})


def qualify_sdk_sources(sdk):
    for sources,number,revision in (
            (SDK_SOURCES,200,'b17c25aced5332229a05f33dfd0202bd17e3a567'),
            (SDK_SOURCES_203,203,'8e3196273cf5b66158577d8da518363f526a9e16')):
        if sources and all((Path(sdk)/name).is_file() and sha256_file(Path(sdk)/name)==digest
                for name,digest in sources.items()):
            return dict(sources),dict(source_pr=f'https://github.com/tekulvw/ps3recomp/pull/{number}',
                source_revision=revision,api_version=1,configure_ex_version=1)
    raise ValueError('Renderer recorder SDK source capability missing or changed')


SOURCES={
    'v212-renderer-atomics-adapter':'src/v212_renderer_atomics.cpp',
    'v212-renderer-atomics-header':'src/v212_renderer_atomics.h',
    'v212-renderer-atomics-profile':'profiles/retail-v2.12-renderer-atomics.json',
    'v212-renderer-atomics-tool':'tools/v212_renderer_atomics.py'}


def validate_profile(profile):
    expected=dict(schema_version=1,target='retail-v2.12',image='mage_g',elf_sha256=ELF_SHA256,
        word_ea=0x1768914,capacity=256,global_print_cap=256,dump_count=1,api_version=1,configure_ex_version=1,modules=MODULES,
        trigger='first original guarded WWS fence observed for250ms whose actual gate counter is01768914',
        qualification='raw code identities/operands/status only; candidate GET/PUT arithmetic is proposed, not committed delta; no decoded K',
        retention='last256 publication tickets; first retained and last retained, not first-ever; gaps/loss explicit',
        producer_spans=PRODUCER_SPANS,observation=OBSERVATION,
        runtime_accepted=False)
    if json.dumps(profile,sort_keys=True)!=json.dumps(expected,sort_keys=True):
        raise ValueError('Renderer atomic profile identity mismatch')
    return profile


def load_profile():
    return validate_profile(json.loads((ROOT/'profiles/retail-v2.12-renderer-atomics.json').read_text()))


def guard_header(profile):
    validate_profile(profile)
    return ('/* Exact producer module identities, metadata only. */\n#pragma once\n'
            'static constexpr RendererAtomicGuard renderer_atomic_guards[] = {\n'+
            ''.join(f"    {{0x{m['address']:08x}, {m['length']}, 0x{m['fnv64']}ULL}},\n" for m in profile['modules'])+'};\n')


def verify_engine(path):
    profile=load_profile();data=Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest()!=ELF_SHA256:raise ValueError('Renderer atomic engine ELF identity mismatch')
    for module in profile['modules']:
        image=virtual_bytes(data,module['address'],module['length'])
        h=14695981039346656037
        for value in image:h=((h^value)*1099511628211)&((1<<64)-1)
        if hashlib.sha256(image).hexdigest()!=module['sha256'] or f'{h:016x}'!=module['fnv64']:
            raise ValueError('Renderer atomic module identity mismatch')
    from tools.v212_launcher_profile import verify_guard_spans
    verify_guard_spans(data,PRODUCER_SPANS)
    return dict(target='retail-v2.12',image='mage_g',elf_sha256=ELF_SHA256,modules_verified=3,runtime_accepted=False)


def validate_capability(binary,runtime):
    if not SDK_SOURCES:raise ValueError('Renderer recorder SDK source capability is not yet qualified')
    sdk=Path(runtime['sdk_path']);receipt=json.loads(Path(binary).with_suffix('.receipt.json').read_text())
    extensions=receipt.get('extensions',{});native={}
    for name,relative in SOURCES.items():
        digest=sha256_file(ROOT/relative)
        if extensions.get(name,{}).get('sha256')!=digest:
            raise ValueError('Renderer recorder native capability missing or changed: '+name)
        native[relative]=digest
    header_hash=hashlib.sha256(guard_header(load_profile()).encode()).hexdigest()
    if extensions.get('v212-renderer-atomics-guard',{}).get('sha256')!=header_hash:
        raise ValueError('Renderer recorder module guard capability missing or changed')
    sdk_sources,component=qualify_sdk_sources(sdk)
    api_digest=sdk_sources.get('runtime/spu/spu_atomic_record.h')
    if not api_digest or extensions.get('v212-renderer-atomics-sdk-api',{}).get('sha256')!=api_digest:
        raise ValueError('Renderer recorder was built without the qualified SDK API')
    return dict(mode='deferred_renderer_producer_atomics',api_version=1,configure_ex_version=1,include_other_put_word_changes=True,word_ea=0x1768914,
        code_image_ids=[308268075,407581476],policy_context_image_id=379826064,
        unselected_capture='changed watched-word PUTLLC proposals, raw unqualified except source-qualified policy context0/379826064; no unselected GET/UC',capacity=256,global_record_print_cap=256,dump_count=1,
        clocks=dict(darwin='CLOCK_MONOTONIC_RAW with ps3_qpc_us bracket at dump; no direct subtraction',
            windows='QueryPerformanceCounter normalized ns',other='CLOCK_MONOTONIC ns'),
        trigger=load_profile()['trigger'],
        time_window=None,hot_printing=False,ppu_watch=False,implies_fence_trace=True,
        native_source_sha256=native,guard_sha256=header_hash,sdk_source_sha256=sdk_sources,component=component,
        source_revision=runtime['sdk_revision'],observation=OBSERVATION,runtime_accepted=False,
        limits='bounded ring is live best-effort; gaps/loss and timing cost remain; current guest metadata is sequential/racy; no all-writer or committed-delta proof',
        retention='last256 publication tickets; first/last retained only; overwritten/dropped/skipped explicit',
        qualification='raw operands/status; candidate proposed-minus-returned arithmetic is not committed delta or decoded K')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('elf',type=Path);parser.add_argument('--header',type=Path)
    args=parser.parse_args();result=verify_engine(args.elf)
    if args.header:args.header.write_bytes(guard_header(load_profile()).encode('ascii'))
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
