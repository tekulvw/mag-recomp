#!/usr/bin/env python3
"""Prepare a private, fixed-width 2.12 news URL override; never install or connect."""
import argparse
import ipaddress
import json
from pathlib import Path
import re
import shutil
import struct
import sys
from urllib.parse import urlsplit

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import psarc
from tools.v212_boot_probe import ARCHIVE, MEMBER, TARGET, validate_archive_settings
from tools.v212_connected_probe import validate_settings as validate_connected_settings
from tools.verified_spu_jobs import fresh_output

COMPILED = '/run/mag/ps3/global_resources/data_scripts.zrb'
LOOSE = '/run/mag/ps3/scripts/news.zpr'
# Input identities and record locations only; no original script or resource bytes.
PROFILE = dict(
    source_sha256='673633164c25bab355a7d42db02d9ffed3da8c96844998841cce72fa21903a4a',
    settings_receipt_sha256='91cc877f55627a4bae29fd52454a19c7c0ab89a6e7a9a7afa24731a35d23157f',
    settings_member_sha256='869c18a6934a271e122212e46b0fc12673f177b0849f519b1ffef32cd7f4c101',
    compiled_sha256='ac1e825d4bc9e4d78093fe04a46427944608999ec611ed90c38b4da43bc8a580',
    loose_sha256='35d6ae6f849e292dfd43641531cdbdf0ecf66222fb657f977b8204af96e64205',
    members=744, compiled_bytes=963840, loose_bytes=221,
    compiled_shape=[415, 963840, 1052782, 15], record_offset=0x10391,
    record_end=0x10511, url_offset=0x1041a)
