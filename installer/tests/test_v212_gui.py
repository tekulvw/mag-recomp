import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from mag_installer.gui import PlayerBuildController
from mag_installer.model import InstallerError


class Retail212GuiControllerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.cache = self.root / 'cache'
        self.installation = self.root / 'MAG-2.12-data'
        self.disc = self.root / 'disc'
        self.local = self.root / 'updates'
        self.decrypted = self.root / 'decrypted'

    def controller(self, **kwargs):
        return PlayerBuildController(self.root, readiness=lambda _root: {'ready': True}, **kwargs)

    def finish(self, controller):
        controller.worker.join(5)
        self.assertFalse(controller.busy)
        return controller.poll()

    def test_explicit_212_build_and_update_supply_verified_layout_and_decrypted_folder(self):
        dispatched = []

        def build(root, source, output, cache, **kwargs):
            dispatched.append((root, source, cache, kwargs['retail_target'], kwargs['decrypted_dir']))
            return output

        def upgrade(root, output, cache, *, source, firmware, **kwargs):
            dispatched.append((root, source, cache, kwargs['retail_target'], kwargs['decrypted_dir']))
            return output

        controller = self.controller(installer=build, updater=upgrade)
        for update in (False, True):
            controller.start(self.installation, self.root, self.cache, update=update,
                             retail_target='retail-v2.12', decrypted_dir=str(self.decrypted))
            self.finish(controller)
            self.assertEqual(controller.state, 'complete')
        self.assertEqual(dispatched, [(self.root, self.installation, self.cache,
                                      'retail-v2.12', self.decrypted)] * 2)

    def test_generic_package_selection_reaches_build_and_update(self):
        calls = []
        def run(*args, **kwargs):
            calls.append(kwargs['package_folder']); return args[2]
        controller = self.controller(installer=run, updater=run)
        for update in (False, True):
            controller.start(self.installation, self.root, self.cache, update=update,
                             retail_target='retail-v2.12', package_folder=self.local)
            self.finish(controller)
            self.assertEqual(controller.state, 'complete')
        self.assertEqual(calls, [self.local, self.local])

    def test_preparation_returns_decryption_commands_without_dispatching_build(self):
        commands = ['rpcs3 --decrypt EBOOT.BIN', 'rpcs3 --decrypt mage_g.self',
                    'rpcs3 --decrypt libpace_g.sprx']
        events_thread = []

        def prepare(root, disc, output, cache, *, local_dir, token, events):
            events_thread.append(threading.current_thread())
            self.assertEqual((root, disc, output, cache, local_dir),
                             (self.root, self.disc, self.installation, self.cache, self.local))
            token.check()
            events({'event': 'local-copy', 'name': 'synthetic.pkg', 'bytes': 10, 'total': 10})
            result = {'state': 'decryption-required', 'installation': str(output),
                      'decrypted_directory': str(self.decrypted), 'decryption': {'commands': commands}}
            events({'event': 'v212-prepared', **result})
            return result

        controller = self.controller(preparer=prepare, installer=lambda *args: self.fail('unexpected build'))
        controller.start_prepare(self.disc, self.installation, self.cache, local_dir=self.local)
        events = self.finish(controller)
        self.assertEqual(controller.state, 'decryption-required')
        self.assertEqual([event['event'] for event in events], ['local-copy', '_prepared'])
        self.assertEqual(events[-1]['result']['decryption']['commands'], commands)
        self.assertEqual(events_thread, [controller.worker])

    def test_missing_update_selection_never_starts_a_preparation_worker(self):
        controller = self.controller(preparer=lambda *args, **kwargs: self.fail('unexpected preparation'))
        for selection in (None, '', '   '):
            with self.subTest(selection=selection), self.assertRaisesRegex(InstallerError, 'local update folder'):
                controller.start_prepare(self.disc, self.installation, self.cache, local_dir=selection)
        self.assertFalse(controller.busy)

    def test_preparation_cancellation_releases_worker_and_does_not_publish_result(self):
        entered = threading.Event()
        release = threading.Event()

        def prepare(*args, token, **kwargs):
            entered.set()
            if not release.wait(5):
                raise AssertionError('test did not release worker')
            token.check()

        controller = self.controller(preparer=prepare)
        controller.start_prepare(self.disc, self.installation, self.cache, local_dir=self.local)
        try:
            self.assertTrue(entered.wait(5))
            self.assertFalse(controller.request_close())
        finally:
            release.set()
        events = self.finish(controller)
        self.assertEqual(controller.state, 'cancelled')
        self.assertEqual([event['event'] for event in events], ['_cancelled'])

    def test_preparation_error_is_visible_and_worker_can_retry(self):
        def prepare(*args, **kwargs):
            raise InstallerError('Use a folder containing the matching update files.')

        controller = self.controller(preparer=prepare)
        controller.start_prepare(self.disc, self.installation, self.cache, local_dir=self.local)
        self.finish(controller)
        self.assertEqual(controller.state, 'failed')
        self.assertIn('matching update files', controller.error)
        self.assertTrue(controller.request_close())


@unittest.skipUnless(os.environ.get('MAG_INSTALLER_WINDOW_TESTS') == '1',
                     'opens an installer window; set MAG_INSTALLER_WINDOW_TESTS=1 (CI does)')
