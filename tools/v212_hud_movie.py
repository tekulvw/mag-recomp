"""Prepare the isolated 2.12 HUD movie measurement from an audited lift."""
import argparse
import json
from pathlib import Path
import re
import shutil
import tempfile

from tools.provenance import validate_lift
from tools.targets import validate_target_output
from tools.render_hooks import common
from tools.v212_controls_hooks import ELF_SHA256, LIFTER_REVISION, TARGET, sha256_file
from tools.v212_render_hooks import UPDATE, UpdateLoop

MOVIE, WRAPPER = '008C1C80', '0034CE58'
KEY = 'v212_hud_movie_lab'
HELPER = Path(__file__).with_suffix('.cpp')
GATE = 'extern const unsigned mag_hud_interval; '


def instrument(body, name):
    if name == WRAPPER:
        # Direct calls and trampolined tail calls both reach the same entry.
        edges = re.findall(r'\bfunc_008C1C80\(ctx\); DRAIN_TRAMPOLINE\(ctx\);'
                           r'|\bg_trampoline_fn = [^;\n]*\bfunc_008C1C80; return;', body)
        if len(edges) != 1:
            raise ValueError('expected one movie draw from 0034CE58 to 008C1C80')
        return body
    if name == UPDATE:
        tick = ('        { ' + GATE + 'extern void mag_hud_picture(); '
                'if (mag_hud_interval) mag_hud_picture(); }\n')
        return common.replace_once(body, UpdateLoop.ACCEPTED, UpdateLoop.ACCEPTED + tick, name)
    anchor = common.signature(name)
    skip = ('\n    { ' + GATE + 'extern bool mag_hud_skip(); '
            'if (mag_hud_interval && mag_hud_skip()) return; }')
    return common.replace_once(body, anchor, anchor + skip, name)


def prepare(base, output):
    base, output = Path(base).resolve(), Path(output).resolve()
    validate_target_output(output, TARGET)
    if output.exists() or base in output.parents or any(p.is_symlink() for p in base.iterdir()):
        raise ValueError('use a plain lift and a fresh, separate output directory')
    record = validate_lift(base, ELF_SHA256, TARGET)
    if record['sdk_revision'] != LIFTER_REVISION or KEY in record or (base / HELPER.name).exists():
        raise ValueError('expected the pinned 2.12 engine without this experiment')
    names = (MOVIE, WRAPPER, UPDATE)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / 'lift'
        shutil.copytree(base, stage)
        if validate_lift(stage, ELF_SHA256, TARGET) != record:
            raise ValueError('base changed during preparation')
        sites = common.current_pins(stage, names)
        for filename in sorted({site['file'] for site in sites.values()}):
            path = stage / filename
            original = source = path.read_text()
            found = common.bodies(source, sites)
            for name, match in sorted(found.items(), key=lambda item: item[1].start(), reverse=True):
                body = instrument(match[0], name)
                source = source[:match.start()] + body + source[match.end():]
            if source != original:
                path.write_text(source)
                record['outputs'][filename] = sha256_file(path)
        shutil.copyfile(HELPER, stage / HELPER.name)
        record['outputs'][HELPER.name] = sha256_file(HELPER)
        record[KEY] = dict(tool_sha256=sha256_file(__file__), input_functions=sites,
                           base_provenance_sha256=sha256_file(stage / 'provenance.json'))
        (stage / 'provenance.json').write_text(json.dumps(record, indent=2) + '\n')
        validate_lift(stage, ELF_SHA256, TARGET)
        stage.rename(output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base')
    parser.add_argument('output')
    args = parser.parse_args()
    try:
        prepare(args.base, args.output)
    except (ValueError, KeyError, OSError) as error:
        parser.error(str(error))
