"""Visible automatic-update progress. Worker state is independent of Tk and testable headlessly."""
from contextlib import contextmanager
import os
import queue
import shutil
import subprocess
import sys
import threading

from .model import InstallerError
from .safety import Cancellation, Cancelled


class UpdateProgress:
    def __init__(self, runner):
        self.runner = runner
        self.state, self.message, self.details = 'idle', 'Preparing the MAG update…', []
        self.busy = False
        self.events = queue.Queue(maxsize=256)
        self.token = Cancellation()
        self.worker = None

    def start(self):
        if self.busy:
            raise RuntimeError('An update is already running')
        self.token = Cancellation()
        self.busy, self.state, self.message = True, 'running', 'Preparing the MAG update…'
        def work():
            try:
                self.runner(self.token, self.events.put)
                self.events.put({'event': '_complete', 'message': 'The MAG update finished.'})
            except Cancelled as error:
                self.events.put({'event': '_cancelled', 'message': str(error)})
            except Exception as error:
                self.events.put({'event': '_failed', 'message': str(error) or type(error).__name__})
        self.worker = threading.Thread(target=work, name='mag-update-worker', daemon=False)
        self.worker.start()

    def cancel(self):
        if self.busy:
            self.token.cancel()
            self.message = 'Cancelling safely; waiting for the current operation to stop…'

    def poll(self):
        for _ in range(256):
            try: event = self.events.get_nowait()
            except queue.Empty: break
            name = event.get('event', '')
            message = event.get('message')
            if not message:
                from .ux import format_event
                message = format_event(event)
            if message:
                self.message = str(message)[:2000]
                self.details = (self.details + [self.message])[-100:]
            if name in ('_complete', '_cancelled', '_failed'):
                self.state = {'_complete': 'complete', '_cancelled': 'cancelled', '_failed': 'failed'}[name]
                self.busy = False


@contextmanager
def _awake():
    helper = None
    if os.name == 'nt':
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    elif sys.platform == 'darwin':
        try:
            helper = subprocess.Popen(['/usr/bin/caffeinate', '-i', '-w', str(os.getpid())],
                                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError: pass
    elif sys.platform.startswith('linux') and shutil.which('systemd-inhibit'):
        try:
            # The fixed read exits on EOF if this installer dies, releasing its inhibitor.
            helper = subprocess.Popen(['systemd-inhibit', '--what=sleep:idle', '--mode=block',
                '--who=MAG Installer', '--why=Updating MAG', '/bin/sh', '-c', 'read -r ignored'],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError: pass
    try:
        yield
    finally:
        if os.name == 'nt':
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        if helper is not None:
            if helper.stdin is not None: helper.stdin.close()
            helper.terminate()
            try: helper.wait(timeout=2)
            except subprocess.TimeoutExpired:
                helper.kill(); helper.wait(timeout=2)


def _missing_gui():
    message = 'The MAG update window could not open. Run the installer manually; MAG has not been updated.'
    if os.name == 'nt':
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, 'MAG update', 0x10)
    elif sys.platform == 'darwin':
        # Fixed script text only, with no request, path or exception interpolated into AppleScript.
        subprocess.run(['/usr/bin/osascript', '-e',
            'display dialog "The MAG update window could not open. Run the installer manually; MAG has not been updated." '
            'buttons {"OK"} default button "OK" with icon stop'], timeout=120, check=False)
    raise InstallerError(message)


def launch(root, output, cache, *, events=None, token=None, **arguments):
    """Run the real bound handoff in an owned worker; closing waits for safe cancellation."""
    try:
        import tkinter as tk
        from tkinter import ttk
        window = tk.Tk()
    except Exception as error:
        from .update_handoff import _record_result
        _record_result(root, output, 'failed', 'The update window could not open. Run the installer manually.',
                       arguments.get('expect_source', ''), events or (lambda event: None))
        _missing_gui()
        raise InstallerError(str(error)) from error
    from .update_handoff import run
    window.title('MAG Installer — Updating MAG')
    window.geometry('620x360')
    window.minsize(480, 280)
    frame = ttk.Frame(window, padding=18); frame.pack(fill='both', expand=True)
    ttk.Label(frame, text='Updating MAG', font=('', 16, 'bold')).pack(anchor='w')
    text = tk.StringVar(value='Preparing the MAG update…')
    ttk.Label(frame, textvariable=text, wraplength=560).pack(fill='x', pady=(12, 8))
    progress = ttk.Progressbar(frame, mode='indeterminate'); progress.pack(fill='x')
    details = tk.Text(frame, height=8, wrap='word', state='disabled'); details.pack(fill='both', expand=True, pady=10)
    wanted = threading.Event()
    if arguments.pop('relaunch', False): wanted.set()
    choice = tk.BooleanVar(value=wanted.is_set())
    ttk.Checkbutton(frame, text='Start MAG when done', variable=choice,
                    command=lambda: wanted.set() if choice.get() else wanted.clear()).pack(anchor='w')
    def runner(worker_token, callback):
        def report(event):
            callback(event)
            if events: events(event)
        run(root, output, cache, **arguments, token=worker_token, events=report, relaunch=wanted.is_set)
    model = UpdateProgress(runner)
    closing = False
    controls = ttk.Frame(frame); controls.pack(fill='x', pady=(10, 0))
    def start():
        if not model.busy:
            model.start(); progress.start()
    retry = ttk.Button(controls, text='Retry', command=start, state='disabled'); retry.pack(side='left')
    def close():
        nonlocal closing
        if model.busy:
            closing = True; model.cancel()
        else: window.destroy()
    def cancel_or_close():
        if model.busy: model.cancel()
        else: window.destroy()
    cancel = ttk.Button(controls, text='Cancel', command=cancel_or_close); cancel.pack(side='right')
    window.protocol('WM_DELETE_WINDOW', close)
    def poll():
        nonlocal closing
        if token is not None:
            try: token.check()
            except Cancelled:
                closing = True; model.cancel()
        model.poll(); text.set(model.message)
        details.configure(state='normal'); details.delete('1.0', 'end')
        details.insert('end', '\n'.join(model.details)); details.see('end'); details.configure(state='disabled')
        retry.configure(state='normal' if not model.busy and model.state in ('failed', 'cancelled') else 'disabled')
        cancel.configure(text='Cancel' if model.busy else 'Close')
        if not model.busy:
            progress.stop()
            if closing or model.state == 'complete':
                window.destroy(); return
        window.after(100, poll)
    with _awake():
        start(); window.after(100, poll); window.mainloop()
    if model.worker is not None: model.worker.join(timeout=2)
    return 0 if model.state == 'complete' else 1
