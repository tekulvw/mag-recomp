"""Render adapter observer hooks for the retail 2.12 engine (docs/render-frontend/retail-v2.12.md).

    python3 tools/v212_render_hooks.py --base generated/retail-v2.12/mage_g \\
        --output generated/retail-v2.12/mage_g-render --stage configuration --stage shadow-view

The 2.12 engine is lifted by its own PPU lifter (`lifter-ppu-v212`), so each seam of
the v1.0 render stages (tools/render_hooks/) is named again here, by 2.12 address,
return address and register, in that lifter's output form. Every instrumented
function and every callee a seam relies on is pinned to the SHA-256 of its complete
2.12 lifted body. The hooks, their guards and the bridge headers they include are
the v1.0 stages' own, so the adapter sees the same events.

Seams that are matched by position but not yet confirmed in a game run are
*candidates*. They are left out unless `--candidate-seams` is given, for a lab
qualification build only, and the record names each one that was applied. Seams
with no 2.12 match yet are not installed at all (`UNQUALIFIED`). The UI handoff
stage is not offered: its v1.0 stage is refused at configure time too.

The `main-submission` stage has no v1.0 counterpart. It is the lab-only stage-1
Main cutover (docs/render-frontend/design/main-cutover.md): an arm scope over the
Main phase and, at the material flush submission, a guarded skip of the
submit call that the adapter may take for Main's flush job. Its own guard and
bridge header keep it inert unless that lab option is on.

The base lift is left untouched and must be the complete, unprepared lift of the
exact 2.12 engine by the pinned lifter. The output directory must be new. Its
provenance.json keeps every base field, updates the hashes of the rewritten sources
and adds a `v212_render_adapter_hooks` record. Hooks only add guarded lines:
removing them restores every original body, and a prepared lift compiled without
the stage guards is the original program. The base may already carry the 2.12
controls stage (tools/v212_controls_hooks.py): both instrument the update function,
whose pin is then checked with the controls hooks removed. The same goes for the Main
phase and the frame-end job free hook (tools/frame_end_free_hooks.py).
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import frame_end_free_hooks
from tools.render_hooks import cohort as v1_cohort
from tools.render_hooks import common
from tools.render_hooks import configuration as v1_configuration
from tools.render_hooks import shadow_view as v1_shadow_view
from tools.render_hooks import update_loop as v1_update_loop
from tools.render_hooks.common import HookError

ROOT = Path(__file__).resolve().parents[1]
ELF_SHA256 = '705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3'
TARGET = 'retail-v2.12'
LIFTER_ROLE = 'lifter-ppu-v212'
LIFTER_REVISION = 'e01945ed11bb63989066e0be9e711b4d33621013'
KEY = 'v212_render_adapter_hooks'
SCHEMA_VERSION = 1
# The 2.12 lifter writes a branch on the equal bit of cr0 in this form.
CR0_EQUAL = '((ctx->cr >> 1) & 1)'


def _pin(sha256, file):
    return {'sha256': sha256, 'file': f'ppu_recomp_{file:03d}.cpp'}


def _call(target):
    return f'func_{target}(ctx); DRAIN_TRAMPOLINE(ctx);'


def _wrap_calls(body, name, calls, opening, stage_name, guard):
    """Put each (return address, callee, scope) original call and its drain inside a guarded scope."""
    for lr, target, scope in calls:
        anchor = f'ctx->lr = 0x{lr};'
        if body.count(anchor) != 1:
            raise HookError(f'{stage_name} {name}: call returning to {lr} is not unique')
        start = body.index(anchor)
        at = body.find(_call(target), start)
        if at < 0 or at - start > v1_cohort.CALL_WINDOW:
            raise HookError(f'{stage_name} {name}: call returning to {lr} has no complete call and drain')
        wrapped = (common.guarded(guard, opening(lr, scope)) + _call(target) + common.guarded(guard, '        }'))
        body = body[:at] + wrapped + body[at + len(_call(target)):]
    return body


def _unwrap_calls(body, calls, opening, guard):
    for lr, target, scope in calls:
        wrapped = (common.guarded(guard, opening(lr, scope)) + _call(target) + common.guarded(guard, '        }'))
        body = body.replace(wrapped, _call(target))
    return body


class Stage:
    """One observer stage on the 2.12 engine: the v1.0 stage's hooks at 2.12 seams."""

    NAME = GUARD = INCLUDE = ''
    PINS = {}
    DEPENDENCIES = {}
    SHARED = set()
    CALLS = {}
    # Seam -> why it is a candidate; applied only when `candidates` is set.
    CANDIDATES = {}
    # v1.0 seams with no 2.12 match yet; never installed.
    UNQUALIFIED = {}

    def __init__(self, candidates=False):
        self.candidates = candidates

    def entry_patches(self, name):
        return []

    def point_patches(self, name):
        return []

    def candidate_patches(self, name):
        return []

    def opening(self, lr, scope):
        raise NotImplementedError

    def patches(self, name):
        result = self.entry_patches(name) + self.point_patches(name)
        return result + (self.candidate_patches(name) if self.candidates else [])

    def applied_candidates(self):
        return sorted(self.CANDIDATES) if self.candidates else []

    def strip_body(self, body, name):
        body = common.remove_patches(body, self.patches(name))
        return _unwrap_calls(body, self.CALLS.get(name, []), self.opening, self.GUARD)

    def instrument_body(self, body, name):
        body = _wrap_calls(body, name, self.CALLS.get(name, []), self.opening, self.NAME, self.GUARD)
        return common.apply_patches(body, self.patches(name), f'{self.NAME} {name}')


