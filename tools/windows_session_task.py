"""Prepare one independent on-demand Windows session task; registers/runs nothing."""
import math
from pathlib import PureWindowsPath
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