_PRIVATE = tuple(ipaddress.IPv4Network(value) for value in
                 ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.0/8'))


def news_route(value):
    """One canonical HTTP/80 literal private IPv4 base with a clean path prefix."""
    if not isinstance(value, str) or not value.isascii() or len(value.encode('ascii')) != 34:
        raise ValueError('News URL must contain exactly 34 ASCII bytes')
    parsed = urlsplit(value)
    try:
        address = ipaddress.IPv4Address(parsed.hostname or '')
    except ipaddress.AddressValueError as exc:
        raise ValueError('News URL requires a canonical private or loopback IPv4 literal') from exc
    if (not any(address in network for network in _PRIVATE) or
            parsed.netloc != str(address) or parsed.scheme != 'http' or
            parsed.query or parsed.fragment or
            not re.fullmatch(r'/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*', parsed.path) or
            value != 'http://' + str(address) + parsed.path):
        raise ValueError('News URL must be canonical HTTP/80 with a private IPv4 and clean prefix')
    return dict(method='GET', scheme='http', host=str(address), port=80, path=parsed.path+'/index.xml')


def _json_bytes(value):
    return (json.dumps(value, indent=2)+'\n').encode()


def _payloads(source, url, profile):
    entries, names, extract, _, _, bs = psarc.parse(source)
    if len(entries) != profile['members'] or bs != 65536:
        raise ValueError('News archive member count or block size changed')
    payload = {}
    for member in (COMPILED, LOOSE, MEMBER):
        if names.count(member) != 1:
            raise ValueError('Expected one qualified news/settings member')
        payload[member] = extract(names.index(member)+1)
    compiled, loose = payload[COMPILED], payload[LOOSE]
    if (len(compiled) != profile['compiled_bytes'] or len(loose) != profile['loose_bytes'] or
            psarc.digest(compiled) != profile['compiled_sha256'] or
            psarc.digest(loose) != profile['loose_sha256'] or
            list(entries[names.index(COMPILED)+1]) != profile['compiled_shape'] or
            psarc.digest(payload[MEMBER]) != profile['settings_member_sha256']):
        raise ValueError('Qualified news carrier or settings identity changed')
    record, end, slot = (profile[key] for key in ('record_offset', 'record_end', 'url_offset'))
    if (not 0 <= record < slot-8 < slot+35 <= end <= len(compiled)-4 or
            struct.unpack_from('>I', compiled, record)[0] != 0x600df00d or
            struct.unpack_from('>II', compiled, record+28) != (0xd67acf1b, 0xddb33dd6) or
            struct.unpack_from('>I', compiled, end)[0] != 0x600df00d or
            struct.unpack_from('>II', compiled, slot-8) != (43, 35) or compiled[slot+34] != 0):
        raise ValueError('Typed NewsProperties record or fixed string slot changed')
    matches = list(re.finditer(rb'''(?m)^([ \t]*NewsURL[ \t]*=[ \t]*)(["'])([^\r\n]*?)\2([ \t]*,?[ \t]*\r?)$''', loose))
    if len(matches) != 1 or matches[0][3] != compiled[slot:slot+34]:
        raise ValueError('Loose live NewsURL must uniquely match the typed record')
    encoded = url.encode('ascii'); match = matches[0]
    changed_compiled = compiled[:slot]+encoded+compiled[slot+34:]
    changed_loose = loose[:match.start(3)]+encoded+loose[match.end(3):]
    if len(changed_compiled) != len(compiled) or len(changed_loose) != len(loose):
        raise ValueError('News override must not resize either resource')
    return payload, {COMPILED: changed_compiled, LOOSE: changed_loose}


def _metadata_edits(before, after, report):
    entries, names, _, start, width, _ = psarc.parse(before)
    target = names.index(report['member'])+1; index, _, _, count = entries[target]
    allowed = set(range(32+target*30+25, 32+target*30+30))
    allowed.update(range(start+index*width, start+(index+count)*width))
    changed = [i for i, value in enumerate(before) if after[i] != value]
    if any(i not in allowed for i in changed):
        raise ValueError('Append changed bytes outside target PSARC metadata')
    edits = []
    for i in changed:
        if edits and i == edits[-1]['offset']+len(bytes.fromhex(edits[-1]['before'])):
            edits[-1]['before'] += before[i:i+1].hex(); edits[-1]['after'] += after[i:i+1].hex()
        else:
            edits.append(dict(offset=i, before=before[i:i+1].hex(), after=after[i:i+1].hex()))
    return dict(report, metadata_edits=edits)


def _undo_step(data, report, member):
    if (report.get('member') != member or report.get('output_bytes') != len(data) or
            report.get('output_sha256') != psarc.digest(data)):
        raise ValueError('News append chain output identity changed')
    size = report.get('source_bytes')
    if type(size) is not int or not 32 <= size < len(data):
        raise ValueError('News append chain source size changed')
    entries, names, extract, start, width, bs = psarc.parse(data)
    if names.count(member) != 1:
        raise ValueError('News append chain member changed')
    target = names.index(member)+1; index, _, offset, count = entries[target]
    stored = sum(int.from_bytes(data[start+i*width:start+(i+1)*width], 'big') or bs
                 for i in range(index, index+count))
    if offset != size or stored != len(data)-size:
        raise ValueError('News append chain is not a contiguous target-only append')
    allowed = set(range(32+target*30+25, 32+target*30+30))
    allowed.update(range(start+index*width, start+(index+count)*width))
    restored = bytearray(data[:size]); seen = set()
    edits = report.get('metadata_edits')
    if not isinstance(edits, list) or not 1 <= len(edits) <= 64:
        raise ValueError('News append chain requires bounded metadata edits')
    for edit in edits:
        old, new = bytes.fromhex(edit['before']), bytes.fromhex(edit['after'])
        at = edit['offset']
        if (type(at) is not int or not 1 <= len(old) <= 64 or len(old) != len(new) or
                any(i not in allowed or i in seen for i in range(at, at+len(old))) or
                bytes(restored[at:at+len(old)]) != new):
            raise ValueError('News append chain metadata changed')
        seen.update(range(at, at+len(old))); restored[at:at+len(old)] = old
    restored = bytes(restored)
    if psarc.digest(restored) != report.get('source_sha256'):
        raise ValueError('News append chain source identity changed')
    before_entries, before_names, before_extract, *_ = psarc.parse(restored)
    if (before_names != names or report.get('entry') != target or
            report.get('members_verified') != len(entries) or
            report.get('unrelated_members_unchanged') != len(entries)-1 or
            report.get('before_member_sha256') != psarc.digest(before_extract(target)) or
            report.get('after_member_sha256') != psarc.digest(extract(target)) or
            report.get('old_payload_offset') != before_entries[target][2] or
            report.get('new_payload_offset') != size or
            report.get('appended_compressed_bytes') != stored or
            (member == COMPILED and report.get('blocks_replaced') != count)):
        raise ValueError('News append step member proof changed')
    return restored


def validate_prepared_news(hdd_root, settings_receipt_path, news_receipt_path, *, _profile=PROFILE):
    """Pure final-archive/settings/chain validation for an owned launcher harness."""
    hdd_root, settings_receipt_path, news_receipt_path = map(Path, (hdd_root, settings_receipt_path, news_receipt_path))
    raw_receipt = news_receipt_path.read_bytes(); chain = json.loads(raw_receipt)
    route = news_route(chain['news_url'])
    if (chain.get('schema_version') != 1 or chain.get('target') != TARGET or
            chain.get('archive') != ARCHIVE or chain.get('http_route') != route or
            chain.get('source_archive_sha256') != _profile['source_sha256'] or
            chain.get('prior_settings_receipt_sha256') != _profile['settings_receipt_sha256'] or
            chain.get('settings_receipt_sha256') != psarc.digest(settings_receipt_path.read_bytes())):
        raise ValueError('News receipt target, route or settings binding changed')
    proof, settings = validate_archive_settings(hdd_root, settings_receipt_path)
    final = (hdd_root/ARCHIVE).read_bytes()
    if (psarc.digest(final) != chain.get('final_sha256') or
            settings.get('source_sha256') != chain.get('intermediate_sha256') or
            settings.get('before_member_sha256') != settings.get('after_member_sha256') or
            settings.get('after_member_sha256') != _profile['settings_member_sha256']):
        raise ValueError('News final settings reapplication proof changed')
    steps = chain.get('steps')
    if not isinstance(steps, list) or len(steps) != 3:
        raise ValueError('News receipt requires exactly three append steps')
    if (steps[-1].get('source_sha256') != chain.get('intermediate_sha256') or
            any(settings.get(key) != value for key, value in steps[-1].items() if key != 'metadata_edits') or
            chain.get('installed') is not False or chain.get('network_contacted') is not False):
        raise ValueError('Flat settings proof must describe the actual final append step')
    source = final
    for report, member in zip(reversed(steps), (MEMBER, LOOSE, COMPILED)):
        source = _undo_step(source, report, member)
    if psarc.digest(source) != _profile['source_sha256']:
        raise ValueError('News chain does not restore the approved original archive')
    old, desired = _payloads(source, chain['news_url'], _profile)
    entries, names, extract, *_ = psarc.parse(final)
    before_names = psarc.parse(source)[1]; before_extract = psarc.parse(source)[2]
    if names != before_names:
        raise ValueError('News archive member names changed')
    for i, name in enumerate(['<names>']+names):
        if extract(i) != (desired[name] if name in desired else before_extract(i)):
            raise ValueError('News archive changed an unexpected decoded member')
    if (chain.get('members_verified') != len(entries) or chain.get('decoded_members_changed') != 2 or
            chain.get('unrelated_members_unchanged') != len(entries)-2):
        raise ValueError('News aggregate member proof changed')
    return dict(target=TARGET, archive_sha256=psarc.digest(final),
                settings_receipt_sha256=psarc.digest(settings_receipt_path.read_bytes()),
                news_receipt_sha256=psarc.digest(raw_receipt), news_url=chain['news_url'], http_route=route,
                source_archive_sha256=_profile['source_sha256'],
                prior_settings_receipt_sha256=_profile['settings_receipt_sha256'],
                settings_member_sha256=proof['member_sha256'])


def prepare(hdd_root, settings_receipt_path, news_url, output, *, _profile=PROFILE):
    route = news_route(news_url)
    hdd_root, settings_receipt_path, output = map(Path, (hdd_root, settings_receipt_path, output))
    if output.exists() or output.is_symlink():
        raise ValueError('News output must be a fresh private directory')
    a, b = output.resolve(), hdd_root.resolve()
    if a == b or a in b.parents or b in a.parents or a == settings_receipt_path.resolve():
        raise ValueError('News output must be separate from its input archive and receipt')
    prior_bytes = settings_receipt_path.read_bytes(); prior = json.loads(prior_bytes)
    if psarc.digest(prior_bytes) != _profile['settings_receipt_sha256']:
        raise ValueError('Approved prior settings receipt changed')
    validate_connected_settings(hdd_root, settings_receipt_path, prior['destination']['ip'])
    source = (hdd_root/ARCHIVE).read_bytes()
    if psarc.digest(source) != _profile['source_sha256'] or settings_receipt_path.read_bytes() != prior_bytes:
        raise ValueError('Approved source archive or prior settings receipt changed')
    old, desired = _payloads(source, news_url, _profile)
    compiled, first = psarc.replace_same_size_blocks(source, COMPILED, desired[COMPILED])
    intermediate, second = psarc.replace(compiled, LOOSE, desired[LOOSE])
    final, last = psarc.replace(intermediate, MEMBER, old[MEMBER])
    steps = [_metadata_edits(source, compiled, first), _metadata_edits(compiled, intermediate, second),
             _metadata_edits(intermediate, final, last)]
    settings = dict(prior, **last)
    settings['scope'] = 'Same literal settings reapplied after isolated live NewsURL replacements; source is news intermediate'
    settings_bytes = _json_bytes(settings)
    chain = dict(schema_version=1, target=TARGET, archive=ARCHIVE, news_url=news_url, http_route=route,
        source_archive_sha256=psarc.digest(source), prior_settings_receipt_sha256=psarc.digest(prior_bytes),
        intermediate_sha256=psarc.digest(intermediate), final_sha256=psarc.digest(final),
        settings_receipt_sha256=psarc.digest(settings_bytes), steps=steps,
        members_verified=_profile['members'], decoded_members_changed=2,
        unrelated_members_unchanged=_profile['members']-2, installed=False, network_contacted=False)
    directory = fresh_output(output)
    try:
        prepared_hdd = directory/'hdd0'; archive = prepared_hdd/ARCHIVE
        archive.parent.mkdir(parents=True)
        archive.write_bytes(final)
        settings_path, chain_path = directory/'prepared-settings-receipt.json', directory/'news-bootstrap-receipt.json'
        settings_path.write_bytes(settings_bytes); chain_path.write_bytes(_json_bytes(chain))
        proof = validate_prepared_news(prepared_hdd, settings_path, chain_path, _profile=_profile)
    except BaseException:
        shutil.rmtree(directory)
        raise
    return dict(proof, hdd_root=str(prepared_hdd), archive=str(archive),
                settings_receipt=str(settings_path), news_receipt=str(chain_path))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('hdd-root', 'settings-receipt', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--news-url', required=True, help='34-byte canonical HTTP private IPv4 base with clean prefix')
    args = parser.parse_args(argv)
    try:
        result = prepare(args.hdd_root, args.settings_receipt, args.news_url, args.output)
        print(json.dumps(result, indent=2))
        return 0
    except (ValueError, KeyError, OSError, UnicodeError, struct.error) as exc:
        print('News preparation failed: '+str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':sys.exit(main())