class Configuration(Stage):
    """Shadow configuration manager init and shutdown (v1.0: tools/render_hooks/configuration.py)."""

    NAME, GUARD, INCLUDE = v1_configuration.NAME, v1_configuration.GUARD, v1_configuration.INCLUDE
    SCOPES = {'00BAB270': v1_configuration.SCOPES['00E8155C'],
              '00BAB0D8': v1_configuration.SCOPES['00E813E8']}
    PINS = {
        '00BAB270': _pin('ec0dca5f0304f0319b2f559f4248bea8bf327118c0b56f4537dc1e04591a78ba', 4),
        '00BAB0D8': _pin('15da5404b0e75a1302729afae430dc3254c46fbe2eea93f6a9d01dc9cad5c7db', 4),
    }
    # The callees the scopes rely on. v1.0 reached them through TOC-switching stubs;
    # 2.12 uses one TOC and calls them directly.
    DEPENDENCIES = {
        '001BA854': _pin('f1d273d128c266be1030e3bdd23ab318d010ff48dab6ead93b59b9b5f5fd8f67', 0),
        '001B9E20': _pin('f73418eeac133287e9b641b0ffd5c1b5246dffbbb5cb7355f37ea1e4f76be62a', 0),
    }

    def entry_patches(self, name):
        entry = common.signature(name)
        return [(entry, entry + common.guarded(self.GUARD, f'        {self.SCOPES[name]} mag_render_config_scope(ctx);'))]


class ShadowView(Stage):
    """The helper that derives one Shadow view's corner vectors (v1.0: shadow_view.py)."""

    NAME, GUARD, INCLUDE = v1_shadow_view.NAME, v1_shadow_view.GUARD, v1_shadow_view.INCLUDE
    PINS = {
        '001B8DEC': _pin('de1aa9f2b58145996cfbad160523220e85e8b41b36bea326b49c2515ad23fe80', 0),
    }
    # The helper's caller (an entry and the lifted chunk holding the call that returns
    # to 0x001BBD30) and the getter it reads through.
    DEPENDENCIES = {
        '001BBC30': _pin('ce05a7c2323ef94f87894ea5719f12b77216a3e0a1123e7b2760795ec2a5d9b4', 0),
        '001BBC44': _pin('e6874bf34157cd223e478df3011b94a437134565824722f4ed5d781e5df75c49', 0),
        '00B94F48': _pin('38a9654cf72beb20a22442da29e43dd3fdd292afbe132aea206547ab3dfcfa71', 4),
    }

    def entry_patches(self, name):
        entry = common.signature(name)
        return [(entry, entry + common.guarded(
            self.GUARD, '        MagRenderShadowCornerScope mag_render_shadow_corner_scope(ctx);'))]


