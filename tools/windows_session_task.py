"""Explicitly prepare, register and clean up one independent on-demand Windows task."""
import math
import os
from pathlib import Path, PureWindowsPath
import re
import subprocess
import xml.etree.ElementTree as ET

NAMESPACE = 'http://schemas.microsoft.com/windows/2004/02/mit/task'


def _local_path(value):
    if not isinstance(value, str) or any(c in value for c in '\x00\r\n'):
        raise ValueError('An explicit local Windows path is required')
    path = PureWindowsPath(value)
    if not path.is_absolute() or not re.fullmatch('[A-Za-z]:', path.drive) or '..' in path.parts:
        raise ValueError('An explicit local Windows path is required')
    return str(path)


def task_xml(*, name, sid, executable, arguments, directory, seconds):
    """Use an existing interactive token, no trigger/retry and a bounded single action."""
    if not isinstance(name, str) or not re.fullmatch('MAG212-[0-9a-f]{32}', name):
        raise ValueError('A unique 2.12-owned task name is required')
    if not isinstance(sid, str) or not re.fullmatch(r'S-1-5-21(?:-[0-9]+){4}', sid):
        raise ValueError('An explicit user SID is required')
    executable, directory = _local_path(executable), _local_path(directory)
    if PureWindowsPath(executable).suffix.lower() != '.exe':
        raise ValueError('Task action requires a native executable, not a shell script')
    if (not isinstance(arguments, list) or
            any(not isinstance(arg, str) or any(c in arg for c in '\x00\r\n') for arg in arguments)):
        raise ValueError('Task action arguments must be explicit strings')
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 30 <= seconds <= 900:
        raise ValueError('Session time must be 30 through 900 seconds')
    root = ET.Element('Task', version='1.2', xmlns=NAMESPACE)
    registration = ET.SubElement(root, 'RegistrationInfo')
    ET.SubElement(registration, 'URI').text = '\\' + name
    ET.SubElement(registration, 'Description').text = 'Owned 2.12 functional session; on demand only'
    ET.SubElement(root, 'Triggers')
    principals = ET.SubElement(root, 'Principals')
    principal = ET.SubElement(principals, 'Principal', id='Owner')
    for key, value in [('UserId', sid), ('LogonType', 'InteractiveToken'), ('RunLevel', 'LeastPrivilege')]:
        ET.SubElement(principal, key).text = value
    settings = ET.SubElement(root, 'Settings')
    values = [('MultipleInstancesPolicy', 'IgnoreNew'), ('DisallowStartIfOnBatteries', 'false'),
              ('StopIfGoingOnBatteries', 'false'), ('AllowHardTerminate', 'true'),
              ('StartWhenAvailable', 'false'), ('RunOnlyIfNetworkAvailable', 'false'),
              ('AllowStartOnDemand', 'true'), ('Enabled', 'true'), ('Hidden', 'false'),
              ('RunOnlyIfIdle', 'false'), ('WakeToRun', 'false'),
              ('ExecutionTimeLimit', 'PT%dS' % math.ceil(seconds + 60)), ('Priority', '7')]
    for key, value in values:
        ET.SubElement(settings, key).text = value
    actions = ET.SubElement(root, 'Actions', Context='Owner')
    action = ET.SubElement(actions, 'Exec')
    for key, value in [('Command', executable), ('Arguments', subprocess.list2cmdline(arguments)),
                       ('WorkingDirectory', directory)]:
        ET.SubElement(action, key).text = value
    return ET.tostring(root, encoding='unicode')


def _run(*arguments, check=True):
    if os.name != 'nt':
        raise RuntimeError('Task operations require Windows')
    system = Path(os.environ['SystemRoot']) / 'System32'
    result = subprocess.run([str(system / 'schtasks.exe'), *arguments], capture_output=True, timeout=30)
    if check and result.returncode:
        raise RuntimeError('Owned task operation failed: ' + result.stderr.decode(errors='replace'))
    return result


def current_user_sid():
    if os.name != 'nt':
        raise RuntimeError('Task identity requires Windows')
    result = subprocess.run([str(Path(os.environ['SystemRoot']) / 'System32/whoami.exe'),
                             '/user', '/fo', 'csv', '/nh'], capture_output=True, check=True, timeout=10)
    match = re.search(rb'S-1-5-21(?:-[0-9]+){4}', result.stdout)
    if not match:
        raise RuntimeError('Cannot establish the interactive user SID')
    return match.group().decode('ascii')


def _name(name):
    if not isinstance(name, str) or not re.fullmatch('MAG212-[0-9a-f]{32}', name):
        raise ValueError('Only a unique 2.12-owned task may be addressed')
    return name


def task_exists(name):
    return _run('/Query', '/TN', _name(name), '/XML', check=False).returncode == 0


def _document(data):
    if isinstance(data, bytes):
        data = data.decode('utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) or b'\x00' in data else 'utf-8-sig')
    return ET.fromstring(data)


def _find(root, path):
    return root.find('/'.join('{' + NAMESPACE + '}' + part for part in path.split('/')))


def verify_definition(expected, actual):
    for path in ('RegistrationInfo/URI', 'Principals/Principal/UserId',
                 'Principals/Principal/LogonType', 'Principals/Principal/RunLevel',
                 'Actions/Exec/Command', 'Actions/Exec/Arguments', 'Actions/Exec/WorkingDirectory'):
        a, b = _find(actual, path), _find(expected, path)
        # Task Scheduler may omit the default least-privilege element on export.
        actual_text = 'LeastPrivilege' if a is None and path.endswith('/RunLevel') else (a.text or '') if a is not None else None
        if b is None or actual_text != (b.text or ''):
            raise RuntimeError('Registered task identity changed: ' + path + ' (actual=' + repr(actual_text) + ')')
    actions, triggers = _find(actual, 'Actions'), _find(actual, 'Triggers')
    if actions is None or len(actions) != 1 or (triggers is not None and len(triggers)):
        raise RuntimeError('Registered task actions or triggers changed')


class OwnedTask:
    """Register without replacement; address only this exact action and user."""
    def __init__(self, name, xml, definition):
        self.name, self.xml, self.definition = _name(name), xml, Path(definition)
        self.expected, self.created = _document(xml), False
        principal = _find(self.expected, 'Principals/Principal')
        actions = _find(self.expected, 'Actions')
        if (principal is None or actions is None or len(actions) != 1
                or _find(principal, 'UserId').text != current_user_sid()
                or _find(principal, 'LogonType').text != 'InteractiveToken'
                or _find(principal, 'RunLevel').text != 'LeastPrivilege'
                or _find(self.expected, 'RegistrationInfo/URI').text != '\\' + self.name):
            raise ValueError('Task must use the exact owning user and independent action')

    def __enter__(self):
        with self.definition.open('x', encoding='utf-16') as stream:
            stream.write(self.xml)
        _run('/Create', '/TN', self.name, '/XML', str(self.definition))  # Deliberately no /F.
        self.created = True
        try:
            self._verify()
        except BaseException:
            # Never stop/delete a task whose registered action could not be identified.
            raise RuntimeError('New task identity was not verified; no start or cleanup attempted')
        return self

    def _verify(self):
        actual = _document(_run('/Query', '/TN', self.name, '/XML').stdout)
        verify_definition(self.expected, actual)

    def start(self):
        if not self.created:
            raise RuntimeError('No owned task is registered')
        self._verify()
        _run('/Run', '/TN', self.name)

    def close(self):
        if self.created:
            self._verify()
            _run('/End', '/TN', self.name)
            _run('/Delete', '/TN', self.name, '/F')
            self.created = False

    def __exit__(self, *_):
        self.close()
