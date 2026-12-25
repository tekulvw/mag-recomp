"""The self-contained MAG folder: its layout, relocation, and what an earlier layout left.

Synthetic only: generated files stand in for game files, tools and binaries.
"""
import json
import os
from contextlib import ExitStack
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from mag_installer import player_build
from mag_installer.gui import PlayerBuildController
from mag_installer.model import InstallerError
from mag_installer.safety import Cancellation


def tree(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob('*'))


class LinkTests(unittest.TestCase):
    def test_game_files_are_hard_linked_where_possible_and_copied_otherwise(self):
        from mag_installer.native_build import link_or_copy, link_tree
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve(); source = root / 'source'
            (source / 'USRDIR/bin').mkdir(parents=True)
            (source / 'PARAM.SFO').write_bytes(b'synthetic param')
            (source / 'USRDIR/bin/data.bin').write_bytes(b'synthetic data')
            counts = link_tree(source, root / 'linked', Cancellation())
            self.assertEqual(counts, {'linked': 2, 'copied': 0})
            self.assertTrue((root / 'linked/USRDIR/bin/data.bin').samefile(source / 'USRDIR/bin/data.bin'))
            # Another volume, or a file system without links: a copy, with the same bytes.
            with patch('os.link', side_effect=OSError(18, 'cross-device link')):
                self.assertFalse(link_or_copy(source / 'PARAM.SFO', root / 'copied/PARAM.SFO', Cancellation()))
            self.assertFalse((root / 'copied/PARAM.SFO').samefile(source / 'PARAM.SFO'))
            self.assertEqual((root / 'copied/PARAM.SFO').read_bytes(), b'synthetic param')
            with self.assertRaisesRegex(InstallerError, 'already exists'):
                link_or_copy(source / 'PARAM.SFO', root / 'copied/PARAM.SFO', Cancellation())
            skipped = link_tree(source, root / 'skipped', Cancellation(), skip={(source / 'PARAM.SFO').resolve()})
            self.assertEqual((skipped, tree(root / 'skipped')), ({'linked': 1, 'copied': 0}, ['USRDIR', 'USRDIR/bin', 'USRDIR/bin/data.bin']))

    @unittest.skipUnless(os.name == 'nt', 'Windows read-only attribute')
    def test_read_only_files_are_copied_on_windows(self):
        from mag_installer.native_build import link_or_copy
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve(); source = root / 'locked.bin'; source.write_bytes(b'synthetic')
            os.chmod(source, 0o444)
            self.assertFalse(link_or_copy(source, root / 'copy.bin', Cancellation()))
            shutil.rmtree(root / 'copy.bin', ignore_errors=True)
            os.chmod(source, 0o666)


