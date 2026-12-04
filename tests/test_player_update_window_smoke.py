"""Withdrawn native Tk smoke: real CLI/window, synthetic updater boundary, no game or focus."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'installer'))


class WithdrawnUpdateWindowTests(unittest.TestCase):
    def test_bound_handoff_cli_runs_real_withdrawn_window_and_worker(self):
        try:
            import tkinter as tk
            window=tk.Tk()
        except (ImportError, RuntimeError) as error:
            self.skipTest(f'Local Tk is unavailable: {error}')
        except Exception as error:
            self.skipTest(f'Local desktop Tk cannot initialize: {error}')
        window.withdraw()  # Before any event-loop turn: never map or focus a desktop window.
        self.assertEqual(window.state(),'withdrawn')
        from mag_installer.__main__ import main
        calls=[]
        expired=[]
        def deadline():
            expired.append(True)
            window.destroy()
        window.after(8000,deadline)
        def update(root,output,cache,**arguments):
            if arguments['from_version']!='1.2.0' or arguments['expect_version']!='v1.3.0' \
                    or arguments['expect_source']!='0123456789abcdef0123456789abcdef01234567':
                raise AssertionError('The visible worker lost its release binding')
            arguments['token'].check()
            arguments['events']({'event':'stage-start','stage':'build','message':'Synthetic withdrawn-window progress'})
            calls.append((output,cache,arguments['relaunch']()))
            return output
        with tempfile.TemporaryDirectory() as temp:
            output=Path(temp)/'MAG'
            with patch.object(tk,'Tk',return_value=window), \
                    patch('mag_installer.update_handoff.run',side_effect=update), \
                    patch('mag_installer.ux.default_cache',return_value=Path(temp)/'cache'):
                code=main(['update','--output',str(output),'--from-version','1.2.0',
                           '--expect-version','v1.3.0','--expect-source','0123456789abcdef0123456789abcdef01234567',
                           '--relaunch','--handoff-window','--json'])
            self.assertEqual(code,0)
            self.assertEqual(calls,[(output,Path(temp)/'cache',True)])
            self.assertFalse(expired,'The visible updater failed to finish its owned worker')


if __name__=='__main__':unittest.main()
