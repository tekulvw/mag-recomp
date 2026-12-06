"""Exact-image 2.12 immutable movie-picture capture; no movie skipping.

The profile stores hashes and semantic locations only. The two original bodies
remain unchanged after deleting the three instrumentation lines and include.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.v212_launcher_profile import verify_guard_spans

ROOT = Path(__file__).resolve().parents[1]
ELF_SHA256 = '705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3'
PROFILE_SHA256 = '78740b8b9484ebc3d864f792f953e7d75cba5df4fffe5d2fcdb66090fe0681cd'
PROFILE = ROOT/'profiles/retail-v2.12-movie-picture.json'
INCLUDE = '#include "v212_movie_picture_hooks.h"\n'
SCOPE = '        V212MoviePictureScope mag_v212_picture_scope((uint32_t)ctx->gpr[3]);\n'
COMMAND = '        mag_v212_movie_picture_command((uint32_t)(ctx->gpr[11]+4),(uint32_t)ctx->gpr[31],(uint32_t)ctx->gpr[10]);\n'
MARKER = '        vm_write32(ctx->gpr[11] + 0x4, ctx->gpr[10]);\n'
KEY = 'v212_movie_picture_hooks'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def review_record():
    data = PROFILE.read_bytes()
    if PROFILE.is_symlink() or digest(data) != PROFILE_SHA256:
        raise ValueError('2.12 movie picture profile identity mismatch')
    record = json.loads(data)
    return dict(record, profile_sha256=PROFILE_SHA256,
                tool_sha256=digest(Path(__file__).read_bytes()),
                native_sources_sha256={name: digest((ROOT/'src'/name).read_bytes())
                    for name in ('v212_movie_picture_hooks.cpp','v212_movie_picture_hooks.h')})


def validate_record(record, elf_hash):
    if elf_hash != ELF_SHA256 or record != review_record():
        raise ValueError('2.12 movie picture generated review identity mismatch')
    return dict(record)


def verify_source(data):
    record = review_record()
    if digest(data) != ELF_SHA256:
        raise ValueError('2.12 movie picture ELF identity mismatch')
    verify_guard_spans(data, [dict(s, address=int(s['address'], 0)) for s in record['guard_spans']])
    return record


def strip_instrumentation(source):
    return source.replace(INCLUDE, '').replace(SCOPE, '').replace(COMMAND, '')


def _instrument_source(source, reviewed_bodies):
    original = strip_instrumentation(source)
    result = original
    found = False
    for name, expected in reviewed_bodies.items():
        start = 'void func_'+name+'(ppu_context* ctx) {'
        if start not in original:
            continue
        matches = list(re.finditer(re.escape(start)+r'.*?^}', original, re.M|re.S))
        if len(matches) != 1 or digest(matches[0].group().encode()) != expected:
            raise ValueError('2.12 movie picture original body identity mismatch: '+name)
        body = matches[0].group()
        if name == '00B459A8':
            changed = body.replace(start, start+'\n'+SCOPE.rstrip('\n'), 1)
        elif name == '0077E6B4':
            if body.count(MARKER) != 1:
                raise ValueError('2.12 movie picture FIFO offset shape mismatch')
            changed = body.replace(MARKER, MARKER+COMMAND, 1)
        else:
            raise ValueError('Unknown movie picture body')
        result = result.replace(body, changed, 1)
        found = True
    if found:
        result = INCLUDE+result
    if strip_instrumentation(result) != original:
        raise ValueError('Original movie instructions changed')
    # Forged instrumentation, moved annotations and unknown movie hooks fail.
    if source != original and source != result:
        raise ValueError('2.12 movie instrumentation shape mismatch')
    return result


def instrument_source(source):
    return _instrument_source(source, review_record()['generated_body_sha256'])


def apply_hooks(directory, elf_path):
    """Verify before changing any files; return the updated lift provenance.

    Call after normal source guards and before the generator finalizes output
    hashes. Existing nonlocal review fields are preserved verbatim.
    """
    directory = Path(directory)
    review = verify_source(Path(elf_path).read_bytes())
    path = directory/'provenance.json'
    record = json.loads(path.read_text())
    if any(record.get(k) != v for k, v in {
            'elf_sha256':ELF_SHA256, 'status':'complete', 'target':'retail-v2.12',
            'lifter_role':'lifter-ppu-v212', 'sdk_revision':review['lifter_revision']}.items()):
        raise ValueError('Movie capture needs the complete reviewed 2.12 lift')
    if KEY in record:
        validate_record(record[KEY], ELF_SHA256)
    for name, expected in record['outputs'].items():
        if Path(name).name != name or digest((directory/name).read_bytes()) != expected:
            raise ValueError('Movie capture generated output identity mismatch')
    planned = {}
    census = {name:0 for name in review['generated_body_sha256']}
    for source_path in directory.glob('ppu_recomp_*.cpp'):
        old = source_path.read_text()
        for name in census:
            census[name] += old.count('void func_'+name+'(ppu_context* ctx) {')
        new = instrument_source(old)
        if old != new:
            planned[source_path] = new
    if any(count != 1 for count in census.values()):
        raise ValueError('Movie capture requires both exact original bodies once')
    for source_path, new in planned.items():
        source_path.write_text(new)
        record['outputs'][source_path.name] = digest(new.encode())
    record[KEY] = review
    path.write_text(json.dumps(record, indent=2)+'\n')
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--elf', type=Path, required=True)
    parser.add_argument('--directory', type=Path)
    args = parser.parse_args()
    result = apply_hooks(args.directory, args.elf) if args.directory else verify_source(args.elf.read_bytes())
    print(json.dumps(result.get(KEY, result), indent=2))


if __name__ == '__main__':
    main()