class LayoutFixture:
    host = 'macos-arm64'

    def inputs(self, root):
        for name in ('PS3_GAME/PARAM.SFO', 'PS3_GAME/USRDIR/EBOOT.BIN', 'PS3_GAME/USRDIR/EBOOT.elf',
                     'PS3_GAME/USRDIR/bin/mage_g.self', 'PS3_GAME/USRDIR/bin/mage_g.elf', 'firmware/libsre.prx'):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'synthetic input')

    def patches(self, stack, package=None, native=None, host=None):
        host = host or self.host
        stack.enter_context(patch('mag_installer.compile_cache.ccache_tool', return_value='/managed/ccache'))
        stack.enter_context(patch.object(player_build, 'readiness', return_value={'ready': True}))
        stack.enter_context(patch.object(player_build, '_manifest', return_value={'host': host, 'kit': {}}))
        stack.enter_context(patch.object(player_build, '_load_kit', return_value={'source_tree': 'source', 'sdks': {}}))
        stack.enter_context(patch('mag_installer.native_build._verify_identities'))
        stack.enter_context(patch('mag_installer.native_build.check_windows_location'))
        stack.enter_context(patch('mag_installer.managed_tools.ensure_apple_sdk'))
        stack.enter_context(patch('mag_installer.managed_tools.ensure_windows_build_tools',
                                  return_value={k: 'C:/VS/' + k for k in ('vcvars', 'clang_cl', 'installation', 'version', 'product')}))
        stack.enter_context(patch('mag_installer.managed_tools.ensure_linux_build_tools', return_value={'cc': 'cc', 'cxx': 'c++'}))
        tools = stack.enter_context(patch('mag_installer.managed_tools.bootstrap', return_value={
            'root': 'managed', 'python': 'python', 'cmake': 'cmake', 'ninja': 'ninja', 'git': 'git', 'ffmpeg': {}}))
        # No test downloads the pinned Rust toolchain for the game controls.
        stack.enter_context(patch('mag_installer.managed_tools.rust_toolchain',
                                  return_value={'cargo': 'cargo', 'rustc': 'rustc'}))
        def default_native(config, work, **kwargs):
            (work / 'workspace').mkdir(parents=True)
        stack.enter_context(patch('mag_installer.native_build.install', side_effect=native or default_native))
        def default_package(config, workspace, destination, **kwargs):
            destination.mkdir(); (destination / 'runtime.json').write_text('{"game": "../game"}')
            (destination.parent / 'game/PS3_GAME').mkdir(parents=True)
            return destination
        packager = stack.enter_context(patch('mag_installer.native_package.package', side_effect=package or default_package))
        return tools, packager

    def legacy(self, root, state='complete', name='MAG.app', host=None):
        """A MAG folder an earlier installer finished, with its build files inside."""
        output = root / 'MAG'
        for path in ('build-work/workspace/local/retail-v1.0/PS3_GAME', 'build-kit/source', 'managed-tools/prefix',
                     name + '/Contents', 'home/gamedata', 'logs/launch-1a2b', 'logs/attempts/1'):
            (output / path).mkdir(parents=True)
        (output / 'build.json').write_text(json.dumps({
            'schema_version': 2, 'state': state, 'output': str(output), 'attempt': 1, 'managed_complete': True,
            'tools_started': True, 'binding': {'host': host or self.host}}))
        (output / 'build-settings.json').write_text(json.dumps({'source_tree': str(output / 'build-kit/source')}))
        (output / name / 'Contents/old-app.txt').write_text('reads ../build-work/workspace')
        (output / 'home/gamedata/save.dat').write_text('synthetic save')
        (output / 'logs/launch-1a2b/engine.log').write_text('synthetic launch log')
        (output / 'logs/attempts/1/build.json').write_text('{}')
        (output / 'launch-error.log').write_text('synthetic launch error')
        return output


