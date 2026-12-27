"""Game controls adapter against the real Rust input engine, over a synthetic guest memory."""
from pathlib import Path
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONTROLS = ('mag_game_controls_adapter', 'mag_game_controls_aim_marker', 'mag_game_controls_catalog',
            'mag_game_controls_guest', 'mag_game_controls_hooks', 'mag_game_controls_mouse_aim')


@unittest.skipIf(os.name == 'nt', 'POSIX C++ linker fixture; Rust core matrix separately covers Windows')
class GameControlsAdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which('cargo'):
            raise unittest.SkipTest('Rust toolchain required')
        if shutil.which('rustup') and subprocess.run(['rustup', 'run', '1.99.0', 'cargo', '--version'],
                                                     capture_output=True).returncode:
            raise unittest.SkipTest('installed pinned Rust toolchain required')
        compiler = shutil.which('clang++') or shutil.which('g++')
        if not compiler:
            raise unittest.SkipTest('C++20 compiler required')
        cls.tmp = tempfile.TemporaryDirectory(prefix='mag-game-controls-')
        cls.addClassCleanup(cls.tmp.cleanup)
        work = Path(cls.tmp.name)
        env = {**os.environ, 'CARGO_TARGET_DIR': str(work / 'cargo')}
        subprocess.run(['cargo', 'build', '--manifest-path', str(ROOT / 'crates/mag-input/Cargo.toml'),
                        '--release', '--locked', '--offline'], cwd=ROOT, env=env, check=True)
        cls.compiler, cls.work = compiler, work
        cls.binary = cls.build('game_controls_adapter')
        cls.seat_stance_binary = cls.v212_binary = None

    @classmethod
    def build(cls, name, *defines):
        src = ROOT / 'src'
        portable = '-DMAG_TEST_PORTABLE_INPUT' in defines
        engine = 'player_controls.cpp' if portable else 'player_controls_rust.cpp'
        sources = [ROOT / 'tests/game_controls_adapter.cpp', src / engine,
                   src / 'player_input_capture.cpp', src / 'player_desktop_capture_core.cpp'] + [src / 'game_controls' / f'{name}.cpp' for name in CONTROLS]
        binary = cls.work / name
        args = [cls.compiler, '-std=c++20', '-Wall', '-Wextra', '-Werror', '-pthread',
                '-DMAG_GAME_CONTROLS_TEST_POLL_TIME', *defines, f'-I{src}',
                f'-I{src / "game_controls"}', *map(str, sources), '-o', str(binary)]
        if not portable:
            args.append(str(cls.work / 'cargo/release/libmag_input.a'))
        if sys.platform == 'darwin':
            args += ['-framework', 'Security', '-framework', 'SystemConfiguration', '-liconv', '-lresolv']
        else:
            args += ['-ldl', '-lm']
        subprocess.run(args, check=True)
        return binary

    def run_scenario(self, name, binary=None):
        result = subprocess.run([str(binary or self.binary), name], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_owner_resolution_accepts_the_local_player_and_rejects_each_broken_link(self):
        self.run_scenario('owner')

    def test_malformed_lists_are_unreadable_not_empty(self):
        self.run_scenario('lists')

    def test_gameplay_and_system_routes_follow_the_ui_rules(self):
        self.run_scenario('routes')

    def test_full_tick_publishes_a_key_bound_action_and_observes_its_receipts(self):
        self.run_scenario('tick')

    def test_route_handler_recognition_publishes_only_the_tuple(self):
        self.run_scenario('route')

    def test_mouse_look_clears_stick_rates_and_turns_the_yaw_request_once(self):
        self.run_scenario('mouse')

    def test_mouse_look_never_writes_a_value_it_cannot_bound(self):
        self.run_scenario('mouse-bounds')

    @classmethod
    def v212(cls):
        """The adapter and the synthetic world, both by the retail 2.12 layout table."""
        if GameControlsAdapterTests.v212_binary is None:
            GameControlsAdapterTests.v212_binary = cls.build(
                'game_controls_adapter_v212', '-DMAG_RETAIL_V212=1', '-DMAG_GUN_MARKER_PROVIDER=1')
        return GameControlsAdapterTests.v212_binary

    def test_aim_assist_is_denied_after_kbm_until_a_clean_cleanup(self):
        self.run_scenario('assist')

    def test_a_controller_used_in_a_menu_is_the_device_in_use(self):
        for binary in (self.binary, self.v212()):
            with self.subTest(binary=binary.name):
                self.run_scenario('menu-device', binary)
                self.run_scenario('front-end-devices', binary)
                self.run_scenario('assist-prompt-device', binary)

    def test_a_controller_only_session_keeps_native_aim_assist(self):
        self.run_scenario('assist-controller')

    def test_kbm_mode_denies_aim_assist_from_the_start(self):
        self.run_scenario('assist-kbm-mode')

    def test_aim_assist_returns_with_the_stick_and_leaves_with_the_mouse(self):
        self.run_scenario('assist-handback')

    def test_the_mouse_in_a_seat_never_brings_aim_assist_back(self):
        self.run_scenario('assist-seat')

    def test_v212_aim_assist_returns_with_the_stick_and_leaves_with_the_mouse(self):
        self.run_scenario('assist-handback', self.v212())

    def test_v212_the_mouse_in_a_seat_never_brings_aim_assist_back(self):
        self.run_scenario('assist-seat', self.v212())

    def test_v212_aim_assist_is_denied_after_kbm_until_a_clean_cleanup(self):
        self.run_scenario('assist', self.v212())

    def test_v212_a_controller_only_session_keeps_native_aim_assist(self):
        self.run_scenario('assist-controller', self.v212())

    def test_v212_kbm_mode_denies_aim_assist_from_the_start(self):
        self.run_scenario('assist-kbm-mode', self.v212())

    def test_aim_assist_follows_the_policy_on_the_listed_camera_classes_only(self):
        for binary in (self.binary, self.v212()):
            with self.subTest(binary=binary.name):
                self.run_scenario('assist-cameras', binary)

    def test_v212_aim_assist_returns_across_a_change_of_camera(self):
        self.run_scenario('assist-camera-change', self.v212())

    def test_the_trace_says_how_often_aim_assist_was_denied(self):
        for binary in (self.binary, self.v212()):
            with self.subTest(binary=binary.name):
                result = subprocess.run([str(binary), 'assist-kbm-mode'], capture_output=True, text=True,
                                        env={**os.environ, 'MAG_GAME_CONTROLS_TRACE': '1'})
                self.assertEqual(result.returncode, 0, result.stderr)
                lines = [line for line in result.stderr.splitlines() if 'trace assist: ' in line]
                self.assertTrue(lines, result.stderr)
                self.assertIn('policy=denied mode=kbm device=kbm', lines[-1])
                self.assertRegex(lines[-1], r'eligibility denied=[1-9]\d*/[1-9]')
                self.assertRegex(lines[-1], r'updates=1 clean=1 friction_target=0 adhesion_target=0 scale_min=1\.00')

    def test_handler_lifecycle_tombstones_and_proven_registration(self):
        self.run_scenario('lifecycle')

    def test_a_rejoined_world_attaches_again_when_its_add_refreshes_the_handler_before_returning(self):
        self.run_scenario('rejoin')

    def test_a_rejoined_world_attaches_again_when_the_refresh_follows_the_add(self):
        self.run_scenario('rejoin-refresh-after-add')

    def test_foreign_threads_and_events_outside_a_tick_are_ignored_and_errors_cancel(self):
        self.run_scenario('threads')

    def test_gameplay_availability_is_read_once_per_handler_update(self):
        self.run_scenario('snapshot')

    def test_a_menu_holding_look_releases_the_mouse_lock_until_look_returns(self):
        self.run_scenario('menu')

    def test_a_frame_withdrawn_by_another_thread_mid_recognition_is_left_to_the_game(self):
        self.run_scenario('withdrawn')

    def test_in_match_menus_keep_the_legacy_keyboard_pad_live(self):
        self.run_scenario('menu-pad')

    def test_prompts_are_told_whether_the_players_keys_reach_the_menus(self):
        for binary in (self.binary, self.v212()):
            with self.subTest(binary=binary.name):
                self.run_scenario('system-keys', binary)
                self.run_scenario('element-buttons', binary)

    def test_a_menu_holding_look_on_foot_gets_the_keyboard_pad(self):
        self.run_scenario('menu-look-pad')

    def test_the_round_results_screen_is_a_menu_and_the_next_round_is_on_foot(self):
        # The retail 2.12 rule (AppStatePointer), on the same synthetic world.
        self.run_scenario('round-results', self.build('game_controls_adapter_round_results',
                                                      '-DMAG_GAME_CONTROLS_TEST_ROUND_RESULTS'))

    def test_v1_does_not_read_the_application_state(self):
        self.run_scenario('round-results')

    def test_melee_keys_press_r3_kill_self_in_a_menu_holding_look(self):
        self.run_scenario('menu-r3')

    def test_situational_actions_are_optional_and_recognized_by_their_own_token(self):
        self.run_scenario('situational')

    def test_the_mouse_buttons_press_the_212_gear_tokens_on_fire_and_aim(self):
        self.run_scenario('gear-tokens')

    def test_a_closed_menu_never_sees_confirm_or_back_from_the_keyboard_on_foot(self):
        self.run_scenario('closed-menu-confirm')

    def test_x_bleeds_out_while_downed_and_presses_nothing_else(self):
        self.run_scenario('downed-x')

    def test_a_press_nothing_read_in_its_poll_never_acts_later(self):
        self.run_scenario('unread-presses')

    def test_an_arrow_nothing_on_a_menu_read_never_acts_later(self):
        self.run_scenario('menu-unread-presses')

    def test_prompts_learn_the_games_active_button_layout(self):
        for binary in (self.binary, self.v212()):
            with self.subTest(binary=binary.name):
                self.run_scenario('layout-report', binary)
                self.run_scenario('seat-layout-report', binary)

    def test_census_reports_each_handler_description_once(self):
        self.run_scenario('census')

    def test_prompt_queries_report_bindings_device_and_revision(self):
        self.run_scenario('prompt-queries')

    def test_a_turret_aims_with_the_mouse_and_fires_with_the_mouse_buttons(self):
        self.run_scenario('mounted')

    def test_a_registered_handler_reads_the_mouse_buttons_on_foot(self):
        self.run_scenario('registered-on-foot')

    def test_w_and_s_drive_a_vehicle_from_the_drivers_seat(self):
        self.run_scenario('vehicle-driver')

    def test_controller_mode_leaves_a_mounted_weapon_to_the_controller(self):
        self.run_scenario('mounted-controller-mode')

    def test_a_seat_takes_its_own_context_and_dismounting_returns_on_foot(self):
        # v1.0 layout: in a seat V changes seats and C does not.
        self.run_scenario('seat-context')

    def test_c_also_changes_seats_where_the_layout_allows_it(self):
        # The retail 2.12 rule (SeatChangeOnStance), on the same synthetic world.
        cls = type(self)
        if cls.seat_stance_binary is None:
            cls.seat_stance_binary = cls.build('game_controls_adapter_seat_stance', '-DMAG_GAME_CONTROLS_TEST_SEAT_STANCE')
        self.run_scenario('seat-context', cls.seat_stance_binary)

    def test_the_mouse_turns_a_gunners_seat_and_the_passenger_seat_around_it(self):
        self.run_scenario('gunner-seat')

    def test_mounted_marker_on_both_input_engines(self):
        portable = self.build('marker_cpp', '-DMAG_RETAIL_V212=1', '-DMAG_GUN_MARKER_PROVIDER=1',
                              '-DMAG_TEST_PORTABLE_INPUT')
        for binary in (self.v212(), portable):
            self.run_scenario('capture-snapshot', binary)
            for case in ('scene', 'invalid', 'shake', 'picture', 'regressions', 'motion', 'hold', 'split',
                         'lifetime', 'threads', 'direct', 'off', 'default', 'change', 'force-on', 'force-off'):
                with self.subTest(engine=binary.name, case=case):
                    scenario = {'off': 'direct', 'default': 'direct',
                                'force-on': 'change', 'force-off': 'change'}.get(case, case)
                    env = dict(os.environ, MAG_GAME_CONTROLS_TRACE='1' if case == 'hold' else '0')
                    if case in ('default', 'change'):
                        env.pop('MAG_GUN_AIM_MARKER', None)
                    else:
                        env['MAG_GUN_AIM_MARKER'] = '0' if case in ('off', 'force-off') else '1'
                    run = subprocess.run([binary, 'marker-' + scenario], capture_output=True,
                                         env=env, timeout=30)
                    self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                    if scenario == 'direct':
                        # Five channel values per update, 240 updates on b0295992
                        # with the same injected clock and synthetic seat.
                        self.assertEqual(hashlib.sha256(run.stdout).hexdigest(),
                                         'd2e85dbb5f9362f9b8864f81695c5efebd698c2684864180c1d97ac3ec8e6ea5')
                    if case == 'hold':
                        lines = [s for s in run.stderr.splitlines() if b'trace marker:' in s]
                        self.assertEqual(len(lines), 228)
                        self.assertIn(b'hold=camera', run.stderr)
                        self.assertIn(b'hold=correction', run.stderr)
                        for field in (b'target=', b'gun=', b'position=', b'state=', b'hold='):
                            self.assertTrue(all(field in line for line in lines))
                    else:
                        self.assertNotIn(b'trace marker:', run.stderr)

    def test_gun_readers_and_steering(self):
        self.on_both_images('gun-reader')
        self.on_both_images('gun-steering')

    def test_unreadable_gun_falls_back_to_speed_once(self):
        result = subprocess.run([str(self.binary), 'gun-fallback'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr.count('mounted gun unavailable'), 1)
        self.assertNotIn('trace seat look', result.stderr)

    def test_v1_gun_bridges_one_bad_read_only_on_the_same_seat(self):
        self.run_scenario('gun-gap')

    def test_v1_gun_checks_pitch_direction_and_warns_once(self):
        result = subprocess.run([str(self.binary), 'gun-invert'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr.count('mounted gun pitch inversion'), 1)

    def test_v1_gun_handles_one_or_two_poll_feedback(self):
        self.run_scenario('gun-delay')

    def test_v1_gun_repeated_skipped_and_menu_polls(self):
        self.run_scenario('gun-polls')

    def test_v1_gun_angles_and_stopping_time(self):
        self.run_scenario('gun-angles')

    def test_v1_gun_drops_unpaid_travel_on_handoff(self):
        self.run_scenario('gun-handoff')

    def test_the_mouse_travel_turns_a_weapon_seat_above_its_press_threshold(self):
        self.run_scenario('weapon-seat-travel', self.v212())

    def test_recapturing_between_polls_discards_old_weapon_mouse_travel(self):
        self.on_both_images('weapon-seat-capture-reset')

    def on_both_images(self, scenario):
        for binary in (self.binary, self.v212()):
            with self.subTest(binary=binary.name):
                self.run_scenario(scenario, binary)

    def test_escape_presses_the_pause_menus_start_once_in_every_context(self):
        self.on_both_images('pause-menu')

    def test_a_ui_element_gets_the_system_buttons_its_context_allows(self):
        self.on_both_images('pause-menu-controls')

    def test_one_escape_press_never_opens_and_closes_the_pause_menu(self):
        self.on_both_images('pause-menu-once')

    def test_a_rebound_start_key_replaces_escape(self):
        self.on_both_images('pause-menu-rebound')

    def test_return_keeps_pressing_start_in_an_open_menu_after_escape(self):
        self.on_both_images('pause-menu-return')
        self.on_both_images('pause-menu-return-kbm')

    def test_a_controllers_start_stays_the_games_beside_escape(self):
        self.on_both_images('pause-menu-controller')

    def test_an_idle_controller_never_takes_return_away(self):
        self.on_both_images('pause-menu-idle-kbm')
        self.on_both_images('pause-menu-idle-remap')

    def test_a_held_escape_presses_start_once_when_the_mouse_lock_drops(self):
        self.on_both_images('pause-menu-lock')

    def test_the_arrows_work_the_tactical_menu_on_2_12_and_the_wheel_does_not(self):
        self.run_scenario('tactical-menu', self.v212())

    def test_the_tactical_menu_keeps_its_keys_until_it_is_gone(self):
        self.run_scenario('tactical-menu-closing', self.v212())

    def test_the_tactical_menu_closes_when_the_mouse_lock_or_focus_goes(self):
        self.run_scenario('tactical-menu-lets-go', self.v212())

    def test_a_new_escape_is_not_lost_when_the_mouse_lock_changes(self):
        self.on_both_images('pause-menu-lock-first')

    def test_the_trace_says_what_a_seats_look_controls_were_given(self):
        result = subprocess.run([str(self.binary), 'gunner-seat-trace'], capture_output=True, text=True,
                                env={**os.environ, 'MAG_GAME_CONTROLS_TRACE': '1'})
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = [line for line in result.stderr.splitlines() if 'trace seat look: handler=01FD424C' in line]
        self.assertTrue(lines, result.stderr)
        # The turret watches the look channels (20..23), R1 (8) and R2 (17) in this world; the mouse gave
        # its look controls two pushes right and a partial push up.
        self.assertIn('channels=00F20100', lines[-1])
        self.assertRegex(lines[-1], r' mouse=3 \(0\.\d+ stick-s\)')
        self.assertIn('peak=1.00', lines[-1])
        polls = [line for line in result.stderr.splitlines() if 'trace seat look: gun poll=' in line]
        self.assertEqual(len(polls), 3, result.stderr)
        self.assertIn('push=1.0000000,0.0000000 yaw=0.0000000 pitch=0.0000000', polls[0])
        self.assertRegex(polls[1], r'speed=0.5000000,0.0000000 M=1.0000000,0.6000000 A=5.0000000,5.0000000')
        self.assertIn('dt=1.100000000', polls[2])


if __name__ == '__main__':
    unittest.main()
