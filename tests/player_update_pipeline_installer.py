"""Test-only installer entry: synthetic build boundaries around the real CLI transaction.

Never shipped. The signed fixture executable imports this entry, with paths bound by its test
creator. It uses no original files, downloads, game binary or real release credentials.
"""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


def _main():
    from test_update import UpdateFixture
    from mag_installer import player_build, update as updating, update_handoff
    from mag_installer.model import InstallerError
    fixture = UpdateFixture()
    config_path = Path(os.environ['MAG_SYNTHETIC_UPDATE_CONFIG'])
    config = json.loads(config_path.read_text())
    root = config_path.parent
    bootstrap=os.environ.get('MAG_SYNTHETIC_INSTALLER_EXE')
    executable = Path(bootstrap or sys.argv[0]).resolve()
    # Source-shaped fallback explicitly simulates only the frozen-loader state. When built
    # with cached PyInstaller the real loader supplies it and this branch is not taken.
    frozen = getattr(sys, 'frozen', False)
    if not frozen:
        sys.frozen = True
        sys._MEIPASS = str(executable.parent)
        sys.executable = str(executable)
    events = []
    with ExitStack() as stack:
        fixture.setup_host(stack, config['host'], '1.3.0')
        stack.enter_context(patch('mag_installer.ux.default_cache', return_value=root/'build-cache'))
        stack.enter_context(patch('mag_installer.native_package.package',
                                  side_effect=fixture.packager('1.3.0', supervisor=Path(config['supervisor']).read_bytes())))
        if config['mode'] == 'rollback':
            def fail(stage):
                if stage == 'verify': raise InstallerError('synthetic pipeline verification failure')
            stack.enter_context(patch.object(updating, '_step', side_effect=fail))
        if config['mode'] == 'timeout':
            wait = update_handoff.wait_for_parent
            stack.enter_context(patch.object(update_handoff, 'wait_for_parent',
                side_effect=lambda pid, supervisor, token=None: wait(pid, supervisor, token, timeout=.15)))
        import mag_installer.__main__ as cli
        # Keep resource lookup and event serialization real, retaining all events for assertions.
        original = cli.write_line
        def record(stream, line):
            try: events.append(json.loads(line))
            except (ValueError, TypeError): pass
            original(stream, line)
        stack.enter_context(patch.object(cli, 'write_line', side_effect=record))
        # Production supervisors always request the visible window. This test entry alone
        # removes it to exercise the same CLI transaction without opening a desktop window.
        code = cli.main([arg for arg in sys.argv[1:] if arg != '--handoff-window'] + ['--json'])
    output = Path(config['output'])
    app = output / updating.app_name(config['host'])
    terminal = dict(code=code, events=events, version=updating.app_version(app, config['host']),
                    loader='pyinstaller' if frozen else ('native-bootstrap/source-fixture' if bootstrap else 'synthetic-frozen-shape'),
                    argv=sys.argv[1:])
    pending = Path(config['terminal']+'.pending')
    pending.write_text(json.dumps(terminal))
    pending.replace(config['terminal'])
    return code


def main():
    try:
        return _main()
    except Exception:
        import traceback
        config = json.loads(Path(os.environ['MAG_SYNTHETIC_UPDATE_CONFIG']).read_text())
        pending = Path(config['terminal']+'.pending')
        pending.write_text(json.dumps(dict(code=98, version=None, traceback=traceback.format_exc())))
        pending.replace(config['terminal'])
        return 98


if __name__ == '__main__': sys.exit(main())
