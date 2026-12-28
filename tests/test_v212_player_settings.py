"""Retail 2.12 player settings use the installed HDD archive, over synthetic inputs."""
import ast
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest

from tests import test_player_settings_portable as portable
from tools import psarc

ARCHIVE = Path('game/BCUS98110/USRDIR/tpps.psarc.sdat')


class EdgeSmoothingWiringTests(unittest.TestCase):
    def test_engine_definition(self):
        cmake = (portable.ROOT / 'CMakeLists.txt').read_text()
        engine = cmake[cmake.index('target_sources(${PROJECT_NAME} PRIVATE src/v212_engine_hooks.cpp'):]
        self.assertRegex(engine, r'set_property\(SOURCE [^)]*\bsrc/main\.cpp\s+APPEND PROPERTY '
                                 r'COMPILE_DEFINITIONS MAG_V212_ENGINE=1\)')
        self.assertEqual(cmake.count('MAG_V212_ENGINE=1'), 1)

    def test_graphics_row_order_and_ids(self):
        # Tab order follows control creation on Win32 and row order in the SDL panel.
        win = (portable.ROOT / 'src/player_settings_win32.cpp').read_text()
        driver = (portable.ROOT / 'tests/player_settings_win32_driver.cpp').read_text()
        ids = 'IdAntiAliasing, IdEdgeSmoothing, IdFov, IdSendReports'
        for source in (win, driver):
            self.assertIn(ids, ' '.join(source.split()))
        self.assertIn('id >= IdDisplay && id <= IdFov', win)
        for host in ('macos.m', 'sdl.cpp', 'win32.cpp'):
            panel = (portable.ROOT / 'src' / ('player_settings_' + host)).read_text()
            edge = panel.index('MAG_SETTINGS_EDGE_SMOOTHING_HINT')
            fov = panel.index('MAG_SETTINGS_FOV_HINT')
            self.assertLess(edge, fov)
            self.assertLess(fov, panel.index('MAG_SETTINGS_VOICE_CHAT_HINT'))
            self.assertIn('mag_settings_fov_label(', panel)
            if host == 'sdl.cpp':
                self.assertIn('MAG_SETTINGS_FOV_HINT_SHORT', panel)

    def test_graphics_headers_packaged_together(self):
        for suffix in ('', '_windows', '_linux'):
            source = portable.ROOT / 'installer/mag_installer' / f'native_package{suffix}.py'
            module = ast.parse(source.read_text())
            sources = next(ast.literal_eval(node.value) for node in module.body
                           if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
                           and node.targets[0].id == 'SUPERVISOR_SOURCES')
            for header in ('mag_edge_smoothing.h', 'mag_field_of_view.h'):
                self.assertEqual(sources.count(header), 1, source)

    @unittest.skipUnless(portable.COMPILER, 'C++ compiler')
    def test_engine_startup(self):
        # Compile the host startup block with a synthetic loader, without the guest SDK or a window.
        main = (portable.ROOT / 'src/main.cpp').read_text()
        block = main[main.index('uint32_t entry = ppu_load_elf(argv[1]);'):main.index('if (auto start = mag_extension()->start)')]
        source = r"""
#include "mag_edge_smoothing.h"
#include <cstdlib>
int installs = 0;
namespace mag {
void install_v212_fov(const char *value) {
    if (!value || strcmp(value, "68")) std::abort();
    ++installs;
}
}
constexpr uint32_t address = 0x01620300u, ppu_vm_size = address + 1;
uint8_t vm_base[ppu_vm_size];
uint32_t ppu_load_elf(const char *name) { vm_base[address] = 1; return *name != 0; }
int start(const char **argv) {
""" + block + r"""
    return 0;
}
int main() {
    const char *args[] = {"fixture", ""};
    if (!start(args) || vm_base[address] != 1 || installs) return 1;
    args[1] = "image";
    if (start(args)) return 2;
    printf("%u %d", unsigned(vm_base[address]), installs);
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / 'startup'
            for engine, adapter in ((False, True), (True, False), (True, True)):
                flags = ['-DMAG_V212_ENGINE=1'] * engine + ['-DMAG_PLAYER_RENDER_SCALE_SUPPORTED=1'] * adapter
                subprocess.run([portable.COMPILER, '-std=c++20', '-DMAG_RETAIL_V212=1', *flags,
                                '-I' + str(portable.ROOT / 'src'), '-x', 'c++', '-', '-o', str(binary)],
                               input=source, text=True, check=True, timeout=60)
                # The setting alone, and the rendering resolution alone: the second needs the adapter.
                for name, value, applies in (('MAG_EDGE_SMOOTHING', '0', engine),
                                             ('MAG_PLAYER_RENDER_SCALE', '200', engine and adapter)):
                    env = {k: v for k, v in os.environ.items() if not k.startswith('MAG_')}
                    env.update({name: value, 'MAG_VERTICAL_FOV_DEGREES': '68'})
                    result = subprocess.run([str(binary)], env=env, capture_output=True, text=True, timeout=10)
                    self.assertEqual((result.returncode, result.stdout), (0, '%d %d' % (not applies, engine)), result.stderr)
        self.assertEqual(main.count('mag::apply_edge_smoothing('), 1)

    def test_macos_snapshot_export(self):
        # Also guard the AppKit wiring on non-Apple hosts. The macOS fixture exercises both phases.
        runtime = (portable.ROOT / 'src/player_settings_runtime.mm').read_text()
        start = runtime.index('settings=MAGSettingsLoad(snapshot,')
        launch = runtime[start:runtime.index('return 1;', start)]
        self.assertIn('mag::edge_smoothing_disabled([settings[@"edge_smoothing"] UTF8String],launcherPhase)', launch)
        self.assertIn('setenv("MAG_EDGE_SMOOTHING","0",1)', launch)
        self.assertIn('unsetenv("MAG_EDGE_SMOOTHING")', launch)


@unittest.skipUnless(portable.COMPILER, 'C++ compiler')
class V212PlayerSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        portable.PortablePlayerSettingsTests.setUpClass.__func__(cls)
        # As Windows and Linux players build it: the Vulkan renderer, with rendering scale.
        cls.binary = cls.build('driver-v212', '-DMAG_PLAYER_RENDER_SCALE_SUPPORTED=1')

    @classmethod
    def build(cls, name, *flags):
        root = cls.binary.parent
        binary = root / name
        subprocess.run([portable.COMPILER, '-std=c++20', '-Wall', '-Wextra', '-Werror',
                        '-DMAG_RETAIL_V212=1', '-DMAG_PLAYER_ARCHIVE_NO_ZLIB=1', *flags,
                        '-DMAG_PLAYER_SETTINGS_MEMBER_SHA256="%s"' % hashlib.sha256(portable.RETAIL_LIKE).hexdigest(),
                        '-I' + str(portable.ROOT / 'src'), '-I' + str(root),
                        *[str(portable.ROOT / p) for p in cls.sources], '-o', str(binary)],
                       check=True, capture_output=True, timeout=120)
        return binary

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_vertical_fov_form(self):
        path = self.binary.parent / 'fov-form.json'
        path.write_text(json.dumps({'server_address': '', 'anti_aliasing': 'fxaa', 'edge_smoothing': 'off'}))
        for before, after in ((0, 1), (1, 20), (20, 0)):
            result = subprocess.run([str(self.binary), 'fov-form', str(path), str(after)],
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), [
                f'{before} dirty=0', f'{after} dirty=1', f'{before} dirty=0', f'{after} dirty=0'])
            saved = json.loads(path.read_text())
            self.assertEqual(saved['anti_aliasing'], 'fxaa')
            self.assertEqual(saved['edge_smoothing'], 'off')
            self.assertEqual(saved.get('vertical_fov_degrees'), 55 + after if after else None)

    def test_restore_both_defaults_keeps_player_choices(self):
        path = self.binary.parent / 'restore.json'
        known = dict(schema_version=1, player_name='Rook_7', tcp_port=10471, udp_port=10472,
                     server_address='', send_reports=False, anti_aliasing='fxaa')
        path.write_text(json.dumps(dict(known, edge_smoothing='off', vertical_fov_degrees=70)))
        for option, expected in [('edge-form', dict(known, vertical_fov_degrees=70)), ('fov-form', known)]:
            subprocess.run([str(self.binary), option, str(path), '0'], check=True, capture_output=True, timeout=30)
            self.assertEqual(json.loads(path.read_text()), expected)

    def test_graphics_text(self):
        row = subprocess.check_output([str(self.binary), 'edge-row'], text=True, timeout=30)
        edge, scale = row.splitlines()
        self.assertEqual(edge, '1 Only at Native (100%) rendering. Off is faster but leaves harder edges. '
                               'Applies on the next launch.')
        self.assertEqual(scale, 'Higher is sharper but slower, and turns edge smoothing off. Applies on the next launch.')
        saved = subprocess.check_output([str(self.binary), 'saved-status'], encoding='utf-8', timeout=30)
        self.assertEqual(saved.splitlines(), ['Saved · connection and graphics apply next launch'] * 3)
        hints = subprocess.check_output([str(self.binary), 'fov-hints'], encoding='utf-8', timeout=30)
        full, short, columns = hints.splitlines()
        self.assertEqual(full, "How much you see from left to right. Wider makes distant things and your weapon "
                               "look smaller and can lower the frame rate. Aiming and scopes don't change. Applies next launch.")
        self.assertLessEqual(len(textwrap.wrap(short, int(columns))), 3)
        for hint in (edge[2:], scale):
            self.assertLessEqual(len(textwrap.wrap(hint, int(columns))), 3)
        for word in ('sides', 'weapon', 'distant', 'FPS', 'scopes', 'launch'):
            self.assertIn(word, short)

    def test_graphics_engine_snapshot(self):
        root = self.binary.parent / self._testMethodName
        root.mkdir()
        settings = root / 'settings.json'
        env = {k: v for k, v in os.environ.items() if not k.startswith(('MAG_', 'PS3'))}
        env.update(MAG_PLAYER_SETTINGS_PATH=str(settings), MAG_PLAYER_OVERLAY_ROOT=str(root / 'owned'))

        def prepare(**phase):
            result = subprocess.run([str(self.binary), 'prepare'], env={**env, **phase},
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            values = dict(line.split('=', 1) for line in result.stdout.splitlines())
            return values['MAG_EDGE_SMOOTHING'], values['MAG_VERTICAL_FOV_DEGREES']

        stale = dict(MAG_EDGE_SMOOTHING='0', MAG_VERTICAL_FOV_DEGREES='60')
        for degrees in (None, 55, 56, 65, 75):
            for smoothing in (None, 'on', 'off'):
                choice = {'server_address': ''}
                if degrees is not None:
                    choice['vertical_fov_degrees'] = degrees
                if smoothing is not None:
                    choice['edge_smoothing'] = smoothing
                settings.write_text(json.dumps(choice))
                self.assertEqual(prepare(MAG_PLAYER_SETUP='1', **stale), ('', ''))
                # Edits after setup must not affect either choice for this session.
                active = degrees is not None and degrees != 55
                off = smoothing == 'off'
                settings.write_text(json.dumps(dict(server_address='', vertical_fov_degrees=55 if active else 75,
                                                    edge_smoothing='on' if off else 'off')))
                expected = ('0' if off else '', str(degrees) if active else '')
                self.assertEqual(prepare(), expected)
                self.assertEqual(prepare(**stale), expected)

    def test_rendering_resolution_above_native_turns_edge_smoothing_off(self):
        # The game smooths a 1280x720 copy on the CPU and draws that, so both cannot apply at once.
        # The launch passes both choices on and the engine alone decides, as without a settings file.
        root = self.binary.parent / self._testMethodName
        root.mkdir()
        settings = root / 'settings.json'
        env = {k: v for k, v in os.environ.items() if not k.startswith(('MAG_', 'PS3'))}
        env.update(MAG_PLAYER_SETTINGS_PATH=str(settings), MAG_PLAYER_OVERLAY_ROOT=str(root / 'owned'))

        def prepare(binary, **phase):
            result = subprocess.run([str(binary), 'prepare'], env={**env, **phase},
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            values = dict(line.split('=', 1) for line in result.stdout.splitlines())
            return (values['MAG_PLAYER_RENDER_SCALE'], values['MAG_EDGE_SMOOTHING']), result.stderr

        def engine_byte(scale, smoothing):  # an unset variable prints as empty
            named = {'MAG_PLAYER_RENDER_SCALE': scale, 'MAG_EDGE_SMOOTHING': smoothing}
            extra = {k: v for k, v in named.items() if v}
            result = subprocess.run([str(self.binary), 'edge-byte', '1', 'last'], env={**env, **extra},
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            return int(result.stdout)

        for scale in (100, 150, 200, 300):
            for smoothing in ('on', 'off'):
                with self.subTest(scale=scale, smoothing=smoothing):
                    text = json.dumps({'server_address': '', 'render_scale': scale, 'edge_smoothing': smoothing})
                    settings.write_text(text)
                    # A leftover 1 in the environment never overrides the player's choices.
                    values, _ = prepare(self.binary, MAG_PLAYER_SETUP='1', MAG_EDGE_SMOOTHING='1')
                    self.assertEqual(values, (str(scale), ''))  # the launcher has no such pass
                    values, _ = prepare(self.binary, MAG_EDGE_SMOOTHING='1')
                    self.assertEqual(values, (str(scale), '0' if smoothing == 'off' else ''))
                    self.assertEqual(engine_byte(*values), int(scale == 100 and smoothing == 'on'))
                    self.assertEqual(settings.read_text(), text)  # the player's own choice stays
        # Without the Vulkan adapter the game renders at 100%, so it keeps its smoothing.
        plain = self.build('driver-v212-no-scale')
        settings.write_text(json.dumps({'server_address': '', 'render_scale': 200}))
        prepare(plain, MAG_PLAYER_SETUP='1')
        values, log = prepare(plain)
        self.assertEqual(values, ('', ''))
        self.assertIn('Rendering resolution 200% needs the Vulkan renderer', log)

    def test_edge_smoothing_guest_byte(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith('MAG_')}

        def check(initial, bounds, switch, expected, message):
            with self.subTest(initial=initial, bounds=bounds, switch=switch):
                extra = {} if switch is None else {'MAG_EDGE_SMOOTHING': switch}
                result = subprocess.run([str(self.binary), 'edge-byte', str(initial), bounds], env={**env, **extra},
                                        capture_output=True, text=True, timeout=30)
                self.assertEqual((result.returncode, result.stdout.strip()), (0, str(expected)), result.stderr)
                self.assertEqual(result.stderr.splitlines(), ['[mag] Edge smoothing ' + message] if message else [])

        for bounds in ('last', 'full'):
            check(1, bounds, '0', 0, 'disabled')
        for value in (0, 2, 255):
            check(value, 'last', '0', value, f'unchanged: expected 1, found {value}')
        for bounds in ('short', 'null'):
            check(1, bounds, '0', 1, 'unchanged: address outside guest memory')
        for switch in (None, '1', '00', ''):
            check(1, 'last', switch, 1, '')
            check(1, 'null', switch, 1, '')  # even the range check must be skipped

    def test_rendering_resolution_from_the_environment_alone(self):
        # MAG_PLAYER_RENDER_SCALE without a settings file (lab runs): the same rule applies.
        env = {k: v for k, v in os.environ.items() if not k.startswith('MAG_')}
        turned_off = ('[mag] Rendering resolution %s%%: turning off the game\'s edge smoothing, which would reduce '
                      'the picture to 1280x720 again')
        kept = ('[mag] Rendering resolution %s%% with MAG_EDGE_SMOOTHING=1: the game still smooths a 1280x720 copy '
                'of the world, so the world stays at that resolution')
        disabled = '[mag] Edge smoothing disabled'
        for scale in (None, '', '100', '150', '200', '300'):
            above = scale in ('150', '200', '300')
            for switch in (None, '', '0', '1'):
                with self.subTest(scale=scale, switch=switch):
                    extra = {k: v for k, v in (('MAG_PLAYER_RENDER_SCALE', scale), ('MAG_EDGE_SMOOTHING', switch)) if v is not None}
                    result = subprocess.run([str(self.binary), 'edge-byte', '1', 'last'], env={**env, **extra},
                                            capture_output=True, text=True, timeout=30)
                    if switch == '0': expected = 0, [disabled]
                    elif not above: expected = 1, []
                    elif switch == '1': expected = 1, [kept % scale]
                    else: expected = 0, [turned_off % scale, disabled]
                    self.assertEqual((result.returncode, int(result.stdout), result.stderr.splitlines()), (0, *expected))

    def test_server_name_without_an_address_ends_the_launch_with_a_note(self):
        root = self.binary.parent / self._testMethodName
        archive = root / 'hdd0' / ARCHIVE
        archive.parent.mkdir(parents=True)
        archive.write_bytes(portable.synthetic_archive(portable.RETAIL_LIKE))
        settings = root / 'settings.json'
        env = {k: v for k, v in os.environ.items() if not k.startswith(('MAG_', 'PS3'))}
        env.update(MAG_PLAYER_SETTINGS_PATH=str(settings), MAG_PLAYER_OVERLAY_ROOT=str(root / 'owned'),
                   PS3_VFS_ROOT=str(root), PS3_HDD0_ROOT=str(root / 'hdd0'), MAG_SKIP_SETUP='1', MAG_PLAYER_SETUP='1')
        note = root / 'owned/sign-in-notice.txt'
        for server, code in (('nothing.invalid', 10), ('', 0)):  # 10: the hook ends the launch, exit code 0
            settings.write_text(json.dumps(dict(server_address=server, player_name='Player212')))
            result = subprocess.run([str(self.binary), 'prepare'], env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertIn('PS3_NET_ONLINE=\n', result.stdout)
            self.assertEqual(note.exists(), bool(server))
            if server:
                self.assertIn("MAG couldn't look up the game server nothing.invalid", note.read_text())
                note.unlink()

    def test_a_moved_server_is_found_at_the_next_launch(self):
        root = self.binary.parent / self._testMethodName
        archive, owned = root / 'hdd0' / ARCHIVE, root / 'owned'
        archive.parent.mkdir(parents=True)
        archive.write_bytes(portable.synthetic_archive(portable.RETAIL_LIKE))
        marker = owned / 'server-overlay.txt'
        for answer in ('192.0.2.1', '192.0.2.2', '192.0.2.3'):
            if answer == '192.0.2.3':  # an installation from before the marker named the address
                marker.write_text(''.join(line for line in marker.read_text().splitlines(True) if not line.startswith('server_ipv4=')))
            subprocess.run([str(self.binary), 'overlay', str(root / 'hdd0'), str(owned), 'play212.example.org',
                            hashlib.sha256(portable.RETAIL_LIKE).hexdigest()], env={**os.environ, 'MAG_TEST_LOOKUP': answer},
                           check=True, capture_output=True, timeout=30)
            payload = psarc.parse((owned / 'overlay' / ARCHIVE).read_bytes())[2](1)
            self.assertIn(('MAPSServerAddr = "%s"' % answer).encode(), payload)

    def test_selected_server_rewrites_only_hdd_settings_and_reuses_them_for_engine(self):
        root = self.binary.parent / self._testMethodName
        hdd, disc, owned = root / 'hdd0', root / 'disc', root / 'owned'
        archive = hdd / ARCHIVE
        archive.parent.mkdir(parents=True)
        original = portable.synthetic_archive(portable.RETAIL_LIKE)
        archive.write_bytes(original)
        (disc / portable.ARCHIVE).parent.mkdir(parents=True)
        (disc / portable.ARCHIVE).write_bytes(b'disc settings must stay unused')
        settings = root / 'settings.json'
        settings.write_text(json.dumps(dict(server_address='127.0.0.1', player_name='Player212')))
        env = {k: v for k, v in os.environ.items() if not k.startswith(('MAG_', 'PS3'))}
        env.update(MAG_PLAYER_SETTINGS_PATH=str(settings), MAG_PLAYER_OVERLAY_ROOT=str(owned),
                   PS3_VFS_ROOT=str(disc), PS3_HDD0_ROOT=str(hdd), MAG_SKIP_SETUP='1')

        def prepare(**extra):
            result = subprocess.run([str(self.binary), 'prepare'], env={**env, **extra},
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            return dict(line.split('=', 1) for line in result.stdout.splitlines())

        values = prepare(MAG_PLAYER_SETUP='1', PS3_HDD0_OVERLAY=str(root / 'stale'))
        overlay = owned / 'server-v212/overlay'
        self.assertEqual(values['PS3_HDD0_OVERLAY'], str(overlay))
        self.assertEqual(values['PS3_HDD0_ROOT'], str(hdd))
        self.assertEqual(values['PS3_VFS_ROOT'], str(disc))
        self.assertEqual(values['PS3_VFS_OVERLAY'], '')
        self.assertEqual(values['MAG_LOCAL_ACCOUNT_NAME'], 'Player212')
        self.assertEqual(values['MAG_LOCAL_NO_TICKET'], '1')
        self.assertEqual(portable.files_under(overlay), [str(ARCHIVE)])
        payload = psarc.parse((overlay / ARCHIVE).read_bytes())[2](1)
        self.assertTrue(payload.startswith(portable.RETAIL_LIKE))
        self.assertIn(b'MAPSServerAddr = "127.0.0.1"', payload)
        # The 2.12 engine's own add-on checks keep their retail value as the final setting:
        # a pack that is not installed is not owned (docs/retail-v2.12-branch.md, "Entitlements").
        self.assertTrue(payload.rstrip().endswith(b'MAGClientNetConfig.CheckEntitlements = true'))
        self.assertNotIn(b'CheckEntitlements = false', payload)
        self.assertEqual(archive.read_bytes(), original)
        self.assertEqual((disc / portable.ARCHIVE).read_bytes(), b'disc settings must stay unused')
        inode = (overlay / ARCHIVE).stat().st_ino
        self.assertEqual(prepare()['PS3_HDD0_OVERLAY'], str(overlay))
        self.assertEqual((overlay / ARCHIVE).stat().st_ino, inode)

        # A same-server overlay from the earlier all-owned policy (CheckEntitlements = false)
        # must be rebuilt, even when its cached archive digest is internally consistent.
        legacy_payload = payload.removesuffix(b'MAGClientNetConfig.CheckEntitlements = true\n') + \
            b'MAGClientNetConfig.CheckEntitlements = false\n'
        legacy_archive, _ = psarc.replace((overlay / ARCHIVE).read_bytes(), portable.MEMBER, legacy_payload)
        (overlay / ARCHIVE).write_bytes(legacy_archive)
        marker = owned / 'server-v212/server-overlay.txt'
        identity = marker.read_text().split('archive_sha256=', 1)[0]
        self.assertIn('entitlement_policy=retail-v212-installed-packs-v1\n', identity)
        identity = identity.replace('entitlement_policy=retail-v212-installed-packs-v1\n',
                                    'entitlement_policy=retail-v212-all-owned-v1\n')
        marker.write_text(identity + 'archive_sha256=' + hashlib.sha256(legacy_archive).hexdigest() + '\n')
        prepare()
        restored = psarc.parse((overlay / ARCHIVE).read_bytes())[2](1)
        self.assertTrue(restored.rstrip().endswith(b'MAGClientNetConfig.CheckEntitlements = true'))
        self.assertNotIn(b'CheckEntitlements = false', restored)
        self.assertEqual(archive.read_bytes(), original)

        # A ticket-backed server uses the same HDD resource, with ticket policy retained
        # when the engine starts as a separate process from the saved launch snapshot.
        ticket = root / 'synthetic-ticket.bin'
        ticket.write_bytes(b'synthetic ticket')
        settings.write_text(json.dumps(dict(server_address='127.0.0.1', player_name='Player212',
                                            ticket_file=str(ticket))))
        values = prepare(MAG_PLAYER_SETUP='1')
        self.assertEqual(values['MAG_LOCAL_NO_TICKET'], '')
        self.assertEqual(values['PS3RECOMP_NP_TICKET_FILE'], str(ticket))
        self.assertIn(b'MAGClientNetConfig.UseNPTicket = true', psarc.parse((overlay / ARCHIVE).read_bytes())[2](1))
        self.assertEqual(prepare()['PS3RECOMP_NP_TICKET_FILE'], str(ticket))
        self.assertEqual(archive.read_bytes(), original)

        # A later offline launch withdraws the inherited replacement and connection identity.
        settings.write_text(json.dumps(dict(server_address='', player_name='Player212')))
        values = prepare(MAG_PLAYER_SETUP='1', PS3_HDD0_OVERLAY=str(overlay))
        self.assertEqual(values['PS3_HDD0_OVERLAY'], '')
        self.assertEqual(values['MAG_LOCAL_NO_TICKET'], '')