class PlayerLayoutTests(LayoutFixture, unittest.TestCase):
    def test_build_folder_sits_beside_the_mag_folder(self):
        self.assertEqual(player_build.build_folder(Path('/install/MAG')), Path('/install/MAG-build'))
        self.assertEqual(player_build.WINDOWS_BUILD_RESERVE, len('-build\\build-work'))

    def test_new_build_keeps_the_mag_folder_self_contained_and_relocatable(self):
        for host, name in (('macos-arm64', 'MAG.app'), ('windows-x86_64', 'MAG'), ('linux-x86_64', 'MAG')):
            with self.subTest(host=host), tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
                root = Path(temp).resolve(); source = root / 'inputs'; self.inputs(source)
                output, build = root / 'MAG', root / 'MAG-build'; events = []
                self.patches(stack, host=host)
                player_build.install(root, source, output, root / 'cache', events=events.append)
                self.assertEqual(sorted(p.name for p in output.iterdir()), [name, 'game'])
                self.assertEqual({p.name for p in build.iterdir()}, {'build.json', 'build-settings.json', 'build-work', 'logs'})
                done = events[-1]
                self.assertEqual((done['event'], done['output'], done['build']), ('player-build-complete', str(output), str(build)))
                self.assertIn('self-contained', done['message'])
                # Relocatable: nothing in the MAG folder names the build folder or the location;
                # moved elsewhere with the build folder deleted, its relative game path still resolves.
                for path in output.rglob('*'):
                    if path.is_file():
                        self.assertNotIn(str(root), path.read_text())
                moved = root / 'moved/MAG'; moved.parent.mkdir(); output.rename(moved); shutil.rmtree(build)
                game = json.loads((moved / name / 'runtime.json').read_text())['game']
                self.assertTrue((moved / name / game / 'PS3_GAME').resolve().is_dir())

    def test_publish_interrupted_after_the_rename_is_recorded_on_the_next_run(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root = Path(temp).resolve(); source = root / 'inputs'; self.inputs(source)
            output, build = root / 'MAG', root / 'MAG-build'
            self.patches(stack)
            player_build.install(root, source, output, root / 'cache')
            journal = json.loads((build / 'build.json').read_text())
            journal['state'] = 'publishing'; journal.pop('app')  # power lost right after the rename
            (build / 'build.json').write_text(json.dumps(journal))
            events = []
            self.assertEqual(player_build.install(root, source, output, root / 'cache', events=events.append), output)
            journal = json.loads((build / 'build.json').read_text())
            self.assertEqual((journal['state'], journal['app']), ('complete', str(output / 'MAG.app')))
            self.assertEqual(events[-1]['event'], 'player-build-complete')

    def test_a_finished_legacy_folder_is_refused_with_what_to_do_instead(self):
        """v0.5.6 and earlier: Update, Build and Retry change nothing and explain the new build."""
        for host, name in (('macos-arm64', 'MAG.app'), ('windows-x86_64', 'MAG'), ('linux-x86_64', 'MAG')):
            with self.subTest(host=host), tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
                root = Path(temp).resolve(); output = self.legacy(root, name=name, host=host); before = tree(root)
                tools, packager = self.patches(stack, host=host)
                stack.enter_context(patch.object(player_build, 'host_key', return_value=host))
                messages = []
                for run in (lambda: player_build.update(root, output, root / 'cache'),
                            lambda: player_build.install(root, root / 'absent', output, root / 'cache'),
                            lambda: player_build.install(root, root / 'absent', output, root / 'cache', retry=True)):
                    with self.assertRaises(InstallerError) as refused:
                        run()
                    messages.append(str(refused.exception))
                self.assertEqual(len(set(messages)), 1)
                for named in ('version 0.5.6 or earlier', 'too old to update in place', 'Nothing was changed', str(root / 'MAG-new'),
                              'most of an hour or more', '40 GB', f'The MAG in {output} stays as it is',
                              'do not come along by themselves', str(output / 'home/gamedata'), 'settings', 'linked account'):
                    self.assertIn(named, messages[0])
                self.assertNotIn('0.1 to 0.3', messages[0])
                tools.assert_not_called(); packager.assert_not_called()
                self.assertEqual(tree(root), before)

    def test_saves_of_the_first_versions_are_named(self):
        """v0.1 to v0.3 kept each launch's saves in its own log folder."""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve(); output = self.legacy(root)
            for number in range(5):
                save = output / f'logs/launch-{number}/gamedata/save.dat'
                save.parent.mkdir(parents=True); save.write_text('synthetic')
                os.utime(save.parent, (number, number))
            (output / 'logs/launch-empty/gamedata').mkdir(parents=True)
            both = player_build.too_old(output)
            self.assertIn(', '.join(str(output / f'logs/launch-{n}/gamedata') for n in (4, 3, 2)) + ' and 2 more in', both)
            self.assertIn(str(output / 'home/gamedata'), both)
            shutil.rmtree(output / 'home')
            self.assertNotIn(str(output / 'home'), player_build.too_old(output))
            shutil.rmtree(output / 'logs')
            self.assertIn('No saves were found', player_build.too_old(output))

    def test_the_command_line_refuses_a_legacy_folder_before_asking_for_the_game(self):
        import contextlib, io
        from mag_installer import __main__ as cli
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root = Path(temp).resolve(); output = self.legacy(root); self.patches(stack)
            stack.enter_context(patch.object(cli, 'ROOT', root))
            said = stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
            self.assertNotEqual(cli.main(['build', '--output', str(output), '--cache', str(root / 'cache')]), 0)
            self.assertIn('too old to update', said.getvalue())

    @unittest.skipUnless(os.environ.get('MAG_INSTALLER_WINDOW_TESTS') == '1',
                         'opens an installer window; set MAG_INSTALLER_WINDOW_TESTS=1 (CI does)')
    def test_the_wizard_refuses_a_legacy_folder(self):
        import tkinter as tk
        from tkinter import messagebox
        from mag_installer import gui
        from mag_installer.rpcs3_detect import Detection
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root = Path(temp).resolve(); output = self.legacy(root); self.patches(stack)
            controller = PlayerBuildController(root, readiness=lambda _root: {'ready': True}, detector=lambda: Detection('linux'))
            window = tk.Tk()
            try:
                with patch.object(gui.ux, 'default_cache', return_value=root / 'cache'), \
                        patch.object(controller, 'start') as start, patch.object(messagebox, 'showinfo') as said:
                    widgets = gui.open_window(window, root, controller=controller)
                    widgets['parent'].set(str(root))
                    widgets['build'].configure(state='normal')
                    widgets['build'].invoke()
                    self.assertEqual(said.call_args.args[1], player_build.too_old(output))
                    start.assert_not_called()
            finally:
                window.destroy()

    def test_a_move_an_earlier_installer_began_is_finished(self):
        """v0.6.0 to v0.20.0 moved the saves of an earlier layout while they went; one that stopped there is finished."""
        for step in ('moving', 'swapping'):
            with self.subTest(step=step), tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
                root = Path(temp).resolve(); output = self.legacy(root); build = root / 'MAG-build'
                (output / 'package/MAG.app').mkdir(parents=True); (output / 'package/MAG.app/new-app.txt').write_text('reads ../game')
                (output / 'package/game/PS3_GAME').mkdir(parents=True)
                journal = json.loads((output / 'build.json').read_text()); journal['migration'] = step
                if step == 'swapping':
                    (output / 'home').rename(output / 'package/home')
                    journal['layout'] = 2
                (output / 'build.json').write_text(json.dumps(journal))
                if step == 'swapping':
                    output.rename(build)
                tools, packager = self.patches(stack)
                player_build.install(root, root / 'absent', output, root / 'cache')
                tools.assert_not_called(); packager.assert_not_called()
                self.assertEqual((output / 'home/gamedata/save.dat').read_text(), 'synthetic save')
                self.assertTrue((output / 'MAG.app/new-app.txt').is_file())
                self.assertFalse((build / 'MAG.app').exists())
                self.assertEqual(json.loads((build / 'build.json').read_text())['migration'], 'complete')

    def test_failed_legacy_build_retries_from_the_build_folder(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root = Path(temp).resolve(); source = root / 'inputs'; self.inputs(source)
            output, build = root / 'MAG', root / 'MAG-build'
            failures = [InstallerError('synthetic failure')]
            def native(config, work, **kwargs):
                (work / 'workspace').mkdir(parents=True)
                if failures: raise failures.pop()
            tools, _ = self.patches(stack, native=native)
            with self.assertRaisesRegex(InstallerError, 'synthetic failure'):
                player_build.install(root, source, output, root / 'cache')
            # Recreate what an earlier installer left: the same failed build inside the MAG folder.
            build.rename(output)
            journal = json.loads((output / 'build.json').read_text())
            for key in ('layout', 'build'): journal.pop(key)
            (output / 'build.json').write_text(json.dumps(journal))
            (output / 'managed-tools').mkdir()
            self.assertTrue(PlayerBuildController(root, readiness=lambda r: {'ready': True}).has_journal(root))
            player_build.install(root, source, output, root / 'cache', retry=True)
            self.assertEqual(sorted(p.name for p in output.iterdir()), ['MAG.app', 'game'])
            # Managed tools record their old location, so the retry set them aside and rebuilt them.
            self.assertTrue((build / 'logs/attempts/1/managed-tools').is_dir())
            self.assertTrue((build / 'logs/attempts/1/build-work/workspace').is_dir())
            self.assertEqual(tools.call_count, 2)
            self.assertEqual(json.loads((build / 'build.json').read_text())['state'], 'complete')

    def test_gui_offers_retry_and_the_layout_move(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            controller = PlayerBuildController(root, readiness=lambda r: {'ready': True})
            self.assertFalse(controller.has_journal(root)); self.assertFalse(controller.legacy_install(root))
            (root / 'MAG-build').mkdir()
            (root / 'MAG-build/build.json').write_text(json.dumps({'schema_version': 2, 'state': 'incomplete'}))
            self.assertTrue(controller.has_journal(root))
            shutil.rmtree(root / 'MAG-build')
            self.legacy(root)
            self.assertTrue(controller.legacy_install(root)); self.assertFalse(controller.has_journal(root))
            calls = []
            controller = PlayerBuildController(root, readiness=lambda r: {'ready': True},
                                               installer=lambda *args, **kwargs: calls.append(args) or args[2])
            controller.start(root / 'disc', root, root / 'cache')  # an existing earlier-layout folder is accepted
            controller.worker.join(2); controller.poll()
            self.assertEqual((controller.state, controller.logs), ('complete', root / 'MAG-build/logs'))


if __name__ == '__main__':
    unittest.main()