UPDATE = '000190D4'
UPDATE_PIN = _pin('2a3ad66fc0fcbc2e4ff23acf5e104e02e9504d87ce437c1c0d5bed068e675d08', 0)
# Return addresses of the two calls to the update function in each loop copy.
LOOP_CALLS = ('00010E38', '00010E74')


class UpdateLoop(Stage):
    """Which accepted engine update a thread's render work belongs to (v1.0: update_loop.py)."""

    NAME, GUARD, INCLUDE = v1_update_loop.NAME, v1_update_loop.GUARD, v1_update_loop.INCLUDE
    CALLS = {name: [(lr, UPDATE, 'Loop') for lr in LOOP_CALLS] for name in ('00010B34', '00010B44')}
    # 2.12 inlines the three time-step helpers v1.0 calls before its accepting call;
    # the accepted step is in f31 when this call returns, and f31 is the step every
    # following subsystem update receives.
    ACCEPTED = '        ctx->lr = 0x00019204; func_0018D174(ctx); DRAIN_TRAMPOLINE(ctx);\n'
    CANDIDATES = {'update-accepted': 'after the first subsystem update call (return 0x00019204), f31'}
    PINS = {
        '00010B34': _pin('d17bf149e3f4668c497c9cae97878b34573bc712fcc5a562e400614dd0f31f56', 0),
        '00010B44': _pin('32688df8d808aa0b97c56eada263c4299025f2583109a251ded3227b7e1484cf', 7),
        UPDATE: UPDATE_PIN,
    }
    SHARED = {UPDATE}

    def opening(self, lr, scope):
        return f'        {{ MagRenderUpdateLoopScope mag_render_update_loop_{lr}(ctx);'

    def candidate_patches(self, name):
        if name != UPDATE:
            return []
        return [(self.ACCEPTED, self.ACCEPTED + common.guarded(
            self.GUARD, f'        mag_render_update_accepted(ctx,{v1_update_loop.ACCEPTED_STEP});'))]


