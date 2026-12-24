"""Updating an existing MAG folder in place (update.py, player_build.update).

Synthetic only: generated files stand in for the game files, the tools and the app; the build and
packaging steps are faked as the layout tests fake them. No game file is read and nothing is run
from the app.
"""
import contextlib
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from mag_installer import installs, platforms, player_build, ux
from mag_installer import update as updating
from mag_installer.gui import PlayerBuildController
from mag_installer.model import InstallerError
from mag_installer.native_build import link_tree
from mag_installer.safety import Cancellation

from test_player_layout import LayoutFixture

HOSTS = (('macos-arm64', 'MAG.app'), ('windows-x86_64', 'MAG'), ('linux-x86_64', 'MAG'))


class Killed(BaseException):
    """Stands in for the process dying: nothing after it runs, not even the rollback."""


def digest_tree(root):
    """Every file and folder under root, with each file's SHA-256."""
    root = Path(root)
    if not root.exists():
        return None
    return {path.relative_to(root).as_posix(): (hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else 'dir')
            for path in sorted(root.rglob('*'))}


def make_app(destination, host, version, options=None, supervisor=None):
    """A minimal app updating accepts: runtime record, both images with receipts, a supervisor.
    supervisor: the supervisor's bytes, for one that has --mag-verify-install."""
    destination.mkdir()
    if host == 'macos-arm64':
        images = {'launcher': 'Contents/MacOS/MagRecomp', 'engine': 'Contents/MacOS/MagEngine'}
    else:
        suffix = '.exe' if host == 'windows-x86_64' else ''
        images = {'launcher': 'bin/MagRecomp' + suffix, 'engine': 'bin/MagEngine' + suffix}
    receipts = updating.receipts_folder(destination, host)
    receipts.mkdir(parents=True)
    for role, relative in images.items():
        binary = destination / relative
        binary.parent.mkdir(parents=True, exist_ok=True)
        binary.write_bytes(f'synthetic {role} {version}'.encode())
        receipt = {'binary_sha256': hashlib.sha256(binary.read_bytes()).hexdigest()}
        elf = destination.parent / 'game/PS3_GAME/USRDIR' / ('EBOOT.elf' if role == 'launcher' else 'bin/mage_g.elf')
        if elf.is_file():
            receipt['elf_sha256'] = hashlib.sha256(elf.read_bytes()).hexdigest()
        (receipts / (role + '.json')).write_text(json.dumps(receipt))
    program = updating.supervisor_path(destination, host)
    program.parent.mkdir(parents=True, exist_ok=True)
    program.write_bytes(supervisor or b'synthetic supervisor')
    program.chmod(0o755)
    runtime = {'schema_version': 2, 'game': '../game', **images, 'version': version}
    if supervisor is not None:
        runtime['supervisor'] = ['mag-verify-install', 'session-lock']
    if options is not None:
        runtime['build_options'] = options
    updating.runtime_path(destination, host).write_text(json.dumps(runtime))
    return destination


def config_host(config):
    return config.get('host') or ('windows-x86_64' if 'msvc' in config else 'macos-arm64')


class UpdateFixture(LayoutFixture):
    def inputs(self, root):
        """A game folder the wizard's checks accept without reviewed identities."""
        files = {'PS3_GAME/PARAM.SFO': b'synthetic param', 'PS3_GAME/USRDIR/EBOOT.BIN': b'SCE\x00synthetic',
                 'PS3_GAME/USRDIR/EBOOT.elf': b'\x7fELFsynthetic launcher', 'PS3_GAME/USRDIR/bin/mage_g.self': b'SCE\x00synthetic',
                 'PS3_GAME/USRDIR/bin/mage_g.elf': b'\x7fELFsynthetic engine',
                 'PS3_GAME/USRDIR/run/mag/ps3/game.psarc.sdat': b'synthetic settings',
                 'firmware/libsre.prx': b'\x7fELFsynthetic firmware'}
        for name, data in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def packager(self, version, calls=None, game=True, supervisor=None):
        def package(config, workspace, destination, token=None, events=None, **kwargs):
            if game:
                if config.get('disc_root'):
                    link_tree(Path(config['disc_root']), destination.parent / 'game' / 'PS3_GAME', Cancellation())
                else:
                    (destination.parent / 'game/PS3_GAME').mkdir(parents=True)
            make_app(destination, config_host(config), version, config.get('build_options'), supervisor)
            if calls is not None:
                calls.append(config)
            return destination
        return package

    def setup_host(self, stack, host, version, calls=None, native=None):
        tools, _ = self.patches(stack, package=self.packager(version, calls), native=native, host=host)
        stack.enter_context(patch.object(player_build, 'host_key', return_value=host))
        stack.enter_context(patch('mag_installer.managed_tools.opus_prefix', return_value='/managed/opus'))
        return tools

    def installed(self, temp, host='macos-arm64', version='0.15.0', voice=None):
        """A MAG folder built (synthetically) at version, played once: saves and launch logs."""
        root = Path(temp).resolve(); source = root / 'inputs'; self.inputs(source)
        output, cache = root / 'MAG', root / 'cache'
        with ExitStack() as stack:
            self.setup_host(stack, host, version)
            player_build.install(root, source, output, cache, **({'voice': voice} if voice is not None else {}))
        (output / 'home/gamedata').mkdir(parents=True); (output / 'home/gamedata/save.dat').write_bytes(b'synthetic save')
        (output / 'logs/launch-1a2b').mkdir(parents=True); (output / 'logs/launch-1a2b/engine.log').write_text('synthetic log')
        (output / 'launch-error.log').write_text('synthetic launch error')
        return root, source, output, cache

    def player_files(self, output):
        return {name: digest_tree(output / name) for name in ('home', 'logs', 'game')}

    def interrupt_update(self, root, output, cache, step='verify'):
        def die(name):
            if name == step:
                raise Killed()
        with patch.object(updating, '_step', side_effect=die), patch.object(updating, 'reverse', side_effect=Killed()):
            with self.assertRaises((Killed, InstallerError)):
                player_build.update(root, output, cache)

    @contextlib.contextmanager
    def active_session(self, output):
        lock = output / updating.SESSION_LOCK
        lock.touch()
        handle = os.open(lock, os.O_RDWR)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
            yield
        finally:
            os.close(handle)


