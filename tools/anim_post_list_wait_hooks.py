"""Two reversible lines around the retail 2.12 AnimPostProcess free."""
import hashlib
from pathlib import Path
import re

KEY = 'anim_post_list_wait_hooks'
ELF = '705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3'
SITE = dict(lifter_revision='e01945ed11bb63989066e0be9e711b4d33621013',
            function='0053CB98', call='0053D108', return_address='0053D10C', callee='00B84C74',
            body_sha256='6668a5b1fa1ba0d28aae66d224fab015fc3181618f730b03cc0f3e3d1c6fe051')
DECLARATION = ('extern "C" void mag_anim_post_list_wait(ppu_context* ctx);\n'
               'extern "C" void mag_anim_post_list_wait_end(void);\n')
BEFORE = '        mag_anim_post_list_wait(ctx);\n'
AFTER = '        mag_anim_post_list_wait_end();\n'


def review_record(elf_hash, revision):
    if elf_hash != ELF or revision != SITE['lifter_revision']:
        raise ValueError('AnimPost list wait requires the reviewed 2.12 engine and lifter')
    from tools.v212_render_hooks import STAGE_TYPES
    for stage in STAGE_TYPES.values():
        name = SITE['function']
        if (name in stage.PINS or name in stage.DEPENDENCIES or name in stage.SHARED or
                name in stage.CALLS or any(target == name for calls in stage.CALLS.values()
                                           for _, target, _ in calls)):
            raise ValueError(f'AnimPost list wait overlaps render stage {stage.NAME}')
    return dict(SITE, elf_sha256=elf_hash, tool_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())


def strip_instrumentation(source):
    return source.replace(DECLARATION, '').replace(BEFORE, '').replace(AFTER, '')


def instrument_source(source, elf_hash):
    if elf_hash != ELF:
        raise ValueError('AnimPost list wait requires the reviewed 2.12 engine')
    raw = strip_instrumentation(source)
    if 'mag_anim_post_list_wait' in raw:
        raise ValueError('Unexpected AnimPost list wait instrumentation')
    start = 'void func_' + SITE['function'] + '(ppu_context* ctx) {\n'
    call = 'func_' + SITE['callee'] + '(ctx);'
    if start not in raw:
        if raw != source or call in raw:
            raise ValueError('AnimPost list wait call or instrumentation in a foreign unit')
        return source
    matches = list(re.finditer('^' + re.escape(start) + r'.*?^}', raw, re.M | re.S))
    if len(matches) != 1 or raw.count(start) != 1:
        raise ValueError('AnimPost list wait needs exactly one function')
    match = matches[0]
    body = match.group()
    if hashlib.sha256(body.encode()).hexdigest() != SITE['body_sha256']:
        raise ValueError('AnimPost list wait body mismatch')
    line = '        ctx->lr = 0x' + SITE['return_address'] + '; ' + call + ' DRAIN_TRAMPOLINE(ctx);\n'
    if body.count(line) != 1 or raw.count(call) != 1:
        raise ValueError('AnimPost list wait call mismatch')
    hooked = body.replace(line, BEFORE + line + AFTER)
    result = raw[:match.start()] + DECLARATION + hooked + raw[match.end():]
    if source not in (raw, result) or strip_instrumentation(result) != raw:
        raise ValueError('AnimPost list wait lines differ from review')
    return result


def validate_record(record, elf_hash):
    if record.get(KEY) != review_record(elf_hash, record.get('sdk_revision')):
        raise ValueError('AnimPost list wait review mismatch')


def validate_lift(directory, record, elf_hash):
    validate_record(record, elf_hash)
    count = 0
    for path in Path(directory).glob('ppu_recomp_*.cpp'):
        source = path.read_text()
        if instrument_source(source, elf_hash) != source:
            raise ValueError('Missing AnimPost list wait lines')
        count += source.count(BEFORE)
    if count != 1:
        raise ValueError('AnimPost list wait needs the reviewed call exactly once')
