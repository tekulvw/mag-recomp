"""2.12 render adapter observer hooks on synthetic lifted sources: seams, pins, candidates and the record."""
import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import frame_end_free_hooks, v212_controls_hooks, v212_render_hooks as tool
from tools.render_hooks import cohort, common, configuration, shadow_view, update_loop
from tools.render_hooks.common import HookError

ALL = list(tool.STAGE_TYPES)
GUARD_LINE = re.compile(r'\n#if [^\n]*\n.*?\n#endif\n', re.S)


def stages(candidates=False):
    return tool.select(ALL, candidates)


def synthetic_body(name, every):
    """A made-up body holding, once each, every seam any stage in `every` needs for `name`."""
    entry = common.signature(name)
    lines = [entry, f'        synthetic_prologue(ctx, 0x{name});']
    for stage in every:
        if name not in stage.PINS:
            continue
        for old, _ in stage.patches(name):
            if old != entry and old.rstrip('\n') not in lines:
                lines += ['        synthetic_step(ctx);', old.rstrip('\n')]
        for lr, target, _ in stage.CALLS.get(name, []):
            lines += [f'        ctx->lr = 0x{lr}; func_{target}(ctx); DRAIN_TRAMPOLINE(ctx);', '        synthetic_after(ctx);']
    lines += ['        return;', '}']
    return '\n'.join(lines)


def synthetic_lift(selected):
    """Files and pin tables for the stages, laid out as their real pins say.

    Bodies always hold the candidate seams' statements, as the real lift does."""
    seams = stages(True)
    files, pins, dependencies = {}, {}, {}
    for stage in selected:
        for table, out in ((stage.PINS, pins), (stage.DEPENDENCIES, dependencies)):
            for name, pin in table.items():
                if name in out:
                    continue
                body = (synthetic_body(name, seams) if table is stage.PINS
                        else f'{common.signature(name)}\n        synthetic_dependency(ctx);\n        return;\n}}')
                files.setdefault(pin['file'], ['#include "ppu_recomp.h"']).append(body)
                out[name] = {'sha256': hashlib.sha256(body.encode()).hexdigest(), 'file': pin['file']}
    return {name: '\n\n'.join(parts) + '\n' for name, parts in files.items()}, pins, dependencies


def instrument_all(source, selected, pins, dependencies, carried=()):
    for stage in selected:
        others = [other for other in selected if other is not stage] + list(carried)
        stage_pins = {name: pins[name] for name in stage.PINS}
        stage_dependencies = {name: dependencies[name] for name in stage.DEPENDENCIES}
        source = common.instrument_source(source, stage, stage_pins, stage_dependencies, others)
    return source


