"""Exact-image hooks for the frame-end job free (docs/frame-end-job-free.md).

At the end of each frame the engine frees the record of one of its SPU jobs but names a job
list that job is not in, so the free does not wait for the job. One hook line before that call
lets src/mag_frame_end_free.cpp name the job's own list (MAG_FRAME_END_JOB_WAIT=0 leaves the
call as it was) and count how often the job was still pending; one line after it ends the
measurement. Lines are only added: removing them restores the generated body.

The render adapter's stages (tools/render_hooks/, tools/v212_render_hooks.py) instrument the same
function. Either tool may run first and both orders write the same text: each checks its pin on
the body with the other's exact lines removed, and leaves those lines alone.

SITES pins, per engine executable, the lifter, the SHA-256 of the whole generated function and
the call's return address. Any other body is refused. Executables without a site (the
launchers) are left alone.
"""
import hashlib
from pathlib import Path
import re

KEY = 'frame_end_free_hooks'
# What may follow the call inside its line: the end of a render stage's scope around it.
SCOPE_END = re.compile(r'\n#if [^\n]*\n        }\n#endif\n')
SITES = {
    # Retail v1.0 mage_g
    '0089f0d6d17e48533ce7ff8d943dddd03487b925e7b04a1a055bfb907568694c': dict(
        lifter_revision='dfa7073d2e164aec6890866c4951d8dedc28619d', function='00D10EB8',
        body_sha256='cd0d34d8c0e97c75b1a593e5de556768ecbb9c80cf251da3cdc39718c7be5d5f',
        return_address='00D11368', callee='00DFD2DC'),
    # Retail 2.12 mage_g
    '705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3': dict(
        lifter_revision='e01945ed11bb63989066e0be9e711b4d33621013', function='001B7518',
        body_sha256='493ec0490c6c71dc500cfd1c12dff32a475bf8722277afb0c3844068c9a612c6',
        return_address='001B79B0', callee='00B7FA54'),
}
DECLARATION = ('extern "C" void mag_frame_end_job_free(ppu_context* ctx);\n'
               'extern "C" void mag_frame_end_job_freed(void);\n')
BEFORE = '        mag_frame_end_job_free(ctx);\n'
AFTER = '        mag_frame_end_job_freed();\n'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def site(elf_hash):
    """The image's site, or None for an image without one."""
    return SITES.get(elf_hash)


def review_record(elf_hash):
    pinned = site(elf_hash)
    if pinned is None:
        raise ValueError('Frame-end job free hooks are pinned to the retail engines')
    return dict(pinned, elf_sha256=elf_hash, tool_sha256=digest(Path(__file__).read_bytes()),
                meaning='Guarded lines only; removing them restores the original body')


def strip_instrumentation(source):
    return source.replace(DECLARATION, '').replace(BEFORE, '').replace(AFTER, '')


class SharedHooks:
    """These hooks as the render hook tools see another stage that shares the function."""

    NAME = 'frame-end-free'

    def __init__(self, elf_hash):
        self.SHARED = {site(elf_hash)['function']}

    @staticmethod
    def strip_body(body, name):
        return body.replace(BEFORE, '').replace(AFTER, '')


def carried_by(record):
    """The hooks a lift's provenance says it already has, for the render hook tools."""
    return [SharedHooks(record['elf_sha256'])] if KEY in record else []


def render_stages(record):
    """The render stages a lift's provenance says it has, whose lines the function may carry."""
    if 'v212_render_adapter_hooks' in record:
        from tools import v212_render_hooks
        return v212_render_hooks.select(record['v212_render_adapter_hooks']['stages'])
    if 'render_adapter_hooks' in record:
        from tools.render_hooks import prepare
        return prepare.select(record['render_adapter_hooks']['stages'])
    return []


def instrument_source(source, elf_hash, others=()):
    """One generated unit with the hook lines, or unchanged when it does not hold the function.

    `others` are the render stages whose lines the function may already carry."""
    pinned = site(elf_hash)
    original = strip_instrumentation(source)
    if 'mag_frame_end_job_free' in original:
        raise ValueError('Frame-end job free instrumentation shape mismatch')
    name = pinned['function']
    start = 'void func_' + name + '(ppu_context* ctx) {\n'
    if start not in original:
        if source != original:
            raise ValueError('Frame-end job free instrumentation in a foreign unit')
        return source
    found = list(re.finditer('^' + re.escape(start) + r'.*?^}', original, re.M | re.S))
    if len(found) != 1:
        raise ValueError('Frame-end job free function identity mismatch: ' + name)
    body = bare = found[0].group()
    for other in others:
        if name in getattr(other, 'SHARED', ()):
            bare = other.strip_body(bare, name)
    if digest(bare.encode()) != pinned['body_sha256']:
        raise ValueError('Frame-end job free function identity mismatch: ' + name)
    link = '        ctx->lr = 0x' + pinned['return_address'] + '; '
    call = 'func_' + pinned['callee'] + '(ctx); DRAIN_TRAMPOLINE(ctx);'
    if bare.count(link + call + '\n') != 1 or body.count(link) != 1:
        raise ValueError('Frame-end job free call shape mismatch')
    # The verified body has the call right after the link; only a stage's scope can be between them.
    at = body.index(link)
    end = body.index(call, at) + len(call)
    scope = SCOPE_END.match(body, end)
    end = scope.end() if scope else end
    if body[end] != '\n':
        raise ValueError('Frame-end job free call shape mismatch')
    hooked = body[:at] + BEFORE + body[at:end + 1] + AFTER + body[end + 1:]
    result = original[:found[0].start()] + DECLARATION + hooked + original[found[0].end():]
    if strip_instrumentation(result) != original or source not in (original, result):
        raise ValueError('Frame-end job free instrumentation shape mismatch')
    return result


def holds_site(source, elf_hash):
    return source.count('void func_' + site(elf_hash)['function'] + '(ppu_context* ctx) {\n')


def validate_record(record, elf_hash):
    if site(elf_hash) is None or record != review_record(elf_hash):
        raise ValueError('Frame-end job free generated review identity mismatch')


def validate_lift(directory, record, elf_hash):
    """The lift, with this provenance record, has the review and exactly the reviewed lines."""
    validate_record(record[KEY], elf_hash)
    others = render_stages(record)
    count = 0
    for path in sorted(Path(directory).glob('ppu_recomp_*.cpp')):
        source = path.read_text()
        count += holds_site(source, elf_hash)
        if instrument_source(source, elf_hash, others) != source:
            raise ValueError('Frame-end job free metadata without its source instrumentation')
    if count != 1:
        raise ValueError('Frame-end job free needs the exact original body once')
