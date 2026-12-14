"""Opt-in payload-override seam in the pinned WWS policy lift.

Wraps the policy's one payload call (call 0x325C, continuation 0x3260) in a guard that first asks
`mag_payload_override` (src/mag_extension.h). With no override registered the guard is one
branch and the lifted job runs exactly as before; a registered override that handles the payload
skips the call. Nothing else in the policy changes.

Only builds that link the native Edge geometry job apply it; the installer does so for the
engine on every host. A policy lift without it is byte-identical to before and its receipt is unchanged. When applied, the lift directory's provenance.json records it under
`payload_override_hooks`. Run it after tools/graphics_payload_hooks.py when both are used.

Retail 2.12 carries the same policy bytes (the `known_policy` row of
profiles/retail-v2.12-spu-programs.json). There the directory is the original-code SPU
preparation (tools/v212_spu_prepare.py): the policy lift is `known_policy_<policy sha>/spu_recomp.c`
and its functions carry the preparation's symbol prefix. The tool recognises that directory by its
provenance target and pins that lift's payload function separately."""
import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.prepare_inputs import sha256_file, verify_hash
from tools.graphics_payload_hooks import POLICY_SHA, FUNCTION_SHA, BEFORE as TRACE_BEFORE, AFTER as TRACE_AFTER

CALL = 'spu_indirect_branch(ctx); spu_drain_call(ctx, 0x3260);'
GUARD_OPEN = 'if (!mag_payload_override(ctx, ctx->pc & 0x3FFFFu)) { '
GUARD_CLOSE = ' }'
DECLARATION = 'extern int mag_payload_override(void* spu_ctx, unsigned int target);\n'
FUNCTION = r'void mag_wws_policy_spu_func_00003190\(spu_context\* ctx\) \{.*?^}'
POLICY_SOURCE = 'mag_wws_policy/spu_recomp.c'

# Retail 2.12: the same policy image, lifted by tools/v212_spu_prepare.py with the runtime-v212 pin's
# lifter and the preparation's symbol prefix. Without register promotion the payload function is
# V212_FUNCTION_SHA. With the preparation's `promote-regs` lift option (alone or with any other; a
# receipt's `lift_options`), it is V212_PROMOTED_FUNCTION_SHA, which is the v1.0 pin FUNCTION_SHA's
# text with the 2.12 prefix: the v1.0 policy is lifted with the same lifter and options, so the
# seam guards the same promoted call site (registers stored before the guard, reloaded after).
# `inline-channels` does not change this function.
V212_TARGET = 'retail-v2.12'
V212_PREFIX = 'audit_' + POLICY_SHA[:16] + '_'
V212_FUNCTION = r'void ' + V212_PREFIX + r'spu_func_00003190\(spu_context\* ctx\) \{.*?^}'
V212_FUNCTION_SHA = '2d16a9b48ede7d772d7a00319bd8950adbbee88bbdecfbbc2cceb21f24360d77'
V212_PROMOTED_FUNCTION_SHA = 'ac28488044a8562b89f5fc858041f008d0ae6daa2d8eefeddd8b09f8cee57134'
V212_POLICY_SOURCE = 'known_policy_' + POLICY_SHA + '/spu_recomp.c'


def output_key(outputs, name):
    """The receipt's own key for `name`: lifts on Windows record outputs with backslashes."""
    for key in outputs:
        if key.replace('\\', '/') == name:
            return key
    return name


def original_body(body):
    """The pinned original function text: without this guard and without the trace hooks."""
    return (body.replace(GUARD_OPEN + CALL + GUARD_CLOSE, CALL, 1)
                .replace(TRACE_BEFORE, '', 1).replace(TRACE_AFTER, '', 1))


def instrument_source(source, pin=None, function=FUNCTION):
    m = re.search(function, source, re.M | re.S)
    if not m:
        raise ValueError('Missing original policy payload function')
    body = m[0]
    digest = hashlib.sha256(original_body(body).encode()).hexdigest()
    if digest != (FUNCTION_SHA if pin is None else pin):
        raise ValueError('Original policy function mismatch')
    if GUARD_OPEN not in body:
        if body.count(CALL) != 1:
            raise ValueError('Original call/continuation mismatch')
        body = body.replace(CALL, GUARD_OPEN + CALL + GUARD_CLOSE, 1)
        source = source[:m.start()] + body + source[m.end():]
    return source if DECLARATION in source else DECLARATION + source


def policy_lift(record):
    """(policy source, payload function pattern, function pin) for a lift directory's receipt."""
    if record.get('status') != 'complete':
        raise ValueError('Policy identity mismatch')
    if record.get('target') == V212_TARGET:
        rows = [row for row in record.get('programs', []) if row.get('kind') == 'known_policy']
        if len(rows) != 1 or rows[0].get('sha256') != POLICY_SHA:
            raise ValueError('Policy identity mismatch')
        options = record.get('lift_options', [])
        if not isinstance(options, list):
            raise ValueError('Policy identity mismatch')
        return V212_POLICY_SOURCE, V212_FUNCTION, (V212_PROMOTED_FUNCTION_SHA if 'promote-regs' in options
                                                   else V212_FUNCTION_SHA)
    if record.get('policy_sha256') != POLICY_SHA:
        raise ValueError('Policy identity mismatch')
    return POLICY_SOURCE, FUNCTION, FUNCTION_SHA


def apply_hooks(directory):
    directory = Path(directory)
    record = json.loads((directory / 'provenance.json').read_text())
    source, function, pin = policy_lift(record)
    for name, digest in record['outputs'].items():
        verify_hash(directory / name, digest)
    path = directory / source
    old = path.read_text()
    new = instrument_source(old, pin, function)
    if new == old and record.get('payload_override_hooks'):
        return record
    record['payload_override_hooks'] = {
        'policy_sha256': POLICY_SHA, 'original_function_sha256': pin,
        'tool_sha256': sha256_file(Path(__file__)), 'original_source_sha256': sha256_file(path),
        'call_pc': '0x325C', 'continuation': '0x3260',
        'scope': 'Ask registered payload overrides before the original payload call; '
                 'unhandled payloads run the original call and drain unchanged'}
    temporary = path.with_suffix('.override-tmp')
    temporary.write_text(new)
    os.replace(temporary, path)
    record['outputs'][output_key(record['outputs'], source)] = sha256_file(path)
    temporary = directory / 'provenance.override-tmp.json'
    temporary.write_text(json.dumps(record, indent=2) + '\n')
    os.replace(temporary, directory / 'provenance.json')
    return record


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--directory', type=Path, required=True,
                        help='engine SPU lift directory holding provenance.json and the policy lift '
                             '(mag_wws_policy/, or known_policy_<sha>/ in a retail 2.12 preparation)')
    args = parser.parse_args()
    record = apply_hooks(args.directory.resolve())
    print(f'Payload override seam present in {args.directory / policy_lift(record)[0]}')