class UpdateTests(UpdateFixture, unittest.TestCase):
    def test_update_replaces_only_the_app_and_keeps_the_previous_one(self):
        for host, name in HOSTS:
            with self.subTest(host=host), tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
                root, source, output, cache = self.installed(temp, host)
                build = root / 'MAG-build'
                before = self.player_files(output)
                game_file = output / 'game/PS3_GAME/USRDIR/EBOOT.elf'
                identity = (game_file.stat().st_ino, game_file.stat().st_dev)
                supervisor = updating.supervisor_path(output / name, host)
                self.setup_host(stack, host, '0.16.0')
                events = []
                self.assertEqual(player_build.update(root, output, cache, events=events.append), output)
                # Same paths; only the app changed.
                self.assertTrue(supervisor.is_file())
                self.assertEqual(updating.app_version(output / name, host), '0.16.0')
                self.assertEqual(sorted(p.name for p in output.iterdir()), sorted([name, 'game', 'home', 'logs', 'launch-error.log']))
                self.assertEqual(self.player_files(output), before)
                self.assertEqual((game_file.stat().st_ino, game_file.stat().st_dev), identity)  # game/ never moved
                self.assertEqual((output / 'launch-error.log').read_text(), 'synthetic launch error')
                # The build folder keeps only its logs, the previous app and the journal (decision 13).
                self.assertEqual(sorted(p.name for p in build.iterdir()), ['build.json', 'logs', 'previous'])
                self.assertEqual(updating.app_version(build / 'previous' / name, host), '0.15.0')
                kept = json.loads((build / 'previous/previous.json').read_text())
                self.assertEqual((kept['version'], kept['game']), ('0.15.0', False))
                journal = json.loads((build / 'build.json').read_text())
                self.assertEqual((journal['state'], journal['swap']['phase'], journal['swap']['kind']), ('complete', 'done', 'update'))
                self.assertEqual((journal['swap']['from_version'], journal['swap']['to_version']), ('0.15.0', '0.16.0'))
                self.assertEqual(journal['swap']['game'], 'kept')
                done = events[-1]
                self.assertEqual((done['event'], done['updated'], done['to_version']), ('player-build-complete', True, '0.16.0'))
                self.assertIn('Your saves, settings and logs were kept', done['message'])
                self.assertEqual(installs.entry(cache, output)['version'], '0.16.0')
                # Another update replaces the kept previous app with this one.
                stack.enter_context(patch('mag_installer.native_package.package', side_effect=self.packager('0.17.0')))
                player_build.update(root, output, cache)
                self.assertEqual(updating.app_version(output / name, host), '0.17.0')
                self.assertEqual(updating.app_version(build / 'previous' / name, host), '0.16.0')
                self.assertEqual(sorted(p.name for p in (build / 'previous').iterdir()), [name, 'previous.json'])
                self.assertEqual(self.player_files(output), before)

    def test_a_failure_at_each_step_restores_the_previous_app(self):
        for step in ('stage', 'set-aside', 'move-in', 'verify', 'permissions'):
            with self.subTest(step=step), tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
                root, source, output, cache = self.installed(temp)
                build = root / 'MAG-build'
                before = self.player_files(output)
                self.setup_host(stack, 'macos-arm64', '0.16.0')
                def fail(name, step=step):
                    if name == step:
                        raise InstallerError(f'synthetic failure at {name}')
                with patch.object(updating, '_step', side_effect=fail):
                    with self.assertRaisesRegex(InstallerError, f'synthetic failure at {step}'):
                        player_build.update(root, output, cache)
                self.assertEqual(updating.app_version(output / 'MAG.app', 'macos-arm64'), '0.15.0')
                self.assertEqual(self.player_files(output), before)
                self.assertFalse(any((output / n).exists() for n in (updating.APP_NEW, updating.APP_PREVIOUS, updating.GAME_PREVIOUS)))
                self.assertEqual(updating.app_version(build / 'package/MAG.app', 'macos-arm64'), '0.16.0')  # kept for the retry
                journal = json.loads((build / 'build.json').read_text())
                self.assertEqual((journal['state'], journal['swap']['phase']), ('incomplete', 'rolled-back'))
                self.assertIn(step, journal['swap']['error'])
                diagnostic = json.loads((build / 'logs/update-failure.json').read_text())
                self.assertEqual(diagnostic['phase'], 'rolled-back')
                self.assertTrue(diagnostic['rollback'])
                self.assertEqual((diagnostic['from_version'], diagnostic['to_version']), ('0.15.0', '0.16.0'))
                # Updating again reuses the attempt's journal (a retry) and finishes.
                player_build.update(root, output, cache)
                self.assertEqual(updating.app_version(output / 'MAG.app', 'macos-arm64'), '0.16.0')
                self.assertEqual(self.player_files(output), before)
                self.assertTrue((build / 'logs/attempts/1').is_dir())

    def test_an_interruption_at_each_step_is_finished_by_the_next_run(self):
        for step in ('stage', 'set-aside', 'move-in', 'verify', 'permissions', 'keep', 'clean'):
            with self.subTest(step=step), tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
                root, source, output, cache = self.installed(temp)
                build = root / 'MAG-build'
                before = self.player_files(output)
                calls = []
                self.setup_host(stack, 'macos-arm64', '0.16.0', calls=calls)
                def die(name, step=step):
                    if name == step:
                        raise Killed()
                # The process dies at this step: no rollback runs, the journal keeps its phase.
                with patch.object(updating, '_step', side_effect=die), patch.object(updating, 'reverse', side_effect=Killed()):
                    with self.assertRaises((Killed, InstallerError)):
                        player_build.update(root, output, cache)
                phase = json.loads((build / 'build.json').read_text())['swap']['phase']
                self.assertIn(phase, updating.OPEN_PHASES)
                built = len(calls)
                events = []
                player_build.update(root, output, cache, events=events.append)
                self.assertEqual(len(calls), built, 'finishing the swap must not rebuild')
                self.assertTrue(any(event['event'] == 'update-recovering' for event in events))
                self.assertEqual(updating.app_version(output / 'MAG.app', 'macos-arm64'), '0.16.0')
                self.assertEqual(updating.app_version(build / 'previous/MAG.app', 'macos-arm64'), '0.15.0')
                self.assertEqual(self.player_files(output), before)
                self.assertFalse(any((output / n).exists() for n in (updating.APP_NEW, updating.APP_PREVIOUS)))
                journal = json.loads((build / 'build.json').read_text())
                self.assertEqual((journal['state'], journal['swap']['phase']), ('complete', 'done'))
                self.assertEqual(sorted(p.name for p in build.iterdir()), ['build.json', 'logs', 'previous'])

    def test_recovery_preserves_backup_moved_before_its_marker(self):
        # The first update has no previous.old to distinguish a newly moved backup from
        # an older one. Exercise both it and a later update, including changed game data.
        for older_backup in (False, True):
            for after in ('app', 'game', 'marker'):
                with self.subTest(older_backup=older_backup, after=after), tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
                    root, source, output, cache = self.installed(temp)
                    self.setup_host(stack, 'macos-arm64', '0.16.0')
                    if older_backup:
                        player_build.update(root, output, cache)
                        stack.enter_context(patch('mag_installer.native_package.package', side_effect=self.packager('0.17.0')))
                    previous_version = '0.16.0' if older_backup else '0.15.0'
                    old_game = digest_tree(output / 'game')
                    (source / 'PS3_GAME/USRDIR/new-data.bin').write_bytes(b'synthetic changed game data')
                    backup = root / 'MAG-build/previous'
                    original_rename = updating._rename
                    original_write = player_build._write_json
                    def rename_and_die(source, destination):
                        original_rename(source, destination)
                        if Path(destination) == backup / ('MAG.app' if after == 'app' else 'game'):
                            if after != 'marker':
                                raise Killed()
                    def write_and_die(path, record):
                        original_write(path, record)
                        if after == 'marker' and Path(path) == backup / 'previous.json':
                            raise Killed()
                    with patch.object(updating, '_rename', side_effect=rename_and_die), \
                            patch('mag_installer.pipeline._write_json', side_effect=write_and_die):
                        with self.assertRaises(Killed):
                            player_build.update(root, output, cache, source=source)
                    self.assertEqual(updating.app_version(backup / 'MAG.app', 'macos-arm64'), previous_version)
                    player_build.update(root, output, cache)
                    self.assertEqual(updating.app_version(backup / 'MAG.app', 'macos-arm64'), previous_version)
                    self.assertEqual(digest_tree(backup / 'game'), old_game)
                    self.assertTrue((output / 'game/PS3_GAME/USRDIR/new-data.bin').is_file())
                    self.assertFalse((root / 'MAG-build/previous.old').exists())
                    self.assertTrue(json.loads((backup / 'previous.json').read_text())['game'])

    def test_changed_game_files_are_swapped_too_and_kept_with_the_previous_app(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp)
            build = root / 'MAG-build'
            (source / 'PS3_GAME/USRDIR/extra.dat').write_bytes(b'a file the new release stages')
            self.setup_host(stack, 'macos-arm64', '0.16.0')
            before = {name: digest_tree(output / name) for name in ('home', 'logs')}
            old_game = digest_tree(output / 'game')
            def fail(name):
                if name == 'verify':
                    raise InstallerError('synthetic verification failure')
            with patch.object(updating, '_step', side_effect=fail):
                with self.assertRaisesRegex(InstallerError, 'verification'):
                    player_build.update(root, output, cache, source=source)
            self.assertEqual(digest_tree(output / 'game'), old_game)  # put back with the previous app
            player_build.update(root, output, cache, source=source)
            self.assertTrue((output / 'game/PS3_GAME/USRDIR/extra.dat').is_file())
            self.assertEqual(digest_tree(build / 'previous/game'), old_game)
            self.assertTrue(json.loads((build / 'previous/previous.json').read_text())['game'])
            self.assertEqual({name: digest_tree(output / name) for name in ('home', 'logs')}, before)
            # Going back puts the earlier game files back as well.
            player_build.update(root, output, cache, restore_previous=True)
            self.assertEqual(digest_tree(output / 'game'), old_game)

    def test_restore_previous_swaps_back_and_forth_without_building(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp)
            build = root / 'MAG-build'
            with self.assertRaisesRegex(InstallerError, 'No previous version'):
                with ExitStack() as first:
                    self.setup_host(first, 'macos-arm64', '0.16.0')
                    player_build.update(root, output, cache, restore_previous=True)
            calls = []
            self.setup_host(stack, 'macos-arm64', '0.16.0', calls=calls)
            player_build.update(root, output, cache)
            before = self.player_files(output)
            events = []
            player_build.update(root, output, cache, restore_previous=True, events=events.append)
            self.assertEqual(len(calls), 1)
            self.assertEqual(updating.app_version(output / 'MAG.app', 'macos-arm64'), '0.15.0')
            self.assertEqual(updating.app_version(build / 'previous/MAG.app', 'macos-arm64'), '0.16.0')
            self.assertTrue(events[-1]['restored'])
            self.assertEqual(installs.entry(cache, output)['version'], '0.15.0')
            player_build.update(root, output, cache, restore_previous=True)
            self.assertEqual(updating.app_version(output / 'MAG.app', 'macos-arm64'), '0.16.0')
            self.assertEqual(self.player_files(output), before)