class Tables(unittest.TestCase):
    def test_tables_are_well_formed_and_disjoint(self):
        tool.check_tables(stages())
        for stage in stages():
            common.check_pins(stage)

    def test_the_stages_reuse_the_v1_guards_and_bridge_headers(self):
        pairs = {'configuration': configuration, 'shadow-view': shadow_view, 'update-loop': update_loop, 'cohort': cohort}
        for stage in stages():
            if stage.NAME == tool.MainSubmission.NAME:
                continue
            v1 = pairs[stage.NAME]
            self.assertEqual((stage.GUARD, stage.INCLUDE), (v1.GUARD, v1.INCLUDE))

    def test_the_main_submission_stage_has_its_own_guard_and_header(self):
        stage = tool.MainSubmission
        self.assertEqual(stage.GUARD, 'defined(MAG_RENDER_ADAPTER_MAIN_SUBMISSION) && MAG_RENDER_ADAPTER_MAIN_SUBMISSION')
        self.assertIn('#include "mag_render_main_submission.h"', stage.INCLUDE)
        guards = {other.GUARD for other in stages() if other.NAME != stage.NAME}
        self.assertNotIn(stage.GUARD, guards)

    def test_no_v1_address_is_reused(self):
        v1 = set()
        for module in (configuration, shadow_view, update_loop, cohort):
            v1 |= set(module.PINS) | set(module.DEPENDENCIES)
        for stage in stages():
            self.assertFalse((set(stage.PINS) | set(stage.DEPENDENCIES)) & v1, stage.NAME)

    def test_the_update_function_pin_is_the_reviewed_2_12_controls_pin(self):
        self.assertEqual(tool.UPDATE_PIN, v212_controls_hooks.PINS[tool.UPDATE])
        for stage in (tool.UpdateLoop, tool.Cohort):
            self.assertEqual(stage.PINS[tool.UPDATE], tool.UPDATE_PIN)
        self.assertEqual(tool.UpdateLoop.SHARED, {tool.UPDATE})
        # The Main phase is shared with the main-submission stage's arm scope and the frame-end job free.
        self.assertEqual(tool.Cohort.SHARED, {tool.UPDATE, tool.MainSubmission.MAIN_PHASE})

    def test_every_cohort_role_and_entry_function_is_pinned(self):
        self.assertEqual(set(tool.Cohort.CALLS) | set(tool.Cohort.ENTRIES) | set(tool.Cohort.RETURNS)
                         | {tool.Cohort.FOG_PARAMETERS}, set(tool.Cohort.PINS))
        roles = {role for calls in tool.Cohort.CALLS.values() for _, _, role in calls}
        self.assertEqual(roles, {role for calls in cohort.CALLS.values() for _, _, role in calls})
        self.assertEqual(set(tool.Cohort.ENTRIES.values()), set(cohort.ENTRIES.values()))

    def test_unqualified_seams_are_not_installed(self):
        self.assertIn('sort-selected', tool.Cohort.UNQUALIFIED)
        for candidates in (False, True):
            for stage in tool.select(ALL, candidates):
                for name in stage.PINS:
                    for _, new in stage.patches(name):
                        self.assertNotIn('sort_selected', new)

    def test_stage_requirements_follow_v1(self):
        with self.assertRaisesRegex(HookError, 'requires'):
            tool.select(['cohort'])
        with self.assertRaisesRegex(HookError, 'requires configuration'):
            tool.select(['shadow-view'])
        with self.assertRaisesRegex(HookError, 'choose stages'):
            tool.select(['ui-handoff'])
        self.assertEqual([stage.NAME for stage in tool.select(['cohort', 'update-loop', 'configuration'])],
                         ['configuration', 'update-loop', 'cohort'])
        with self.assertRaisesRegex(HookError, 'main-submission requires cohort'):
            tool.select(['configuration', 'update-loop', 'main-submission'])

    def test_main_submission_takes_over_the_flush_chunk_dependency_with_the_same_pin(self):
        flush = tool.MainSubmission.FLUSH
        alone = {stage.NAME: stage for stage in tool.select(['configuration', 'update-loop', 'cohort'])}
        self.assertIn(flush, alone['cohort'].DEPENDENCIES)
        both = {stage.NAME: stage for stage in stages()}
        self.assertNotIn(flush, both['cohort'].DEPENDENCIES)
        self.assertEqual(both['main-submission'].PINS[flush], tool.Cohort.DEPENDENCIES[flush])
        # The class table is untouched.
        self.assertIn(flush, tool.Cohort.DEPENDENCIES)
        changed = dict(tool.MainSubmission.PINS, **{flush: {'sha256': '1' * 64, 'file': 'ppu_recomp_000.cpp'}})
        with mock.patch.object(tool.MainSubmission, 'PINS', changed):
            with self.assertRaisesRegex(HookError, 'pinned differently'):
                stages()