class Cohort(Stage):
    """Ownership and publication of the retained visibility cohorts (v1.0: cohort.py)."""

    NAME, GUARD, INCLUDE = v1_cohort.NAME, v1_cohort.GUARD, v1_cohort.INCLUDE
    # Caller -> (return address of the original call, callee as written in the lift, role).
    CALLS = {
        UPDATE: [('0001956C', '001B3B50', 'Regular')],
        '001B7DDC': [('001B7E04', '001B3114', 'Regular'), ('001B7E68', '001B7518', 'Main')],
        # v1.0 reaches Main through one shared caller; 2.12 inlines it into both of its callers.
        '001B7CF0': [('001B7D74', '001B7518', 'Main')],
        # 2.12 runs the minimap phase from two call sites.
        '000C2120': [('000C2344', '001B0D94', 'Minimap'), ('000C236C', '001B0D30', 'Minimap')],
        '001B3114': [('001B3894', '001ABBB4', 'DepthSort')],
        '001B2ACC': [('001B2DDC', '001AC834', 'DepthRoot')],
        # The joins now go through a TOC-switching stub (0x00B7FA54) to the job return.
        '001B7518': [('001B78A8', '001ABBB4', 'Sort'),
                     ('001B79A0', '00B7FA54', 'Join'),
                     ('001B79B0', '00B7FA54', 'Join'),
                     ('001B7A88', '001AC834', 'Root')],
    }
    ENTRIES = {'00B39868': 'Allocate', '00B38964': 'Submit',
               '00802688': 'Barrier', '007FFBF0': 'ResetAll',
               '001BD278': 'Producer',
               **dict.fromkeys(('007FFCE0', '008004F8', '008005A8', '00800658'), 'Reset')}
    # Job-return function -> (register holding the returning job, success label).
    RETURNS = {'00B39E98': (8, '00B39FCC'), '00B3A0E0': (30, '00B3A160')}
    FOG_PARAMETERS = '001C36E8'
    FOG_SEAM = '        ctx->lr = 0x001C3AE0; func_001CD2B4(ctx); DRAIN_TRAMPOLINE(ctx);'
    CANDIDATES = {'fog-parameters': 'after the call returning to 0x001C3AE0; the bridge reads callee-saved '
                                    'registers there, whose 2.12 roles are not reviewed'}
    UNQUALIFIED = {'sort-selected': 'v1.0 0x00CFDF44 is a chunk of the sort function; 2.12 0x001ABBB4 is '
                                    'restructured and has no matching entry'}
    PINS = {
        UPDATE: UPDATE_PIN,
        '000C2120': _pin('3ace638d7dafc844eefd025e226a7799128a859d9fbb1c6aeeb90396fa26f793', 0),
        '001B2ACC': _pin('a66c8cbcb3264b0d1c41c4077be2095558bd9d60173c7a7ef84bf20619bf9c46', 0),
        '001B3114': _pin('894f0db75d625409a86f5a485fef64043c87eb434610ebb961b2e8b017b49cd4', 0),
        '001B7518': _pin('493ec0490c6c71dc500cfd1c12dff32a475bf8722277afb0c3844068c9a612c6', 0),
        '001B7CF0': _pin('2d5a425070ab401282714f916390dcc7a7a9be90d4c60cec37c5f7e5c9bd744d', 0),
        '001B7DDC': _pin('d76febd4874e03de4191a25d84b5745a1757cfb45cb451c3854eed65ce261fe1', 0),
        '001BD278': _pin('2acc0fbc4cf9625fd8786dfe98ea1fa6bda0db6f608d0cb2317507358a3a2a6e', 0),
        '001C36E8': _pin('1bf8487e611382633326717a86c3f8310eb51d02743753f1af3d6c4791da11ef', 0),
        '007FFBF0': _pin('e465cec3b9e209acf46224b823b7264a6748e7c1e2422b6db7073e9a757a210e', 8),
        '007FFCE0': _pin('127eecaeb697d4f11cb5d153358e0a0106bec81790236e062206b21cd72ffb94', 3),
        '008004F8': _pin('0016a1a6e8091b8f689e625eb8207cd1d318d5880387aca1de0a0520807c8502', 3),
        '008005A8': _pin('0b691f9fad2db44cd7242e59906c6180fb504fa8eb80f733ae8ad897db89d7c8', 3),
        '00800658': _pin('624847eb7a19af59225f4631176fd1f7cd8c2e6a32524abebb94196f4422b635', 3),
        '00802688': _pin('479bda803bc0a4a59babf20120d15d79b97fd685106f1925722b96c6f86d8bcd', 3),
        '00B38964': _pin('630f235e951bebcd5aa2feb98a2c0d6a0849f3eaa904e883e46c057554c740c4', 4),
        '00B39868': _pin('1fc763cfc65c85a93f10de08e7ac5f61c0dcaf286b2beee8efe871a3cc675b16', 4),
        '00B39E98': _pin('166ad2b41a8c420cde6fa1b0480c0f1888956b831f824fa3ecc1a068e4c90ae1', 4),
        '00B3A0E0': _pin('3e89ff7e97b8120a24b686a840e296930707a57ce2779d0eec4ea5cbde901fb2', 4),
    }
    # The Main phase is shared with the main-submission stage's arm scope and the frame-end job free.
    SHARED = {UPDATE, '001B7518'}
    # Callees the scoped calls reach; verified, never changed.
    DEPENDENCIES = {
        '001AC834': _pin('23661a87d1c564c7d11e54d726069774fef8bda6e57ae2396ca7c16eae0aedfd', 0),
        '001AC8C4': _pin('6a51293088f077ff1a5ae5587bc9503432e43c37ad07245af24fa2f19f45c3a8', 0),
        '001ABBB4': _pin('5f6f86f9a9f3b331457c83eb17b29d7c6e8eb9d92084e641f75e6e4359fff90e', 7),
        '001B3B50': _pin('1cd6883a9a58a52805325e179c3217417a8117995b95fdb064c20c613f9ee856', 0),
        '001B0D30': _pin('0f614b889babe5cd021b31a421284f65365070f4c147db592dd319324f5b7827', 0),
        '001B0D94': _pin('db1de9726ddd48dd99fe67b5063fb6fb0fea3b5de3f5e471ace7beff05aac0ed', 0),
        '00B7FA54': _pin('9efa4f5f34ff102e8a60addc3d42f88e9420f279481c0f3e35bb8ad2edc8a31a', 4),
    }

    def opening(self, lr, scope):
        return f'        {{ MagRenderCohortScope mag_render_cohort_{lr}(ctx,MagRenderCohortRole::{scope});'

    def entry_patches(self, name):
        entry = common.signature(name)
        if name in self.ENTRIES:
            return [(entry, entry + common.guarded(
                self.GUARD, f'        MagRenderCohortScope mag_render_cohort_scope(ctx,MagRenderCohortRole::{self.ENTRIES[name]});'))]
        return []

    def point_patches(self, name):
        if name not in self.RETURNS:
            return []
        entry = common.signature(name)
        register, label = self.RETURNS[name]
        store = f'        vm_write32(ctx->gpr[{register}] + 0x288, ctx->gpr[0]);'
        branch = f'        if ({CR0_EQUAL}) goto loc_{label};\n'
        return [(entry, entry + common.guarded(self.GUARD, '        uint32_t mag_render_returning_job=0;')),
                (store, common.guarded(self.GUARD,
                                       f'        mag_render_returning_job=static_cast<uint32_t>(ctx->gpr[{register}]);\n'
                                       '        mag_render_cohort_pool_before(mag_render_returning_job);') + store),
                (branch, branch + common.guarded(self.GUARD, '        mag_render_cohort_pool_returned(mag_render_returning_job);'))]

    def candidate_patches(self, name):
        if name != self.FOG_PARAMETERS:
            return []
        return [(self.FOG_SEAM, self.FOG_SEAM + common.guarded(self.GUARD, '        mag_render_cohort_fog_parameters(ctx);'))]


