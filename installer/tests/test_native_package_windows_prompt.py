"""The Windows supervisor's setup window and account link: when they may appear (synthetic, host-built)."""
import os
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from mag_installer import native_package_windows as windows

MINGW = shutil.which('x86_64-w64-mingw32-g++')
ROOT = Path(__file__).resolve().parents[2]


# As much of Windows as the supervisor's message functions use: message boxes and games are printed.
# As on the real one after the settings window, MB_TOPMOST alone keeps no box above the others: only
# an owner that is above them does.
MADE_UP_WINDOWS = r"""
#include <stdio.h>
#include <string.h>
#include <wchar.h>
typedef unsigned UINT; typedef unsigned DWORD; typedef void *HANDLE; typedef struct { int a; void *b; int c; } SECURITY_ATTRIBUTES;
typedef struct { int cb; DWORD dwFlags; HANDLE hStdInput, hStdOutput, hStdError; } STARTUPINFOW;
typedef struct { HANDLE hProcess, hThread; } PROCESS_INFORMATION;
typedef struct { DWORD extended; int open; } *HWND;
enum { MAX_PATH = 260, MB_OK = 0, MB_ICONERROR = 0x10, MB_ICONWARNING = 0x30, MB_ICONINFORMATION = 0x40, MB_SETFOREGROUND = 0x10000,
       MB_TOPMOST = 0x40000, MAG_PORTAL_NONE = 0, MAG_PORTAL_READY = 1, MAG_PORTAL_FALL_BACK = 2, MAG_PORTAL_STOP = 3 };
#define WS_EX_TOPMOST 8
#define WS_EX_TOOLWINDOW 0x80
#define WS_POPUP 0x80000000u
#define WS_VISIBLE 0x10000000u
#define GWL_EXSTYLE (-20)
#define INVALID_HANDLE_VALUE ((HANDLE)-1)
#define TRUE 1
#define INFINITE 0
#define STARTF_USESTDHANDLES 0
#define FILE_APPEND_DATA 0
#define GENERIC_WRITE 0
#define FILE_SHARE_READ 0
#define OPEN_ALWAYS 0
#define CREATE_NEW 0
#define FILE_ATTRIBUTE_NORMAL 0
#define CREATE_NO_WINDOW 0
#define CREATE_SUSPENDED 0
#define CP_UTF8 0
#define CreateFileW(...) ((HANDLE)1)
#define WideCharToMultiByte(...) 0
#define WriteFile(...) 0
#define CloseHandle(h) 0
#define SetEnvironmentVariableW(n, v) 1
#define CreateProcessW(...) 1
#define AssignProcessToJobObject(...) 1
#define ResumeThread(h) printf("game\n")
#define WaitForSingleObject(...) 0
#define GetExitCodeProcess(...) 0
#define join(out, a, b) ((out)[0] = 0)
#define set_env(n, v) 0
#define fail(m, d) printf("fail\n")
#undef swprintf
#define swprintf(...) 0
static int g_refuse_topmost;  /* a Windows that keeps the owner itself down */
static HWND CreateWindowExW(DWORD extended, const wchar_t *type, const wchar_t *text, DWORD style, int x, int y, int w, int h,
                            HWND parent, void *menu, void *instance, void *data) {
    static __typeof__(*(HWND)0) window;
    if (window.open || style & WS_VISIBLE) printf("a window left over or shown\n");
    window.extended = g_refuse_topmost ? extended & ~WS_EX_TOPMOST : extended; window.open = 1;
    return &window;
}
static int GetWindowLongW(HWND window, int index) { return (int)window->extended; }
static int DestroyWindow(HWND window) { window->open = 0; return 1; }
static void MessageBoxW(HWND owner, const wchar_t *text, const wchar_t *title, UINT style) {
    printf("%ls: %ls (%s%s%s)\n", title, text, style & MB_SETFOREGROUND ? "front" : "behind",
           owner && owner->open && owner->extended & WS_EX_TOPMOST ? ", above" : "", owner ? "" : ", in the taskbar");
}
static int mag_portal_phase(const wchar_t *settings, const wchar_t *server, const wchar_t *ticket, int launcher, wchar_t *name, int n,
                            wchar_t *message, int m) {
    name[0] = 0; wcscpy(message, launcher ? L"no ticket for the launcher" : L"no ticket for the engine"); return MAG_PORTAL_FALL_BACK;
}
"""
MESSAGES_MAIN = r"""
int main(void) {
    portal_phase(L"", 0, L"", 1, L"", 1);
    run(0, L"", L"", L"", L"log");
    notice(L"", L"after the launcher", 1, MB_ICONWARNING);
    portal_phase(L"", 0, L"", 0, L"", 1);
    run(0, L"", L"", L"", L"log");
    notice(L"", L"after the engine", 1, MB_ICONWARNING);
    printf("without a prompt\n");
    portal_phase(L"", 0, L"", 1, L"", 0);
    g_refuse_topmost = 1;
    portal_phase(L"", 0, L"", 1, L"", 1);
}
"""