class Instrument(unittest.TestCase):
    def test_hooks_strip_back_to_the_original_and_are_idempotent(self):
        for candidates in (False, True):
            selected = stages(candidates)
            files, pins, dependencies = synthetic_lift(selected)
            for filename, source in files.items():
                with self.subTest(candidates=candidates, file=filename):
                    hooked = instrument_all(source, selected, pins, dependencies)
                    self.assertNotEqual(hooked, source)
                    self.assertEqual(instrument_all(hooked, selected, pins, dependencies), hooked)
                    restored = hooked
                    for stage in selected:
                        restored = restored.replace(stage.INCLUDE, '')
                    restored = GUARD_LINE.sub('', restored)
                    self.assertEqual([line for line in restored.split('\n') if line.strip()],
                                     [line for line in source.split('\n') if line.strip()])

    def hooked_body(self, name, candidates=False):
        selected = stages(candidates)
        files, pins, dependencies = synthetic_lift(selected)
        hooked = instrument_all(files[pins[name]['file']], selected, pins, dependencies)
        return common.bodies(hooked, {name})[name][0]

    def test_candidate_seams_only_with_the_lab_switch(self):
        for name, marker in ((tool.UPDATE, 'mag_render_update_accepted(ctx,ctx->fpr[31]);'),
                             (tool.Cohort.FOG_PARAMETERS, 'mag_render_cohort_fog_parameters(ctx);')):
            self.assertNotIn(marker, self.hooked_body(name))
            self.assertIn(marker, self.hooked_body(name, candidates=True))
        self.assertEqual([stage.applied_candidates() for stage in stages()], [[], [], [], [], []])
        self.assertEqual({stage.NAME: stage.applied_candidates() for stage in stages(True) if stage.applied_candidates()},
                         {'update-loop': ['update-accepted'], 'cohort': ['fog-parameters']})

    def test_main_is_scoped_in_both_callers_and_joins_wrap_the_stub(self):
        for caller, lr in (('001B7DDC', '001B7E68'), ('001B7CF0', '001B7D74')):
            body = self.hooked_body(caller)
            opened = body.index(f'MagRenderCohortScope mag_render_cohort_{lr}(ctx,MagRenderCohortRole::Main);')
            self.assertLess(opened, body.index('func_001B7518(ctx); DRAIN_TRAMPOLINE(ctx);', opened))
        body = self.hooked_body('001B7518')
        for lr in ('001B79A0', '001B79B0'):
            opened = body.index(f'MagRenderCohortScope mag_render_cohort_{lr}(ctx,MagRenderCohortRole::Join);')
            call = body.index('func_00B7FA54(ctx); DRAIN_TRAMPOLINE(ctx);', opened)
            self.assertLess(call, body.index('        }', call))

    def test_the_flush_submit_is_skipped_only_through_its_own_guarded_label(self):
        stage = tool.MainSubmission
        body = self.hooked_body(stage.FLUSH)
        guard = f'#if {stage.GUARD}\n'
        skip = f'{guard}        if (mag_render_main_submission(ctx)) goto {stage.CONTINUATION};\n#endif\n'
        label = f'{guard}{stage.CONTINUATION}:;\n#endif\n'
        self.assertEqual(body.count(skip), 1)
        self.assertEqual(body.count(label), 1)
        # The skip comes right before the submit call, the label right after it.
        self.assertIn(skip + stage.SUBMIT, body)
        self.assertIn(stage.SUBMIT + '\n' + label, body)
        self.assertEqual(body.count(f'goto {stage.CONTINUATION};'), 1)

    def test_the_main_phase_is_armed_at_its_entry_beside_the_cohort_scopes(self):
        stage = tool.MainSubmission
        body = self.hooked_body(stage.MAIN_PHASE)
        entry = common.signature(stage.MAIN_PHASE)
        arm = f'\n#if {stage.GUARD}\n        MagRenderMainSubmissionArm mag_render_main_submission_arm(ctx);\n#endif\n'
        self.assertTrue(body.startswith(entry + arm))
        self.assertIn('MagRenderCohortScope mag_render_cohort_001B7A88(ctx,MagRenderCohortRole::Root);', body)
        restored = stage().strip_body(body, stage.MAIN_PHASE)
        self.assertNotIn('MagRenderMainSubmissionArm', restored)
        self.assertIn('MagRenderCohortRole::Root', restored)

    def test_a_changed_flush_submission_is_refused(self):
        selected = stages()
        files, pins, dependencies = synthetic_lift(selected)
        flush = tool.MainSubmission.FLUSH
        source = files[pins[flush]['file']].replace('ctx->lr = 0x001AD8BC; func_00B7F864(ctx);',
                                                    'ctx->lr = 0x001AD8BC; func_00B7F868(ctx);')
        with self.assertRaisesRegex(HookError, 'not unique|does not match its pin'):
            instrument_all(source, selected, pins, dependencies)
        # A changed dependency (the submit stub) is refused too.
        source = files[pins[flush]['file']]
        stub = dependencies['00B7F864']['file']
        changed = files[stub].replace(f'{common.signature("00B7F864")}\n        synthetic_dependency(ctx);',
                                      f'{common.signature("00B7F864")}\n        synthetic_dependency(ctx, 1);')
        self.assertNotEqual(changed, files[stub])
        with self.assertRaisesRegex(HookError, 'dependency 00B7F864 does not match'):
            instrument_all(changed, selected, pins, dependencies)

    def test_job_returns_report_on_the_2_12_branch_form(self):
        for name, (register, label) in tool.Cohort.RETURNS.items():
            body = self.hooked_body(name)
            before = body.index('mag_render_cohort_pool_before(mag_render_returning_job);')
            self.assertLess(before, body.index(f'vm_write32(ctx->gpr[{register}] + 0x288, ctx->gpr[0]);'))
            branch = body.index(f'if (((ctx->cr >> 1) & 1)) goto loc_{label};')
            self.assertLess(branch, body.index('mag_render_cohort_pool_returned(mag_render_returning_job);'))

    def test_a_changed_body_is_refused(self):
        selected = stages()
        files, pins, dependencies = synthetic_lift(selected)
        source = files[pins['00B39E98']['file']].replace('goto loc_00B39FCC;', 'goto loc_00B39FD0;')
        with self.assertRaisesRegex(HookError, 'not unique|does not match its pin'):
            instrument_all(source, selected, pins, dependencies)

    def test_a_controls_prepared_update_function_is_shared(self):
        selected = stages()
        files, pins, dependencies = synthetic_lift(selected)
        filename = pins[tool.UPDATE]['file']
        original = common.bodies(files[filename], {tool.UPDATE})[tool.UPDATE][0]
        controlled = v212_controls_hooks.instrument_body(original, tool.UPDATE)
        self.assertNotEqual(controlled, original)
        source = files[filename].replace(original, controlled)
        with self.assertRaisesRegex(HookError, 'does not match its pin'):
            instrument_all(source, selected, pins, dependencies)
        carried = tool.base_stages({'v212_controls_hooks': {}})
        hooked = instrument_all(source, selected, pins, dependencies, carried)
        self.assertEqual(instrument_all(hooked, selected, pins, dependencies, carried), hooked)
        body = common.bodies(hooked, {tool.UPDATE})[tool.UPDATE][0]
        self.assertIn('MagControlsHook::OuterEnter', body)
        self.assertIn('MagRenderCohortScope mag_render_cohort_0001956C(ctx,MagRenderCohortRole::Regular);', body)
        restored = body
        for stage in selected:
            if tool.UPDATE in stage.PINS:
                restored = stage.strip_body(restored, tool.UPDATE)
        self.assertEqual(v212_controls_hooks.strip_body(restored, tool.UPDATE), original)
        self.assertEqual(tool.base_stages({}), [])

    def test_the_frame_end_job_free_and_the_stages_work_in_either_order(self):
        frame_end, name = frame_end_free_hooks, tool.MainSubmission.MAIN_PHASE
        for candidates in (False, True):
            selected = stages(candidates)
            files, pins, dependencies = synthetic_lift(selected)
            source = files[pins[name]['file']]
            site = dict(frame_end.SITES[tool.ELF_SHA256], body_sha256=pins[name]['sha256'])
            with mock.patch.dict(frame_end.SITES, {tool.ELF_SHA256: site}):
                carried = frame_end.carried_by({frame_end.KEY: {}, 'elf_sha256': tool.ELF_SHA256})
                lifted = frame_end.instrument_source(source, tool.ELF_SHA256)
                # Without the shared declaration, each still refuses the other's lines.
                with self.assertRaisesRegex(HookError, f'{name} does not match its pin'):
                    instrument_all(lifted, selected, pins, dependencies)
                rendered = instrument_all(source, selected, pins, dependencies)
                with self.assertRaisesRegex(ValueError, 'identity mismatch'):
                    frame_end.instrument_source(rendered, tool.ELF_SHA256)
                both = instrument_all(lifted, selected, pins, dependencies, carried)
                self.assertEqual(frame_end.instrument_source(rendered, tool.ELF_SHA256, selected), both)
                self.assertEqual(frame_end.instrument_source(both, tool.ELF_SHA256, selected), both)
                self.assertEqual(instrument_all(both, selected, pins, dependencies, carried), both)
                self.assertEqual(frame_end.strip_instrumentation(both), rendered)
                body = common.bodies(both, {name})[name][0]
                order = [body.index(part) for part in (
                    'MagRenderMainSubmissionArm', frame_end.BEFORE, 'mag_render_cohort_001B79B0(ctx', frame_end.AFTER)]
                self.assertEqual(order, sorted(order))
                # A changed statement is refused by both, with every hook present.
                changed = both.replace(f'synthetic_prologue(ctx, 0x{name});', f'synthetic_prologue(ctx, 0x{name}, 1);')
                self.assertNotEqual(changed, both)
                with self.assertRaisesRegex(HookError, 'does not match its pin'):
                    instrument_all(changed, selected, pins, dependencies, carried)
                with self.assertRaisesRegex(ValueError, 'identity mismatch'):
                    frame_end.instrument_source(changed, tool.ELF_SHA256, selected)
        self.assertEqual(frame_end.carried_by({}), [])

    def test_the_movie_capture_include_stays_first(self):
        from tools.v212_movie_picture_hooks import INCLUDE as movie
        selected = stages()
        files, pins, dependencies = synthetic_lift(selected)
        stage = selected[0]
        name = next(iter(stage.PINS))
        source = movie + files[pins[name]['file']]
        with mock.patch.object(type(stage), 'PINS', {n: pins[n] for n in stage.PINS}), \
                mock.patch.object(type(stage), 'DEPENDENCIES', {n: dependencies[n] for n in stage.DEPENDENCIES}):
            hooked = tool.instrument_source(source, stage)
            self.assertTrue(hooked.startswith(movie + stage.INCLUDE))
            self.assertEqual(tool.instrument_source(hooked, stage), hooked)