class MainSubmission(Stage):
    """Stage 1 of the Main cutover: Main's material flush job may be left unkicked (lab only).

    Seam facts (2.12 lift, in our words):
    - The flush chunk 0x001AC8C4 ends by submitting the job it built through the
      TOC-switching stub 0x00B7F864 (to the submit entry 0x00B38964), with the job's
      type record in r3, the job in r4 and 5 in r5; the call returns to 0x001AD8BC.
    - The submit only pushes the job to the job queue and stores the queue's ticket
      in the job (+0x2A0, +0x2A4). Its caller reads no register the call sets: at
      0x001AD8BC it reloads r2 from its frame's TOC slot (which the previous stub call
      in the chunk filled with the same TOC), overwrites r3 and goes on to the
      chunk's epilogue. So the continuation of a skipped call is the return address
      itself. The lift has no label there, so the stage adds its own guarded label.
    - A job that is never pushed is never waited for by ticket, but the per-type
      reaps (0x00B39E98) collect every allocated job of a type and wait on its
      ticket. The adapter therefore returns a skipped job's record at once through
      the game's single-job return (stub 0x00B7F874 to 0x00B3A0E0, job in r4).
    """

    NAME = 'main-submission'
    GUARD = 'defined(MAG_RENDER_ADAPTER_MAIN_SUBMISSION) && MAG_RENDER_ADAPTER_MAIN_SUBMISSION'
    INCLUDE = '#if ' + GUARD + '\n#include "mag_render_main_submission.h"\n#endif\n'
    FLUSH = '001AC8C4'
    SUBMIT = '        ctx->lr = 0x001AD8BC; func_00B7F864(ctx); DRAIN_TRAMPOLINE(ctx);\n'
    CONTINUATION = 'mag_render_main_submission_001AD8BC'
    # The arm scope: the Main phase's entry. Its only callers are the calls returning to
    # 0x001B7D74 and 0x001B7E68 (the trace sees only the first); the bridge checks the
    # return address, so the scope is the Main phase call. An entry scope leaves the
    # cohort stage's wrappers of those calls untouched.
    MAIN_PHASE = '001B7518'
    PINS = {
        FLUSH: Cohort.DEPENDENCIES[FLUSH],
        MAIN_PHASE: Cohort.PINS[MAIN_PHASE],
    }
    SHARED = {MAIN_PHASE}
    # The submit stub the hook may skip, and the single-job return stub the bridge calls.
    DEPENDENCIES = {
        '00B7F864': _pin('312862323b03c34cb0ad9b572f9a7f1f17bbdd0cf409eee9f255df937bd6d33d', 4),
        '00B7F874': _pin('0b9c25420ef0289a1a4b7130ec07f60ca8e04e6838a2ba18a69e70800448a1e8', 4),
    }

    def entry_patches(self, name):
        if name != self.MAIN_PHASE:
            return []
        entry = common.signature(name)
        return [(entry, entry + common.guarded(
            self.GUARD, '        MagRenderMainSubmissionArm mag_render_main_submission_arm(ctx);'))]

    def point_patches(self, name):
        if name != self.FLUSH:
            return []
        skip = f'        if (mag_render_main_submission(ctx)) goto {self.CONTINUATION};'
        return [(self.SUBMIT, common.guarded(self.GUARD, skip) + self.SUBMIT
                 + common.guarded(self.GUARD, f'{self.CONTINUATION}:;'))]