class SupervisorCheckTests(UpdateFixture, unittest.TestCase):
    def test_the_new_supervisors_own_check_runs_and_its_failure_rolls_back(self):
        import subprocess as processes
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp)
            self.setup_host(stack, 'macos-arm64', '0.16.0')
            stack.enter_context(patch('mag_installer.native_package.package',
                                      side_effect=self.packager('0.16.0', supervisor=b'native supervisor')))
            calls = []
            def run(argv, **kwargs):
                calls.append((argv, kwargs))
                return processes.CompletedProcess(argv, 3, b'', b'MAG could not start: Local input identity changed')
            with patch.object(updating.subprocess, 'run', side_effect=run), patch.dict(os.environ, {'MAG_SKIP_SETUP': '1'}):
                with self.assertRaisesRegex(InstallerError, 'failed its own check .*identity changed'):
                    player_build.update(root, output, cache)
            self.assertEqual(calls[0][0], [str(output / 'MAG.app/Contents/MacOS/MAG'), '--mag-verify-install'])
            self.assertNotIn('MAG_SKIP_SETUP', calls[0][1]['env'])
            self.assertEqual(updating.app_version(output / 'MAG.app', 'macos-arm64'), '0.15.0')
            with patch.object(updating.subprocess, 'run', return_value=processes.CompletedProcess([], 0, b'MAG install verified', b'')):
                player_build.update(root, output, cache)
            self.assertEqual(updating.app_version(output / 'MAG.app', 'macos-arm64'), '0.16.0')

    @unittest.skipIf(os.name == 'nt', 'a POSIX script stands in for the supervisor')
    def test_a_real_supervisor_program_is_run_from_the_app(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp).resolve() / 'MAG'; (output / 'game/PS3_GAME').mkdir(parents=True)
            script = b'#!/bin/sh\n[ "$1" = --mag-verify-install ] && [ -z "$MAG_PLAYER_SETUP" ] && echo verified && exit 0\necho "wrong $1" >&2; exit 9\n'
            app = make_app(output / 'MAG', 'linux-x86_64', '1.0.0', supervisor=script)
            with patch.dict(os.environ, {'MAG_PLAYER_SETUP': '1'}):
                self.assertTrue(updating.supervisor_check(app, 'linux-x86_64'))
            updating.supervisor_path(app, 'linux-x86_64').write_bytes(b'#!/bin/sh\necho "bad identity" >&2; exit 1\n')
            with self.assertRaisesRegex(InstallerError, 'bad identity'):
                updating.supervisor_check(app, 'linux-x86_64')
            self.assertFalse(updating.supervisor_check(make_app(output / 'Old', 'linux-x86_64', '0.9.0'), 'linux-x86_64'))


class RememberedInputTests(UpdateFixture, unittest.TestCase):
    def test_a_build_remembers_its_inputs_options_and_a_firmware_copy(self):
        with tempfile.TemporaryDirectory() as temp:
            root, source, output, cache = self.installed(temp, voice=True)
            entry = installs.entry(cache, output)
            self.assertEqual((entry['game_folder'], entry['firmware'], entry['version'], entry['firmware_copy']),
                             (str(source), str(source / 'firmware/libsre.prx'), '0.15.0', True))
            self.assertGreater(entry['peak_build_bytes'], 0)
            self.assertIn('build', entry['stage_seconds'])
            self.assertEqual((cache / installs.FIRMWARE_COPY).read_bytes(), (source / 'firmware/libsre.prx').read_bytes())
            if os.name != 'nt':
                self.assertEqual((cache / installs.FIRMWARE_COPY).stat().st_mode & 0o777, 0o600)
            options = updating.app_options(output / 'MAG.app', 'macos-arm64')
            self.assertEqual(options, {'voice': True, 'game_controls': True, 'x86_level': None})
            # Nothing in the MAG folder names the game folder or the cache.
            for path in output.rglob('*'):
                if path.is_file() and path.suffix == '.json':
                    self.assertNotIn(str(source), path.read_text()); self.assertNotIn(str(cache), path.read_text())

    def test_an_update_keeps_the_options_the_app_was_built_with(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp, voice=True)
            from mag_installer import voice_option
            voice_option.remember(cache, False)  # another MAG folder was built without voice since
            calls = []
            self.setup_host(stack, 'macos-arm64', '0.16.0', calls=calls)
            with patch.dict(os.environ, {'MAG_VOICE': '', 'MAG_GAME_CONTROLS': '', 'MAG_X86_LEVEL': ''}):
                player_build.update(root, output, cache)
            self.assertEqual(calls[-1]['build_options']['voice'], True)
            self.assertIn('opus', calls[-1])
            self.assertFalse(voice_option.remembered(cache))  # the preference itself is unchanged
            with patch.dict(os.environ, {'MAG_VOICE': '', 'MAG_GAME_CONTROLS': '', 'MAG_X86_LEVEL': ''}):
                player_build.update(root, output, cache, voice=False)  # an explicit choice wins
            self.assertEqual(calls[-1]['build_options']['voice'], False)

    def test_moved_inputs_fall_back_to_the_mag_folder_and_the_firmware_copy(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp)
            shutil.rmtree(source)  # the player moved or deleted the game folder and the firmware file
            self.setup_host(stack, 'macos-arm64', '0.16.0')
            stack.enter_context(patch('mag_installer.rpcs3_detect.detect', side_effect=AssertionError('not needed')))
            events = []
            player_build.update(root, output, cache, events=events.append)
            chosen = {event['input']: event['path'] for event in events if event['event'] == 'update-input'}
            self.assertEqual(chosen, {'game': str(output / 'game'), 'firmware': str(cache / installs.FIRMWARE_COPY)})
            self.assertEqual(updating.app_version(output / 'MAG.app', 'macos-arm64'), '0.16.0')
            self.assertTrue((output / 'game/PS3_GAME/USRDIR/EBOOT.elf').is_file())

    def test_rpcs3_is_asked_last_and_missing_inputs_change_nothing(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp)
            elsewhere = root / 'rpcs3-copy'; shutil.copytree(source, elsewhere)
            shutil.rmtree(source); (cache / installs.FIRMWARE_COPY).unlink()
            self.setup_host(stack, 'macos-arm64', '0.16.0')
            before = digest_tree(output)
            survey = stack.enter_context(patch('mag_installer.input_guide.survey', return_value=([], None, None, None, None)))
            stack.enter_context(patch('mag_installer.rpcs3_detect.detect', return_value=object()))
            with self.assertRaisesRegex(InstallerError, 'firmware file'):
                player_build.update(root, output, cache)
            self.assertEqual(digest_tree(output), before)
            survey.return_value = ([], None, None, elsewhere, elsewhere / 'firmware/libsre.prx')
            events = []
            player_build.update(root, output, cache, events=events.append)
            chosen = {event['input']: event['path'] for event in events if event['event'] == 'update-input'}
            self.assertEqual(chosen['firmware'], str(elsewhere / 'firmware/libsre.prx'))
            self.assertEqual(chosen['game'], str(output / 'game'))
            # With the MAG folder's game files changed and nothing remembered, the player must choose.
            (output / 'game/PS3_GAME/USRDIR/EBOOT.elf').unlink()
            (output / 'game/PS3_GAME/USRDIR/EBOOT.elf').write_bytes(b'SCE\x00renamed, still encrypted')
            survey.return_value = ([], None, None, None, None)
            installs.record(cache, output, version='0.16.0')
            with self.assertRaisesRegex(InstallerError, 'Choose your MAG game folder'):
                player_build.update(root, output, cache)