class Preparation(unittest.TestCase):
    def test_preparation_writes_its_record_and_leaves_the_base(self):
        selected = stages()
        files, pins, dependencies = synthetic_lift(selected)
        patches = []
        for stage_type in tool.STAGE_TYPES.values():
            patches += [mock.patch.object(stage_type, 'PINS', {n: pins[n] for n in stage_type.PINS}),
                        # A dependency another stage instruments carries that stage's pin.
                        mock.patch.object(stage_type, 'DEPENDENCIES',
                                          {n: dependencies.get(n) or pins[n] for n in stage_type.DEPENDENCIES})]
        with tempfile.TemporaryDirectory() as tmp:
            base, output = Path(tmp) / 'base', Path(tmp) / 'out'
            base.mkdir()
            for name, text in files.items():
                (base / name).write_text(text)
            outputs = {name: hashlib.sha256(text.encode()).hexdigest() for name, text in files.items()}
            record = {'target': tool.TARGET, 'lifter_role': tool.LIFTER_ROLE, 'sdk_revision': tool.LIFTER_REVISION,
                      'elf_sha256': tool.ELF_SHA256, 'status': 'complete', 'outputs': outputs}
            (base / 'provenance.json').write_text(json.dumps(record))
            for patch in patches:
                patch.start()
            try:
                with mock.patch('tools.provenance.validate_lift',
                                lambda d, *_: json.loads((Path(d) / 'provenance.json').read_text())):
                    tool.prepare(base, output, ['cohort', 'update-loop', 'configuration', 'shadow-view',
                                                'main-submission'])
                    with self.assertRaisesRegex(HookError, 'already has'):
                        tool.check_base(output)
            finally:
                for patch in patches:
                    patch.stop()
            prepared = json.loads((output / 'provenance.json').read_text())
            review = prepared[tool.KEY]
            self.assertEqual(tool.validate_record(review, tool.ELF_SHA256), review)
            self.assertEqual(review['stages'], ALL)
            self.assertEqual(review['candidate_seams'], {})
            self.assertNotIn(tool.MainSubmission.FLUSH, review['dependencies']['cohort'])
            self.assertEqual(review['functions']['main-submission'],
                             sorted([tool.MainSubmission.FLUSH, tool.MainSubmission.MAIN_PHASE]))
            self.assertEqual(review['base_hooks'], [])
            self.assertEqual(review['changed_outputs'], sorted(files))
            self.assertEqual(set(review['tools']), set(tool.tool_files()))
            for name in files:
                self.assertEqual((base / name).read_text(), files[name])
                self.assertEqual(prepared['outputs'][name], hashlib.sha256((output / name).read_bytes()).hexdigest())
            with self.assertRaisesRegex(ValueError, 'identity mismatch'):
                tool.validate_record(dict(review, stages=['ui-handoff']), tool.ELF_SHA256)

    def test_preparation_keeps_the_base_lifts_frame_end_job_free(self):
        frame_end, name = frame_end_free_hooks, tool.MainSubmission.MAIN_PHASE
        files, pins, dependencies = synthetic_lift(stages())
        site = dict(frame_end.SITES[tool.ELF_SHA256], body_sha256=pins[name]['sha256'])
        for stage_type in tool.STAGE_TYPES.values():
            self.enterContext(mock.patch.object(stage_type, 'PINS', {n: pins[n] for n in stage_type.PINS}))
            self.enterContext(mock.patch.object(stage_type, 'DEPENDENCIES',
                                                {n: dependencies.get(n) or pins[n] for n in stage_type.DEPENDENCIES}))
        self.enterContext(mock.patch.dict(frame_end.SITES, {tool.ELF_SHA256: site}))
        from tools.provenance import validate_lift
        with tempfile.TemporaryDirectory() as tmp:
            base, output = Path(tmp) / 'base', Path(tmp) / 'out'
            base.mkdir()
            outputs = {}
            for filename, text in files.items():
                text = frame_end.instrument_source(text, tool.ELF_SHA256)
                (base / filename).write_text(text)
                outputs[filename] = hashlib.sha256(text.encode()).hexdigest()
            record = {'target': tool.TARGET, 'lifter_role': tool.LIFTER_ROLE, 'sdk_revision': tool.LIFTER_REVISION,
                      'elf_sha256': tool.ELF_SHA256, 'status': 'complete', 'exit_code': 0, 'audit_exit': 0,
                      'outputs': outputs, frame_end.KEY: frame_end.review_record(tool.ELF_SHA256)}
            (base / 'provenance.json').write_text(json.dumps(record))
            with mock.patch('builtins.print') as printed:
                tool.print_pins(base, ['main-submission', 'cohort'])
            self.assertEqual(json.loads(printed.call_args.args[0])['cohort']['functions'][name], pins[name])
            prepared = tool.prepare(base, output, ['configuration', 'update-loop', 'cohort', 'main-submission'])
            self.assertEqual(prepared[frame_end.KEY], record[frame_end.KEY])
            self.assertEqual(prepared[tool.KEY]['base_hooks'], [])
            self.assertEqual(validate_lift(output, tool.ELF_SHA256, tool.TARGET), prepared)
            unit = (output / pins[name]['file']).read_text()
            self.assertEqual([unit.count(line) for line in (frame_end.DECLARATION, frame_end.BEFORE, frame_end.AFTER)],
                             [1, 1, 1])

    def test_lift_validation_accepts_this_record_and_still_refuses_v1_hooks(self):
        from tools.provenance import validate_v212_lift_extensions
        self.assertIn(f"render_key='{tool.KEY}'", (Path(__file__).resolve().parents[1] / 'tools/provenance.py').read_text())
        review = tool.review_record(stages(), '0' * 64, ['ppu_recomp_000.cpp'])
        validate_v212_lift_extensions({tool.KEY: review}, tool.ELF_SHA256)
        with self.assertRaisesRegex(ValueError, 'identity mismatch'):
            validate_v212_lift_extensions({tool.KEY: dict(review, target='retail-v1.0')}, tool.ELF_SHA256)
        with self.assertRaisesRegex(ValueError, 'stale v1 lift hooks'):
            validate_v212_lift_extensions({'render_adapter_hooks': {'stages': ['cohort']}}, tool.ELF_SHA256)

    def test_a_prepared_or_foreign_base_is_refused(self):
        with mock.patch('tools.provenance.validate_lift', lambda *_: {'lifter_role': tool.LIFTER_ROLE,
                                                                       'sdk_revision': '0' * 40}):
            with self.assertRaisesRegex(HookError, 'pins are for PPU lifter'):
                tool.check_base(Path('.'))
        with mock.patch('tools.provenance.validate_lift', lambda *_: {
                'lifter_role': tool.LIFTER_ROLE, 'sdk_revision': tool.LIFTER_REVISION, tool.KEY: {}}):
            with self.assertRaisesRegex(HookError, f'already has {tool.KEY}'):
                tool.check_base(Path('.'))
        controls = {'lifter_role': tool.LIFTER_ROLE, 'sdk_revision': tool.LIFTER_REVISION, 'v212_controls_hooks': {}}
        with mock.patch('tools.provenance.validate_lift', lambda *_: controls):
            self.assertIs(tool.check_base(Path('.')), controls)


if __name__ == '__main__':
    unittest.main()