STAGE_TYPES = {stage.NAME: stage for stage in (Configuration, ShadowView, UpdateLoop, Cohort, MainSubmission)}
REQUIRES = {'shadow-view': {'configuration'}, 'cohort': {'configuration', 'update-loop'},
            'main-submission': {'configuration', 'update-loop', 'cohort'}}


def select(names, candidates=False):
    names = list(dict.fromkeys(names))
    unknown = [name for name in names if name not in STAGE_TYPES]
    if not names or unknown:
        raise HookError('choose stages from ' + ', '.join(STAGE_TYPES) + (f' (unknown: {", ".join(unknown)})' if unknown else ''))
    for name in names:
        missing = REQUIRES.get(name, set()) - set(names)
        if missing:
            raise HookError(f'stage {name} requires {", ".join(sorted(missing))}')
    chosen = [stage(candidates) for name, stage in STAGE_TYPES.items() if name in names]
    # A dependency that another chosen stage instruments is verified by that stage's
    # pin, which must be the same; the dependent stage then leaves it to that stage.
    owners = {name: stage for stage in chosen for name in stage.PINS}
    for stage in chosen:
        taken = {name for name in stage.DEPENDENCIES if name in owners}
        for name in taken:
            if owners[name].PINS[name] != stage.DEPENDENCIES[name]:
                raise HookError(f'{stage.NAME} dependency {name} is pinned differently by {owners[name].NAME}')
        if taken:
            stage.DEPENDENCIES = {name: pin for name, pin in stage.DEPENDENCIES.items() if name not in taken}
    return chosen