class UpdateRefusalTests(UpdateFixture, unittest.TestCase):
    def test_recovery_refuses_while_mag_runs_from_the_folder(self):
        for step in ('stage', 'verify', 'keep'):
            with self.subTest(step=step), tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
                root, source, output, cache = self.installed(temp)
                self.setup_host(stack, 'macos-arm64', '0.16.0')
                self.interrupt_update(root, output, cache, step)
                (output / updating.SESSION_LOCK).touch()
                before = digest_tree(root)
                with self.active_session(output):
                    with self.assertRaisesRegex(InstallerError, 'MAG is running'):
                        player_build.update(root, output, cache)
                # Windows byte locks also block reads; inspect the unchanged tree after release.
                self.assertEqual(digest_tree(root), before)
                (output / updating.SESSION_LOCK).unlink()
                # Older supervisors have no session lock; their executable paths still block recovery.
                engine = output / 'MAG.app/Contents/MacOS/MagEngine'
                before = digest_tree(root)
                with patch.object(platforms, 'running_executables', return_value=[os.path.realpath(engine)]):
                    with self.assertRaisesRegex(InstallerError, 'MAG is running'):
                        player_build.update(root, output, cache)
                self.assertEqual(digest_tree(root), before)
                player_build.update(root, output, cache)
                self.assertEqual(updating.app_version(output / 'MAG.app', 'macos-arm64'), '0.16.0')

    def test_recovery_holds_the_session_lock_through_the_swap(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp)
            self.setup_host(stack, 'macos-arm64', '0.16.0')
            self.interrupt_update(root, output, cache)
            lock = output / updating.SESSION_LOCK
            lock.touch()
            checked = []
            def check_lock(step):
                checked.append(step)
                self.assertFalse(platforms.lock_is_free(lock), f'recovery released the session lock at {step}')
            with patch.object(updating, '_step', side_effect=check_lock):
                player_build.update(root, output, cache)
            self.assertIn('move-in', checked)
            self.assertIn('clean', checked)
            self.assertTrue(platforms.lock_is_free(lock))

    def test_refuses_while_mag_runs_from_the_folder(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp)
            tools = self.setup_host(stack, 'macos-arm64', '0.16.0')
            tools.reset_mock()
            before = digest_tree(root)
            # The launcher holds the session lock (shared) while it runs.
            lock = output / updating.SESSION_LOCK
            lock.write_bytes(b'')
            handle = os.open(lock, os.O_RDWR)
            try:
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_SH)
                with self.assertRaisesRegex(InstallerError, 'MAG is running'):
                    player_build.update(root, output, cache)
            finally:
                os.close(handle)
            lock.unlink()
            self.assertEqual(digest_tree(root), {**before})
            # MAG built before the lock: found by its processes' paths.
            engine = output / 'MAG.app/Contents/MacOS/MagEngine'
            with patch.object(platforms, 'running_executables', return_value=[os.path.realpath(engine)]):
                with self.assertRaisesRegex(InstallerError, 'MAG is running'):
                    player_build.update(root, output, cache)
            tools.assert_not_called()
            self.assertEqual(digest_tree(root), before)
            # A free lock file is held during the update, and the update goes ahead.
            lock.write_bytes(b'')
            player_build.update(root, output, cache)
            self.assertEqual(updating.app_version(output / 'MAG.app', 'macos-arm64'), '0.16.0')

    @unittest.skipUnless(sys.platform.startswith('linux') and Path('/bin/sleep').is_file(), 'a program to run from the app folder')
    def test_a_real_process_inside_the_app_folder_is_found(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve(); output = root / 'MAG'
            app = output / 'MAG'; (app / 'bin').mkdir(parents=True)
            program = app / 'bin/sleep'; shutil.copy2('/bin/sleep', program)
            self.assertIsNone(updating.running_reason(output, 'linux-x86_64'))
            try:
                process = subprocess.Popen([str(program), '30'])
            except OSError as exc:  # a temporary folder mounted noexec
                self.skipTest(f'cannot run a program from the temporary folder: {exc}')
            try:
                for _ in range(50):
                    if updating.running_reason(output, 'linux-x86_64'):
                        break
                    import time; time.sleep(0.1)
                self.assertIn('MAG is running', updating.running_reason(output, 'linux-x86_64') or '')
            finally:
                process.kill(); process.wait()

    def test_refuses_without_disk_space_and_changes_nothing(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp)
            tools = self.setup_host(stack, 'macos-arm64', '0.16.0')
            tools.reset_mock()
            before, build_before = digest_tree(output), digest_tree(root / 'MAG-build')
            usage = shutil.disk_usage(root)
            # Without a measured peak (no record of this folder), the default applies.
            entry = installs.entry(cache, output)
            (cache / installs.INSTALLS).unlink()
            with patch.object(updating.shutil, 'disk_usage', return_value=usage._replace(free=3 * updating.GIB)):
                with self.assertRaisesRegex(InstallerError, r'needs about .* free'):
                    player_build.update(root, output, cache)
            tools.assert_not_called()
            self.assertEqual(digest_tree(output), before)
            self.assertEqual(digest_tree(root / 'MAG-build'), build_before)  # not even the build folder changed
            # The measured peak replaces the default: a small build needs little room.
            kept = {key: value for key, value in entry.items() if key not in ('output', 'recorded')}
            installs.record(cache, output, **{**kept, 'peak_build_bytes': 1024})
            with patch.object(updating.shutil, 'disk_usage', return_value=usage._replace(free=3 * updating.GIB)):
                player_build.update(root, output, cache)
            self.assertEqual(updating.app_version(output / 'MAG.app', 'macos-arm64'), '0.16.0')

    def test_unknown_files_or_a_foreign_build_folder_stop_the_update(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp)
            self.setup_host(stack, 'macos-arm64', '0.16.0')
            (output / 'notes.txt').write_text('the player\'s own file')
            before = digest_tree(root)
            with self.assertRaisesRegex(InstallerError, 'notes.txt'):
                player_build.update(root, output, cache)
            self.assertEqual(digest_tree(root), before)
            (output / 'notes.txt').unlink()
            (root / 'MAG-build/notes.txt').write_text('another file')
            with self.assertRaisesRegex(InstallerError, 'notes.txt'):
                player_build.update(root, output, cache)
            (root / 'MAG-build/notes.txt').unlink()
            with self.assertRaisesRegex(InstallerError, 'There is no MAG folder'):
                player_build.update(root, root / 'Elsewhere', cache)

    def test_any_update_on_a_drive_without_safe_renames_is_refused_before_the_build(self):
        """exFAT: the rename that never replaces a folder is not supported there."""
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp)
            tools = self.setup_host(stack, 'macos-arm64', '0.16.0'); tools.reset_mock()
            stack.enter_context(patch.object(updating, 'check_space'))
            before = digest_tree(root)
            with patch.object(updating, 'publish_directory', side_effect=InstallerError('Operation not supported')):
                with self.assertRaises(InstallerError) as refused:
                    player_build.update(root, output, cache)
            for named in ('exFAT', 'Nothing was changed', 'on another drive', 'most of an hour or more', str(output / 'home/gamedata')):
                self.assertIn(named, str(refused.exception))
            tools.assert_not_called()
            self.assertEqual(digest_tree(root), before)
            player_build.update(root, output, cache)
            self.assertEqual(updating.app_version(output / 'MAG.app', 'macos-arm64'), '0.16.0')


def update_and_die(root, host, name, step):
    """Runs in a process of its own (EarlierLayoutTests.kill_update)."""
    def die(reached):
        if reached == step:
            os.kill(os.getpid(), signal.SIGTERM if os.name == 'nt' else signal.SIGKILL)  # nt: TerminateProcess
    with EarlierLayoutTests().scene(host, name, at=root) as (root, output, cache), patch.object(updating, '_step', side_effect=die):
        player_build.update(root, output, cache)


