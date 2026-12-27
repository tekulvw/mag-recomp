"""Retail 2.12 camera-aspect scopes. The camera call itself belongs to v212_fov_hooks."""
import hashlib
import re
from pathlib import Path

from tools import v212_fov_hooks as fov
from tools.render_hooks.common import FUNCTION_BODY, signature

KEY = 'v212_wide_hooks'
SHARED = {'00474954'}  # also pinned by the controls stage
FUNCTIONS = ('00474954', '00462E54', '00465A04', '00C6FE48')
INCLUDE = '#ifdef MAG_V212_WIDE_VIEW\n#include "v212_wide_view.h"\n#endif\n'
TAIL_EXIT = re.compile(r'\bg_trampoline_fn\s*=(?!=)')


def scope(name):
    return f'\n#ifdef MAG_V212_WIDE_VIEW\n        MagWideScope mag_wide_scope(0x{name});\n#endif\n'


def review_record(elf_hash, revision):
    fov.review_record(elf_hash, revision)
    return dict(elf_sha256=elf_hash, lifter_revision=revision, functions=list(FUNCTIONS),
                tool_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())


def strip_body(body, name):
    return body.replace(signature(name) + scope(name), signature(name))


def instrument_source(source, elf_hash):
    if elf_hash != fov.ELF:
        raise ValueError('Wide view requires the reviewed 2.12 engine')
    original = source.replace(INCLUDE, '')
    for name in FUNCTIONS:
        original = strip_body(original, name)
    if 'mag_wide_scope' in original or 'MagWideScope' in original or 'v212_wide_view.h' in original:
        raise ValueError('Unexpected wide view instrumentation')
    result = original
    for name in FUNCTIONS:
        entry = signature(name)
        start = original.find(entry)
        if start < 0:
            continue
        body = FUNCTION_BODY.match(original, start)
        if not body or original.count(entry) != 1 or not original.startswith(entry + '\n', start):
            raise ValueError('Unexpected wide view function entry ' + name)
        # A trampoline runs after the local scope has already restored the aspect.
        if TAIL_EXIT.search(body[0]):
            raise ValueError('Wide view cannot cover a trampoline exit in ' + name)
        result = result.replace(entry, INCLUDE + entry + scope(name))
    if source not in (original, result):
        raise ValueError('Misplaced wide view scope')
    return result


def validate_lift(directory, record, elf_hash):
    from tools import v212_controls_hooks as controls
    counts = dict.fromkeys(FUNCTIONS, 0)
    for path in Path(directory).glob('ppu_recomp_*.cpp'):
        source = path.read_text()
        if KEY not in record:
            if 'MagWideScope' in source or 'mag_wide_scope' in source or 'v212_wide_view.h' in source:
                raise ValueError('Wide view scope without provenance')
            continue
        if controls.KEY in record:
            # Controls enter first and leave last, outside the temporary aspect.
            for name in SHARED:
                source = controls.strip_body(source, name)
        if instrument_source(source, elf_hash) != source:
            raise ValueError('Missing wide view scope')
        for name in FUNCTIONS:
            counts[name] += source.count(signature(name))
    if KEY in record and any(count != 1 for count in counts.values()):
        raise ValueError('Wide view requires each camera consumer exactly once')
