"""2.12 controls hook stage on synthetic lifted sources: seams, pins, preparation and its record."""
import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_render_hooks import synthetic_lift
from tools import v212_controls_hooks as stage
from tools.render_hooks import common, controls

ROOT = Path(__file__).resolve().parents[1]
HEADER = ROOT / 'src/game_controls/mag_game_controls_hooks.h'


def hooked(name):
    files, pins, dependencies = synthetic_lift(stage)
    source = files[pins[name]['file']]
    return common.bodies(common.instrument_source(source, stage, pins, dependencies), {name})[name][0]


class V212ControlsStage(unittest.TestCase):
    def test_tables_are_well_formed_and_cover_exactly_the_instrumented_functions(self):
        common.check_pins(stage)
        self.assertEqual(set(stage.SCOPES) | set(stage.EARLY) | set(stage.POINTS), set(stage.PINS))
        self.assertEqual(stage.DEPENDENCIES, {})

    def test_every_event_is_an_adapter_event_and_only_prompts_stay_native(self):
        enum = re.search(r'enum class MagControlsHook : uint8_t \{(.*?)\};', HEADER.read_text(), re.S)[1]
        used = {event for pair in stage.SCOPES.values() for event in pair} | set(stage.EARLY.values())
        used |= {event for points in stage.POINTS.values() for event, *_ in points}
        self.assertLessEqual(used, set(re.findall(r'[A-Za-z]+', enum)))
        # Prompts stay native on 2.12: none of their events has a seam. Everything else v1.0 hooks is hooked.
        self.assertFalse({event for event in used if event.startswith('Prompt')})
        v1 = {event for pair in controls.SCOPES.values() for event in pair} | set(controls.EARLY.values())
        v1 |= {event for points in controls.POINTS.values() for event, *_ in points}
        self.assertEqual(used, {event for event in v1 if not event.startswith('Prompt')})

    def test_no_v1_address_is_reused(self):
        self.assertFalse(set(stage.PINS) & (set(controls.PINS) | set(controls.DEPENDENCIES)))

    def test_hooks_strip_back_to_the_original_and_are_idempotent(self):
        files, pins, dependencies = synthetic_lift(stage)
        for source in files.values():
            once = common.instrument_source(source, stage, pins, dependencies)
            self.assertNotEqual(once, source)
            self.assertEqual(common.instrument_source(once, stage, pins, dependencies), once)
            for name, match in common.bodies(once, set(pins)).items():
                self.assertEqual(stage.strip_body(match[0], name), common.bodies(source, {name})[name][0])

    def test_recognition_continues_at_its_2_12_label(self):
        body = hooked('00325268')
        hook = body.index('if (mag_game_controls_hook(MagControlsHook::ControlRecognize, ctx)) goto loc_0032543C;')
        self.assertLess(hook, body.index(controls.call('00325384', '00321560')))

    def test_the_assist_queries_can_return_at_their_entry(self):
        for name, event in stage.EARLY.items():
            body = hooked(name)
            entry = body.index(f'if (mag_game_controls_hook(MagControlsHook::{event}, ctx)) return;')
            self.assertEqual(entry, body.index('if (mag_game_controls_hook('))

    def test_points_sit_on_the_named_side_of_their_statement(self):
        for name, points in stage.POINTS.items():
            body = hooked(name)
            for event, placement, statement, _ in points:
                with self.subTest(event=event):
                    hook, at = body.index(f'MagControlsHook::{event}, ctx)'), body.index(statement)
                    self.assertEqual(hook < at, placement == 'before')

    def test_a_file_the_movie_picture_stage_also_marks_stays_valid_for_it(self):
        from tools import v212_movie_picture_hooks as movie
        binder = 'void func_00B459A8(ppu_context* ctx) {\n        return;\n}\n'
        pinned = {'00B459A8': hashlib.sha256(binder.rstrip('\n').encode()).hexdigest()}
        files, pins, dependencies = synthetic_lift(stage)
        for name, source in files.items():
            with self.subTest(file=name):
                marked = movie._instrument_source(source + binder, pinned)
                hooked_too = common.instrument_source(marked, stage, pins, dependencies)
                self.assertIn(stage.INCLUDE, hooked_too)
                self.assertEqual(movie._instrument_source(hooked_too, pinned), hooked_too)
                self.assertEqual(common.instrument_source(hooked_too, stage, pins, dependencies), hooked_too)

    def test_a_changed_body_is_refused(self):
        files, pins, dependencies = synthetic_lift(stage)
        name = '0056BEF8'
        source = files[pins[name]['file']].replace('ctx->fpr[0] = fabs(ctx->fpr[31]);', 'ctx->fpr[0] = ctx->fpr[31];')
        with self.assertRaisesRegex(common.HookError, 'not unique|does not match its pin'):
            common.instrument_source(source, stage, pins, dependencies)

    def test_preparation_writes_its_record_and_leaves_the_base(self):
        files, pins, dependencies = synthetic_lift(stage)
        with tempfile.TemporaryDirectory() as tmp:
            base, output = Path(tmp) / 'base', Path(tmp) / 'out'
            base.mkdir()
            for name, text in files.items():
                (base / name).write_text(text)
            outputs = {name: hashlib.sha256(text.encode()).hexdigest() for name, text in files.items()}
            record = {'target': stage.TARGET, 'lifter_role': stage.LIFTER_ROLE, 'sdk_revision': stage.LIFTER_REVISION,
                      'elf_sha256': stage.ELF_SHA256, 'status': 'complete', 'outputs': outputs}
            (base / 'provenance.json').write_text(json.dumps(record))
            with mock.patch.object(stage, 'PINS', pins), mock.patch('tools.provenance.validate_lift',
                                                                     lambda d, *_: json.loads((Path(d) / 'provenance.json').read_text())):
                stage.prepare(base, output)
                with self.assertRaisesRegex(common.HookError, 'already has'):
                    stage.check_base(output)
            prepared = json.loads((output / 'provenance.json').read_text())
            review = prepared[stage.KEY]
            self.assertEqual(stage.validate_record(review, stage.ELF_SHA256), review)
            self.assertEqual(review['changed_outputs'], sorted(files))
            self.assertEqual(set(review['tools']), set(stage.tool_files()))
            for name in files:
                self.assertEqual((base / name).read_text(), files[name])
                self.assertEqual(prepared['outputs'][name], hashlib.sha256((output / name).read_bytes()).hexdigest())
                self.assertIn('MAG_GAME_CONTROLS_HOOKS', (output / name).read_text())
            with self.assertRaisesRegex(ValueError, 'identity mismatch'):
                stage.validate_record(dict(review, lifter_revision='0' * 40), stage.ELF_SHA256)

    def test_lift_validation_accepts_only_this_tools_record(self):
        from tools.provenance import validate_v212_lift_extensions
        review = stage.review_record('0' * 64, ['ppu_recomp_001.cpp'])
        validate_v212_lift_extensions({stage.KEY: review}, stage.ELF_SHA256)
        with self.assertRaisesRegex(ValueError, 'identity mismatch'):
            validate_v212_lift_extensions({stage.KEY: dict(review, target='retail-v1.0')}, stage.ELF_SHA256)
        with self.assertRaisesRegex(ValueError, 'stale v1 lift hooks'):
            validate_v212_lift_extensions({'render_adapter_hooks': {'stages': ['controls']}}, stage.ELF_SHA256)

    def test_a_base_from_another_lifter_is_refused(self):
        with mock.patch('tools.provenance.validate_lift', lambda *_: {'lifter_role': stage.LIFTER_ROLE,
                                                                       'sdk_revision': '0' * 40}):
            with self.assertRaisesRegex(common.HookError, 'pins are for PPU lifter'):
                stage.check_base(Path('.'))


if __name__ == '__main__':
    unittest.main()