class EarlierLayoutTests(UpdateFixture, unittest.TestCase):
    """Updating a MAG folder built by v0.5.6 or earlier, with its build files inside it."""
    def earlier(self, root, host, name):
        """What v0.5.6 left: a source tree without today's supervisor files, an app that records no
        version and reads the game from the build's workspace, and the player's files."""
        output = root / 'MAG'
        workspace = output / 'build-work/workspace'
        self.inputs(root / 'chosen')
        shutil.copytree(root / 'chosen/PS3_GAME', workspace / 'local/retail-v1.0/PS3_GAME')
        (workspace / 'src').mkdir(); (workspace / 'src/player_settings_file.cpp').write_text('synthetic 0.5.6 source')
        (workspace / '.release-please-manifest.json').write_text('{".": "0.5.6"}')
        make_app(output / name, host, None)
        runtime = updating.runtime_path(output / name, host)
        runtime.write_text(json.dumps({'schema_version': 1, 'workspace': '../build-work/workspace',
                                       'launcher': 'bin/MagRecomp', 'engine': 'bin/MagEngine'}))
        for path, text in (('home/gamedata/save.dat', 'synthetic save'), ('home/player/choice.txt', 'synthetic choice'),
                           ('logs/launch-1a2b/engine.log', 'synthetic launch log'), ('logs/attempts/1/build.json', '{}'),
                           ('launch-error.log', 'synthetic launch error'), ('build-kit/source/a.txt', 'synthetic kit'),
                           ('managed-tools/prefix/tool', 'synthetic tool')):
            (output / path).parent.mkdir(parents=True, exist_ok=True)
            (output / path).write_text(text)
        # The second view of the game that v0.5.6 linked for a chosen server (README, "MAG 0.9.0 and earlier").
        view = output / 'home/player/server/vfs/PS3_GAME'; view.mkdir(parents=True)
        os.link(workspace / 'local/retail-v1.0/PS3_GAME/PARAM.SFO', view / 'PARAM.SFO')
        (output / 'build-settings.json').write_text(json.dumps({
            'source_tree': str(output / 'build-kit/source'), 'disc_root': str(root / 'chosen/PS3_GAME'),
            'firmware': str(root / 'chosen/firmware/libsre.prx')}))
        (output / 'build.json').write_text(json.dumps({
            'schema_version': 2, 'state': 'complete', 'output': str(output), 'attempt': 1, 'managed_complete': True,
            'tools_started': True, 'app': str(output / name), 'binding': {'host': host}}))
        return output

    @contextlib.contextmanager
    def scene(self, host='macos-arm64', name='MAG.app', at=None):
        """An earlier install and a current installer, whose packager needs today's supervisor sources."""
        from mag_installer import native_package, native_package_linux, native_package_windows
        needed = {'macos-arm64': native_package, 'windows-x86_64': native_package_windows,
                  'linux-x86_64': native_package_linux}[host].SUPERVISOR_SOURCES
        self.assertIn('player_portal.h', needed)
        def native(config, work, **kwargs):
            (work / 'workspace/src').mkdir(parents=True)
            for source in needed:
                (work / 'workspace/src' / source).write_text('synthetic current source')
        fake = self.packager('0.21.0')
        def package(config, workspace, destination, **kwargs):
            for source in needed:
                native_package._ordinary(Path(workspace) / 'src' / source)
            return fake(config, workspace, destination, **kwargs)
        with tempfile.TemporaryDirectory() if at is None else contextlib.nullcontext(at) as temp, ExitStack() as stack:
            root = Path(temp).resolve()
            output = self.earlier(root, host, name) if at is None else root / 'MAG'
            self.setup_host(stack, host, '0.21.0', native=native)
            stack.enter_context(patch('mag_installer.native_package.package', side_effect=package))
            # Capacity refusal has its own tests; a developer's free disk must not decide this one.
            stack.enter_context(patch.object(updating, 'check_space'))
            yield root, output, root / 'cache'

    def kill_update(self, root, host, name, step):
        """Run the update in a process of its own that is killed at a step: no handler, no cleanup."""
        result = subprocess.run([sys.executable, '-c', 'import sys, test_update; test_update.update_and_die(*sys.argv[1:])',
                                 str(root), host, name, step], capture_output=True, text=True, timeout=120,
                                env={**os.environ, 'PYTHONPATH': os.pathsep.join(filter(None, sys.path))},
                                cwd=str(Path(__file__).parent))
        self.assertEqual(result.returncode, signal.SIGTERM if os.name == 'nt' else -signal.SIGKILL, result.stderr)

    def assert_updated(self, output, name, host, before):
        root = output.parent
        self.assertEqual(updating.app_version(output / name, host), '0.21.0')
        self.assertEqual({p.name for p in output.iterdir()}, {name, 'game', 'home'})
        updating.verify_app(output / name, host, output)
        self.assertEqual(digest_tree(output / 'home'), {
            k[5:]: v for k, v in before.items() if k.startswith('home/') and not k.startswith('home/player/server')})
        self.assertTrue((output / 'game/PS3_GAME/USRDIR/EBOOT.elf').is_file())
        # The earlier MAG, its saves, logs and game data included, is whole under its new name.
        self.assertEqual(digest_tree(root / 'MAG-old'), before)
        self.assertEqual({p.name for p in (root / 'MAG-build').iterdir()}, {'build.json', 'logs'})

    def test_an_earlier_install_updates_to_the_current_version(self):
        for host, name in HOSTS:
            for start in ('update', 'build'):
                with self.subTest(host=host, start=start), self.scene(host, name) as (root, output, cache):
                    before, events = digest_tree(output), []
                    if start == 'update':  # every input remembered in the old folder
                        player_build.update(root, output, cache, events=events.append)
                    else:
                        player_build.install(root, root / 'chosen', output, cache, events=events.append)
                    self.assert_updated(output, name, host, before)
                    # What stays only in the old folder is named; the wait is announced before anything runs.
                    self.assertIn(str(root / 'MAG-old'), events[-1]['message'])
                    self.assertIn('launch logs are only there', events[-1]['message'])
                    self.assertIn('were copied', events[-1]['message']); self.assertNotIn('elete', events[-1]['message'])
                    names = [event['event'] for event in events]
                    self.assertLess(names.index('update-start'), names.index('stage-start'))
                    said = ux.format_event(events[names.index('update-start')])
                    for named in ('full build', 'most of an hour or more', '40.0 GB', str(root / 'MAG-old')):
                        self.assertIn(named, said)
                    # An ordinary MAG folder from here on.
                    shutil.rmtree(root / 'MAG-old')
                    player_build.update(root, output, cache)
                    self.assertTrue((root / 'MAG-build/previous').is_dir())
                    self.assertEqual((output / 'home/gamedata/save.dat').read_text(), 'synthetic save')

    def test_the_wizard_and_build_offer_the_update(self):
        with self.scene() as (root, output, cache):
            plan = PlayerBuildController(root, readiness=lambda r: {'ready': True}).update_plan(root, cache)
            self.assertEqual((plan['from_version'], plan['legacy']), ('0.5.6', str(root / 'MAG-old')))
            self.assertIn('0.5.6', PlayerBuildController.update_label(plan))

    def test_a_212_kit_moves_an_earlier_install_to_212(self):
        """The Windows release: an earlier retail 1.0 install needs the prepared 2.12 files first."""
        from test_v212_migration import make_pair
        with self.scene('windows-x86_64', 'MAG') as (root, output, cache), \
                patch.object(player_build, 'bundled_retail_target', return_value='retail-v2.12'):
            before = digest_tree(output)
            with self.assertRaisesRegex(InstallerError, 'Prepare 2.12'):
                player_build.update(root, output, cache)
            self.assertEqual(digest_tree(output), before); self.assertFalse((root / 'MAG-build').exists())
            def build(kit, source, destination, cache, *, _update, **options):
                self.assertEqual(options['retail_target'], 'retail-v2.12')
                status, _ = _update['prepare']({'host': 'windows-x86_64'})
                (root / 'MAG-build/package').mkdir()
                make_pair(root / 'MAG-build/package', 'windows-x86_64', '0.21.0', 'retail-v2.12')
                return _update['swap'](status)
            with patch.object(player_build, 'install', side_effect=build), patch.object(player_build, 'locate_v212_inputs'):
                player_build.update(root, output, cache, source=root / 'prepared', firmware=root / 'chosen/firmware/libsre.prx')
            self.assertEqual(updating.app_version(output / 'MAG', 'windows-x86_64'), '0.21.0')
            self.assertEqual((output / 'home/gamedata/save.dat').read_text(), 'synthetic save')
            self.assertEqual(digest_tree(root / 'MAG-old'), before)

    def test_the_old_folders_own_game_files_serve_when_the_chosen_ones_are_gone(self):
        with self.scene() as (root, output, cache):
            before = digest_tree(output)
            shutil.rmtree(root / 'chosen/PS3_GAME')
            player_build.update(root, output, cache)
            self.assert_updated(output, 'MAG.app', 'macos-arm64', before)
            shutil.rmtree(root / 'MAG-old')
            player_build.update(root, output, cache)  # from MAG/game: the folder used last time is gone

    def test_a_failure_at_any_step_leaves_the_earlier_install_as_it_was(self):
        def failing(target, name, **kwargs):
            return patch.object(target, name, side_effect=InstallerError('synthetic failure'), **kwargs)
        real_rename = updating._rename
        def second_rename(source, destination):
            if Path(source).name == 'package':
                raise InstallerError('synthetic failure')
            real_rename(source, destination)
        steps = {'tools': lambda: patch('mag_installer.managed_tools.bootstrap', side_effect=InstallerError('synthetic failure')),
                 'build': lambda: patch('mag_installer.native_build.install', side_effect=InstallerError('synthetic failure')),
                 'package': lambda: patch('mag_installer.native_package.package', side_effect=InstallerError('synthetic failure')),
                 'copy saves': lambda: patch.object(player_build.shutil, 'copyfileobj', side_effect=OSError(5, 'synthetic failure')),
                 'check': lambda: failing(updating, 'verify_app'), 'own check': lambda: failing(updating, 'supervisor_check'),
                 'first rename': lambda: failing(updating, '_rename'),
                 'second rename': lambda: patch.object(updating, '_rename', side_effect=second_rename)}
        for host, name in HOSTS:
            for step, fail in steps.items():
                with self.subTest(host=host, step=step), self.scene(host, name) as (root, output, cache):
                    before = digest_tree(output)
                    with fail(), self.assertRaisesRegex((InstallerError, OSError), 'synthetic failure'):
                        player_build.update(root, output, cache)
                    self.assertEqual(digest_tree(output), before)
                    self.assertFalse((root / 'MAG-old').exists())
                    player_build.update(root, output, cache)
                    self.assert_updated(output, name, host, before)

    def test_a_kill_around_the_renames_is_recovered_by_the_next_run(self):
        for host, name in HOSTS:
            for step in ('legacy-before', 'legacy-between', 'legacy-after', 'legacy-cleaning'):
                for finish in ('update', 'build'):
                    with self.subTest(host=host, step=step, finish=finish), self.scene(host, name) as (root, output, cache):
                        before = digest_tree(output)
                        self.kill_update(root, host, name, step)
                        self.assertEqual(digest_tree(output if step == 'legacy-before' else root / 'MAG-old'), before)
                        self.assertEqual(output.exists(), step != 'legacy-between')
                        plan = player_build.update_plan(root, output, cache)  # what the wizard and CLI go by: no input asked
                        self.assertEqual(plan['output'], output)
                        if finish == 'update':
                            player_build.update(root, output, cache)
                        else:
                            player_build.install(root, root / 'chosen', output, cache)
                        self.assert_updated(output, name, host, before)

    def test_progress_made_in_the_old_folder_after_a_kill_is_kept(self):
        for step in ('legacy-between', 'legacy-after'):
            with self.subTest(step=step), self.scene() as (root, output, cache):
                self.kill_update(root, 'macos-arm64', 'MAG.app', step)
                (root / 'MAG-old' / 'home/gamedata/save.dat').write_text('later progress')
                events = []
                player_build.update(root, output, cache, events=events.append)
                self.assertEqual((output / 'home/gamedata/save.dat').read_text(), 'later progress')
                self.assertIn('did not finish', ' '.join(event.get('message', '') for event in events))

    def test_a_new_folder_damaged_by_a_power_loss_is_not_kept(self):
        for damaged in ('home/gamedata/save.dat', 'MAG.app/Contents/MacOS/MagEngine'):
            with self.subTest(damaged=damaged), self.scene() as (root, output, cache):
                before = digest_tree(output)
                self.kill_update(root, 'macos-arm64', 'MAG.app', 'legacy-after')
                (output / damaged).write_bytes(b'')
                player_build.update(root, output, cache)
                self.assert_updated(output, 'MAG.app', 'macos-arm64', before)

    def test_a_new_mag_already_played_keeps_its_own_saves(self):
        with self.scene() as (root, output, cache):
            self.kill_update(root, 'macos-arm64', 'MAG.app', 'legacy-after')
            (output / 'logs/launch-3c4d').mkdir(parents=True)
            (output / 'home/gamedata/save.dat').write_text('progress in the new MAG')
            player_build.update(root, output, cache)
            self.assertEqual((output / 'home/gamedata/save.dat').read_text(), 'progress in the new MAG')
            self.assertEqual((root / 'MAG-old' / 'home/gamedata/save.dat').read_text(), 'synthetic save')

    def test_another_folder_in_the_way_stops_recovery_until_it_is_moved(self):
        with self.scene() as (root, output, cache):
            before = digest_tree(output)
            self.kill_update(root, 'macos-arm64', 'MAG.app', 'legacy-between')
            (output / 'stray').mkdir(parents=True)
            for run in (player_build.update, lambda *where: player_build.install(root, root / 'chosen', *where[1:]),
                        lambda *where: player_build.install(root, root / 'chosen', *where[1:], retry=True)):
                with self.assertRaisesRegex(InstallerError, 'MAG-old, whole.*Move that aside'):
                    run(root, output, cache)
            shutil.rmtree(output)
            player_build.update(root, output, cache)
            self.assert_updated(output, 'MAG.app', 'macos-arm64', before)

    def test_recovery_waits_for_another_installer(self):
        from mag_installer.pipeline import _exclusive_lock
        with self.scene() as (root, output, cache):
            self.kill_update(root, 'macos-arm64', 'MAG.app', 'legacy-between')
            with _exclusive_lock(root / '.MAG.player-lock', True, reclaim=True), self.assertRaises(InstallerError):
                player_build.update(root, output, cache)
            self.assertFalse(output.exists())
            self.assertTrue((root / 'MAG-old').is_dir())

    def test_a_session_played_during_the_checks_is_copied_too(self):
        with self.scene() as (root, output, cache):
            real = player_build._copy_home
            sessions = ['played meanwhile']
            def copy(home, destination, token):
                real(home, destination, token)
                if sessions:
                    (output / 'home/gamedata/save.dat').write_text(sessions.pop())
            with patch.object(player_build, '_copy_home', side_effect=copy):
                player_build.update(root, output, cache)
            self.assertEqual((output / 'home/gamedata/save.dat').read_text(), 'played meanwhile')

    def test_a_copy_that_differs_is_never_used(self):
        with self.scene() as (root, output, cache):
            before = digest_tree(output)
            with patch.object(player_build.shutil, 'copyfileobj', side_effect=lambda source, target, size: target.write(b'short')):
                with self.assertRaisesRegex(InstallerError, 'could not be copied completely'):
                    player_build.update(root, output, cache)
            self.assertEqual(digest_tree(output), before)
            self.assertFalse((root / 'MAG-old').exists())

    def test_a_drive_without_safe_renames_is_refused_before_the_build(self):
        """exFAT: the rename that never replaces a folder is not supported there."""
        with self.scene() as (root, output, cache):
            before, events = digest_tree(root), []
            with patch.object(updating, 'publish_directory', side_effect=InstallerError('Operation not supported')):
                with self.assertRaisesRegex(InstallerError, '(?s)exFAT.*new folder on another drive.*keeps working.*gamedata'):
                    player_build.update(root, output, cache, events=events.append)
            self.assertNotIn('acquire', [event.get('stage') for event in events])
            after = digest_tree(root)
            self.assertEqual({k: v for k, v in after.items() if not k.startswith('cache')}, before)

    def test_saves_of_the_first_versions_are_named_not_claimed(self):
        """v0.1 to v0.3 kept each launch's saves in its own log folder."""
        with self.scene() as (root, output, cache):
            shutil.rmtree(output / 'home')
            (output / 'logs/launch-1a2b/gamedata').mkdir()
            (output / 'logs/launch-1a2b/gamedata/old.dat').write_text('synthetic early save')
            events = []
            player_build.update(root, output, cache, events=events.append)
            kept = root / 'MAG-old/logs/launch-1a2b/gamedata'
            self.assertTrue((kept / 'old.dat').is_file())
            started = next(event['message'] for event in events if event['event'] == 'update-start')
            for said in (started, events[-1]['message']):
                self.assertIn(str(kept), said); self.assertIn('not copied', said)
                self.assertIn('no saves in its home folder', said)
                self.assertNotIn('were copied', said)

    def test_saves_that_cannot_be_brought_over_are_refused_before_the_build(self):
        with self.scene() as (root, output, cache):
            before = digest_tree(output)
            real = Path.open
            def held(path, *args, **kwargs):
                if path.name == 'save.dat':
                    raise PermissionError(13, 'synthetic: in use', str(path))
                return real(path, *args, **kwargs)
            with patch.object(Path, 'open', held), self.assertRaisesRegex(InstallerError, r'save\.dat \(synthetic: in use\)'):
                player_build.update(root, output, cache)
            self.assertEqual(digest_tree(output), before)
            self.assertFalse((root / 'MAG-build').exists())

    @unittest.skipIf(os.name == 'nt', 'links need a privilege on Windows')
    def test_a_linked_home_is_refused_with_what_to_do(self):
        with self.scene() as (root, output, cache):
            (output / 'home').rename(root / 'elsewhere'); (output / 'home').symlink_to(root / 'elsewhere')
            with self.assertRaisesRegex(InstallerError, 'home is a link.*Put the folder it points to in its place'):
                player_build.update(root, output, cache)
            self.assertFalse((root / 'MAG-build').exists())

    def test_an_install_from_another_system_is_refused(self):
        with self.scene() as (root, output, cache):
            journal = json.loads((output / 'build.json').read_text()); journal['binding']['host'] = 'linux-x86_64'
            (output / 'build.json').write_text(json.dumps(journal))
            with self.assertRaisesRegex(InstallerError, 'was built for'):
                player_build.update(root, output, cache)
            self.assertFalse((root / 'MAG-build').exists())

    def test_the_space_check_counts_the_copy_of_the_saves(self):
        with self.scene() as (root, output, cache), patch.object(updating, 'check_space') as check:
            (output / 'home/gamedata/large.dat').write_bytes(b'x' * 1000000)
            (output / 'home/player/server/vfs/PS3_GAME/view.dat').write_bytes(b'x' * 5000000)
            player_build.update(root, output, cache)
            for call in check.call_args_list:
                self.assertGreater(call.args[2], 1000000)
                self.assertLess(call.args[2], 2000000)

    def test_the_command_line_needs_no_game_folder_after_an_interruption(self):
        from mag_installer import __main__ as cli
        for step in ('legacy-between', 'legacy-after'):
            with self.subTest(step=step), self.scene() as (root, output, cache):
                before = digest_tree(output)
                self.kill_update(root, 'macos-arm64', 'MAG.app', step)
                with patch.object(cli, 'ROOT', root), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.main(['build', '--output', str(output), '--cache', str(cache)]), 0)
                self.assert_updated(output, 'MAG.app', 'macos-arm64', before)

    def test_the_players_settings_and_account_link_are_not_touched(self):
        """They live in the player's own configuration folder, which old and new MAG share."""
        with self.scene('linux-x86_64', 'MAG') as (root, output, cache):
            config = root / 'config/MAG'; config.mkdir(parents=True)
            for name in ('settings.json', 'controls.json', 'portal-link.json'):
                (config / name).write_text('synthetic ' + name)
            before = digest_tree(config)
            with patch.dict(os.environ, {'XDG_CONFIG_HOME': str(root / 'config'), 'APPDATA': str(root / 'config')}):
                player_build.update(root, output, cache)
            self.assertEqual(digest_tree(config), before)

    def test_an_old_folder_that_appears_during_the_build_is_never_replaced(self):
        for host, name in HOSTS:
            for content in ('empty', 'an earlier update'):
                with self.subTest(host=host, content=content), self.scene(host, name) as (root, output, cache):
                    before = digest_tree(output)
                    def appear(*args):
                        (root / 'MAG-old').mkdir()
                        if content != 'empty':
                            (root / 'MAG-old/save.dat').write_text(content)
                    with patch.object(updating, 'supervisor_check', side_effect=appear), \
                            self.assertRaisesRegex(InstallerError, 'MAG-old.*unchanged'):
                        player_build.update(root, output, cache)
                    self.assertEqual(digest_tree(output), before)
                    self.assertEqual({p.name for p in (root / 'MAG-old').iterdir()}, set() if content == 'empty' else {'save.dat'})
                    # And neither is it by the next run, which refuses before it builds.
                    with self.assertRaisesRegex(InstallerError, 'MAG-old, which already exists'):
                        player_build.update(root, output, cache)
                    self.assertEqual(digest_tree(output), before)

    def test_too_little_space_is_said_before_anything_starts(self):
        real = updating.check_space
        for host, name in HOSTS:
            with self.subTest(host=host), self.scene(host, name) as (root, output, cache):
                before, events = digest_tree(output), []
                usage = shutil.disk_usage(root)
                with patch.object(updating, 'check_space', real), \
                        patch.object(updating.shutil, 'disk_usage', return_value=usage._replace(free=3 * updating.GIB)), \
                        self.assertRaisesRegex(InstallerError, r'needs about 42\.0 GB free .*3\.0 GB free now.*MAG was not changed'):
                    player_build.update(root, output, cache, events=events.append)
                self.assertEqual(digest_tree(output), before)
                self.assertFalse((root / 'MAG-build').exists())
                self.assertNotIn('acquire', [event.get('stage') for event in events])

    def test_a_mag_started_during_the_update_stops_it(self):
        with self.scene('windows-x86_64', 'MAG') as (root, output, cache):
            before = digest_tree(output)
            with patch.object(updating, 'running_reason', side_effect=[None, None, 'MAG is running. Close MAG.']), \
                    self.assertRaisesRegex(InstallerError, 'MAG is running'):
                player_build.update(root, output, cache)
            self.assertEqual(digest_tree(output), before)
            self.assertFalse((root / 'MAG-old').exists())

    def test_a_rename_back_that_fails_too_is_finished_by_the_next_run(self):
        for host, name in HOSTS:
            with self.subTest(host=host), self.scene(host, name) as (root, output, cache):
                before, real = digest_tree(output), updating._rename
                def held(source, destination):
                    if Path(destination) == output:
                        raise InstallerError('synthetic file in use')
                    real(source, destination)
                with patch.object(updating, '_rename', side_effect=held), \
                        self.assertRaisesRegex(InstallerError, 'Nothing is lost.*MAG-old.*puts it back first'):
                    player_build.update(root, output, cache)
                self.assertEqual(digest_tree(root / 'MAG-old'), before)
                player_build.update(root, output, cache)
                self.assert_updated(output, name, host, before)

    @unittest.skipUnless(os.name == 'nt', 'Windows refuses to rename a folder holding an open file')
    def test_windows_file_held_open_fails_cleanly(self):
        with self.scene('windows-x86_64', 'MAG') as (root, output, cache):
            before = digest_tree(output)
            with open(output / 'build-kit/source/a.txt', 'rb'):  # the old folder: a game, launcher or scanner
                with self.assertRaisesRegex(InstallerError, 'unchanged. Close MAG and any program'):
                    player_build.update(root, output, cache)
                self.assertEqual(digest_tree(output), before)
                self.assertFalse((root / 'MAG-old').exists())
            held = []
            real = updating.supervisor_check
            def hold(app, host):
                held.append(open(updating.supervisor_path(app, host), 'rb'))  # the new folder: a scanner
                return real(app, host)
            try:
                with patch.object(updating, 'supervisor_check', side_effect=hold), \
                        self.assertRaisesRegex(InstallerError, 'unchanged. Close MAG and any program'):
                    player_build.update(root, output, cache)
            finally:
                for handle in held:
                    handle.close()
            self.assertEqual(digest_tree(output), before)
            self.assertFalse((root / 'MAG-old').exists())
            player_build.update(root, output, cache)
            self.assert_updated(output, 'MAG', 'windows-x86_64', before)

    @unittest.skipUnless(os.environ.get('MAG_INSTALLER_WINDOW_TESTS') == '1',
                         'opens an installer window; set MAG_INSTALLER_WINDOW_TESTS=1 (CI does)')
    def test_the_wizard_asks_before_the_full_build(self):
        import tkinter as tk
        from tkinter import messagebox
        from mag_installer import gui
        from mag_installer.rpcs3_detect import Detection
        with self.scene('linux-x86_64', 'MAG') as (root, output, cache):
            controller = PlayerBuildController(root, readiness=lambda _root: {'ready': True}, detector=lambda: Detection('linux'))
            window = tk.Tk()
            try:
                with patch.object(gui.ux, 'default_cache', return_value=cache), patch.object(controller, 'start') as start, \
                        patch.object(messagebox, 'askyesno', return_value=False) as ask:
                    widgets = gui.open_window(window, root, controller=controller)
                    widgets['parent'].set(str(root))
                    widgets['build'].configure(state='normal')
                    widgets['build'].invoke()
                    self.assertIn('most of an hour or more', ask.call_args.args[1])
                    start.assert_not_called()
                    ask.return_value = True
                    widgets['build'].invoke()
                    self.assertTrue(start.call_args.kwargs['update'])
            finally:
                window.destroy()

    def test_what_the_update_cannot_replace_is_refused_unchanged(self):
        with self.scene() as (root, output, cache):
            (output / 'notes.txt').write_text('the player\'s own file')
            before = digest_tree(output)
            with self.assertRaisesRegex(InstallerError, 'notes.txt'):
                player_build.update(root, output, cache)
            self.assertEqual(digest_tree(output), before)
            (output / 'notes.txt').unlink()
            (root / 'MAG-old').mkdir()
            with self.assertRaisesRegex(InstallerError, 'MAG-old, which already exists'):
                player_build.update(root, output, cache)
            (root / 'MAG-old').rmdir()
            with patch('mag_installer.platforms.running_executables', return_value=[str(output / 'MAG.app/Contents/MacOS/MAG')]):
                with self.assertRaisesRegex(InstallerError, 'MAG is running'):
                    player_build.update(root, output, cache)
            self.assertFalse((root / 'MAG-build').exists())


