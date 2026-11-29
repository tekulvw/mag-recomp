#!/usr/bin/env python3
"""Grant every 2.12 entitlement in a prepared private settings override; never install or connect.

Takes a prepared disposable TPPS archive and its settings receipt (the literal
`maglocalsettings.lua` override written for the isolated server), and writes a
fresh directory with the same override plus `MAGClientNetConfig.CheckEntitlements
= false` and a receipt chained to the prior one. The result is what
`tools/v212_news_bootstrap.py` expects as its prior settings. Only literal
settings the 2.12 probes accept are written; the archive stays private.

    python3 tools/v212_settings_author.py --prior-archive <tpps.psarc.sdat> \\
        --prior-receipt <prepared-settings-receipt.json> --output <fresh ignored dir>
"""
import argparse
import json
from pathlib import Path
import shutil
import struct
import sys

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import psarc
from tools.v212_boot_probe import ARCHIVE, MEMBER, grant_entitlements, validate_archive_settings
from tools.verified_spu_jobs import fresh_output


def _json_bytes(value):
    return (json.dumps(value, indent=2)+'\n').encode()


def author(prior_archive, prior_receipt, output):
    prior_archive, prior_receipt, output = map(Path, (prior_archive, prior_receipt, output))
    prior_bytes = prior_receipt.read_bytes(); prior = json.loads(prior_bytes)
    source = prior_archive.read_bytes()
    if prior.get('archive') != ARCHIVE or prior.get('member') != MEMBER:
        raise ValueError('Prior receipt must name the authoritative HDD tpps archive and settings member')
    if psarc.digest(source) != prior.get('output_sha256'):
        raise ValueError('Prior archive does not match its settings receipt')
    entries, names, extract, *_ = psarc.parse(source)
    if names.count(MEMBER) != 1:
        raise ValueError('Settings member must occur exactly once')
    payload = extract(names.index(MEMBER)+1)
    if psarc.digest(payload) != prior.get('after_member_sha256'):
        raise ValueError('Prior settings member does not match its receipt')
    granted = grant_entitlements(payload.decode('utf-8')).encode('utf-8')
    prepared, fields = psarc.replace(source, MEMBER, granted)
    receipt = dict(prior, **fields)
    receipt['entitlement_grant'] = dict(setting='MAGClientNetConfig.CheckEntitlements', value=False,
                                        prior_settings_receipt_sha256=psarc.digest(prior_bytes))
    directory = fresh_output(output)
    try:
        hdd = directory/'hdd0'; archive = hdd/ARCHIVE
        archive.parent.mkdir(parents=True)
        archive.write_bytes(prepared)
        receipt_path = directory/'prepared-settings-receipt.json'
        receipt_path.write_bytes(_json_bytes(receipt))
        proof, _ = validate_archive_settings(hdd, receipt_path)
    except BaseException:
        shutil.rmtree(directory)
        raise
    return dict(hdd_root=str(hdd), archive=str(archive), settings_receipt=str(receipt_path),
                archive_sha256=proof['archive_sha256'], member_sha256=proof['member_sha256'],
                receipt_sha256=proof['receipt_sha256'], check_entitlements=proof['values']['CheckEntitlements'])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('prior-archive', 'prior-receipt', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(author(args.prior_archive, args.prior_receipt, args.output), indent=2))
        return 0
    except (ValueError, KeyError, OSError, UnicodeError, struct.error) as exc:
        print('Settings authoring failed: '+str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
