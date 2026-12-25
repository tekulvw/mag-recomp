"""Prepare the isolated 2.12 clear experiment from an existing audited lift."""
import argparse
import json
from pathlib import Path
import shutil
import tempfile

from tools.provenance import validate_lift
from tools.targets import validate_target_output
from tools.render_hooks import common
from tools.render_hooks.controls import call
from tools.v212_controls_hooks import ELF_SHA256, LIFTER_REVISION, TARGET, sha256_file

ENTRY, CALLER, END = '00AFA928', '001A0CBC', '001B2624'
KEY = 'v212_bulk_clear_lab'
HELPER = Path(__file__).with_suffix('.cpp')
GATE = 'extern const bool mag_clear_enabled; '


def instrument(body, name):
    if name == ENTRY:
        anchor = common.signature(name)
        extra = ('\n    { ' + GATE + 'extern bool mag_clear_try(ppu_context*);\n'
                 '      if (mag_clear_enabled && ctx->lr == 0x001A0D78 && mag_clear_try(ctx)) return; }')
        return common.replace_once(body, anchor, anchor + extra, name)
    if name == CALLER:
        # Run the TOC stub and drain even when the actual fill returns early.
        anchors = [call('001A0D78', target) + '\n' for target in ('00B7C534', ENTRY)]
        if body.count('ctx->lr = 0x001A0D78;') != 1 or sum(body.count(a) for a in anchors) != 1:
            raise ValueError('expected unique record clear returning to 001A0D78')
        anchor = next(a for a in anchors if a in body)
        before = ('        { ' + GATE + 'extern void mag_clear_begin(ppu_context*); '
                  'if (mag_clear_enabled) mag_clear_begin(ctx); }\n')
        after = ('        { ' + GATE + 'extern void mag_clear_end(); '
                 'if (mag_clear_enabled) mag_clear_end(); }\n')
        return body.replace(anchor, before + anchor + after)
    anchor = call('001B2850', CALLER) + '\n'
    report = ('        { ' + GATE + 'extern void mag_clear_report(); '
              'if (mag_clear_enabled) mag_clear_report(); }\n')
    return common.replace_once(body, anchor, anchor + report, 'end-of-picture clear')


def prepare(base, output):
    base, output = Path(base).resolve(), Path(output).resolve()
    validate_target_output(output, TARGET)
    if output.exists() or base in output.parents or any(p.is_symlink() for p in base.iterdir()):
        raise ValueError('use a plain lift and a fresh, separate output directory')
    record = validate_lift(base, ELF_SHA256, TARGET)
    if record['sdk_revision'] != LIFTER_REVISION or KEY in record or (base / HELPER.name).exists():
        raise ValueError('expected the pinned 2.12 engine without this experiment')
    names = (ENTRY, CALLER, END)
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