class Retail212WizardWindowTests(unittest.TestCase):
    def test_212_source_kit_opens_on_retail_2_12_only_and_says_so(self):
        import json
        import tkinter as tk
        from mag_installer import gui
        from mag_installer.rpcs3_detect import Detection
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'release').mkdir()
            (root / 'release/player-build.json').write_text(json.dumps({
                'schema_version': 1, 'host': 'windows-x86_64', 'retail_target': 'retail-v2.12'}))
            controller = PlayerBuildController(root, readiness=lambda _root: {'ready': True},
                                               detector=lambda: Detection('linux'))
            window = tk.Tk()
            try:
                with patch.object(gui.ux, 'default_cache', return_value=root / 'cache'):
                    widgets = gui.open_window(window, root, controller=controller)
                    # The Windows release kit holds retail 2.12 only: it is selected and the only choice.
                    self.assertEqual(widgets['target'].get(), 'Retail 2.12')
                    self.assertEqual(tuple(window.tk.splitlist(widgets['target_picker'].cget('values'))), ('Retail 2.12',))
                    self.assertIn('no retail 1.0 build kit', widgets['kit_note'].cget('text'))
                    self.assertEqual(widgets['build'].cget('text'), 'Build MAG 2.12')
                    guide = widgets['guide'].get('1.0', 'end')
                    for named in ('BCUS98110', 'UP9000-BCUS98110_00-MAGPATCH00000001-A0212-V0100-PE.pkg',
                                  'patch_r467225_489979.psarc', 'RPCS3', 'libsre.prx'):
                        self.assertIn(named, guide)
                    self.assertNotIn('experimental', guide)
                    self.assertTrue(widgets['prepare'].grid_info())
            finally:
                window.destroy()

    def test_v1_source_kit_opens_on_retail_1_0_without_prepare(self):
        import json
        import tkinter as tk
        from mag_installer import gui
        from mag_installer.rpcs3_detect import Detection
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'release').mkdir()
            (root / 'release/player-build.json').write_text(json.dumps({'schema_version': 1, 'host': 'linux-x86_64'}))
            controller = PlayerBuildController(root, readiness=lambda _root: {'ready': True},
                                               detector=lambda: Detection('linux'))
            window = tk.Tk()
            try:
                with patch.object(gui.ux, 'default_cache', return_value=root / 'cache'):
                    widgets = gui.open_window(window, root, controller=controller)
                    self.assertEqual(widgets['target'].get(), 'Retail 1.0')
                    self.assertEqual(tuple(window.tk.splitlist(widgets['target_picker'].cget('values'))), ('Retail 1.0',))
                    self.assertIn('Windows installer', widgets['kit_note'].cget('text'))
                    self.assertNotIn('2.12', widgets['build'].cget('text'))
                    self.assertEqual(widgets['prepare'].grid_info(), {})
            finally:
                window.destroy()

    def test_prepare_button_fills_212_source_and_renders_commands(self):
        import tkinter as tk
        from mag_installer import gui
        from mag_installer.rpcs3_detect import Detection
        from test_guide_window import wait_for

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            disc = root / 'US retail disc'
            prepared = root / 'MAG-2.12-data'
            local = root / 'updates'
            command = 'rpcs3 --decrypt "MAG-2.12-data-decrypted/USRDIR/EBOOT.BIN"'

            def prepare(*_args, **_kwargs):
                return {'state': 'decryption-required', 'installation': str(prepared),
                        'decrypted_directory': str(prepared) + '-decrypted',
                        'decryption': {'commands': [command]}}

            builds = []
            def build(*args, **kwargs):
                builds.append(kwargs.get('package_folder')); return args[2]
            controller = PlayerBuildController(root, readiness=lambda _root: {'ready': True},
                                               preparer=prepare, installer=build, detector=lambda: Detection('linux'))
            window = tk.Tk()
            try:
                with patch.object(gui.ux, 'default_cache', return_value=root / 'cache'), \
                        patch.object(gui, '_choose_v212_inputs', return_value={'disc': disc, 'output': prepared, 'local': local}):
                    widgets = gui.open_window(window, root, controller=controller)
                    self.assertEqual(widgets['target'].get(), 'Retail 1.0')
                    widgets['source'].set(str(disc))
                    widgets['prepare'].invoke()
                    self.assertTrue(wait_for(lambda: command in widgets['guide'].get('1.0', 'end'), window.update))
                    self.assertEqual(widgets['target'].get(), 'Retail 2.12')
                    self.assertEqual(widgets['source'].get(), str(prepared))
                    self.assertEqual(widgets['decrypted'].get(), '')  # automatic prepared sibling
                    widgets['target'].set('Retail 1.0')
                    self.assertEqual(widgets['source'].get(), str(disc))
                    widgets['target'].set('Retail 2.12')
                    self.assertEqual(widgets['source'].get(), str(prepared))
                    widgets['packages'].set(str(local))
                    widgets['build'].invoke()
                    self.assertTrue(wait_for(lambda: controller.state == 'complete', window.update))
                    self.assertEqual(builds, [local])
                    widgets['use_packages'].set(False)
                    widgets['build'].invoke()
                    self.assertTrue(wait_for(lambda: controller.state == 'complete', window.update))
                    self.assertEqual(builds, [local, ''])
            finally:
                window.destroy()
