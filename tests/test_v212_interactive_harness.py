"""Synthetic native mailbox/process fixtures; no game or desktop actions."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import sys
import unittest
from unittest.mock import patch


class InteractiveHarnessTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.v212_interactive_harness'),
                             'source-qualified interactive harness is missing')
        from tools import v212_interactive_harness
        return v212_interactive_harness

    def test_osk_generation_requires_matching_load_ready_and_closure_invalidates_it(self):
        harness = self.module()
        state = harness.OskLifecycle()
        state.observe('[cellOskDialog] native control ready token=7')
        self.assertIsNone(state.ready_token)
        state.observe('[cellOskDialog] LoadAsync native token=7 limit=15 panels=0x0')
        state.observe('[cellOskDialog] native control ready token=8')
        self.assertIsNone(state.ready_token)
        state.observe('[cellOskDialog] native control ready token=7')
        self.assertEqual(state.ready_token, 7)
        state.observe('[cellOskDialog] sysutil status=0x503')
        self.assertIsNone(state.ready_token)
        state.observe('[cellOskDialog] native control ready token=7')
        self.assertIsNone(state.ready_token)
        state.observe('[cellOskDialog] LoadAsync native token=8 limit=15 panels=0x0')
        state.observe('[cellOskDialog] native control ready token=8')
        self.assertEqual(state.ready_token, 8)

    def test_osk_stale_reloaded_or_malformed_generation_cannot_be_confirmed(self):
        harness = self.module()
        for bad in ('0', '18446744073709551616', '8 junk', '-1'):
            state = harness.OskLifecycle()
            state.observe('[cellOskDialog] LoadAsync native token='+bad+' limit=15 panels=0x0')
            state.observe('[cellOskDialog] native control ready token='+bad)
            self.assertIsNone(state.ready_token)
        state = harness.OskLifecycle()
        state.observe('[cellOskDialog] LoadAsync native token=9 limit=15 panels=0x0')
        state.observe('[cellOskDialog] native control ready token=9')
        state.observe('[cellOskDialog] Abort()')
        state.observe('[cellOskDialog] LoadAsync native token=9 limit=15 panels=0x0')
        state.observe('[cellOskDialog] native control ready token=9')
        self.assertIsNone(state.ready_token)

    def test_bound_log_excludes_partial_lines_and_rejects_rotation_or_truncation(self):
        harness = self.module()
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'console.log'; path.write_bytes(b'')
            tail = harness.BoundLog(path)
            path.write_bytes(b'first\npartial')
            self.assertEqual(tail.read_lines(), ['first'])
            with path.open('ab') as stream: stream.write(b' line\n')
            self.assertEqual(tail.read_lines(), ['partial line'])
            path.rename(path.with_suffix('.old')); path.write_text('replacement\n')
            with self.assertRaises(ValueError): tail.read_lines()
            fresh = harness.BoundLog(path)
            self.assertEqual(fresh.read_lines(), ['replacement'])
            path.write_bytes(b'')
            with self.assertRaises(ValueError): fresh.read_lines()

    def test_d1_command_binds_exact_focus_window_generation_clock_and_nonce(self):
        harness = self.module()
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'pad'; path.write_bytes(b'')
            state = dict(version=1, protocol='D1', nonce='a'*32, pid=42, window_id=7,
                focus_generation=3, focused=True, osk_active=False, osk_focused=False, clock_ms=1000)
            path.with_suffix('.state').write_text(json.dumps(state))
            channel = harness.D1Channel(path, 'a'*32, 42, 7)
            with patch.object(harness, 'sdk_clock_ms', return_value=1000):
                command = channel.submit(16384, reports=2, timeout_ms=400)
            self.assertEqual(command, 'D1 '+('a'*32)+' 1 2 1400 42 7 3 16384\n')
            self.assertEqual(path.read_text(), command)
            # Emptying the mailbox proves admission only, never consumption.
            path.write_bytes(b'')
            with patch.object(harness, 'sdk_clock_ms', return_value=1100):
                self.assertIsNone(channel.acknowledgement())
            ack = dict(state, sequence=1, mask=16384, requested=2, delivered=2,
                status='consumed', neutral_delivered=True, clock_ms=1100)
            path.with_suffix('.ack').write_text(json.dumps(ack))
            with patch.object(harness, 'sdk_clock_ms', return_value=1100):
                self.assertEqual(channel.acknowledgement()['status'], 'consumed')

    def test_focus_loss_stale_status_or_osk_pauses_without_publishing(self):
        harness = self.module()
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'pad'; path.write_bytes(b'')
            base = dict(version=1, protocol='D1', nonce='a'*32, pid=42, window_id=7,
                focus_generation=3, focused=True, osk_active=False, osk_focused=False, clock_ms=1000)
            for replacement in ({'focused':False}, {'osk_active':True}, {'clock_ms':700},
                    {'clock_ms':1001}, {'window_id':8}, {'pid':43}, {'nonce':'b'*32},
                    {'focus_generation':True}):
                path.with_suffix('.state').write_text(json.dumps(dict(base, **replacement)))
                channel = harness.D1Channel(path, 'a'*32, 42, 7)
                with patch.object(harness, 'sdk_clock_ms', return_value=1000):
                    with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                        channel.submit(16384)
                self.assertEqual(path.read_bytes(), b'')

    def test_d1_ack_cannot_certify_wrong_identity_partial_delivery_or_missing_neutral(self):
        harness = self.module()
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'pad'; path.write_bytes(b'')
            state = dict(version=1, protocol='D1', nonce='a'*32, pid=42, window_id=7,
                focus_generation=3, focused=True, osk_active=False, osk_focused=False, clock_ms=1000)
            path.with_suffix('.state').write_text(json.dumps(state))
            channel = harness.D1Channel(path, 'a'*32, 42, 7)
            with patch.object(harness, 'sdk_clock_ms', return_value=1000):
                channel.submit(16384, reports=2)
            path.write_bytes(b'')
            ack = dict(version=1, protocol='D1', nonce='a'*32, pid=42, window_id=7,
                focus_generation=3, sequence=1, mask=16384, requested=2, delivered=2,
                status='consumed', neutral_delivered=True, clock_ms=1100)
            for replacement in ({'nonce':'b'*32}, {'sequence':2}, {'window_id':8},
                    {'focus_generation':4}, {'neutral_delivered':False}, {'delivered':1},
                    {'requested':True}, {'mask':32768}):
                path.with_suffix('.ack').write_text(json.dumps(dict(ack, **replacement)))
                with patch.object(harness, 'sdk_clock_ms', return_value=1100):
                    with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                        channel.acknowledgement()
            path.with_suffix('.ack').write_text(json.dumps(dict(ack, status='canceled', delivered=1)))
            with patch.object(harness, 'sdk_clock_ms', return_value=1100):
                receipt = channel.acknowledgement()
            self.assertEqual(receipt['status'], 'canceled')
            self.assertNotEqual(receipt['status'], 'consumed')

    def test_d1_old_ack_and_unadmitted_matching_ack_cannot_complete_new_command(self):
        harness = self.module()
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'pad'; path.write_bytes(b'')
            state = dict(version=1, protocol='D1', nonce='a'*32, pid=42, window_id=7,
                focus_generation=3, focused=True, osk_active=False, osk_focused=False, clock_ms=1000)
            path.with_suffix('.state').write_text(json.dumps(state))
            channel = harness.D1Channel(path, 'a'*32, 42, 7, sequence=1)
            with patch.object(harness, 'sdk_clock_ms', return_value=1000):
                channel.submit(16384, reports=2)
            ack = dict(version=1, protocol='D1', nonce='a'*32, pid=42, window_id=7,
                focus_generation=3, sequence=2, mask=16384, requested=2, delivered=2,
                status='consumed', neutral_delivered=True, clock_ms=1100)
            path.with_suffix('.ack').write_text(json.dumps(ack))
            with patch.object(harness, 'sdk_clock_ms', return_value=1100):
                self.assertIsNone(channel.acknowledgement())
            path.write_bytes(b'')
            path.with_suffix('.ack').write_text(json.dumps(dict(ack, sequence=1)))
            with patch.object(harness, 'sdk_clock_ms', return_value=1100):
                self.assertIsNone(channel.acknowledgement())

    def test_process_guard_rejects_pid_reuse_changed_hash_and_nonexclusive_group(self):
        harness = self.module()
        with tempfile.TemporaryDirectory() as td:
            executable = Path(td).resolve()/'native'; executable.write_bytes(b'synthetic native')
            import hashlib
            digest = hashlib.sha256(executable.read_bytes()).hexdigest()
            guard = harness.ProcessGuard(42, executable, digest)
            with patch.object(harness, 'process_identity', return_value=(executable, 'start1', 42, 42)):
                guard.verify()
            for identity in ((executable, 'start2', 42, 42), (executable, 'start1', 41, 42),
                             (executable, 'start1', 42, 41)):
                with patch.object(harness, 'process_identity', return_value=identity):
                    with self.assertRaises(ValueError): guard.verify()
            executable.write_bytes(b'changed')
            with patch.object(harness, 'process_identity', return_value=(executable, 'start1', 42, 42)):
                with self.assertRaises(ValueError): guard.verify()

    def test_osk_confirmation_is_current_sheet_only_and_never_claims_guest_closure(self):
        harness = self.module()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); pad = root/'pad'; pad.write_bytes(b'')
            log = root/'console.log'
            original = ('[cellOskDialog] LoadAsync native token=7 limit=15 panels=0x0\n'
                        '[cellOskDialog] native control ready token=7\n')
            log.write_text(original)
            state = dict(version=1, protocol='D1', nonce='a'*32, pid=42, window_id=7,
                focus_generation=3, focused=False, osk_active=True, osk_focused=True,
                osk_token=7, clock_ms=1000)
            pad.with_suffix('.state').write_text(json.dumps(state))
            channel = harness.D1Channel(pad, 'a'*32, 42, 7)
            control = root/'osk'
            with patch.object(harness, 'sdk_clock_ms', return_value=1000):
                result = harness.confirm_osk(channel, harness.BoundLog(log), control)
            self.assertEqual(control.read_bytes(), b'confirm 7\n')
            self.assertFalse(result['closure_verified'])
            with patch.object(harness, 'sdk_clock_ms', return_value=1000):
                with self.assertRaises(FileExistsError):
                    harness.confirm_osk(channel, harness.BoundLog(log), control)
            self.assertEqual(control.read_bytes(), b'confirm 7\n')
            control.unlink()
            for replacement in ({'osk_focused':False}, {'osk_token':8}, {'osk_active':False}):
                pad.with_suffix('.state').write_text(json.dumps(dict(state, **replacement)))
                with patch.object(harness, 'sdk_clock_ms', return_value=1000):
                    with self.assertRaises(ValueError):
                        harness.confirm_osk(channel, harness.BoundLog(log), control)
                self.assertFalse(control.exists())
            pad.with_suffix('.state').write_text(json.dumps(state))
            log.write_text(original+'[cellOskDialog] sysutil status=0x504\n')
            with patch.object(harness, 'sdk_clock_ms', return_value=1000):
                with self.assertRaises(ValueError):
                    harness.confirm_osk(channel, harness.BoundLog(log), control)

    def test_unqualified_sdk_or_invalid_duration_cannot_create_controls_or_start_client(self):
        harness = self.module()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with self.assertRaises(ValueError): harness.validate_capability({'sdk_path':str(root)})
            for seconds in (0, 61, True, float('nan')):
                with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                    harness.probe(root/'binary', root/'elf', root/'disc', root/'hdd',
                        root/'settings', root/'output', seconds=seconds)
            self.assertFalse((root/'output').exists())
            for text in ('ab', '1abc', 'A'*16, 'has space', 'Caf\u00e9', 'A.b'):
                with self.subTest(text=text), self.assertRaises(ValueError):
                    harness.probe(root/'binary', root/'elf', root/'disc', root/'hdd',
                        root/'settings', root/'output', osk_initial_text=text)
            for mode in (None, 1, '1', [], {}):
                with self.subTest(mode=mode), self.assertRaises(ValueError):
                    harness.probe(root/'binary', root/'elf', root/'disc', root/'hdd',
                        root/'settings', root/'output', loopback_sockets=mode)
                with self.subTest(trace=mode), self.assertRaises(ValueError):
                    harness.probe(root/'binary', root/'elf', root/'disc', root/'hdd',
                        root/'settings', root/'output', trace_network=mode)

    def test_wws_trace_rejects_nonboolean_before_inputs_or_launch(self):
        harness=self.module()
        for mode in (None,1,'1',[],{}):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                harness.probe(*(Path('/unused')/name for name in ('binary','elf','disc','hdd','settings','output')), trace_wws_fence=mode)

    def test_spurs_trace_rejects_nonboolean_before_inputs_or_launch(self):
        harness=self.module()
        for mode in (None,1,'1',[],{}):
            with self.subTest(mode=mode),self.assertRaises(ValueError):
                harness.probe(*(Path('/unused')/name for name in ('binary','elf','disc','hdd','settings','output')), trace_spurs_dispatch=mode)

    def test_offline_launch_prepares_bound_mailboxes_before_owned_lifecycle(self):
        self.check_offline_launch()

    def test_explicit_loopback_sockets_use_reserved_literal_settings_and_same_owned_actor(self):
        self.check_offline_launch(loopback_sockets=True)

    def test_network_trace_is_explicit_and_does_not_enable_host_sockets(self):
        self.check_offline_launch(trace_network=True)

    def test_deferred_renderer_recorder_is_opt_in_implies_fence_and_has_no_host_sockets(self):
        self.assertIn('trace_renderer_producer_atomics',__import__('inspect').signature(self.module().probe).parameters)
        self.check_offline_launch(trace_renderer_producer_atomics=True)

    def test_deferred_renderer_recorder_rehashes_sdk_sources_after_run(self):
        self.check_offline_launch(trace_renderer_producer_atomics=True,atomic_source_tamper=True)

    def test_deferred_renderer_recorder_rejects_conflicts_before_inputs(self):
        harness=self.module();paths=[Path('/unused')/n for n in ('binary','elf','disc','hdd','settings','output')]
        for mode in ('1',1,None):
            with self.assertRaises(ValueError):harness.probe(*paths,trace_renderer_producer_atomics=mode)
        for extra in (dict(full_intro=True),dict(trace_renderer_gate_writes=True),
                      dict(renderer_gate_control='ppu-slow'),dict(renderer_gate_control='spu-only')):
            with self.assertRaises(ValueError):harness.probe(*paths,trace_renderer_producer_atomics=True,**extra)

    def test_renderer_gate_controls_select_exact_paths_without_full_capture_or_sockets(self):
        import inspect
        self.assertIn('renderer_gate_control',inspect.signature(self.module().probe).parameters)
        for variant in ('ppu-slow','spu-only'):
            with self.subTest(variant=variant):self.check_offline_launch(renderer_gate_control=variant)

    def test_renderer_gate_cli_rejects_control_with_full_writer_mode(self):
        import subprocess
        args=[sys.executable,'-m','tools.v212_interactive_harness','run']
        for name in ('binary','elf','disc-root','hdd-root','settings-receipt','output'):
            args.extend(('--'+name,'/unused'))
        for variant in ('ppu-slow','spu-only'):
            result=subprocess.run(args+['--trace-renderer-gate-writes','--renderer-gate-control',variant],
                capture_output=True,text=True)
            self.assertEqual(result.returncode,2,result.stderr)
            self.assertIn('not allowed with argument',result.stderr)

    def test_renderer_gate_controls_reject_unknown_conflicting_or_long_intro_before_inputs(self):
        harness=self.module()
        self.assertIn('renderer_gate_control',__import__('inspect').signature(harness.probe).parameters)
        paths=tuple(Path('/unused')/name for name in ('binary','elf','disc','hdd','settings','output'))
        for bad in ('','full','0','ppu-fast',True,1,[],{}):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                harness.probe(*paths,renderer_gate_control=bad)
        for variant in ('ppu-slow','spu-only'):
            for extra in (dict(trace_renderer_gate_writes=True),dict(full_intro=True)):
                with self.subTest(variant=variant,extra=extra),self.assertRaises(ValueError):
                    harness.probe(*paths,renderer_gate_control=variant,**extra)

    def test_renderer_gate_control_source_change_is_reported_after_capture(self):
        import inspect
        self.assertIn('renderer_gate_control',inspect.signature(self.module().probe).parameters)
        for variant in ('ppu-slow','spu-only'):
            with self.subTest(variant=variant):
                self.check_offline_launch(renderer_gate_control=variant,gate_source_tamper=True)

    def test_renderer_gate_write_trace_is_fixed_and_does_not_enable_sockets(self):
        import inspect
        self.assertIn('trace_renderer_gate_writes',inspect.signature(self.module().probe).parameters)
        self.check_offline_launch(trace_renderer_gate_writes=True)

    def test_renderer_gate_source_change_is_reported_after_owned_capture(self):
        self.check_offline_launch(trace_renderer_gate_writes=True,gate_source_tamper=True)

    def test_renderer_gate_capability_checks_each_source_and_retains_coverage_limits(self):
        harness=self.module()
        self.assertTrue(callable(getattr(harness,'validate_renderer_gate_write_capability',None)))
        import hashlib
        with tempfile.TemporaryDirectory() as directory:
            sdk=Path(directory);runtime=dict(sdk_path=str(sdk),sdk_revision='synthetic')
            sources={name:hashlib.sha256(name.encode()).hexdigest() for name in
                ('runtime/ppu/ppu_loader.cpp','runtime/ppu/ppu_memory.h',
                 'runtime/spu/spu_channels.c','runtime/spu/spu_dma.h','runtime/spu/spu_fast_path_env.h',
                 'runtime/spu/spu_channel_inline.h')}
            for relative in sources:
                path=sdk/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(relative.encode())
            with patch.dict(harness.RENDERER_GATE_WRITE_SOURCES,sources,clear=True):
                proof=harness.validate_renderer_gate_write_capability(runtime)
                self.assertEqual(proof['gate_ea'],0x01768914)
                self.assertEqual(proof['ppu']['span_bytes'],32)
                self.assertEqual(proof['ppu']['log_cap'],2048)
                self.assertEqual(proof['ppu']['hle_log_cap'],64)
                self.assertEqual(proof['spu_atomic']['duration_seconds'],20)
                self.assertEqual(proof['spu_atomic']['log_cap'],400000)
                self.assertEqual(proof['spu_put']['log_cap'],20000)
                self.assertFalse(proof['all_writers_covered'])
                self.assertTrue(proof['inline_store_path_changes'])
                self.assertIn('gate address changes',proof['address_qualification'])
                for relative in sources:
                    path=sdk/relative;payload=path.read_bytes()
                    path.unlink()
                    with self.subTest(missing=relative),self.assertRaises(ValueError):
                        harness.validate_renderer_gate_write_capability(runtime)
                    path.write_bytes(payload+b'tamper')
                    with self.subTest(tamper=relative),self.assertRaises(ValueError):
                        harness.validate_renderer_gate_write_capability(runtime)
                    path.write_bytes(payload)

    def test_renderer_gate_trace_rejects_nonboolean_and_long_intro_before_inputs(self):
        harness=self.module()
        self.assertIn('trace_renderer_gate_writes',__import__('inspect').signature(harness.probe).parameters)
        paths=tuple(Path('/unused')/name for name in ('binary','elf','disc','hdd','settings','output'))
        for mode in (None,1,'1',[],{}):
            with self.subTest(mode=mode),self.assertRaises(ValueError):
                harness.probe(*paths,trace_renderer_gate_writes=mode)
        with self.assertRaises(ValueError):
            harness.probe(*paths,trace_renderer_gate_writes=True,full_intro=True)

    def test_renderer_gate_missing_cap_rejects_before_reservation_or_launch(self):
        harness=self.module()
        self.assertIn('trace_renderer_gate_writes',__import__('inspect').signature(harness.probe).parameters)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            for name in ('binary','elf','settings'):(root/name).write_text('synthetic')
            for name in ('disc','hdd','sdk'):(root/name).mkdir()
            (root/'binary').with_suffix('.receipt.json').write_text('{}')
            identity=dict(movie_playback_available=True,
                runtime_validation=dict(sdk_path=str(root/'sdk'),sdk_revision='synthetic'))
            with patch.object(harness.sys,'platform','darwin'), \
                 patch.object(harness,'validate_inputs',return_value=identity), \
                 patch.object(harness,'validate_capability',return_value={}), \
                 patch('tools.v212_wws_fence_profile.validate_capability',return_value={}), \
                 patch.object(harness,'ClosedLoopback') as ports, \
                 patch.object(harness,'supervise') as run:
                for mode in (dict(trace_renderer_gate_writes=True),
                        dict(renderer_gate_control='ppu-slow'),dict(renderer_gate_control='spu-only'),dict(trace_renderer_producer_atomics=True)):
                    with self.subTest(mode=mode),self.assertRaises(ValueError):
                        harness.probe(*(root/name for name in ('binary','elf','disc','hdd','settings','output')),**mode)
                ports.assert_not_called();run.assert_not_called()
            self.assertFalse((root/'output').exists())

    def test_spurs_dispatch_trace_requires_fixed_window_capability_and_no_sockets(self):
        import inspect
        self.assertIn('trace_spurs_dispatch',inspect.signature(self.module().probe).parameters)
        self.check_offline_launch(trace_spurs_dispatch=True)

    def test_missing_spurs_source_rejects_before_reservation_or_owned_launch(self):
        harness=self.module()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            for name in ('binary','elf','settings'):(root/name).write_text('synthetic')
            for name in ('disc','hdd','sdk'):(root/name).mkdir()
            identity=dict(movie_playback_available=True,
                runtime_validation=dict(sdk_path=str(root/'sdk'),sdk_revision='synthetic'))
            with patch.object(harness.sys,'platform','darwin'), \
                 patch.object(harness,'validate_inputs',return_value=identity), \
                 patch.object(harness,'validate_capability',return_value={}), \
                 patch('tools.v212_wws_fence_profile.validate_capability',return_value={}), \
                 patch.object(harness,'ClosedLoopback') as ports, \
                 patch.object(harness,'supervise') as run:
                with self.assertRaises(ValueError):
                    harness.probe(*(root/name for name in ('binary','elf','disc','hdd','settings','output')),
                        trace_spurs_dispatch=True)
                ports.assert_not_called();run.assert_not_called()
            self.assertFalse((root/'output').exists())

    def test_spurs_dispatch_capability_rejects_missing_or_tampered_sdk_source(self):
        harness=self.module()
        self.assertTrue(callable(getattr(harness,'validate_spurs_dispatch_capability',None)))
        import hashlib
        with tempfile.TemporaryDirectory() as directory:
            sdk=Path(directory);source=sdk/'libs/spurs/cellSpurs.c'
            payload=b'synthetic generic dispatch diagnostic'
            digest=hashlib.sha256(payload).hexdigest()
            runtime=dict(sdk_path=str(sdk),sdk_revision='synthetic')
            with patch.dict(harness.SPURS_DISPATCH_SOURCES,{'libs/spurs/cellSpurs.c':digest},clear=True):
                with self.assertRaises(ValueError):harness.validate_spurs_dispatch_capability(runtime)
                source.parent.mkdir(parents=True);source.write_bytes(payload)
                result=harness.validate_spurs_dispatch_capability(runtime)
                self.assertEqual(result['window'],'10:1')
                self.assertEqual(result['relative_to'],'first SDK kernel pass')
                self.assertEqual(result['sdk_line_cap'],400000)
                source.write_bytes(payload+b'tampered')
                with self.assertRaises(ValueError):harness.validate_spurs_dispatch_capability(runtime)

    def test_wws_fence_trace_is_explicit_source_bound_and_does_not_enable_sockets(self):
        import inspect
        self.assertIn('trace_wws_fence', inspect.signature(self.module().probe).parameters)
        self.check_offline_launch(trace_wws_fence=True)

    def test_full_intro_uses_fixed120_with_explicit_movie_mode_and_bound_companion_proof(self):
        self.check_offline_launch(full_intro=True)

    def test_full_intro_rejects_no_movies_invalid_mode_and_arbitrary_duration_before_launch(self):
        harness = self.module(); root = Path('/unused-full-intro')
        for kwargs in (dict(seconds=61), dict(full_intro=True,movies=False),
                dict(full_intro=True,seconds=60), dict(full_intro=True,seconds=121),
                dict(full_intro=1), dict(full_intro=True,seconds=True)):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                harness.probe(*(root/name for name in ('binary','elf','disc','hdd','settings','output')), **kwargs)

    def check_offline_launch(self, loopback_sockets=None, trace_network=None, full_intro=None, trace_wws_fence=None, trace_spurs_dispatch=None, trace_renderer_gate_writes=None, gate_source_tamper=False, renderer_gate_control=None, trace_renderer_producer_atomics=None, atomic_source_tamper=False):
        import hashlib
        from tools.prepare_inputs import sha256_file
        harness = self.module()
        from tests import test_v212_boot_probe as fixtures
        fixture = fixtures.InputValidationTests(); self.addCleanup(fixture.doCleanups); fixture.setUp()
        fixture.receipt.update(image_name='mage_g', movie_playback=True,
            elf_sha256=fixture.manifest['images']['mage_g']['elf_sha256'])
        effective_fence=bool(trace_wws_fence or trace_renderer_producer_atomics)
        if effective_fence:
            from tools import v212_wws_fence_profile as fence
            from tools.prepare_inputs import sha256_file
            fixture.receipt['extensions']={name: {'sha256':sha256_file(fence.ROOT/relative)}
                for name,relative in fence.CAPABILITY_SOURCES.items()}
            import hashlib
            fixture.receipt['extensions']['v212-wws-fence-guard']={'sha256':hashlib.sha256(
                fence.guard_header(fence.load_profile()).encode()).hexdigest()}
        from tools import v212_renderer_atomics as atomics
        atomic_sources={'runtime/spu/spu_atomic_record.h':hashlib.sha256(b'synthetic recorder API').hexdigest()}
        if trace_renderer_producer_atomics:
            api=fixture.sdk/'runtime/spu/spu_atomic_record.h';api.parent.mkdir(parents=True,exist_ok=True)
            api.write_bytes(b'synthetic recorder API')
            fixture.receipt.setdefault('extensions',{}).update({name:{'sha256':sha256_file(atomics.ROOT/relative)}
                for name,relative in atomics.SOURCES.items()})
            fixture.receipt['extensions']['v212-renderer-atomics-guard']={'sha256':hashlib.sha256(atomics.guard_header(atomics.load_profile()).encode()).hexdigest()}
            fixture.receipt['extensions']['v212-renderer-atomics-sdk-api']={'sha256':atomic_sources['runtime/spu/spu_atomic_record.h']}
        fixture.binary.with_suffix('.receipt.json').write_text(json.dumps(fixture.receipt))
        output = fixture.root/'interactive'
        import hashlib
        spurs_payload=b'synthetic generic dispatch diagnostic'
        spurs_sources={'libs/spurs/cellSpurs.c':hashlib.sha256(spurs_payload).hexdigest()}
        if trace_spurs_dispatch:
            source=fixture.sdk/'libs/spurs/cellSpurs.c'
            source.parent.mkdir(parents=True);source.write_bytes(spurs_payload)
        gate_sources={name:hashlib.sha256(name.encode()).hexdigest() for name in
            ('runtime/ppu/ppu_loader.cpp','runtime/ppu/ppu_memory.h',
             'runtime/spu/spu_channels.c','runtime/spu/spu_dma.h','runtime/spu/spu_fast_path_env.h',
                 'runtime/spu/spu_channel_inline.h')}
        if trace_renderer_gate_writes or renderer_gate_control:
            for relative in gate_sources:
                path=fixture.sdk/relative;path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(relative.encode())


        # Capability fixture sources belong to the synthetic pinned SDK tree.
        # Target2.12 rejects untracked files as well as dirty tracked sources.
        if trace_spurs_dispatch or trace_renderer_gate_writes or renderer_gate_control or trace_renderer_producer_atomics:
            fixture.git('add','.')
            fixture.git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','synthetic capabilities')
            revision=fixture.git('rev-parse','HEAD').strip()
            framework=json.loads(fixture.framework_path.read_text())
            for name in ('allowed_runtime_revisions','strict_runtime_revisions','strict_hle_runtime_revisions'):
                framework[name]=[revision]
            for role in ('runtime','runtime-v212'):
                if role in framework['ps3recomp']:framework['ps3recomp'][role]['commit']=revision
            fixture.framework_path.write_text(json.dumps(framework))
            fixture.receipt['sdk_revision']=revision
            fixture.receipt['framework']={'sha256':sha256_file(fixture.framework_path)}
            fixture.binary.with_suffix('.receipt.json').write_text(json.dumps(fixture.receipt))

        def capture(command, env, child_output, seconds, identity, **options):
            self.assertEqual(seconds, 120 if full_intro else 60)
            self.assertIsInstance(options.pop('cancel_event'), threading.Event)
            if full_intro: self.assertEqual(options.pop('max_seconds'), 120)
            self.assertEqual(options, dict(headless=False, input_mode='focus_checked_mailbox'))
            self.assertEqual(env['PAD_FILE_PROTOCOL'], 'D1')
            self.assertEqual(env['PAD_FILE_REQUIRE_FOCUS'], '1')
            self.assertEqual(env['PAD_NO_KEYBOARD'], '1')
            self.assertEqual(env['MAG_LOCAL_ACCOUNT_NAME'], 'Port212Test')
            self.assertEqual(env['PS3RECOMP_OSK_INITIAL_TEXT'], 'Harness212')
            if loopback_sockets:
                self.assertEqual(env['PS3_NET_ONLINE'], '1')
                self.assertEqual(env['PS3_NETCTL_IPV4_OVERRIDE'], '127.0.0.1')
                self.assertIn('enabled', identity['network_scope'])
            else:
                self.assertNotIn('PS3_NET_ONLINE', env)
                self.assertNotIn('PS3_NETCTL_IPV4_OVERRIDE', env)
                self.assertIn('disabled', identity['network_scope'])
            self.assertIs(identity['loopback_sockets'], bool(loopback_sockets))
            if trace_network:
                self.assertEqual(env['MAG_TRACE_NETWORK'], '1')
            else:
                self.assertNotIn('MAG_TRACE_NETWORK', env)
            self.assertIs(identity['trace_network'], bool(trace_network))
            self.assertIs(identity['trace_wws_fence'], effective_fence)
            if effective_fence:
                self.assertEqual(env['MAG_V212_WWS_FENCE_TRACE'],'1')
                self.assertEqual(identity['wws_fence_observer']['snapshot_limit'],8)
            else:
                self.assertNotIn('MAG_V212_WWS_FENCE_TRACE',env)
            self.assertIs(identity['trace_renderer_producer_atomics'],bool(trace_renderer_producer_atomics))
            self.assertIs(identity['fence_implied_by_renderer_producer_atomics'],bool(trace_renderer_producer_atomics))
            if trace_renderer_producer_atomics:
                self.assertEqual(env['MAG_V212_RENDERER_PRODUCER_ATOMICS'],'1')
                self.assertEqual(identity['renderer_producer_atomic_observer']['capacity'],256)
                self.assertFalse(identity['renderer_producer_atomic_observer']['ppu_watch'])
            else:
                self.assertNotIn('MAG_V212_RENDERER_PRODUCER_ATOMICS',env)
                self.assertIsNone(identity['renderer_producer_atomic_observer'])
            if trace_spurs_dispatch:
                self.assertEqual(env['PS3RECOMP_SPURS_DISPATCH_DIAG'],'10:1')
                self.assertEqual(identity['spurs_dispatch_observer']['sdk_line_cap'],400000)
            else:
                self.assertNotIn('PS3RECOMP_SPURS_DISPATCH_DIAG',env)
            self.assertIs(identity['trace_spurs_dispatch'],bool(trace_spurs_dispatch))
            gate_env={'PPU_WWATCH':'01768914','PPU_WWATCH_LEN':'32','PPU_WWATCH_MAX':'2048',
                'PS3RECOMP_SPU_LINE_WATCH':'01768914:0:20','PS3RECOMP_SPU_PUT_WATCH':'01768914'}
            selected_gate_env=gate_env if trace_renderer_gate_writes else (
                {'PPU_WWATCH':'0'} if renderer_gate_control=='ppu-slow' else
                {'PS3RECOMP_SPU_LINE_WATCH':'01768914:0:20','PS3RECOMP_SPU_PUT_WATCH':'01768914'}
                if renderer_gate_control=='spu-only' else {})
            for name in gate_env:
                if name in selected_gate_env:self.assertEqual(env.get(name),selected_gate_env[name])
                else:self.assertNotIn(name,env)
            self.assertEqual(identity['renderer_gate_control'],renderer_gate_control)
            if renderer_gate_control:
                proof=identity['renderer_gate_control_observer']
                self.assertEqual(proof['variant'],renderer_gate_control)
                self.assertEqual(proof['environment'],selected_gate_env)
                self.assertIsNone(identity['renderer_gate_write_observer'])
                if renderer_gate_control=='ppu-slow':
                    self.assertEqual(proof['active_hooks'],[])
                    self.assertEqual(proof['ppu_path_selection'],'fallback selected by PPU_WWATCH presence; no nonzero window')
                    self.assertTrue(proof['inline_store_path_changes'])
                    self.assertIsNone(proof['gate_ea'])
                else:
                    self.assertEqual(proof['active_hooks'],['spu_atomic','spu_put'])
                    self.assertFalse(proof['inline_store_path_changes'])
                    self.assertFalse(proof['ppu']['active'])
            else:self.assertIsNone(identity['renderer_gate_control_observer'])
            self.assertIs(identity['trace_renderer_gate_writes'],bool(trace_renderer_gate_writes))
            if trace_renderer_gate_writes:
                self.assertEqual(identity['renderer_gate_write_observer']['gate_ea'],0x01768914)
                self.assertEqual(identity['renderer_gate_write_observer']['environment'],gate_env)
            for name in ('PPU_WW_GUARD','VM_WRITE_WATCH','VM_WRITE_WATCH_STRICT','PPU_RESV_OFF',
                         'PS3RECOMP_COH_VERSIONS','SPU_LOCKLINE_MODE','PPU_WWATCH_DYNAMIC',
                         'PS3RECOMP_VM_WRITE_WATCH','PS3RECOMP_VM_WRITE_WATCH_STRICT'):
                self.assertNotIn(name,env)
            for name in ('PS3RECOMP_SPURS_READY_TARGET','SPURS_PM_FRESH',
                         'PS3RECOMP_SPURS_SELF_DISPATCH','PS3RECOMP_SPURS_MODULE_POLL_PREEMPT'):
                self.assertNotIn(name,env)
            self.assertNotIn('PS3RECOMP_METAL_HEADLESS', env)
            session = json.loads((output/'session.json').read_text())
            self.assertIs(session['trace_renderer_producer_atomics'],bool(trace_renderer_producer_atomics))
            self.assertIs(session['full_intro'], bool(full_intro))
            self.assertIs(session['trace_wws_fence'], effective_fence)
            self.assertIs(session['trace_spurs_dispatch'],bool(trace_spurs_dispatch))
            self.assertIs(session['trace_renderer_gate_writes'],bool(trace_renderer_gate_writes))
            self.assertEqual(session['renderer_gate_control'],renderer_gate_control)
            if renderer_gate_control:self.assertEqual(session['renderer_gate_control_observer']['variant'],renderer_gate_control)
            if trace_renderer_gate_writes:self.assertEqual(session['renderer_gate_write_observer']['gate_ea'],0x01768914)
            if trace_spurs_dispatch:self.assertEqual(session['spurs_dispatch_observer']['window'],'10:1')
            self.assertTrue(session['movies'])
            self.assertIs(identity['full_intro'], bool(full_intro))
            self.assertEqual(env['PAD_FILE_ANALOG_NONCE'], session['nonce'])
            self.assertEqual(Path(env['PAD_FILE']).read_bytes(), b'')
            self.assertFalse(Path(env['OSK_NATIVE_CONTROL_FILE']).exists())
            child_output.mkdir()
            if atomic_source_tamper:(fixture.sdk/'runtime/spu/spu_atomic_record.h').write_bytes(b'changed after capture')
            if gate_source_tamper:(fixture.sdk/'runtime/ppu/ppu_loader.cpp').write_bytes(b'changed after capture')
            return dict(identity, errors=[], reaped=True, group_cleanup_verified=True)

        prepare = harness.ensure_bundle
        with patch('tools.v212_boot_probe.validate_v212_lift_extensions'), \
                patch('tools.provenance.validate_v212_lift_extensions'), \
                patch.object(harness.sys, 'platform', 'darwin'), \
                patch.object(harness, 'validate_capability', return_value={'protocol':'D1'}), \
                patch('tools.v212_visible_probe.assert_not_running'), \
                patch.object(harness, 'ensure_bundle', side_effect=lambda binary,digest:prepare(binary,digest,workspace=fixture.root)), \
                patch.object(harness, 'run_owned', side_effect=capture), \
                patch.dict(os.environ, {'MAG_V212_WWS_FENCE_TRACE':'1','MAG_V212_RENDERER_PRODUCER_ATOMICS':'1',
                    'PS3RECOMP_SPURS_DISPATCH_DIAG':'0:999','PS3RECOMP_SPURS_READY_TARGET':'1',
                    'SPURS_PM_FRESH':'1','PS3RECOMP_SPURS_SELF_DISPATCH':'1',
                    'PS3RECOMP_SPURS_MODULE_POLL_PREEMPT':'1',
                    'PPU_WWATCH':'DEADBEEF','PPU_WWATCH_LEN':'9999','PPU_WWATCH_MAX':'0',
                    'PS3RECOMP_SPU_LINE_WATCH':'DEADBEEF:0:999','PS3RECOMP_SPU_PUT_WATCH':'DEADBEEF',
                    'PPU_WW_GUARD':'0','VM_WRITE_WATCH':'1','VM_WRITE_WATCH_STRICT':'1',
                    'PPU_RESV_OFF':'1','PS3RECOMP_COH_VERSIONS':'1','SPU_LOCKLINE_MODE':'exclusive',
                    'PS3RECOMP_VM_WRITE_WATCH':'1','PS3RECOMP_VM_WRITE_WATCH_STRICT':'1','PPU_WWATCH_DYNAMIC':'1'}), \
                patch.dict(harness.SPURS_DISPATCH_SOURCES,spurs_sources,clear=True), \
                patch.dict(harness.RENDERER_GATE_WRITE_SOURCES,gate_sources,clear=True), \
                patch.dict(atomics.SDK_SOURCES,atomic_sources,clear=True):
            network = {} if loopback_sockets is None else dict(loopback_sockets=loopback_sockets)
            if trace_renderer_producer_atomics is not None:network['trace_renderer_producer_atomics']=trace_renderer_producer_atomics
            if trace_network is not None: network['trace_network'] = trace_network
            if full_intro is not None: network['full_intro'] = full_intro
            if trace_wws_fence is not None: network['trace_wws_fence'] = trace_wws_fence
            if trace_spurs_dispatch is not None:network['trace_spurs_dispatch']=trace_spurs_dispatch
            if trace_renderer_gate_writes is not None:network['trace_renderer_gate_writes']=trace_renderer_gate_writes
            if renderer_gate_control is not None:network['renderer_gate_control']=renderer_gate_control
            result = harness.probe(fixture.binary, fixture.root/'mage_g.elf', fixture.disc,
                fixture.hdd, fixture.settings, output, osk_initial_text='Harness212', **network)
        self.assertTrue(result['reservations_released'])
        if gate_source_tamper or atomic_source_tamper:
            self.assertEqual(result['errors'],['Validated interactive inputs changed during the owned run'])
            self.assertEqual(result['input_changes_after_run'],[str(fixture.sdk/('runtime/spu/spu_atomic_record.h' if atomic_source_tamper else 'runtime/ppu/ppu_loader.cpp'))])
        else:
            self.assertEqual(result['errors'], [])
            self.assertEqual(result['input_changes_after_run'], [])
        self.assertTrue(result['reaped'] and result['group_cleanup_verified'])
        self.assertEqual(result['interactive_harness']['protocol'], 'D1')

    def test_companion_deadline_cap_requires_full_intro_movie_proof(self):
        harness = self.module()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); path = root/'session.json'
            base = dict(schema_version=1,target='retail-v2.12',offline=True,nonce='a'*32,
                deadline_ms=1000+90000,full_intro=False,movies=True)
            for change in ({}, {'full_intro':True,'movies':False},
                    {'full_intro':True,'deadline_ms':1000+121000}, {'full_intro':1}):
                path.write_text(json.dumps(dict(base,**change)))
                with patch.object(harness,'sdk_clock_ms',return_value=1000):
                    with self.subTest(change=change), self.assertRaises(ValueError): harness.request(root,'status')
            path.write_text(json.dumps(dict(base,full_intro=True)))
            def transport(output,kind,**kwargs):
                self.assertEqual(kwargs['max_seconds'],120)
                return {'ok':True}
            with patch.object(harness,'rpc_request',side_effect=transport):
                self.assertTrue(harness.request(root,'status')['ok'])
            original = path.read_bytes()
            with patch.object(harness,'sdk_clock_ms',return_value=91001):
                with self.assertRaises(ValueError): harness.request(root,'status')
            self.assertEqual(path.read_bytes(), original)

    def test_owned_supervisor_cancel_reaps_only_its_child_before_deadline(self):
        from tools import v212_boot_probe as boot
        with tempfile.TemporaryDirectory() as td:
            stop = threading.Event()
            timer = threading.Timer(.2, stop.set); timer.start()
            try:
                result = boot.run_owned([sys.executable, '-c', 'import time;time.sleep(30)'],
                    {}, Path(td)/'child', 3, cancel_event=stop)
            finally:
                timer.cancel(); timer.join()
            self.assertTrue(result['cancel_requested'])
            self.assertFalse(result['timed_out'])
            self.assertTrue(result['reaped'] and result['group_cleanup_verified'])
            self.assertLess(result['elapsed_seconds'], 2)
            with self.assertRaises(ProcessLookupError): os.kill(result['pid'], 0)

    def test_supervisor_keeps_pid_checks_local_and_focus_loss_cancels_without_stopping_worker(self):
        harness = self.module()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve(); (root/'controls').mkdir(); (root/'engine').mkdir()
            executable = root/'native'; executable.write_bytes(b'synthetic native')
            import hashlib
            digest = hashlib.sha256(executable.read_bytes()).hexdigest()
            session = dict(nonce='a'*32, supervisor_pid=os.getpid(), executable=str(executable),
                elf='synthetic.elf', binary_sha256=digest, ownership=str(root/'engine/ownership.json'),
                console=str(root/'engine/console.log'), pad_file=str(root/'controls/pad'),
                osk_control_file=str(root/'controls/osk'), deadline_ms=6000)
            owner = dict(pid=42, owner_pid=os.getpid(), ownership_verified=True, owned_process_group=42,
                session_id=42, target='retail-v2.12', image='mage_g', interactive_nonce='a'*32,
                command=[str(executable), 'synthetic.elf'])
            Path(session['ownership']).write_text(json.dumps(owner))
            Path(session['console']).write_bytes(b''); Path(session['pad_file']).write_bytes(b'')
            state = dict(version=1, protocol='D1', nonce='a'*32, pid=42, window_id=7,
                focus_generation=3, focused=True, osk_active=False, osk_focused=False, osk_token=0, clock_ms=1000)
            Path(session['pad_file']+'.state').write_text(json.dumps(state))
            stop = threading.Event()
            with patch.object(harness, 'process_identity', return_value=(executable,'start1',42,42)), \
                    patch.object(harness, 'sdk_clock_ms', return_value=1000):
                controller = harness.Controller(session, stop)
                request = dict(version=1, nonce='a'*32, request_id='b'*32, kind='press',
                    issued_ms=1000, button='cross', reports=2, timeout_ms=400)
                self.assertIsNone(controller.handle(request))
                self.assertTrue(Path(session['pad_file']).read_text().endswith('42 7 3 16384\n'))
                # Actual SDK loss/cancel facts, not an external focus override.
                Path(session['pad_file']+'.state').write_text(json.dumps(dict(state, focused=False, focus_generation=4)))
                Path(session['pad_file']).write_bytes(b'')
                Path(session['pad_file']+'.ack').write_text(json.dumps(dict(version=1, protocol='D1',
                    nonce='a'*32, pid=42, window_id=7, focus_generation=3, sequence=1, mask=16384,
                    requested=2, delivered=1, status='canceled', neutral_delivered=True, clock_ms=1000)))
                reply_id, result = controller.poll()
                self.assertEqual(reply_id, 'b'*32)
                self.assertFalse(result['ok']); self.assertTrue(result['paused'])
                self.assertFalse(stop.is_set())
                request.update(request_id='c'*32, issued_ms=1000)
                paused = controller.handle(request)
                self.assertTrue(paused['paused']); self.assertFalse(stop.is_set())
                Path(session['pad_file']+'.state').write_text(json.dumps(dict(state, focus_generation=5)))
                self.assertEqual(Path(session['pad_file']).read_bytes(), b'')
                request.update(request_id='e'*32, button='down')
                self.assertIsNone(controller.handle(request))
                self.assertTrue(Path(session['pad_file']).read_text().endswith('42 7 5 64\n'))
                request = dict(version=1, nonce='a'*32, request_id='d'*32, kind='stop', issued_ms=1000)
                self.assertTrue(controller.handle(request)['ok'])
                self.assertTrue(stop.is_set())

    def test_per_action_rpc_uses_only_bounded_local_files(self):
        harness = self.module()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); controls = root/'controls'; controls.mkdir(); (controls/'replies').mkdir()
            (root/'session.json').write_text(json.dumps(dict(schema_version=1, target='retail-v2.12',
                offline=True, nonce='a'*32, deadline_ms=6000)))
            observed = []
            def server():
                path = controls/'request.json'
                deadline = time.monotonic()+1
                while not path.exists() and time.monotonic()<deadline: time.sleep(.005)
                record = harness.read_json(path); observed.append(record)
                harness.publish(controls/'replies'/(record['request_id']+'.json'),
                    json.dumps(dict(version=1, nonce='a'*32, request_id=record['request_id'],
                        result={'ok':True,'focused':True})).encode())
            with patch.object(harness, 'sdk_clock_ms', return_value=1000), \
                    patch.object(harness.subprocess, 'check_output', side_effect=AssertionError('no per-action ps')):
                worker = threading.Thread(target=server); worker.start()
                try: result = harness.request(root, 'status')
                finally: worker.join(timeout=2)
            self.assertFalse(worker.is_alive())
            self.assertTrue(result['ok']); self.assertEqual(observed[0]['kind'], 'status')

    def test_supervisor_sigterm_sets_owned_cancel_and_joins_reaped_worker(self):
        harness = self.module()
        import signal
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); (root/'controls').mkdir(); (root/'controls/replies').mkdir()
            session = dict(pad_file=str(root/'controls/pad'), nonce='a'*32)
            before = signal.getsignal(signal.SIGTERM)
            timer = threading.Timer(.2, lambda:os.kill(os.getpid(), signal.SIGTERM)); timer.start()
            try:
                result = harness.supervise([sys.executable, '-c', 'import time;time.sleep(30)'],
                    {}, root/'engine', 3, {}, session)
            finally:
                timer.cancel(); timer.join()
            self.assertEqual(signal.getsignal(signal.SIGTERM), before)
            self.assertEqual(result['supervisor_signal'], signal.SIGTERM)
            self.assertTrue(result['cancel_requested'])
            self.assertTrue(result['reaped'] and result['group_cleanup_verified'])

    def test_cli_invalid_duration_rejects_before_files_or_native_launch(self):
        harness = self.module()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            arguments = [sys.executable, harness.__file__, 'run', '--seconds', '61', '--loopback-sockets']
            for field in ('binary', 'elf', 'disc-root', 'hdd-root', 'settings-receipt', 'output'):
                arguments += ['--'+field, str(root/field)]
            import subprocess
            result = subprocess.run(arguments, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(json.loads(result.stdout)['ok'])
            self.assertFalse((root/'output').exists())


if __name__ == '__main__':
    unittest.main()