@unittest.skipIf(os.name == 'nt', 'POSIX modes')
class PosixPermissionTests(UpdateFixture, unittest.TestCase):
    def test_the_new_app_gets_the_previous_app_folders_mode(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp)
            (output / 'MAG.app').chmod(0o750)
            self.setup_host(stack, 'macos-arm64', '0.16.0')
            player_build.update(root, output, cache)
            self.assertEqual((output / 'MAG.app').stat().st_mode & 0o777, 0o750)


@unittest.skipUnless(os.name == 'nt', 'Windows folder permissions')
class WindowsPermissionTests(UpdateFixture, unittest.TestCase):
    def installed_in_profile(self):
        # Like the player's own profile folder: tempfile.mkdtemp would itself be protected.
        import secrets
        parent = (Path(tempfile.gettempdir()) / ('mag-update-acl-' + secrets.token_hex(6))).resolve()
        parent.mkdir()
        self.addCleanup(shutil.rmtree, parent, ignore_errors=True)
        root, source, output, cache = self.installed(parent, host='windows-x86_64')
        app = output / 'MAG'
        # The player's own explicit full-access entry, as the manual fix added it.
        sid = platforms.current_user_sid()
        flags, aces = platforms.dacl_parts(platforms.folder_dacl(app))
        explicit = ''.join(f'({ace})' for ace in aces if 'ID' not in ace.split(';')[1])
        platforms.apply_explicit_dacl(app, f'D:{flags}{explicit}(A;OICI;FA;;;{sid})')
        return root, output, cache, app, sid

    def test_the_new_app_keeps_the_previous_app_folders_permissions(self):
        root, output, cache, app, sid = self.installed_in_profile()
        before = platforms.explicit_dacl(platforms.folder_dacl(app))
        folder = platforms.dacl_parts(platforms.folder_dacl(output))
        names = {sid} | ({'LA'} if sid.endswith('-500') else set())  # SDDL names the built-in Administrator LA
        self.assertTrue(any(ace.split(';')[5] in names for ace in before[1]), before)
        with ExitStack() as stack:
            self.setup_host(stack, 'windows-x86_64', '0.16.0')
            player_build.update(root, output, cache)
        self.assertEqual(updating.app_version(app, 'windows-x86_64'), '0.16.0')
        self.assertEqual(platforms.explicit_dacl(platforms.folder_dacl(app)), before)
        self.assertEqual(platforms.dacl_parts(platforms.folder_dacl(output)), folder)
        for path in [app, *app.rglob('*')]:
            self.assertTrue(platforms.grants_full_control(platforms.dacl_parts(platforms.folder_dacl(path))[1], sid), path)

    def test_a_permission_mismatch_rolls_the_update_back(self):
        root, output, cache, app, sid = self.installed_in_profile()
        before = platforms.explicit_dacl(platforms.folder_dacl(app))
        with ExitStack() as stack:
            self.setup_host(stack, 'windows-x86_64', '0.16.0')
            stack.enter_context(patch.object(platforms, 'apply_explicit_dacl'))  # the entries are not copied
            with self.assertRaisesRegex(InstallerError, 'permissions differ'):
                player_build.update(root, output, cache)
        self.assertEqual(updating.app_version(app, 'windows-x86_64'), '0.15.0')
        self.assertEqual(platforms.explicit_dacl(platforms.folder_dacl(app)), before)