def check_tables(stages):
    owners = {}
    for stage in stages:
        common.check_pins(stage)
        for name, pin in stage.PINS.items():
            other = owners.get(name)
            if other is None:
                owners[name] = stage
            elif name not in stage.SHARED or name not in other.SHARED or pin != other.PINS[name]:
                raise HookError(f'function {name} is instrumented by both {other.NAME} and {stage.NAME}')
    for stage in stages:
        for name in stage.DEPENDENCIES:
            if name in owners:
                raise HookError(f'{stage.NAME} dependency {name} is instrumented by {owners[name].NAME}')


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tool_files():
    """Repository-relative paths of every file whose code shapes these hooks."""
    return ['tools/render_hooks/cohort.py', 'tools/render_hooks/common.py', 'tools/render_hooks/configuration.py',
            'tools/render_hooks/shadow_view.py', 'tools/render_hooks/update_loop.py', 'tools/v212_render_hooks.py']


class ControlsHooks:
    """The 2.12 controls stage, as another stage sharing the update function."""

    NAME = 'controls'
    SHARED = {UPDATE}

    @staticmethod
    def strip_body(body, name):
        from tools import v212_controls_hooks
        return v212_controls_hooks.strip_body(body, name)


def base_stages(record):
    """Stages a base lift already carries that share functions with these stages."""
    return [ControlsHooks()] if 'v212_controls_hooks' in record else []


def check_base(base):
    from tools.provenance import validate_lift
    record = validate_lift(base, ELF_SHA256, TARGET)
    if record.get('lifter_role') != LIFTER_ROLE or record.get('sdk_revision') != LIFTER_REVISION:
        raise HookError(f'2.12 render hook pins are for PPU lifter {LIFTER_REVISION}, not {record.get("sdk_revision")}; '
                        'regenerate them with --print-pins')
    if KEY in record:
        raise HookError(f'base lift already has {KEY}; start from an unprepared lift')
    if any(path.is_symlink() for path in base.iterdir()):
        raise HookError('base lift must not contain symbolic links')
    return record


def review_record(stages, base_provenance_sha256, changed, base_hooks=()):
    return {
        'schema_version': SCHEMA_VERSION,
        'stages': [stage.NAME for stage in stages],
        'target': TARGET,
        'elf_sha256': ELF_SHA256,
        'lifter_revision': LIFTER_REVISION,
        'base_provenance_sha256': base_provenance_sha256,
        'tools': {name: sha256_file(ROOT / name) for name in tool_files()},
        'functions': {stage.NAME: sorted(stage.PINS) for stage in stages},
        'dependencies': {stage.NAME: sorted(stage.DEPENDENCIES) for stage in stages},
        'candidate_seams': {stage.NAME: stage.applied_candidates() for stage in stages if stage.applied_candidates()},
        'base_hooks': sorted(base_hooks),
        'changed_outputs': sorted(changed),
        'meaning': 'Guarded observer hooks only; removing them restores every original body',
    }


def validate_record(record, elf_hash):
    """The record a prepared 2.12 lift carries: this tool's exact shape for the exact engine."""
    if (not isinstance(record, dict) or elf_hash != ELF_SHA256 or record.get('schema_version') != SCHEMA_VERSION
            or record.get('elf_sha256') != ELF_SHA256 or record.get('lifter_revision') != LIFTER_REVISION
            or record.get('target') != TARGET or not record.get('stages')
            or not set(record['stages']) <= set(STAGE_TYPES)):
        raise ValueError('2.12 render hook record identity mismatch')
    return record


