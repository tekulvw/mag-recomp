"""Synthetic bounded connected-budget fixtures; no game or service runs."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import patch
from tests import test_v212_connected_harness as connected_fixtures
from tools import v212_boot_probe as boot
from tools import v212_interactive_harness as ui
from tools import v212_connected_harness as connected


def identity():
    return dict(target='retail-v2.12',image='mage_g',scope=connected.SCOPE,actor='v212probe',auth_only=False,
        functional_budget_seconds=360,owner_readiness_sha256='b'*64,interactive_nonce='a'*32)


def ready_budget(record):
    now=datetime.now(timezone.utc)
    return dict(record,max_total_seconds=360,shared_client_log_bytes=boot.MAX_LOG_BYTES,single_run=True,
        issued_at_utc=(now-timedelta(seconds=1)).isoformat(),latest_start_utc=(now+timedelta(minutes=2)).isoformat(),
        capture_expires_at_utc=(now+timedelta(minutes=10)).isoformat())


class ConnectedBudgetTests(unittest.TestCase):
    def test_owned360_requires_connected_visible_mailbox_identity_and_keeps_cleanup(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            for changed in (dict(headless=True,input_mode='none'),dict(headless=False,input_mode='focus_checked_keyboard'),
                    dict(headless=False,input_mode='focus_checked_mailbox',identity={}),
                    dict(headless=False,input_mode='focus_checked_mailbox',identity=dict(identity(),actor='other')),
                    dict(headless=False,input_mode='focus_checked_mailbox',max_seconds=361)):
                options=dict(headless=False,input_mode='focus_checked_mailbox',identity=identity(),max_seconds=360);options.update(changed)
                with self.subTest(changed=changed),self.assertRaises(ValueError):boot.run_owned(['never-start'],{},root/'rejected',1,**options)
            result=boot.run_owned([sys.executable,'-c','print("synthetic connected long budget")'],{},root/'owned',1,
                identity(),headless=False,input_mode='focus_checked_mailbox',max_seconds=360)
            self.assertEqual(result['exit_code'],0);self.assertTrue(result['reaped'] and result['group_cleanup_verified'])
            self.assertEqual(result['live_group_after_cleanup'],[])

    def test_lower_boundaries_reject_duration_above_exact_selected_budget(self):
        selected=dict(identity(),functional_budget_seconds=181)
        session=dict(selected,offline=False,nonce='a'*32)
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            with self.assertRaises(ValueError):
                boot.run_owned(['never-start'],{},root/'owned',300,selected,
                    headless=False,input_mode='focus_checked_mailbox',max_seconds=360)
            with patch.object(ui,'run_owned') as launch,self.assertRaises(ValueError):
                ui.supervise(['never-start'],{},root/'supervised',300,selected,session,max_seconds=360)
            launch.assert_not_called()

    def test_long_GO_budget_exact_and_capture_covers_start_plus_cleanup(self):
        good=ready_budget({})
        proof=connected.validate_functional_budget(360,good)
        self.assertEqual(proof['maximum_total_seconds'],360);self.assertTrue(proof['quiet_high_volume_logs'])
        for change in ({'max_total_seconds':180},{'max_total_seconds':True},{'shared_client_log_bytes':boot.MAX_LOG_BYTES+1},
                {'single_run':False},{'capture_expires_at_utc':'2000-01-01T00:00:00+00:00'},
                {'issued_at_utc':'2099-01-01T00:00:00+00:00'},{'latest_start_utc':'2000-01-01T00:00:00+00:00'},
                {'capture_expires_at_utc':'2099-01-01T00:00:00'}, {'capture_expires_at_utc':None}):
            with self.subTest(change=change),self.assertRaises(ValueError):connected.validate_functional_budget(360,dict(good,**change))
        with self.assertRaises(ValueError):connected.validate_functional_budget(300,good)
        for field in ('max_total_seconds','issued_at_utc','latest_start_utc','capture_expires_at_utc'):
            record=dict(good);record.pop(field)
            with self.subTest(missing=field),self.assertRaises(ValueError):connected.validate_functional_budget(360,record)
        self.assertFalse(connected.validate_functional_budget(180,{})['quiet_high_volume_logs'])
        with self.assertRaises(ValueError):connected.validate_functional_budget(361,good)

    def test_RPC360_requires_connected_identity_and_never_extends_deadline(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);controls=root/'controls';controls.mkdir();(controls/'replies').mkdir()
            session=dict(identity(),schema_version=1,offline=False,nonce='a'*32,deadline_ms=361000)
            (root/'session.json').write_text(json.dumps(session));observed=[]
            def server():
                path=controls/'request.json';end=time.monotonic()+2
                while not path.exists() and time.monotonic()<end:time.sleep(.005)
                r=ui.read_json(path);observed.append(r)
                ui.publish(controls/'replies'/(r['request_id']+'.json'),json.dumps(dict(version=1,nonce='a'*32,request_id=r['request_id'],result={'ok':True})).encode())
            with patch.object(ui,'sdk_clock_ms',return_value=1000):
                for change in ({'offline':True},{'actor':'other'},{'functional_budget_seconds':180}):
                    (root/'session.json').write_text(json.dumps(dict(session,**change)))
                    with self.assertRaises(ValueError):ui.rpc_request(root,'status',max_seconds=360)
                    self.assertFalse((controls/'request.json').exists())
                (root/'session.json').write_text(json.dumps(session));worker=threading.Thread(target=server);worker.start()
                try:self.assertTrue(ui.rpc_request(root,'status',max_seconds=360)['ok'])
                finally:worker.join(timeout=3)
            self.assertEqual(observed[0]['kind'],'status');self.assertEqual(ui.read_json(root/'session.json')['deadline_ms'],361000)

    def test_connected360_exact_GO_quiet_engine_only_and_supervisor_bound(self):
        fixtures=connected_fixtures.ConnectedHarnessTests();self.addCleanup(fixtures.doCleanups)
        f=fixtures.fixture(engine_code="import os\nassert os.environ['PS3_VERBOSE']=='0'\nassert os.environ['PS3_HLE_UNRESOLVED']=='halt'\nassert os.environ['PS3_SYSCALL_UNRESOLVED']=='halt'",
            launcher_tail="assert 'PS3_VERBOSE' not in os.environ")
        f.ready.write_text(json.dumps(ready_budget(json.loads(f.ready.read_text()))))
        cap=dict(source_sha256={'runtime.c':boot.sha256_file(f.sdk/'runtime.c')},environment={'PS3_VERBOSE':'0'})
        with patch.object(connected,'validate_long_run_quiet_capability',return_value=cap) as quiet,patch('socket.socket',side_effect=AssertionError('no host socket')):
            result=fixtures.run_fixture(f,seconds=360)
        self.assertEqual(result['errors'],[]);self.assertEqual(result['deadline_seconds'],360)
        self.assertEqual(result['engine_capture']['exit_code'],0);self.assertEqual(quiet.call_count,2)
        self.assertTrue(result['engine_capture']['reaped'] and result['engine_capture']['group_cleanup_verified'])
        session=json.loads((f.root/'connected/session.json').read_text());self.assertEqual(session['functional_budget_seconds'],360)
        self.assertEqual(session['quiet_high_volume_capability'],cap)
        fixtures=connected_fixtures.ConnectedHarnessTests();self.addCleanup(fixtures.doCleanups);f=fixtures.fixture()
        for seconds in (181,360,361):
            with patch.object(connected,'run_owned') as launch,self.assertRaises(ValueError):fixtures.run_fixture(f,seconds=seconds)
            launch.assert_not_called()

    def test_long_mode_missing_quiet_source_rejected_before_launch(self):
        fixtures=connected_fixtures.ConnectedHarnessTests();self.addCleanup(fixtures.doCleanups);f=fixtures.fixture()
        f.ready.write_text(json.dumps(ready_budget(json.loads(f.ready.read_text()))))
        with patch.object(connected,'validate_long_run_quiet_capability',side_effect=ValueError('quiet source changed')),patch.object(connected,'run_owned') as launch:
            with self.assertRaisesRegex(ValueError,'quiet source'):fixtures.run_fixture(f,seconds=360)
            launch.assert_not_called()

    def test_default180_does_not_select_quiet_and_cap_sources_are_exact(self):
        fixtures=connected_fixtures.ConnectedHarnessTests();self.addCleanup(fixtures.doCleanups)
        f=fixtures.fixture(engine_code="import os\nassert 'PS3_VERBOSE' not in os.environ")
        with patch.object(connected,'validate_long_run_quiet_capability') as quiet,patch.dict(os.environ,{'PS3_VERBOSE':'0'}):
            result=fixtures.run_fixture(f,seconds=180);quiet.assert_not_called()
        self.assertEqual(result['deadline_seconds'],180);self.assertIsNone(result['quiet_high_volume_capability'])
        with tempfile.TemporaryDirectory() as td:
            sdk=Path(td);sources={}
            for relative in connected.LONG_RUN_QUIET_SOURCES:
                file=sdk/relative;file.parent.mkdir(parents=True,exist_ok=True);file.write_bytes(relative.encode());sources[relative]=boot.sha256_file(file)
            with patch.dict(connected.LONG_RUN_QUIET_SOURCES,sources,clear=True):
                proof=connected.validate_long_run_quiet_capability(dict(sdk_path=str(sdk),sdk_revision='whole'))
                self.assertEqual(proof['environment'],{'PS3_VERBOSE':'0'})
                file.write_bytes(b'changed')
                with self.assertRaises(ValueError):connected.validate_long_run_quiet_capability(dict(sdk_path=str(sdk),sdk_revision='whole'))
                file.unlink()
                with self.assertRaises(ValueError):connected.validate_long_run_quiet_capability(dict(sdk_path=str(sdk),sdk_revision='whole'))

    def test_long_supervisor_keeps_owned_timeout_cleanup_and_rejects_foreign_session(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/'controls/replies').mkdir(parents=True)
            session=dict(identity(),offline=False,nonce='a'*32,pad_file=str(root/'controls/pad'),deadline_ms=ui.sdk_clock_ms()+360000)
            with patch.object(ui,'run_owned') as launch,self.assertRaises(ValueError):
                ui.supervise(['never'],{},root/'bad',1,dict(identity(),interactive_nonce='c'*32),session,max_seconds=360)
            launch.assert_not_called()
            result=ui.supervise([sys.executable,'-c','import time;time.sleep(30)'],{},root/'owned',1,identity(),session,max_seconds=360)
            self.assertTrue(result['timed_out']);self.assertTrue(result['reaped'] and result['group_cleanup_verified'])
            self.assertEqual(result['live_group_after_cleanup'],[])

    def test_quiet_cap_rehash_and_strict_runtime_failure_remain_visible(self):
        for tamper in (False,True):
            fixtures=connected_fixtures.ConnectedHarnessTests();self.addCleanup(fixtures.doCleanups)
            code="print('[hle] UNRESOLVED NID 0x1234ABCD lr=0x00001000; halting');raise SystemExit(88)"
            f=fixtures.fixture(engine_code=code);f.ready.write_text(json.dumps(ready_budget(json.loads(f.ready.read_text()))))
            cap=dict(source_sha256={'runtime.c':boot.sha256_file(f.sdk/'runtime.c')},environment={'PS3_VERBOSE':'0'})
            original=connected.supervise
            def run(*args,**kwargs):
                result=original(*args,**kwargs)
                if tamper:(f.sdk/'runtime.c').write_bytes(b'changed after run')
                return result
            with patch.object(connected,'validate_long_run_quiet_capability',return_value=cap),patch.object(connected,'supervise',side_effect=run):
                result=fixtures.run_fixture(f,seconds=360)
            self.assertTrue(result['acceptance_failure']);self.assertEqual(result['stop_reason'],'unresolved_import')
            self.assertTrue(result['engine_capture']['reaped'] and result['engine_capture']['group_cleanup_verified'])
            if tamper:self.assertIn(str(f.sdk/'runtime.c'),result['input_changes_after_run'])

if __name__=='__main__':unittest.main()