class EntryPointTests(UpdateFixture, unittest.TestCase):
    def test_build_on_an_existing_mag_folder_updates_it(self):
        from mag_installer import __main__ as cli
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp)
            calls = []
            stack.enter_context(patch.object(player_build, '_manifest', return_value={'host': 'macos-arm64', 'kit': {}}))
            update = stack.enter_context(patch.object(player_build, 'update', side_effect=lambda *a, **k: calls.append((a, k))))
            install = stack.enter_context(patch.object(player_build, 'install'))
            stack.enter_context(contextlib.redirect_stdout(open(os.devnull, 'w')))
            self.assertEqual(cli.main(['build', '--output', str(output), '--cache', str(cache), '--json']), 0)
            install.assert_not_called()
            self.assertEqual((calls[-1][0][1], calls[-1][1]['source']), (output, None))
            self.assertEqual(cli.main(['update', '--output', str(output), '--cache', str(cache), '--restore-previous', '--json']), 0)
            self.assertTrue(calls[-1][1]['restore_previous'])
            # A new folder still builds, and needs the game folder.
            self.assertEqual(cli.main(['build', '--output', str(root / 'New'), '--cache', str(cache), '--json']), 2)
            self.assertEqual(cli.main(['build', '--output', str(root / 'New'), '--source', str(source), '--json']), 0)
            install.assert_called_once()

    def test_wizard_offers_update_mag_for_an_existing_folder(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root, source, output, cache = self.installed(temp)
            stack.enter_context(patch.object(player_build, '_manifest', return_value={'host': 'macos-arm64', 'kit': {}}))
            calls = []
            controller = PlayerBuildController(root, readiness=lambda r: {'ready': True},
                                               updater=lambda *a, **k: calls.append((a, k)) or a[1])
            plan = controller.update_plan(root, cache)
            self.assertEqual((plan['from_version'], plan['remembered']['game_folder']), ('0.15.0', str(source)))
            self.assertEqual(controller.update_label(plan), 'Update MAG (0.15.0 → this version)')
            self.assertEqual(controller.update_label({'from_version': None, 'to_version': '0.16.0'}),
                             'Update MAG (an earlier MAG → 0.16.0)')
            self.assertIsNone(controller.update_plan(root / 'nowhere', cache))
            # No "Output already exists": the folder is updated, with empty fields meaning "as last time".
            controller.start('', root, cache, update=True)
            controller.worker.join(2); controller.poll()
            self.assertEqual(controller.state, 'complete')
            self.assertEqual((calls[0][0][1], calls[0][1]['source'], calls[0][1]['firmware']), (output, None, None))
            with self.assertRaisesRegex(InstallerError, 'Output already exists'):
                controller.start(source, root, cache)


class HelperTests(unittest.TestCase):
    def test_explicit_dacl_ignores_inherited_entries_and_auto_inherit_flags(self):
        self.assertEqual(platforms.explicit_dacl('D:AI(A;OICIID;FA;;;SY)(A;OICI;FA;;;S-1-5-21-1)'),
                         (False, ['A;OICI;FA;;;S-1-5-21-1']))
        self.assertEqual(platforms.explicit_dacl('D:(A;OICI;FA;;;S-1-5-21-1)(A;OICIID;FA;;;BA)'),
                         platforms.explicit_dacl('D:AI(A;OICI;FA;;;S-1-5-21-1)'))
        self.assertEqual(platforms.explicit_dacl('D:PAI(A;OICI;FA;;;SY)'), (True, ['A;OICI;FA;;;SY']))

    def test_the_self_check_reads_receipts_launcher_and_game_identities(self):
        for host, name in HOSTS:
            with self.subTest(host=host), tempfile.TemporaryDirectory() as temp:
                output = Path(temp).resolve() / 'MAG'
                elf = output / 'game/PS3_GAME/USRDIR/EBOOT.elf'; elf.parent.mkdir(parents=True); elf.write_bytes(b'\x7fELF one')
                app = make_app(output / name, host, '1.0.0')
                updating.verify_app(app, host, output)
                elf.write_bytes(b'\x7fELF two')
                with self.assertRaisesRegex(InstallerError, 'not the ones'):
                    updating.verify_app(app, host, output)
                elf.write_bytes(b'\x7fELF one')
                updating.receipts_folder(app, host).joinpath('engine.json').write_text('{"binary_sha256": "0"}')
                with self.assertRaisesRegex(InstallerError, 'engine does not match'):
                    updating.verify_app(app, host, output)
                updating.supervisor_path(app, host).unlink()
                with self.assertRaisesRegex(InstallerError, 'launcher'):
                    updating.verify_app(app, host, output)

    def test_same_tree_compares_names_and_contents(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root / 'a/sub').mkdir(parents=True); (root / 'a/sub/f').write_bytes(b'one')
            link_tree(root / 'a', root / 'linked', Cancellation())
            shutil.copytree(root / 'a', root / 'copied')
            self.assertTrue(updating.same_tree(root / 'a', root / 'linked'))
            self.assertTrue(updating.same_tree(root / 'a', root / 'copied'))
            (root / 'copied/sub/f').write_bytes(b'two')
            self.assertFalse(updating.same_tree(root / 'a', root / 'copied'))
            (root / 'linked/extra').write_bytes(b'')
            self.assertFalse(updating.same_tree(root / 'a', root / 'linked'))

    def test_a_damaged_firmware_copy_is_deleted_and_records_tolerate_damage(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp) / 'cache'; firmware = Path(temp) / 'libsre.prx'; firmware.write_bytes(b'\x7fELFfirmware')
            digest = hashlib.sha256(firmware.read_bytes()).hexdigest()
            self.assertFalse(installs.keep_firmware(cache, firmware, '0' * 64))  # a mismatch keeps nothing
            self.assertFalse((cache / installs.FIRMWARE_COPY).exists())
            self.assertTrue(installs.keep_firmware(cache, firmware, digest))
            reviewed = {'firmware': [{'sha256': digest}]}
            self.assertEqual(installs.firmware_copy(cache, reviewed), cache / installs.FIRMWARE_COPY)
            (cache / installs.FIRMWARE_COPY).write_bytes(b'changed')
            self.assertIsNone(installs.firmware_copy(cache, reviewed))
            self.assertFalse((cache / installs.FIRMWARE_COPY).exists())
            (cache / installs.INSTALLS).write_text('{not json')
            self.assertEqual(installs.read(cache), {})
            installs.record(cache, Path(temp) / 'MAG', version='1.0.0')
            self.assertEqual(installs.entry(cache, Path(temp) / 'MAG')['version'], '1.0.0')

    def test_build_options_are_checked_in_the_recipe(self):
        from mag_installer.native_recipe import _object
        self.assertIsNone(_object({'voice': True}, set(), {'voice', 'game_controls', 'x86_level'}, 'build_options'))


if __name__ == '__main__':
    unittest.main()