class WindowsSetupTests(unittest.TestCase):
    def main(self):
        source = windows._SUPERVISOR
        return source[source.index('int WINAPI wWinMain('):]

    def test_setup_opens_at_every_launch_unless_the_caller_opts_out(self):
        source = windows._SUPERVISOR
        main = self.main()
        self.assertIn('L"--no-prompt"', source)
        # Every launch: the settings window with Play MAG, before the launcher and its ticket.
        gate = 'if (prompt && !server && !player && !(skip[0] && wcscmp(skip, L"0"))) {'
        self.assertIn(gate, main)
        self.assertIn('DWORD chosen = run_settings(job, engine, logs, NULL);', main)
        self.assertIn('if (chosen == 3) { mag_reports_end(NULL); return 0; }', main)
        self.assertLess(main.index(gate), main.index('portal_phase(settings, server, ticket, 1, logs, prompt);'))
        self.assertLess(main.index('HANDLE job = CreateJobObjectW'), main.index(gate))
        self.assertLess(main.index('check(engine, MAG_ENGINE_SHA256)'), main.index(gate))  # a verified engine only
        # The caller's MAG_SKIP_SETUP is read before the inherited MAG_ variables are dropped.
        self.assertLess(main.index('GetEnvironmentVariableW(L"MAG_SKIP_SETUP", skip, 8);'), main.index('clear_inherited();'))
        # The launcher never opens a second setup, and the engine never sees the switch.
        self.assertIn('set_env(L"MAG_SKIP_SETUP", L"1");', main)
        self.assertIn('L"MAG_SKIP_SETUP"};', main)
        run = source[source.index('static DWORD run_settings('):source.index('/* Account messages')]
        self.assertIn('--mag-player-settings-setup', run)
        self.assertIn('AssignProcessToJobObject(job, process.hProcess);', run)

    def test_missing_name_reopens_the_settings_window_never_with_no_prompt(self):
        main = self.main()
        loop = main[main.index('for (int attempt = 2;'):main.index('    if (result != 90) {')]
        self.assertIn('result != 90 && prompt', loop)
        self.assertIn('if (!needs_link && GetFileAttributesW(marker) == INVALID_FILE_ATTRIBUTES) break;', loop)
        # The official server needs an account link instead: the window opens on it.
        self.assertIn('int needs_link = GetFileAttributesW(link_marker) != INVALID_FILE_ATTRIBUTES;', loop)
        self.assertIn('DWORD answer = run_settings(job, engine, logs, needs_link ? L"--notice=account-link" : L"--notice=player-name");', loop)
        self.assertIn('DeleteFileW(marker); DeleteFileW(link_marker);', loop)
        self.assertIn('if (answer == 3) { mag_reports_end(NULL); return 0; }', loop)
        # A link made in the window supplies the ticket and the account's name for the next try.
        self.assertIn('portal_phase(settings, server, ticket, 1, logs, prompt);', loop)
        # The supervisor's own name prompt is gone: one window for every choice.
        self.assertNotIn('ask_player_name', windows._SUPERVISOR)

    def test_logs_folder_for_the_debug_page(self):
        # MAG Settings' Debug page opens this MAG folder's logs, which the supervisor names.
        self.assertIn('set_env(L"MAG_PLAYER_LOGS_ROOT", logs_root);', self.main())

    def test_supervisor_links_the_window_libraries(self):
        import inspect
        compile_source = inspect.getsource(windows._compile)
        for library in ('user32.lib', 'gdi32.lib', 'shell32.lib', 'winhttp.lib'):  # windows, font, command line, portal
            self.assertIn(library, compile_source)

    def test_account_link_and_a_ticket_before_each_phase(self):
        source = windows._SUPERVISOR
        self.assertIn('if (!wcscmp(a, L"--link")) { account = 1; continue; }', source)
        self.assertIn('if (!wcscmp(a, L"--unlink")) { account = 2; continue; }', source)
        # Account commands exit before any game file is checked or a launch folder is made.
        self.assertLess(source.index('if (account) {'), source.index('check(launcher, MAG_LAUNCHER_SHA256)'))
        launcher = source.index('portal_phase(settings, server, ticket, 1, logs, prompt);')
        self.assertLess(launcher, source.index('join(log, logs, L"launcher.log");'))
        engine = source.index('if (portal_phase(settings, NULL, ticket, 0, logs, prompt) == MAG_PORTAL_READY) {')
        self.assertLess(launcher, engine)
        phase = source[source.index('static int portal_phase('):source.index('int WINAPI wWinMain(')]
        self.assertIn('SetEnvironmentVariableW(L"MAG_PLAYER_PORTAL_TICKET", NULL);', phase)  # never a stale ticket
        self.assertIn('if (launcher && name[0]) set_env(L"MAG_PLAYER_SET_NAME", name);', phase)
        self.assertIn('if (prompt) show_message(', source[source.index('static void titled_notice('):])  # --no-prompt: logged only
        self.assertTrue(all((ROOT / 'src' / name).is_file() for name in windows.SUPERVISOR_SOURCES))

    # Off Windows only: on Windows the installer job builds the real supervisor with clang-cl, and
    # a hosted MinGW may have older headers (no BCRYPT_SHA256_ALG_HANDLE).
    @unittest.skipUnless(MINGW and os.name != 'nt', 'MinGW-w64 cross compiler, off Windows')
    def test_supervisor_compiles(self):
        from mag_installer.native_package_target import PackageInputs
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            windows.copy_supervisor_sources(ROOT, folder)
            digest = '"' + '0' * 64 + '"'
            config = (
                '#define MAG_GAME_ROOT L"..\\\\game"\n' + ''.join(
                    f'#define {name} {digest}\n' for name in ('MAG_LAUNCHER_SHA256', 'MAG_ENGINE_SHA256', 'MAG_LAUNCHER_ELF_SHA256',
                                                             'MAG_ENGINE_ELF_SHA256', 'MAG_ENGINE_SELF_SHA256')))
            (folder / 'supervisor.c').write_text(windows._SUPERVISOR, encoding='utf-8')
            gcc = MINGW[:-2] + 'cc'
            target = PackageInputs('retail-v2.12', {'images': {'EBOOT': {'source_sha256': '0' * 64}}},
                                   key_address=0x445500, key_sha256='0' * 64)
            target_config = target.supervisor_config(lambda value: 'L' + json.dumps(value))
            target_config += ''.join(f'#define MAG_TARGET_{name}_RECEIPT_SHA256 {digest}\n'
                                     for name in ('LAUNCHER', 'ENGINE'))
            for extra in ('', target_config):
                with self.subTest(v212=bool(extra)):
                    (folder / 'supervisor_config.h').write_text(config + extra)
                    result = subprocess.run([gcc if Path(gcc).exists() else MINGW, '-x', 'c', '-std=c11', '-Wall', '-Werror',
                                             '-Wno-unused-function', '-c', str(folder / 'supervisor.c'), '-o', str(folder / 's.o')],
                                            capture_output=True, text=True, timeout=120)
                    self.assertEqual(result.returncode, 0, result.stderr)


    def test_friends_run_beside_the_engine_only(self):
        """Friends and presence (docs/player-social.md): started only when the engine's ticket is
        ready, stopped when the engine exits, with the caller's MAG_SOCIAL read before MAG_
        variables are cleared; the token stays in this process (MAG_SOCIAL_SPOOL names a folder)."""
        source = windows._SUPERVISOR
        main = source[source.index('int WINAPI wWinMain('):]
        self.assertLess(main.index('GetEnvironmentVariableW(L"MAG_SOCIAL", social, 8);'), main.index('clear_inherited();'))
        start = main.index('mag_social_start(settings, NULL, spool, friends_log, social[0] && !wcscmp(social, L"0"));')
        self.assertLess(main.index('if (portal_phase(settings, NULL, ticket, 0, logs, prompt) == MAG_PORTAL_READY) {'), start)
        self.assertLess(start, main.index('DWORD code = run(job, engine, engine_elf, logs, log);'))
        self.assertEqual(main.count('mag_social_start('), 1)
        portal = (ROOT / 'src/player_portal_win32.cpp').read_text(encoding='utf-8')
        self.assertIn('SetEnvironmentVariableW(L"MAG_SOCIAL_SPOOL", spool_dir);', portal)
        self.assertNotIn('MAG_SOCIAL_TOKEN', portal)

    def test_session_ends_with_a_report_decision_on_every_path(self):
        """Performance and error reports (src/player_reports_win32.h): begun once the launch folder
        exists, ended on every way out, with the caller's MAG_REPORTS read before MAG_ variables are cleared."""
        source = windows._SUPERVISOR
        main = source[source.index('int WINAPI wWinMain('):]
        self.assertLess(main.index('GetEnvironmentVariableW(L"MAG_REPORTS", reports, 8);'), main.index('clear_inherited();'))
        self.assertLess(main.index('clear_inherited();'), main.index('set_env(L"MAG_SESSION_DIR", logs);'))
        self.assertLess(main.index('set_env(L"MAG_SESSION_DIR", logs);'), main.index('mag_reports_begin(self, g_root, logs, settings'))
        self.assertIn('mag_reports_end(text);', source[source.index('static void fail('):source.index('static void join(')])
        self.assertIn('mag_reports_player_stop(); fail(message, NULL);', main)
        engine = main[main.index('DWORD code = run(job, engine, engine_elf, logs, log);'):]
        self.assertLess(engine.index('mag_social_stop();'), engine.index('mag_reports_engine_exit(code);'))
        self.assertLess(engine.index('mag_reports_engine_exit(code);'), engine.index('mag_reports_end(NULL);'))
        self.assertEqual(main.count('mag_reports_launcher_exit(result);'), 2)
        # The detached sender: before any game file is checked or a launch folder is made.
        self.assertLess(main.index('return mag_reports_send(g_root, send_logs, settings);'), main.index('check(launcher, MAG_LAUNCHER_SHA256)'))

    def test_link_token_reads_standard_input_and_reports_for_automation(self):
        source = windows._SUPERVISOR
        self.assertIn('if (!wcscmp(a, L"--link-token")) { account = 3; continue; }', source)
        self.assertIn('else if (!wcsncmp(a, L"--portal-url", 12)) { target = &portal_url; prefix = 12; }', source)
        # --portal-url only with --link-token, which takes the account's name rather than --name.
        self.assertIn('if ((portal_url && account != 3) || (account == 3 && player)) fail(usage, NULL);', source)
        # An account command: it exits before any game file is checked.
        command = source[source.index('if (account) {'):source.index('check(launcher, MAG_LAUNCHER_SHA256)')]
        self.assertIn('int ok = mag_portal_link_token(settings, server, portal_url, message, 1024);', command)
        self.assertIn('report(message, ok, prompt);', command)
        # The result goes to redirected standard output or error; a message box only when interactive.
        report = source[source.index('static void report('):source.index('int WINAPI wWinMain(')]
        self.assertIn('GetStdHandle(ok ? STD_OUTPUT_HANDLE : STD_ERROR_HANDLE)', report)
        self.assertIn('else if (prompt) show_message(', report)
        # The token comes from standard input only, through the shared import (src/player_portal.cpp).
        root = windows.Path(__file__).resolve().parents[2] / 'src'
        portal = (root / 'player_portal_win32.cpp').read_text(encoding='utf-8')
        body = portal[portal.index('int link_token(const wchar_t *settings_file'):portal.index('extern "C" int mag_portal_unlink(')]
        self.assertIn('GetStdHandle(STD_INPUT_HANDLE)', body)
        self.assertIn('read_device_token(input, token)', body)
        self.assertIn('import_device_token(*transport, portal, settings.server_address, token, link_path(path), link)', body)
        self.assertIn('int mag_portal_link_token(', (root / 'player_portal_win32.h').read_text(encoding='utf-8'))
        # Each phase asks for a ticket for the configured server.
        self.assertIn('"Link it again in MAG Settings (Account), or run MAG.exe --link."', portal)
        self.assertIn('settings.server_address, relink);', portal)
        self.assertIn('start_ticket_refill(make_platform_transport', portal)
        # After the game exits, a refused or expired sign-in is said once, in the account dialog.
        source = (ROOT / 'installer/mag_installer/native_package_windows.py').read_text()
        self.assertEqual(source.count('if (mag_portal_take_notice(ticket, sign_in, 1024)) notice(logs, sign_in, prompt, MB_ICONWARNING);'), 2)
        self.assertIn('take_sign_in_notice(fs::path(ticket_file), text)', portal)
        # The waiting ticket goes when a launch fails (ExitProcess runs no destructors), and at each
        # start when a crash left one, unless the settings name it as the player's own file.
        failing = source[source.index('static void fail('):source.index('static void join(')]
        self.assertLess(failing.index('mag_portal_stop();'), failing.index('show_message('))
        self.assertLess(source.index('mag_portal_clean_start(settings, ticket, players);'), source.index('DWORD chosen = run_settings('))
        self.assertIn('if (!launch_settings(settings_file, nullptr, settings)) return;', portal)
        self.assertLess(portal.index('if (!alone) return;'), portal.index('remove_waiting_ticket(fs::path(ticket_file)'))
        # A problem the game found with its own files is said the same way, under its own title.
        self.assertIn('if (mag_portal_take_game_notice(ticket, sign_in, 1024))', source)
        self.assertIn('titled_notice(logs, code == 86 ? L"MAG stopped" : L"MAG game files", sign_in, prompt, MB_ICONWARNING);', source)
        self.assertIn('take_game_notice(fs::path(ticket_file), text)', portal)
        # The note takes the keyboard, which the game allows just before it ends.
        main = (ROOT / 'src/main.cpp').read_text(encoding='utf-8')
        self.assertRegex(main, r'mag_session_monitor_finish\("window_closed"\);\s+mag::let_supervisor_come_to_front\(\);[^\n]*\s+_Exit\(0\);')

    def test_every_message_comes_to_the_front(self):
        # One function shows them all, and whichever process the player used last lets it.
        self.assertEqual(windows._SUPERVISOR.count('MessageBoxW('), 1)
        read = lambda name: (ROOT / 'src' / name).read_text(encoding='utf-8')
        settings = read('player_settings_win32.cpp')
        self.assertEqual(settings.count('DestroyWindow(s->hwnd);'), 1)
        self.assertRegex(settings, r'if \(s->options\.setup\) let_supervisor_come_to_front\(\);\s+DestroyWindow\(s->hwnd\);')
        self.assertRegex(read('retail_handoff.cpp'), r'mag::let_supervisor_come_to_front\(\);[^\n]*\s+std::_Exit\(90\);')
        portal = read('player_portal_win32.cpp')
        self.assertEqual(portal.count('MessageBoxW('), portal.count('MB_SETFOREGROUND | MB_TOPMOST);'))

    @unittest.skipUnless(shutil.which('cc') and os.name != 'nt', 'C compiler, off Windows')
    def test_messages_stay_above_only_while_mag_is_starting(self):
        # The supervisor's own message, phase and run functions over a made-up Windows.
        source = windows._SUPERVISOR
        def function(start):
            at = source.index(start)
            return source[at:source.index('\n}\n', at) + 3]
        flag = source[source.index('static UINT g_starting'):source.index('static void show_message(')]
        parts = [flag, *(function(name) for name in ('static void show_message(', 'static void titled_notice(', 'static void notice(',
                                                     'static int portal_phase(', 'static DWORD run('))]
        with tempfile.TemporaryDirectory() as tmp:
            program = Path(tmp) / 'messages.c'
            program.write_text(MADE_UP_WINDOWS + '\n'.join(parts) + MESSAGES_MAIN, encoding='utf-8')
            subprocess.run(['cc', '-w', '-o', str(program.with_suffix('')), str(program)], check=True, timeout=120)
            said = subprocess.run([str(program.with_suffix(''))], check=True, capture_output=True, text=True, timeout=30).stdout
        self.assertEqual(said.splitlines(), [
            'MAG account: no ticket for the launcher (front, above)',
            'game',
            'MAG account: after the launcher (front, in the taskbar)',
            'MAG account: no ticket for the engine (front, above)',
            'game',
            'MAG account: after the engine (front, in the taskbar)',
            'without a prompt',
            'MAG account: no ticket for the launcher (front, in the taskbar)'])

    @unittest.skipUnless(shutil.which('x86_64-w64-mingw32-g++') and shutil.which('x86_64-w64-mingw32-gcc'), 'MinGW-w64 cross compiler')
    def test_supervisor_and_portal_sources_compile(self):
        """The supervisor and its portal sources build for Windows (MinGW-w64 here; the installer uses clang-cl)."""
        with tempfile.TemporaryDirectory() as tmp:
            scratch = Path(tmp)
            digest = '"' + 'a' * 64 + '"'
            (scratch / 'supervisor_config.h').write_text(
                '#define MAG_GAME_ROOT L"..\\\\game"\n' + ''.join(f'#define MAG_{name}_SHA256 {digest}\n' for name in
                                                              ('LAUNCHER', 'ENGINE', 'LAUNCHER_ELF', 'ENGINE_ELF', 'ENGINE_SELF')) +
                '#define MAG_RUNTIME_DEFAULTS {{NULL, NULL}}\n', encoding='utf-8')
            (scratch / 'supervisor.c').write_text(windows._SUPERVISOR, encoding='utf-8')
            windows.copy_supervisor_sources(windows.Path(__file__).resolve().parents[2], scratch)
            portable = [name for name in windows.SUPERVISOR_SOURCES if name.endswith('.cpp')]
            for argv in (['x86_64-w64-mingw32-g++', '-std=c++20', '-DUNICODE', '-D_UNICODE', '-c', *portable],
                         ['x86_64-w64-mingw32-gcc', '-c', 'supervisor.c']):
                result = subprocess.run(argv, cwd=scratch, capture_output=True, text=True, timeout=300)
                self.assertEqual(result.returncode, 0, result.stderr[-3000:])


if __name__ == '__main__':
    unittest.main()
