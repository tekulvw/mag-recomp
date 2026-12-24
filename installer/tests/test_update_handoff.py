"""Bounded handoff tests: disposable synthetic apps, no game/network/tool downloads."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from mag_installer import player_build, update as updating
from mag_installer.model import InstallerError
from mag_installer.safety import Cancellation
from test_update import UpdateFixture

REVISION = '1234567890abcdef1234567890abcdef12345678'


class HandoffTests(UpdateFixture, unittest.TestCase):
    def handoff(self):
        from mag_installer import update_handoff
        return update_handoff

    def provenance(self, root, **changes):
        executable = root / 'frozen' / 'mag-installer'
        executable.parent.mkdir(exist_ok=True)
        executable.write_bytes(b'synthetic frozen installer')
        data = {'kind': 'release', 'version': 'v0.16.0', 'source_revision': REVISION,
                'source_repository': 'tekulvw/mag-recomp'}
        data.update(changes)
        (executable.parent / 'PROVENANCE.json').write_text(json.dumps(data))
        return executable

    def frozen(self, stack, root, **changes):
        executable = self.provenance(root, **changes)
        stack.enter_context(patch.object(sys, 'frozen', True, create=True))
        stack.enter_context(patch.object(sys, 'executable', str(executable)))
        stack.enter_context(patch.object(player_build, '_manifest', return_value={'host': 'macos-arm64', 'kit': {}}))
        stack.enter_context(patch.object(player_build, 'host_key', return_value='macos-arm64'))

    def run_handoff(self, root, output, cache, **kw):
        return self.handoff().run(root, output, cache, from_version='0.15.0',
                                  expect_version='v0.16.0', expect_source=REVISION, **kw)

    def prepare_previous(self, stack, root, output, cache):
        self.setup_host(stack, 'macos-arm64', '0.16.0')
        self.frozen(stack, root)
        self.run_handoff(root, output, cache)
        previous = player_build.build_folder(output) / 'previous/previous.json'
        import hashlib
        return previous, hashlib.sha256(previous.read_bytes()).hexdigest()

    def test_bound_restore_toggles_previous_with_installer_source_bound_separately(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp)
            previous, digest = self.prepare_previous(stack, root, output, cache)
            self.handoff().run(root, output, cache, from_version='0.16.0', expect_version='v0.16.0',
                               expect_source=REVISION, restore_previous=True,
                               expect_previous_version='0.15.0', expect_previous_receipt=digest)
            self.assertEqual(updating.app_version(output / 'MAG.app', 'macos-arm64'), '0.15.0')
            import hashlib
            self.handoff().run(root, output, cache, from_version='0.15.0', expect_version='v0.16.0',
                               expect_source=REVISION, restore_previous=True,
                               expect_previous_version='0.16.0',
                               expect_previous_receipt=hashlib.sha256(previous.read_bytes()).hexdigest())
            self.assertEqual(updating.app_version(output / 'MAG.app', 'macos-arm64'), '0.16.0')

    def test_bound_restore_rechecks_receipt_after_parent_exit_and_inside_session_guard(self):
        for change_at in ('wait', 'guard'):
            with self.subTest(change_at=change_at), tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
                root, source, output, cache = self.installed(temp)
                previous, digest = self.prepare_previous(stack, root, output, cache)
                def change(*args, **kwargs):
                    previous.write_text(previous.read_text() + ' ')
                if change_at == 'wait':
                    stack.enter_context(patch.object(self.handoff(), 'wait_for_parent', side_effect=change))
                else:
                    import contextlib
                    original = player_build._session_guard
                    @contextlib.contextmanager
                    def guard(*args, **kwargs):
                        with original(*args, **kwargs):
                            change()
                            yield
                    stack.enter_context(patch.object(player_build, '_session_guard', side_effect=guard))
                with self.assertRaisesRegex(InstallerError, 'previous|receipt|consent'):
                    self.handoff().run(root, output, cache, from_version='0.16.0', expect_version='v0.16.0',
                                       expect_source=REVISION, restore_previous=True, wait_pid=12345,
                                       expect_previous_version='0.15.0', expect_previous_receipt=digest)
                self.assertEqual(updating.app_version(output / 'MAG.app', 'macos-arm64'), '0.16.0')

    def test_bound_restore_uses_existing_rollback_and_relaunches_only_verified_current_app(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp)
            previous, digest = self.prepare_previous(stack, root, output, cache)
            launches = []
            def fail(name):
                if name == 'verify': raise InstallerError('synthetic restore verification failure')
            stack.enter_context(patch.object(updating, '_step', side_effect=fail))
            stack.enter_context(patch('mag_installer.update_handoff.subprocess.Popen', side_effect=lambda *a, **kw: launches.append(a)))
            with self.assertRaisesRegex(InstallerError, 'restore verification failure'):
                self.handoff().run(root, output, cache, from_version='0.16.0', expect_version='v0.16.0',
                                   expect_source=REVISION, restore_previous=True, relaunch=True,
                                   expect_previous_version='0.15.0', expect_previous_receipt=digest)
            self.assertEqual(updating.app_version(output / 'MAG.app', 'macos-arm64'), '0.16.0')
            self.assertEqual(len(launches), 1)
            journal=json.loads((player_build.build_folder(output)/'build.json').read_text())
            self.assertEqual(journal['swap']['phase'], 'rolled-back')

    def test_bound_restore_cli_forwards_receipt_consent_and_rejects_incomplete_binding(self):
        from mag_installer import __main__ as cli
        with tempfile.TemporaryDirectory() as temp:
            output=Path(temp)/'MAG'
            common=['update', '--output', str(output), '--from-version', '0.16.0',
                    '--expect-version', 'v0.16.0', '--expect-source', REVISION, '--restore-previous', '--json']
            with patch('mag_installer.update_handoff.run') as run:
                with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()): self.assertNotEqual(cli.main(common), 0)
                run.assert_not_called()
                with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.main(common+['--expect-previous-version', '0.15.0',
                                                      '--expect-previous-receipt', 'a'*64, '--wait-pid', '123', '--relaunch']), 0)
                self.assertTrue(run.call_args.kwargs['restore_previous'])
                self.assertEqual(run.call_args.kwargs['expect_previous_receipt'], 'a'*64)

    def test_mismatched_provenance_and_old_version_leave_all_files_unchanged(self):
        from test_update import digest_tree
        for changes in ({'kind': 'preview'}, {'version': 'v9.0.0'}, {'source_revision': 'a' * 40},
                        {'source_repository': 'other/repo'}):
            with self.subTest(changes=changes), tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
                root, source, output, cache = self.installed(temp)
                self.frozen(stack, root, **changes)
                before = digest_tree(output / 'MAG.app')
                with self.assertRaises(InstallerError):
                    self.run_handoff(root, output, cache, wait_pid=os.getpid())
                self.assertEqual(digest_tree(output / 'MAG.app'), before)
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp, version='0.14.0')
            self.frozen(stack, root)
            with self.assertRaisesRegex(InstallerError, 'version'):
                self.run_handoff(root, output, cache)

    def test_source_installer_and_nondefault_target_fail_before_update(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp)
            with self.assertRaisesRegex(InstallerError, 'frozen'):
                self.run_handoff(root, output, cache)
            self.frozen(stack, root)
            runtime_path = updating.runtime_path(output / 'MAG.app', 'macos-arm64')
            runtime = json.loads(runtime_path.read_text()); runtime['target'] = 'v2.12'
            runtime_path.write_text(json.dumps(runtime))
            with self.assertRaisesRegex(InstallerError, 'target'):
                self.run_handoff(root, output, cache)
            self.assertEqual(updating.app_version(output / 'MAG.app', 'macos-arm64'), '0.15.0')

    def test_connected_update_preserves_inputs_options_and_starts_only_exact_supervisor(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp, voice=True)
            calls = []
            self.setup_host(stack, 'macos-arm64', '0.16.0', calls)
            self.frozen(stack, root)
            events, launches = [], []
            def start(argv, **kw):
                launches.append((argv, kw, updating.app_version(output / 'MAG.app', 'macos-arm64')))
            stack.enter_context(patch('mag_installer.update_handoff.subprocess.Popen', side_effect=start))
            stack.enter_context(patch.dict(os.environ, {'DISPLAY': ':9', 'MAG_UPDATE_REQUEST': '/bad',
                'MAG_UPDATE_CACHE': '/cache', 'MAG_UPDATE_INSTALL_ROOT': '/root', 'MAG_SERVER_HOST': 'kept'}))
            self.run_handoff(root, output, cache, relaunch=True, events=events.append)
            self.assertEqual(len(launches), 1)
            argv, options, version = launches[0]
            self.assertEqual(argv, [str(output / 'MAG.app/Contents/MacOS/MAG')])
            self.assertEqual(version, '0.16.0')
            self.assertEqual(options['env']['DISPLAY'], ':9')
            self.assertEqual(options['env']['MAG_SERVER_HOST'], 'kept')
            self.assertFalse(any(key.startswith('MAG_UPDATE_') for key in options['env']))
            self.assertEqual(options['cwd'], str(output))
            if os.name != 'nt': self.assertTrue(options['start_new_session'])
            self.assertTrue(calls[-1]['build_options']['voice'])
            self.assertEqual(Path(calls[-1]['disc_root']), source / 'PS3_GAME')
            self.assertEqual(updating.app_version(output / 'MAG.app', 'macos-arm64'), '0.16.0')

    def test_failed_swap_relaunches_verified_previous_with_notice(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp)
            self.setup_host(stack, 'macos-arm64', '0.16.0')
            self.frozen(stack, root)
            events, launches = [], []
            def fail(name):
                if name == 'verify': raise InstallerError('synthetic failed verification')
            stack.enter_context(patch.object(updating, '_step', side_effect=fail))
            stack.enter_context(patch('mag_installer.update_handoff.subprocess.Popen', side_effect=lambda *a, **kw: launches.append(a)))
            with self.assertRaisesRegex(InstallerError, 'synthetic failed'):
                self.run_handoff(root, output, cache, relaunch=True, events=events.append)
            self.assertEqual(len(launches), 1)
            self.assertEqual(updating.app_version(output / 'MAG.app', 'macos-arm64'), '0.15.0')
            self.assertTrue(any(event.get('event') == 'update-handoff-failed' for event in events))

    def test_incomplete_swap_or_tampered_previous_is_never_launched(self):
        for phase in ('swapping', 'rolled-back'):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
                root, source, output, cache = self.installed(temp)
                self.setup_host(stack, 'macos-arm64', '0.16.0')
                self.frozen(stack, root)
                def broken(*a, **kw):
                    journal = player_build.build_folder(output) / 'build.json'
                    data = json.loads(journal.read_text()); data['swap'] = {'phase': phase}
                    journal.write_text(json.dumps(data))
                    if phase == 'rolled-back':
                        (output / 'MAG.app/Contents/MacOS/MagEngine').write_bytes(b'tampered')
                    raise InstallerError('synthetic broken update')
                stack.enter_context(patch.object(player_build, 'update', side_effect=broken))
                launches = []
                stack.enter_context(patch('mag_installer.update_handoff.subprocess.Popen', side_effect=lambda *a, **kw: launches.append(a)))
                with self.assertRaises(InstallerError):
                    self.run_handoff(root, output, cache, relaunch=True)
                self.assertEqual(launches, [])

    def test_failure_cancel_and_success_notices_persist_before_relaunch(self):
        for mode in ('binding', 'timeout', 'cancelled', 'success'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
                root, source, output, cache = self.installed(temp)
                self.setup_host(stack, 'macos-arm64', '0.16.0')
                self.frozen(stack, root, **({'source_revision': 'b'*40} if mode=='binding' else {}))
                notice = output / 'home/player/update-result.json'
                launches = []
                def start(*a, **kw):
                    launches.append(json.loads(notice.read_text()))
                stack.enter_context(patch('mag_installer.update_handoff.subprocess.Popen', side_effect=start))
                kwargs = dict(relaunch=True)
                if mode=='timeout':
                    stack.enter_context(patch.object(self.handoff(), 'wait_for_parent', side_effect=InstallerError('Timed out')))
                    kwargs['wait_pid'] = 12345
                if mode=='cancelled':
                    token=Cancellation();token.cancel();kwargs['token']=token
                if mode=='success':
                    self.run_handoff(root, output, cache, **kwargs)
                else:
                    with self.assertRaises(InstallerError):self.run_handoff(root, output, cache, **kwargs)
                record=json.loads(notice.read_text())
                self.assertLessEqual(notice.stat().st_size,16384)
                self.assertEqual(record['schema_version'],1)
                self.assertEqual(record['outcome'], {'success':'updated','cancelled':'cancelled'}.get(mode,'failed'))
                self.assertEqual(record['version'], '0.16.0' if mode=='success' else '0.15.0')
                self.assertEqual(record['source_revision'],REVISION)
                self.assertTrue(record['message'])
                self.assertEqual(len(launches),1 if mode=='success' else 0)

    def test_relaunch_callable_is_evaluated_only_after_update_and_honors_false(self):
        for enable in (False, True):
            with self.subTest(enable=enable), tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
                root, source, output, cache = self.installed(temp)
                self.setup_host(stack, 'macos-arm64', '0.16.0')
                self.frozen(stack, root)
                choice=[False]
                launches=[]
                stack.enter_context(patch('mag_installer.update_handoff.subprocess.Popen', side_effect=lambda *a,**kw:launches.append(a)))
                def events(event):
                    if event.get('event')=='update-verified':choice[0]=enable
                self.run_handoff(root,output,cache,relaunch=lambda:choice[0],events=events)
                self.assertEqual(len(launches),int(enable))
                self.assertEqual(updating.app_version(output/'MAG.app','macos-arm64'),'0.16.0')

    def test_updated_app_with_relaunch_failure_keeps_updated_notice_and_manual_start(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp)
            self.setup_host(stack, 'macos-arm64', '0.16.0')
            self.frozen(stack, root)
            stack.enter_context(patch('mag_installer.update_handoff.subprocess.Popen', side_effect=OSError('synthetic spawn failure')))
            with self.assertRaisesRegex(OSError,'spawn failure'):
                self.run_handoff(root,output,cache,relaunch=True)
            notice=json.loads((output/'home/player/update-result.json').read_text())
            self.assertEqual((notice['outcome'],notice['version']),('updated','0.16.0'))
            self.assertIn('Start MAG manually',notice['message'])
            journal=json.loads((player_build.build_folder(output)/'build.json').read_text())
            self.assertEqual(journal['swap']['phase'],'done')

    def test_unknown_future_or_invalid_existing_notice_is_preserved(self):
        base=dict(schema_version=1,outcome='failed',message='Previous result',version='0.15.0',source_revision=REVISION)
        cases=[dict(base,extra='future data'),{k:v for k,v in base.items() if k!='source_revision'},
               dict(base,schema_version=True),dict(base,version='v0.15.0'),dict(base,version='1000000000.1.2'),
               dict(base,source_revision='A'*40),dict(base,message=''),dict(base,message='bad\x00message'),
               dict(base,message='bad\x01message'),dict(base,message='x'*12001)]
        for record in cases:
            with self.subTest(record=str(record)[:150]),tempfile.TemporaryDirectory() as temp,ExitStack() as stack:
                root,source,output,cache=self.installed(temp)
                self.frozen(stack,root,kind='preview')
                path=output/'home/player/update-result.json';path.parent.mkdir()
                before=json.dumps(record).encode();path.write_bytes(before)
                with self.assertRaises(InstallerError):self.run_handoff(root,output,cache)
                self.assertEqual(path.read_bytes(),before)

    def test_notice_never_overwrites_unknown_files_or_follows_links(self):
        for mode in ('unknown-file','linked-home','linked-result'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
                root, source, output, cache = self.installed(temp)
                self.frozen(stack, root, kind='preview')
                outside=root/'outside.txt';outside.write_text('preserve user file')
                player=output/'home/player'
                if mode=='linked-home':
                    import shutil
                    shutil.rmtree(output/'home')
                    (output/'home').symlink_to(root,target_is_directory=True)
                else:
                    player.mkdir()
                    if mode=='linked-result':(player/'update-result.json').symlink_to(outside)
                    else:(player/'update-result.json').write_text('preserve user file')
                with self.assertRaises(InstallerError):self.run_handoff(root,output,cache)
                self.assertEqual(outside.read_text(),'preserve user file')
                if mode=='unknown-file':self.assertEqual((player/'update-result.json').read_text(),'preserve user file')
                if mode=='linked-home':self.assertFalse((root/'player').exists())

    def test_cli_binds_options_and_rejects_partial_handoff_without_update(self):
        from mag_installer.__main__ import main
        for args in (['--expect-version', 'v0.16.0'], ['--wait-pid', '2'], ['--relaunch']):
            with self.subTest(args=args), patch('sys.stderr', new_callable=io.StringIO):
                self.assertEqual(main(['update', '--output', '/missing', *args]), 2)
        # No arbitrary executable can be selected by the caller.
        with self.assertRaises(SystemExit), patch('sys.stderr', new_callable=io.StringIO):
            main(['update', '--output', '/missing', '--exe', '/bin/true'])

    def test_parent_wait_is_bounded_and_does_not_kill_or_accept_unrelated_pid(self):
        handoff = self.handoff()
        program = Path('/bin/sleep') if os.name != 'nt' else Path(sys.executable).resolve()
        child = subprocess.Popen([str(program), '10'] if os.name != 'nt' else
                                 [str(program), '-c', 'import time; time.sleep(10)'])
        try:
            with self.assertRaisesRegex(InstallerError, 'supervisor|parent'):
                handoff.wait_for_parent(child.pid, Path('/not/the/supervisor'), timeout=0.1)
            self.assertIsNone(child.poll())
            with self.assertRaisesRegex(InstallerError, '60|timed out|waiting'):
                handoff.wait_for_parent(child.pid, program, timeout=0.1)
            self.assertIsNone(child.poll())
        finally:
            child.terminate(); child.wait(timeout=5)

    def test_parent_wait_accepts_owned_process_exit_and_reused_identity(self):
        handoff = self.handoff()
        program = Path('/bin/sleep') if os.name != 'nt' else Path(sys.executable).resolve()
        child = subprocess.Popen([str(program), '.15'] if os.name != 'nt' else
                                 [str(program), '-c', 'import time; time.sleep(.15)'])
        try:
            handoff.wait_for_parent(child.pid, program, timeout=2)
        finally:
            child.wait(timeout=5)
        with patch.object(handoff, '_process_identity', side_effect=[('start1', '/supervisor'), ('start2', '/supervisor')]):
            handoff.wait_for_parent(1234, Path('/supervisor'), timeout=0.1)

    def ends_during(self, step):
        """A real child that ends, and is reaped, right before one step of reading its identity."""
        handoff = self.handoff()
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        self.addCleanup(child.wait); self.addCleanup(child.kill)
        self.assertIsNotNone(handoff._process_identity(child.pid))
        def end():
            child.kill(); child.wait()
        with step(end):
            handoff.wait_for_parent(child.pid, Path(sys.executable), timeout=1)
        self.assertIsNotNone(child.poll())

    @unittest.skipUnless(sys.platform.startswith('linux'), 'reads /proc')
    def test_parent_that_ends_while_linux_reads_it_has_exited(self):
        real_link = os.readlink
        def read(end):
            def opened_then_ended(path, *args, **kwargs):
                with open(path) as stream:
                    end()
                    return stream.read()  # the kernel says ESRCH here
            return patch.object(Path, 'read_text', opened_then_ended)
        def link(end):
            def ended(path, *args, **kwargs):
                if str(path).startswith('/proc/'): end()
                return real_link(path, *args, **kwargs)
            return patch.object(os, 'readlink', side_effect=ended)
        for step in (read, link):
            with self.subTest(step=step.__name__):
                self.ends_during(step)

    def test_linux_only_ignores_errors_of_a_process_that_is_gone(self):
        handoff = self.handoff()
        for error, exists, gone in ((ProcessLookupError(3, 'synthetic'), True, True), (PermissionError(13, 'synthetic'), False, True),
                                    (PermissionError(13, 'synthetic'), True, False)):
            with self.subTest(error=error, exists=exists), patch.object(sys, 'platform', 'linux'), patch.object(os, 'name', 'posix'), \
                    patch.object(handoff, 'Path') as path, patch.object(os.path, 'exists', return_value=exists):
                path.return_value.read_text.side_effect = error
                if gone:
                    self.assertIsNone(handoff._process_identity(1234))
                else:
                    with self.assertRaisesRegex(InstallerError, 'Cannot identify'):
                        handoff._process_identity(1234)

    @unittest.skipUnless(os.name == 'nt', 'Windows process handles')
    def test_parent_that_ends_while_windows_reads_it_has_exited(self):
        import ctypes
        real = ctypes.WinDLL
        def query(end):
            class Kernel:
                def __init__(self, *args, **kwargs): self.real = real(*args, **kwargs)
                def __getattr__(self, name):
                    function = getattr(self.real, name)
                    if name != 'QueryFullProcessImageNameW': return function
                    class Ended:
                        def __setattr__(self, key, value): setattr(function, key, value)
                        def __call__(self, *args):
                            end()
                            return function(*args)
                    return Ended()
            return patch.object(ctypes, 'WinDLL', Kernel)
        self.ends_during(query)


if __name__ == '__main__': unittest.main()