def instrument_source(source, stage, others=()):
    """`common.instrument_source`, keeping the 2.12 movie capture's include first.

    The movie capture's own check re-instruments a file from its stripped form, which
    puts its include at the very start; these hooks go after it."""
    from tools.v212_movie_picture_hooks import INCLUDE as movie
    result = common.instrument_source(source, stage, others=others)
    if source.startswith(movie) and not result.startswith(movie):
        result = movie + result.replace(movie, '', 1)
    return result


def prepare(base, output, names, candidates=False):
    base, output = Path(base).resolve(), Path(output).resolve()
    stages = select(names, candidates)
    check_tables(stages)
    record = check_base(base)
    carried = base_stages(record)
    # Recorded under its own key, which the prepared lift keeps; not one of the base's prepared stages.
    frame_end = frame_end_free_hooks.carried_by(record)
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise HookError(f'use a fresh output directory: {output}')
    partial = output.with_name(output.name + '.partial')
    if partial.exists():
        raise HookError(f'remove the stale partial output first: {partial}')
    shutil.copytree(base, partial)
    try:
        changed = set()
        for stage in stages:
            others = [other for other in stages if other is not stage] + carried + frame_end
            for filename in common.locate(partial, stage):
                path = partial / filename
                source = path.read_text()
                result = instrument_source(source, stage, others)
                if instrument_source(result, stage, others) != result:
                    raise HookError(f'{stage.NAME}: hooks are not idempotent in {filename}')
                if result != source:
                    path.write_text(result)
                    changed.add(filename)
        for filename in sorted(changed):
            record['outputs'][filename] = sha256_file(partial / filename)
        record[KEY] = review_record(stages, sha256_file(base / 'provenance.json'), changed,
                                    [f'v212_{stage.NAME}_hooks' for stage in carried])
        (partial / 'provenance.json').write_text(json.dumps(record, indent=2) + '\n')
        from tools.provenance import validate_lift
        validate_lift(partial, ELF_SHA256, TARGET)
        if output.exists():
            output.rmdir()
        os.replace(partial, output)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    return record


def current_pins(directory, names, carried):
    """common.current_pins, without the lines of `carried`, hooks the lift already has."""
    result = common.current_pins(directory, names)
    for other in carried:
        for name in other.SHARED & set(names):
            body = common.bodies((Path(directory) / result[name]['file']).read_text(), {name})[name][0]
            result[name]['sha256'] = common.sha256_text(other.strip_body(body, name))
    return result


def print_pins(directory, names):
    directory = Path(directory)
    record = json.loads((directory / 'provenance.json').read_text())
    if KEY in record:
        raise HookError('print pins from an unprepared lift')
    frame_end = frame_end_free_hooks.carried_by(record)
    tables = {}
    for name, stage in STAGE_TYPES.items():
        if names and name not in names:
            continue
        tables[name] = {'functions': current_pins(directory, stage.PINS, frame_end),
                        'dependencies': current_pins(directory, stage.DEPENDENCIES, frame_end)}
    print(json.dumps(tables, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--base', type=Path, help='complete unprepared 2.12 engine lift')
    parser.add_argument('--output', type=Path, help='new directory for the prepared copy')
    parser.add_argument('--stage', action='append', default=[], choices=list(STAGE_TYPES))
    parser.add_argument('--candidate-seams', action='store_true',
                        help='also install the unconfirmed candidate seams (lab qualification builds only)')
    parser.add_argument('--print-pins', type=Path, metavar='DIRECTORY',
                        help='print the pin tables computed from a lift instead of preparing')
    args = parser.parse_args(argv)
    try:
        if args.print_pins:
            print_pins(args.print_pins, args.stage)
            return 0
        if not args.base or not args.output:
            parser.error('--base and --output are required')
        record = prepare(args.base, args.output, args.stage, args.candidate_seams)
    except ValueError as error:
        print(f'2.12 render hooks refused: {error}', file=sys.stderr)
        return 1
    print(f'Prepared {args.output} with the 2.12 render stages {", ".join(record[KEY]["stages"])}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
