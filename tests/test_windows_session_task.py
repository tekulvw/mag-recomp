"""Task-definition preparation is pure data and cannot start a session."""
import importlib
import importlib.util
import unittest
import xml.etree.ElementTree as ET


class WindowsTaskPreparationTests(unittest.TestCase):
    def tool(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.windows_session_task'),
                             'Independent Windows session task definition is missing')
        return importlib.import_module('tools.windows_session_task')

    def settings(self):
        return dict(name='MAG212-' + '1' * 32, sid='S-1-5-21-100-200-300-1001',
                    executable=r'C:\source tools\runner.exe',
                    arguments=['--plan', r'C:\private\plan & context.json'],
                    directory=r'C:\private', seconds=600)

    def test_independent_on_demand_task_has_one_bounded_interactive_action(self):
        tool = self.tool()
        text = tool.task_xml(**self.settings())
        root = ET.fromstring(text)
        ns = {'t': 'http://schemas.microsoft.com/windows/2004/02/mit/task'}
        self.assertEqual(len(root.find('t:Triggers', ns)), 0)
        self.assertEqual(root.findtext('t:Principals/t:Principal/t:LogonType', namespaces=ns), 'InteractiveToken')
        self.assertEqual(root.findtext('t:Principals/t:Principal/t:RunLevel', namespaces=ns), 'LeastPrivilege')
        self.assertEqual(root.findtext('t:Settings/t:ExecutionTimeLimit', namespaces=ns), 'PT660S')
        self.assertEqual(root.findtext('t:Settings/t:WakeToRun', namespaces=ns), 'false')
        actions = root.find('t:Actions', ns)
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions.findtext('t:Exec/t:Command', namespaces=ns), r'C:\source tools\runner.exe')
        self.assertIn('"C:\\private\\plan & context.json"', actions.findtext('t:Exec/t:Arguments', namespaces=ns))
        self.assertNotIn('mag-fps-lane', text)

    def test_no_shared_name_privileged_principal_or_unbounded_action(self):
        for changes in ({'name': 'mag-fps-lane'}, {'sid': 'S-1-5-18'},
                        {'executable': 'relative.exe'}, {'directory': 'relative'},
                        {'seconds': 0}, {'seconds': 36000}, {'seconds': True},
                        {'arguments': ['--plan\nother']}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.tool().task_xml(**{**self.settings(), **changes})


if __name__ == '__main__':
    unittest.main()
