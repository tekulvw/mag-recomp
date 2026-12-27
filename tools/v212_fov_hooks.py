"""One optional argument adjustment on the retail 2.12 engine's final camera call."""
import hashlib
from pathlib import Path

from tools.render_hooks.controls import call

KEY = 'v212_fov_hooks'
ELF = '705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3'
LIFTER = 'e01945ed11bb63989066e0be9e711b4d33621013'
RETURN_ADDRESS = '001DC0E4'
CALLEE = '001E60C4'
CALL = call(RETURN_ADDRESS, CALLEE) + '\n'
BEFORE = ('        { extern void (*mag_v212_fov_hook)(double&);\n'
          '          if (mag_v212_fov_hook) mag_v212_fov_hook(ctx->fpr[1]); }\n')


def review_record(elf_hash, revision):
    if elf_hash != ELF or revision != LIFTER:
        raise ValueError('Field of view requires the reviewed 2.12 engine and lifter')
    return dict(elf_sha256=ELF, lifter_revision=LIFTER, return_address=RETURN_ADDRESS,
                callee=CALLEE, tool_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())


def instrument_source(source, elf_hash):
    """Direct calls bypass the function registry. Keep the entire original call intact."""
    if elf_hash != ELF:
        raise ValueError('Field of view requires the reviewed 2.12 engine')
    original = source.replace(BEFORE, '')
    if 'mag_v212_fov_hook' in original:
        raise ValueError('Unexpected field of view instrumentation')
    links = original.count(f'ctx->lr = 0x{RETURN_ADDRESS};')
    if links:
        if links != 1 or original.count('\n' + CALL) != 1:
            raise ValueError('Field of view call mismatch')
        result = original.replace('\n' + CALL, '\n' + BEFORE + CALL)
    else:
        result = original
    if source not in (original, result):
        raise ValueError('Misplaced field of view instrumentation')
    return result


def validate_record(record, elf_hash):
    if record[KEY] != review_record(elf_hash, record.get('sdk_revision')):
        raise ValueError('Field of view review mismatch')


def validate_lift(directory, record, elf_hash):
    count = 0
    for path in Path(directory).glob('ppu_recomp_*.cpp'):
        source = path.read_text()
        if KEY not in record:
            if 'mag_v212_fov_hook' in source:
                raise ValueError('Field of view instrumentation without provenance')
        elif instrument_source(source, elf_hash) != source:
            raise ValueError('Missing field of view instrumentation')
        count += source.count(BEFORE)
    if KEY in record and count != 1:
        raise ValueError('Field of view requires exactly one camera call')
