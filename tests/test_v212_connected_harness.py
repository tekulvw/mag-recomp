"""Synthetic launcher/visible-engine handoffs; never run a game or service."""
import importlib.util
import contextlib
import io
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from tests import test_v212_session_probe as fixtures
from tools import v212_boot_probe as boot
from tools import v212_interactive_harness as interactive


class ConnectedHarnessTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.v212_connected_harness'),
            'separate owner-GO connected harness is missing')
        from tools import v212_connected_harness
        return v212_connected_harness

    def fixture(self, **kwargs):
        owner = fixtures.SessionProbeTests(); self.addCleanup(owner.doCleanups)
        fixture = owner.fixture(**kwargs)
        module = self.module()
        prepare = interactive.ensure_bundle
        self.enterContext(patch.object(module, 'ensure_bundle',
            side_effect=lambda binary,digest:prepare(binary,digest,workspace=fixture.root)))
        self.enterContext(patch.object(module, 'validate_capability', return_value={'protocol':'D1'}))
        self.enterContext(patch.object(module, 'validate_http_capture_capability', return_value={
            'mode':'capture_only','source_sha256':{},'source_revision':'fixture'}))
        return fixture

    def run_fixture(self, fixture, **kwargs):
        module = self.module()
        # These are Python executable/ELF metadata fixtures, not native Mac UI.
        # Keep the production platform gate and isolate only this synthetic call.
        with patch.object(module.sys, 'platform', 'darwin'):
            return module.probe(fixture.binary, fixture.elf, fixture.engine_binary,
                fixture.engine_elf, fixture.disc, fixture.hdd, fixture.settings,
                fixture.ready, fixture.root/'connected', **kwargs)

    def test_local_news_route_requires_exact_literal_owner_tuple(self):
        module=self.module()
        route=dict(method='GET',scheme='http',host='192.168.1.10',port=80,path='/news/index.xml')
        self.assertEqual(module.validate_http_local_route(route),route)
        for field,value in [('method','POST'),('scheme','https'),('host','news.invalid'),
                ('host','8.8.8.8'),('host','169.254.1.1'),('host','010.0.0.1'),
                ('port',True),('port','80'),('port',0),('path','/news/index.xml?q=1'),
                ('path','/news/index.xml#part'),('path','/news\\index.xml'),('path','/news/ index.xml')]:
            with self.subTest(field=field,value=value),self.assertRaises(ValueError):
                module.validate_http_local_route(dict(route,**{field:value}))
        for value in (None,{},dict(route,extra=True)):
            with self.subTest(value=value),self.assertRaises(ValueError):module.validate_http_local_route(value)

    def local_news(self,fixture):
        route=dict(method='GET',scheme='http',host='127.0.0.1',port=80,path='/news/index.xml')
        ready=json.loads(fixture.ready.read_text());ready['http_local_route']=route
        fixture.ready.write_text(json.dumps(ready))
        receipt=fixture.root/'prepared-news.json';receipt.write_text('synthetic prepared chain')
        proof=dict(target='retail-v2.12',http_route=route,news_url='http://127.0.0.1/news',
            archive_sha256=boot.sha256_file(fixture.archive),settings_receipt_sha256=boot.sha256_file(fixture.settings),
            news_receipt_sha256=boot.sha256_file(receipt))
        sources={'runtime.c':boot.sha256_file(fixture.sdk/'runtime.c')}
        return route,receipt,proof,sources

    def test_local_news_is_engine_only_explicit_and_source_bound(self):
        module=self.module()
        code="""import os
assert os.environ['PS3RECOMP_HTTP_CAPTURE_ONLY']=='0'
assert {k:v for k,v in os.environ.items() if k.startswith('PS3RECOMP_HTTP_LOCAL_')}==dict(
 PS3RECOMP_HTTP_LOCAL_ONLY='1',PS3RECOMP_HTTP_LOCAL_METHOD='GET',PS3RECOMP_HTTP_LOCAL_HOST='127.0.0.1',
 PS3RECOMP_HTTP_LOCAL_PORT='80',PS3RECOMP_HTTP_LOCAL_PATH='/news/index.xml')
"""
        fixture=self.fixture(engine_code=code,launcher_tail="assert os.environ['PS3RECOMP_HTTP_CAPTURE_ONLY']=='1'\nassert not any(k.startswith('PS3RECOMP_HTTP_LOCAL_') for k in os.environ)")
        route,receipt,proof,sources=self.local_news(fixture)
        with patch.object(module,'validate_prepared_news',return_value=proof) as validate, \
             patch.object(module,'HTTP_LOCAL_SOURCES',sources), \
             patch.dict(os.environ,{'PS3RECOMP_HTTP_LOCAL_ONLY':'1','PS3RECOMP_HTTP_LOCAL_HOST':'8.8.8.8'}), \
             patch('socket.socket',side_effect=AssertionError('no host socket preflight')):
            result=self.run_fixture(fixture,seconds=180,local_news_http=True,news_receipt=receipt)
        self.assertEqual(result['errors'],[]);self.assertEqual(result['exit_code'],0)
        self.assertEqual(validate.call_count,2)
        self.assertFalse(result['http_capture_only']);self.assertTrue(result['local_news_http'])
        self.assertEqual(result['http_capture_only_by_phase'],dict(launcher=True,engine=False))
        self.assertEqual(result['http_local_route'],route)
        self.assertEqual(result['engine_identity']['http_capture_capability']['source_sha256'],sources)
        session=json.loads((fixture.root/'connected/session.json').read_text())
        self.assertFalse(session['http_capture_only']);self.assertEqual(session['prepared_news'],proof)
        self.assertEqual(result['deadline_seconds'],180);self.assertEqual(result['shared_log_limit'],boot.MAX_LOG_BYTES)

    def test_local_news_rejects_missing_go_receipt_route_or_cap_before_launch(self):
        module=self.module()
        for failure in ('go','route','receipt','cap'):
            fixture=self.fixture();route,receipt,proof,sources=self.local_news(fixture)
            if failure=='go':
                ready=json.loads(fixture.ready.read_text());del ready['http_local_route'];fixture.ready.write_text(json.dumps(ready))
            if failure=='route':proof=dict(proof,http_route=dict(route,path='/another/index.xml'))
            with self.subTest(failure=failure),patch.object(module,'validate_prepared_news',
                    **({'side_effect':ValueError('invalid news chain')} if failure=='receipt' else {'return_value':proof})), \
                 patch.object(module,'HTTP_LOCAL_SOURCES',{} if failure=='cap' else sources), \
                 patch.object(module,'run_owned') as run,patch.object(module,'supervise') as engine:
                with self.assertRaises(ValueError):self.run_fixture(fixture,local_news_http=True,news_receipt=receipt)
                run.assert_not_called();engine.assert_not_called()
            self.assertFalse((fixture.root/'connected').exists())
        for selected,receipt in ((True,None),(False,Path('unused')),(1,Path('unused'))):
            with self.subTest(selected=selected,receipt=receipt),self.assertRaises(ValueError):
                module.probe(*([Path('/unused')]*9),local_news_http=selected,news_receipt=receipt)

    def test_local_http_component_requires_all_files_even_for_capture(self):
        module=self.module()
        with tempfile.TemporaryDirectory() as td:
            sdk=Path(td);source=sdk/'http.c';header=sdk/'policy.h';utility=sdk/'uri.c'
            files={source:b'synthetic transport',header:b'synthetic policy',utility:b'synthetic URI parser'}
            for path,payload in files.items():path.write_bytes(payload)
            sources={path.name:boot.sha256_file(path) for path in files}
            runtime=dict(sdk_path=str(sdk),sdk_revision='a'*40)
            route=dict(method='GET',scheme='http',host='127.0.0.1',port=80,path='/news/index.xml')
            with patch.object(module,'HTTP_CAPTURE_SOURCES',{'old.c':'0'*64}),patch.object(module,'HTTP_LOCAL_SOURCES',sources):
                self.assertEqual(module.validate_http_capture_capability(runtime)['source_sha256'],sources)
                self.assertEqual(module.validate_http_local_capability(runtime,route)['source_sha256'],sources)
                for path,payload in files.items():
                    path.write_bytes(b'changed')
                    for call in (lambda:module.validate_http_capture_capability(runtime),lambda:module.validate_http_local_capability(runtime,route)):
                        with self.subTest(file=path.name),self.assertRaises(ValueError):call()
                    path.write_bytes(payload)
                utility.unlink()
                with self.assertRaises(ValueError):module.validate_http_local_capability(runtime,route)

    def test_local_news_rehashes_chain_and_sdk_and_rejects_handoff_tamper(self):
        module=self.module()
        for changed in ('receipt','sdk','handoff'):
            fixture=self.fixture();route,receipt,proof,sources=self.local_news(fixture)
            original=module.run_owned if changed=='handoff' else module.supervise
            target=fixture.sdk/'runtime.c' if changed=='sdk' else receipt
            def tamper(*args,**kwargs):
                capture=original(*args,**kwargs);target.write_bytes(b'changed after owned phase');return capture
            name='run_owned' if changed=='handoff' else 'supervise'
            with self.subTest(changed=changed),patch.object(module,'validate_prepared_news',return_value=proof), \
                 patch.object(module,'HTTP_LOCAL_SOURCES',sources),patch.object(module,name,side_effect=tamper):
                result=self.run_fixture(fixture,seconds=4,local_news_http=True,news_receipt=receipt)
            self.assertTrue(result['errors']);self.assertIn(str(target),result['input_changes_after_run'])
            if changed=='handoff':self.assertFalse(result['engine_process_started'])

    def test_ppu_store_fallback_source_capability_is_exact(self):
        module=self.module()
        with tempfile.TemporaryDirectory() as td:
            sdk=Path(td);sources={}
            for name in ('runtime/ppu/ppu_loader.cpp','runtime/ppu/ppu_memory.h'):
                file=sdk/name;file.parent.mkdir(parents=True,exist_ok=True);file.write_bytes(name.encode());sources[name]=boot.sha256_file(file)
            with patch.dict(module.PPU_STORE_FALLBACK_SOURCES,sources,clear=True):
                proof=module.validate_ppu_store_fallback_capability(dict(sdk_path=str(sdk),sdk_revision='whole-candidate'))
                self.assertEqual(proof['environment'],{'PPU_WWATCH':'0'})
                self.assertIsNone(proof['watched_address']);self.assertFalse(proof['target_logging'])
                self.assertEqual(proof['source_revision'],'whole-candidate')
                file.write_bytes(b'changed')
                with self.assertRaises(ValueError):module.validate_ppu_store_fallback_capability(dict(sdk_path=str(sdk),sdk_revision='whole-candidate'))
                file.unlink()
                with self.assertRaises(ValueError):module.validate_ppu_store_fallback_capability(dict(sdk_path=str(sdk),sdk_revision='whole-candidate'))

    def store_fallback_cap(self,fixture):
        return dict(mode='ppu_store_fallback',environment={'PPU_WWATCH':'0'},
            source_sha256={'runtime.c':boot.sha256_file(fixture.sdk/'runtime.c')},watched_address=None,target_logging=False)

    def test_ppu_store_fallback_engine_only_and_default_off(self):
        module=self.module()
        fixture=self.fixture(engine_code="import os\nassert os.environ['PPU_WWATCH']=='0'\nassert 'PPU_WW_GUARD' not in os.environ\nassert 'VM_WRITE_WATCH' not in os.environ\nassert 'PS3RECOMP_COH_VERSIONS' not in os.environ",
            launcher_tail="assert 'PPU_WWATCH' not in os.environ")
        cap=self.store_fallback_cap(fixture)
        with patch.object(module,'validate_ppu_store_fallback_capability',return_value=cap) as checked, \
             patch.dict(os.environ,{'PPU_WWATCH':'BAD','PPU_WW_GUARD':'1','VM_WRITE_WATCH':'1','PS3RECOMP_COH_VERSIONS':'1'}), \
             patch('socket.socket',side_effect=AssertionError('no network preflight')):
            result=self.run_fixture(fixture,seconds=180,ppu_store_fallback=True)
        self.assertEqual(result['errors'],[]);self.assertEqual(result['engine_capture']['exit_code'],0)
        self.assertEqual(checked.call_count,2);self.assertTrue(result['ppu_store_fallback'])
        self.assertEqual(result['ppu_store_fallback_capability'],cap)
        session=json.loads((fixture.root/'connected/session.json').read_text());self.assertEqual(session['ppu_store_fallback_capability'],cap)
        fixture=self.fixture(engine_code="import os\nassert 'PPU_WWATCH' not in os.environ")
        with patch.object(module,'validate_ppu_store_fallback_capability') as checked,patch.dict(os.environ,{'PPU_WWATCH':'0'}):
            result=self.run_fixture(fixture,seconds=4);checked.assert_not_called()
        self.assertFalse(result['ppu_store_fallback']);self.assertIsNone(result['ppu_store_fallback_capability'])

    def test_ppu_store_fallback_rejects_before_launch_and_rehashes(self):
        module=self.module();fixture=self.fixture()
        with patch.object(module,'validate_ppu_store_fallback_capability',side_effect=ValueError('fallback source changed')),patch.object(module,'run_owned') as launched:
            with self.assertRaisesRegex(ValueError,'fallback source'):self.run_fixture(fixture,ppu_store_fallback=True)
            launched.assert_not_called()
        fixture=self.fixture();cap=self.store_fallback_cap(fixture);original=module.supervise
        def changed(*args,**kwargs):
            result=original(*args,**kwargs);(fixture.sdk/'runtime.c').write_bytes(b'changed');return result
        with patch.object(module,'validate_ppu_store_fallback_capability',return_value=cap),patch.object(module,'supervise',side_effect=changed):
            result=self.run_fixture(fixture,seconds=4,ppu_store_fallback=True)
        self.assertTrue(result['errors']);self.assertIn(str(fixture.sdk/'runtime.c'),result['input_changes_after_run'])
        for value in (None,1,'0'):
            with self.assertRaises(ValueError):module.probe(*([Path('/unused')]*9),ppu_store_fallback=value)

    def ref_cap(self,fixture):
        from tools import v212_gcm_ref_profile as ref
        return dict(native_source_sha256={name:boot.sha256_file(ref.ROOT/name) for name in ref.SOURCES.values()},
            sdk_source_sha256={'runtime.c':boot.sha256_file(fixture.sdk/'runtime.c')},
            limits=dict(minimum_wait_us=250000,interval_us=1000000,records=8),current_racy=True)

    def test_gcm_ref_observer_engine_only_and_bounded(self):
        module=self.module()
        fixture=self.fixture(engine_code="import os\nassert os.environ['MAG_V212_GCM_REF_TRACE']=='1'\nassert os.environ['PS3RECOMP_HTTP_CAPTURE_ONLY']=='1'",
            launcher_tail="assert 'MAG_V212_GCM_REF_TRACE' not in os.environ")
        cap=self.ref_cap(fixture)
        with patch.object(module,'validate_gcm_ref_capability',return_value=cap) as checked, \
             patch.dict(os.environ,{'MAG_V212_GCM_REF_TRACE':'1'}), \
             patch('socket.socket',side_effect=AssertionError('no host socket')):
            result=self.run_fixture(fixture,seconds=180,trace_gcm_ref_wait=True)
        self.assertEqual(result['errors'],[]);self.assertTrue(result['engine_process_started'])
        self.assertEqual(result['engine_capture']['exit_code'],0)
        self.assertTrue(result['trace_gcm_ref_wait']);self.assertEqual(result['gcm_ref_observer'],cap)
        self.assertEqual(checked.call_count,2)
        session=json.loads((fixture.root/'connected/session.json').read_text())
        self.assertEqual(session['gcm_ref_observer'],cap)
        self.assertEqual(session['diagnostic_limits'],dict(scope='engine_only',total_deadline_seconds=180,shared_log_limit=boot.MAX_LOG_BYTES))

    def test_gcm_ref_default_off_missing_cap_and_nonboolean_rejected(self):
        module=self.module();fixture=self.fixture(engine_code="import os\nassert 'MAG_V212_GCM_REF_TRACE' not in os.environ")
        with patch.object(module,'validate_gcm_ref_capability') as checked,patch.dict(os.environ,{'MAG_V212_GCM_REF_TRACE':'1'}):
            result=self.run_fixture(fixture,seconds=4);checked.assert_not_called()
        self.assertFalse(result['trace_gcm_ref_wait']);self.assertIsNone(result['gcm_ref_observer'])
        fixture=self.fixture()
        with patch.object(module,'validate_gcm_ref_capability',side_effect=ValueError('GCM query source changed')), \
             patch.object(module,'run_owned') as launched:
            with self.assertRaisesRegex(ValueError,'GCM query source'):self.run_fixture(fixture,trace_gcm_ref_wait=True)
            launched.assert_not_called()
        self.assertFalse((fixture.root/'connected').exists())
        for value in (None,1,'1'):
            with self.assertRaises(ValueError):module.probe(*([Path('/unused')]*9),trace_gcm_ref_wait=value)

    def test_gcm_ref_sources_rehashed_after_run(self):
        module=self.module();fixture=self.fixture();cap=self.ref_cap(fixture);original=module.supervise
        def changed(*args,**kwargs):
            result=original(*args,**kwargs);(fixture.sdk/'runtime.c').write_bytes(b'changed');return result
        with patch.object(module,'validate_gcm_ref_capability',return_value=cap),patch.object(module,'supervise',side_effect=changed):
            result=self.run_fixture(fixture,seconds=4,trace_gcm_ref_wait=True)
        self.assertIn(str(fixture.sdk/'runtime.c'),result['input_changes_after_run']);self.assertTrue(result['errors'])

    def recorder_caps(self, fixture):
        from tools import v212_renderer_atomics as atomics
        from tools import v212_wws_fence_profile as fence
        from tools.prepare_inputs import ROOT,sha256_file
        native={name:sha256_file(ROOT/name) for name in atomics.SOURCES.values()}
        fence_cap=dict(source_sha256={name:sha256_file(ROOT/name) for name in fence.CAPABILITY_SOURCES.values()},
            snapshot_limit=8,minimum_wait_us=250000)
        atomic_cap=dict(native_source_sha256=native,sdk_source_sha256={'runtime.c':sha256_file(fixture.sdk/'runtime.c')},
            capacity=256,dump_count=1,trigger='qualified target gate',runtime_accepted=False)
        return fence_cap,atomic_cap

    def test_connected_recorder_is_engine_only_bounded_and_source_retained(self):
        module=self.module()
        code="import os\nassert os.environ['MAG_V212_RENDERER_PRODUCER_ATOMICS']=='1'\nassert os.environ['MAG_V212_WWS_FENCE_TRACE']=='1'\nassert os.environ['PS3RECOMP_HTTP_CAPTURE_ONLY']=='1'"
        tail="assert 'MAG_V212_RENDERER_PRODUCER_ATOMICS' not in os.environ\nassert 'MAG_V212_WWS_FENCE_TRACE' not in os.environ"
        fixture=self.fixture(engine_code=code,launcher_tail=tail)
        fence,atomic=self.recorder_caps(fixture)
        with patch.object(module,'validate_fence_capability',return_value=fence) as f, \
             patch.object(module,'validate_renderer_atomic_capability',return_value=atomic) as a, \
             patch.dict(os.environ,{'MAG_V212_RENDERER_PRODUCER_ATOMICS':'1','MAG_V212_WWS_FENCE_TRACE':'1'}), \
             patch('socket.socket',side_effect=AssertionError('no network preflight')):
            result=self.run_fixture(fixture,seconds=180,trace_renderer_producer_atomics=True)
        self.assertEqual(result['errors'],[]);self.assertTrue(result['engine_process_started'])
        self.assertEqual(result['engine_capture']['exit_code'],0)
        self.assertTrue(result['trace_renderer_producer_atomics'] and result['trace_wws_fence'])
        self.assertEqual(result['renderer_producer_atomic_observer'],atomic)
        self.assertEqual(result['diagnostic_limits'],dict(scope='engine_only',total_deadline_seconds=180,shared_log_limit=boot.MAX_LOG_BYTES))
        session=json.loads((fixture.root/'connected/session.json').read_text())
        self.assertTrue(session['trace_renderer_producer_atomics'] and session['trace_wws_fence'])
        self.assertEqual(session['renderer_producer_atomic_observer'],atomic)
        self.assertEqual(f.call_count,2);self.assertEqual(a.call_count,2)
        self.assertEqual(f.call_args.args,(fixture.engine_binary,))
        self.assertEqual(a.call_args.args[0],fixture.engine_binary)
        self.assertEqual(a.call_args.args[1]['sdk_path'],str(fixture.sdk))

    def test_connected_recorder_default_off_and_rejects_missing_cap_before_launch(self):
        module=self.module();fixture=self.fixture(engine_code="import os\nassert 'MAG_V212_RENDERER_PRODUCER_ATOMICS' not in os.environ\nassert 'MAG_V212_WWS_FENCE_TRACE' not in os.environ")
        with patch.object(module,'validate_renderer_atomic_capability') as a,patch.object(module,'validate_fence_capability') as f, \
             patch.dict(os.environ,{'MAG_V212_RENDERER_PRODUCER_ATOMICS':'1','MAG_V212_WWS_FENCE_TRACE':'1'}):
            result=self.run_fixture(fixture,seconds=4)
            a.assert_not_called();f.assert_not_called()
        self.assertFalse(result['trace_renderer_producer_atomics']);self.assertIsNone(result['renderer_producer_atomic_observer'])
        fixture=self.fixture();fence,_=self.recorder_caps(fixture)
        with patch.object(module,'validate_fence_capability',return_value=fence), \
             patch.object(module,'validate_renderer_atomic_capability',side_effect=ValueError('changed recorder source')), \
             patch.object(module,'run_owned') as launch,patch.object(module,'supervise') as engine:
            with self.assertRaisesRegex(ValueError,'recorder source'):
                self.run_fixture(fixture,seconds=4,trace_renderer_producer_atomics=True)
            launch.assert_not_called();engine.assert_not_called()
        self.assertFalse((fixture.root/'connected').exists())

    def test_connected_recorder_rehashes_after_run_and_rejects_nonboolean(self):
        module=self.module();fixture=self.fixture();fence,atomic=self.recorder_caps(fixture)
        original=module.supervise
        def changed(*args,**kwargs):
            result=original(*args,**kwargs);(fixture.sdk/'runtime.c').write_bytes(b'changed after engine');return result
        with patch.object(module,'validate_fence_capability',return_value=fence), \
             patch.object(module,'validate_renderer_atomic_capability',return_value=atomic), \
             patch.object(module,'supervise',side_effect=changed):
            result=self.run_fixture(fixture,seconds=4,trace_renderer_producer_atomics=True)
        self.assertIn(str(fixture.sdk/'runtime.c'),result['input_changes_after_run']);self.assertTrue(result['errors'])
        fixture=self.fixture();fence,atomic=self.recorder_caps(fixture)
        fence['source_sha256']={};atomic['native_source_sha256']={}
        native=fixture.sdk.parent/'native-observer.cpp';native.write_bytes(b'synthetic observer')
        atomic['native_source_sha256']={native.name:boot.sha256_file(native)}
        def changed_native(*args,**kwargs):
            result=original(*args,**kwargs);native.write_bytes(b'changed after engine');return result
        with patch.object(module,'ROOT',native.parent), \
             patch.object(module,'validate_fence_capability',return_value=fence), \
             patch.object(module,'validate_renderer_atomic_capability',return_value=atomic), \
             patch.object(module,'supervise',side_effect=changed_native):
            result=self.run_fixture(fixture,seconds=4,trace_renderer_producer_atomics=True)
        self.assertIn(str(native),result['input_changes_after_run']);self.assertTrue(result['errors'])
        for value in (None,1,'1'):
            with self.subTest(value=value),self.assertRaises(ValueError):
                module.probe(*([Path('/unused')]*9),trace_renderer_producer_atomics=value)

    def test_exact_strict_runtime_failures_are_not_cleanup_success(self):
        module=self.module()
        cases=[('[hle] UNRESOLVED NID 0x1234ABCD lr=0x00001000 r3..r6=0 0 0 0; halting\n',88,'unresolved_import'),
            ('[ppu] UNRESOLVED syscall 999 lr=0x00001000 tid=1 r3=0 r4=0 r5=0 r6=0\n',87,'unresolved_syscall'),
            ('[mag] unsupported retail SPU fixture in fixture_function\n',86,'unsupported_lift'),
            ('[mag] unsupported lifted code in fixture_function\n',86,'unsupported_lift'),
            ('[hle] UNRESOLVED NID 0x1234ABCD lr=0x00001000; halting\r\n',88,'unresolved_import'),
            ('[cellHttp] DIAGNOSTIC STOP before network method=GET hostname=fixture.invalid port=80 path=/fixture\n',85,'http_endpoint_unqualified')]
        for text,code,outcome in cases:
            with self.subTest(outcome=outcome):
                record=module.classify_runtime_capture(text,dict(exit_code=code,reaped=True,group_cleanup_verified=True))
                self.assertEqual(record['outcome'],outcome)
                self.assertTrue(record['acceptance_failure'])
                self.assertFalse(record['acceptance_verified'])
                self.assertLessEqual(len(record['failure_detail']),2048)
        unclassified=module.classify_runtime_capture('ordinary output\n',dict(exit_code=88))
        self.assertEqual(unclassified['outcome'],'strict_runtime_exit')
        self.assertTrue(unclassified['acceptance_failure'])

    def test_planned_timeout_and_unknown_nonhalting_logs_claim_no_acceptance(self):
        module=self.module()
        for text,capture,outcome in [
            ('ordinary output\n',dict(exit_code=-15,timed_out=True),'timeout'),
            ('unresolved diagnostic spelling in ordinary text\n',dict(exit_code=0),'process_exited'),
            ('[hle] UNRESOLVED NID 0x1234ABCD -> known_name (unregistered import)\n',dict(exit_code=0),'process_exited'),
            ('[cellHttp] DIAGNOSTIC STOP before network method=GET hostname=fixture.invalid port=80 path=/fixture\n',dict(exit_code=0),'process_exited')]:
            with self.subTest(outcome=outcome):
                record=module.classify_runtime_capture(text,capture)
                self.assertEqual(record['outcome'],outcome)
                self.assertFalse(record['acceptance_failure'])
                self.assertFalse(record['acceptance_verified'])
        with self.assertRaises(ValueError):
            module.classify_runtime_capture('x'*(boot.MAX_LOG_BYTES+1),dict(exit_code=0))

    def test_strict_engine_exit_is_reported_even_when_group_cleanup_succeeds(self):
        fixture=self.fixture(engine_code="print('[hle] UNRESOLVED NID 0x1234ABCD lr=0x00001000; halting',flush=True)\nraise SystemExit(88)")
        result=self.run_fixture(fixture,seconds=4)
        self.assertTrue(result['engine_capture']['reaped'] and result['engine_capture']['group_cleanup_verified'])
        self.assertEqual(result['stop_reason'],'unresolved_import')
        self.assertTrue(result['acceptance_failure'])
        self.assertFalse(result['acceptance_verified'])
        self.assertTrue(result['errors'])
        self.assertEqual(result['functional_outcome']['outcome'],'unresolved_import')

    def test_final_native_input_record_binds_identity_and_marks_stale_observations(self):
        module=self.module()
        with tempfile.TemporaryDirectory() as td:
            pad=Path(td)/'pad';session=dict(pad_file=str(pad),nonce='a'*32)
            state=dict(version=1,protocol='D1',nonce='a'*32,pid=42,window_id=7,
                focus_generation=3,focused=False,osk_active=True,osk_focused=True,osk_token=1,clock_ms=1000)
            Path(str(pad)+'.state').write_text(json.dumps(state))
            lines=['[cellOskDialog] LoadAsync native token=1 limit=16 panels=0x01000000',
                '[cellOskDialog] native control ready token=1']
            with patch.object(module,'sdk_clock_ms',return_value=1100):
                record=module.native_input_observation(session,dict(pid=42,ownership_verified=True),lines)
            self.assertTrue(record['identity_verified'] and record['historical'])
            self.assertFalse(record['live_proof'] or record['stale'])
            self.assertTrue(record['last_observed_osk_active'] and record['awaiting_native_osk_at_last_observation'])
            with patch.object(module,'sdk_clock_ms',return_value=1100):
                loading=module.native_input_observation(session,dict(pid=42,ownership_verified=True),lines[:1])
            self.assertTrue(loading['last_observed_osk_active'])
            self.assertFalse(loading['awaiting_native_osk_at_last_observation'])
            with patch.object(module,'sdk_clock_ms',return_value=1300):
                record=module.native_input_observation(session,dict(pid=42,ownership_verified=True),lines)
            self.assertTrue(record['stale'] and record['historical'])
            self.assertTrue(record['awaiting_native_osk_at_last_observation'])
            self.assertTrue(record['last_observed_osk_active'])
            state['focus_generation']=0;Path(str(pad)+'.state').write_text(json.dumps(state))
            with patch.object(module,'sdk_clock_ms',return_value=1100):
                record=module.native_input_observation(session,dict(pid=42,ownership_verified=True),lines)
            self.assertFalse(record['identity_verified'])
            self.assertNotIn('state',record)
            self.assertIsNone(record['awaiting_native_osk_at_last_observation'])
            state['focus_generation']=3
            state['nonce']='b'*32;Path(str(pad)+'.state').write_text(json.dumps(state))
            with patch.object(module,'sdk_clock_ms',return_value=1100):
                record=module.native_input_observation(session,dict(pid=42,ownership_verified=True),lines)
            self.assertFalse(record['identity_verified'])
            self.assertNotIn('state',record)

    def test_cli_fails_strict_runtime_exit_but_timeout_remains_capture_only(self):
        module=self.module()
        arguments=['connected','run','--ppu-store-fallback','--trace-renderer-producer-atomics','--local-news-http','--news-receipt','prepared-news.json']
        for name in ('launcher-binary','launcher-elf','engine-binary','engine-elf',
                     'disc-root','hdd-root','settings-receipt','owner-readiness','output'):
            arguments+=['--'+name,'fixture']
        for failure in (True,False):
            record=dict(engine_capture=dict(reaped=True,group_cleanup_verified=True),
                acceptance_failure=failure,acceptance_verified=False,
                errors=['engine runtime failure: unresolved_import (exit 88)'] if failure else [],
                stop_reason='unresolved_import' if failure else 'engine_capture_stopped')
            with self.subTest(failure=failure), patch.object(module.sys,'argv',arguments), \
                    patch.object(module,'probe',return_value=record) as run, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(module.main(),1 if failure else 0)
                self.assertIs(run.call_args.kwargs['trace_renderer_producer_atomics'],True)
                self.assertIs(run.call_args.kwargs['local_news_http'],True)
                self.assertIs(run.call_args.kwargs['ppu_store_fallback'],True)
                self.assertEqual(run.call_args.kwargs['news_receipt'],Path('prepared-news.json'))

    def test_http_capture_capability_requires_exact_present_source(self):
        module=self.module()
        with tempfile.TemporaryDirectory() as td:
            sdk=Path(td);source=sdk/'libs/network/cellHttp.c';source.parent.mkdir(parents=True)
            runtime=dict(sdk_path=str(sdk),sdk_revision='fixture-revision')
            expected=hashlib.sha256(b'synthetic capture guard').hexdigest()
            with patch.object(module,'HTTP_CAPTURE_SOURCES',{'libs/network/cellHttp.c':expected}):
                with self.assertRaisesRegex(ValueError,'HTTP capture'):
                    module.validate_http_capture_capability(runtime)
                source.write_bytes(b'synthetic capture guard')
                proof=module.validate_http_capture_capability(runtime)
                self.assertEqual(proof['mode'],'capture_only')
                self.assertEqual(proof['source_sha256']['libs/network/cellHttp.c'],expected)
                source.write_bytes(b'changed')
                with self.assertRaises(ValueError):module.validate_http_capture_capability(runtime)

    def test_missing_http_capture_capability_refuses_before_either_phase(self):
        fixture=self.fixture();module=self.module()
        for effects in ([ValueError('HTTP capture source missing')],
                        [dict(mode='capture_only',source_sha256={}),ValueError('HTTP capture source missing')]):
            with self.subTest(failing_phase=len(effects)), \
                    patch.object(module,'validate_http_capture_capability',side_effect=effects), \
                    patch.object(module,'run_owned') as run,patch.object(module,'supervise') as engine:
                with self.assertRaisesRegex(ValueError,'HTTP capture'):
                    self.run_fixture(fixture,seconds=4)
                run.assert_not_called();engine.assert_not_called()
            self.assertFalse((fixture.root/'connected').exists())

    def test_http_endpoint_diagnostic_stops_without_fake_success_and_reaps(self):
        fixture=self.fixture(engine_code="print('[cellHttp] DIAGNOSTIC STOP before network method=GET hostname=fixture.invalid port=80 path=/fixture',flush=True)\nraise SystemExit(85)")
        result=self.run_fixture(fixture,seconds=4)
        self.assertEqual(result['exit_code'],85)
        self.assertEqual(result['stop_reason'],'http_endpoint_unqualified')
        self.assertTrue(result['acceptance_failure'])
        self.assertTrue(result['engine_capture']['reaped'] and result['engine_capture']['group_cleanup_verified'])
        self.assertEqual(result['functional_outcome']['outcome'],'http_endpoint_unqualified')

    def test_auth_only_readiness_and_invalid_budget_reject_before_input_or_output(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); ready = root/'ready.json'
            ready.write_text(json.dumps(fixtures.fixtures.readiness()))
            for seconds in (0, 181, True, float('nan'), 180):
                with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                    module.probe(*(root/name for name in ('launcher','launcher.elf','engine','engine.elf',
                        'disc','hdd','settings')), ready, root/'out', seconds=seconds)
            self.assertFalse((root/'out').exists())

    def test_linux_rejects_native_request_but_runs_platform_isolated_synthetic_handoff(self):
        module = self.module()
        with patch.object(module.sys, 'platform', 'linux'):
            with tempfile.TemporaryDirectory() as td:
                root = Path(td); ready = root/'ready.json'
                ready.write_text(json.dumps(fixtures.ready_session()))
                with self.assertRaisesRegex(ValueError, 'requires macOS'):
                    module.probe(*(root/name for name in ('launcher','launcher.elf','engine','engine.elf',
                        'disc','hdd','settings')), ready, root/'out', seconds=4)
                self.assertFalse((root/'out').exists())
            fixture = self.fixture()
            result = self.run_fixture(fixture, seconds=4)
            self.assertTrue(result['engine_process_started'])
            self.assertEqual(result['errors'], [])
            self.assertEqual(module.sys.platform, 'linux')

    def test_full_go_exact_request_launches_hash_identical_bundle_with_fresh_actor(self):
        code = '''import os,pathlib,sys
assert os.environ['PS3RECOMP_HTTP_CAPTURE_ONLY']=='1'
assert not any(k.startswith('PS3RECOMP_HTTP_LOCAL_') for k in os.environ)
assert os.environ['MAG_LOCAL_ACCOUNT_NAME']=='v212probe'
assert os.environ['MAG_LOCAL_NO_TICKET']=='1'
assert os.environ['PS3_NET_ONLINE']=='1' and os.environ['PS3_NET_TRACE']=='1'
assert os.environ['PS3_BOOT_PATH']=='/dev_hdd0/game/BCUS98110/USRDIR/bin/mage_g.self'
assert os.environ['PAD_FILE_PROTOCOL']=='D1' and os.environ['PAD_NO_KEYBOARD']=='1'
assert os.environ['PS3RECOMP_OSK_INITIAL_TEXT']=='v212probe'
assert 'PS3RECOMP_METAL_HEADLESS' not in os.environ and 'SDL_VIDEODRIVER' not in os.environ
assert os.environ['PS3RECOMP_METAL_FRAME_DUMP_FIRST_NONBLACK']=='0'
assert 'PS3_NETCTL_IPV4_OVERRIDE' not in os.environ and 'PS3_ARGV' not in os.environ
assert not any(k.startswith(('MAG_HANDOFF_','MAG_ENGINE_')) for k in os.environ)
assert not pathlib.Path(sys.argv[0]).with_suffix('.receipt.json').exists()
print('synthetic connected engine')
'''
        fixture = self.fixture(engine_code=code,launcher_tail="assert os.environ['PS3RECOMP_HTTP_CAPTURE_ONLY']=='1'")
        module = self.module(); calls = []
        original = module.supervise
        def capture(command, env, output, seconds, identity, session, **kwargs):
            calls.append((command, seconds, kwargs, session))
            return original(command, env, output, seconds, identity, session, **kwargs)
        with patch.object(module, 'supervise', side_effect=capture), \
                patch.dict(os.environ,{'PS3RECOMP_HTTP_LOCAL_ONLY':'1','PS3RECOMP_HTTP_LOCAL_HOST':'8.8.8.8'}), \
                patch('socket.socket', side_effect=AssertionError('no preflight')):
            result = self.run_fixture(fixture, seconds=180, movies=True, osk_initial_text='v212probe')
        self.assertTrue(result['engine_process_started']); self.assertEqual(result['exit_code'], 0)
        self.assertEqual(result['errors'], []); self.assertEqual(result['input_changes_after_run'], [])
        first, child = result['launcher_capture'], result['engine_capture']
        self.assertEqual(first['deadline_seconds'], 60)
        self.assertLess(child['deadline_seconds'], 180)
        self.assertGreater(child['deadline_seconds'], 170)
        self.assertTrue(first['headless']); self.assertEqual(first['input'], 'none')
        self.assertFalse(child['headless']); self.assertEqual(child['input'], 'focus_checked_mailbox')
        for capture in (first, child):
            self.assertTrue(capture['reaped'] and capture['group_cleanup_verified'])
        self.assertNotEqual(first['owned_process_group'], child['owned_process_group'])
        command, seconds, options, session = calls[0]
        self.assertEqual(options['max_seconds'], 180)
        self.assertEqual(options['log_limit'], boot.MAX_LOG_BYTES-first['log_bytes'])
        self.assertEqual(boot.sha256_file(Path(command[0])), boot.sha256_file(fixture.engine_binary))
        self.assertFalse(session['offline']); self.assertEqual(session['actor'], 'v212probe')
        self.assertTrue(result['http_capture_only'] and session['http_capture_only'])
        self.assertEqual(session['http_capture_capability']['mode'],'capture_only')
        self.assertTrue(first['http_capture_only'] and child['http_capture_only'])
        mapping = json.loads((fixture.root/'connected/handoff-mapping.json').read_text())
        self.assertEqual(mapping['binary'], str(fixture.engine_binary))
        self.assertEqual(mapping['command'][0], str(fixture.engine_binary))

    def test_wrong_nonce_and_changed_source_refuse_engine(self):
        cases = [dict(request_token='b'*32), dict(launcher_tail=
            'pathlib.Path(os.environ["MAG_ENGINE_SELF"]).write_bytes(b"changed")')]
        for case in cases:
            with self.subTest(case=case):
                fixture = self.fixture(**case)
                result = self.run_fixture(fixture, seconds=4)
                self.assertFalse(result['engine_process_started'])
                self.assertTrue(result['errors'])
                self.assertTrue(result['launcher_capture']['reaped'])
                self.doCleanups()

    def test_shared_console_budget_stops_and_reaps_visible_engine(self):
        fixture = self.fixture(launcher_tail='print("a"*399,flush=True)',
            engine_code='import os\nwhile True: os.write(1,b"x"*4096)')
        result = self.run_fixture(fixture, seconds=4, log_limit=1024)
        self.assertTrue(result['engine_process_started'])
        self.assertEqual(result['log_bytes_total'], 1024)
        self.assertTrue(result['engine_capture']['log_limit_reached'])
        self.assertTrue(result['engine_capture']['reaped'] and result['engine_capture']['group_cleanup_verified'])

    def test_remaining_deadline_refuses_second_phase(self):
        fixture = self.fixture(launcher_tail='time.sleep(.2)')
        result = self.run_fixture(fixture, seconds=1)
        self.assertFalse(result['engine_process_started'])
        self.assertEqual(result['stop_reason'], 'deadline_budget')

    def test_changed_owner_go_after_launcher_prevents_engine(self):
        fixture = self.fixture()
        module = self.module(); original = module.run_owned
        def capture(*args, **kwargs):
            result = original(*args, **kwargs)
            fixture.ready.write_bytes(fixture.ready.read_bytes()+b' ')
            return result
        with patch.object(module, 'run_owned', side_effect=capture):
            result = self.run_fixture(fixture, seconds=4)
        self.assertFalse(result['engine_process_started'])
        self.assertIn(str(fixture.ready), result['input_changes_after_run'])
        self.assertTrue(result['errors'])

    def test_launched_bundle_copy_is_retained_without_changing_canonical_mapping(self):
        fixture = self.fixture(engine_code='import pathlib,sys\npathlib.Path(sys.argv[0]).write_bytes(b"changed")')
        before = boot.sha256_file(fixture.engine_binary)
        result = self.run_fixture(fixture, seconds=4)
        self.assertTrue(result['engine_process_started'])
        self.assertEqual(boot.sha256_file(fixture.engine_binary), before)
        self.assertTrue(any(path.endswith('MAG.app/Contents/MacOS/MAG') for path in result['input_changes_after_run']))
        self.assertTrue(result['errors'])

    def test_companion_policy_rechecks_full_go_actor_and_bound_phase_receipts_without_ps(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve(); ready = root/'ready.json'
            ready.write_text(json.dumps(fixtures.ready_session()))
            mapping, handoff = root/'handoff-mapping.json', root/'handoff-request.json'
            mapping.write_text('synthetic mapping'); handoff.write_text('synthetic handoff')
            session = dict(schema_version=1, target='retail-v2.12', image='mage_g', offline=False,
                scope=module.SCOPE, actor='v212probe', auth_only=False, nonce='a'*32,
                deadline_ms=interactive.sdk_clock_ms()+120000, owner_readiness_path=str(ready),
                owner_readiness_sha256=boot.sha256_file(ready), mapping_path=str(mapping),
                mapping_sha256=boot.sha256_file(mapping), handoff_request_path=str(handoff),
                handoff_request_sha256=boot.sha256_file(handoff))
            path = root/'session.json'; path.write_text(json.dumps(session))
            with patch.object(module, 'rpc_request', return_value={'ok':True}), \
                    patch.object(interactive.subprocess, 'check_output', side_effect=AssertionError('no client ps')):
                self.assertTrue(module.request(root, 'status')['ok'])
                with self.assertRaises(ValueError): interactive.request(root, 'status')
                for field, value in [('actor','Port212Test'), ('auth_only',True), ('offline',True)]:
                    path.write_text(json.dumps(dict(session, **{field:value})))
                    with self.subTest(field=field), self.assertRaises(ValueError): module.request(root,'status')
                path.write_text(json.dumps(session))
                for proof in (ready, mapping, handoff):
                    original = proof.read_bytes(); proof.write_bytes(original+b' ')
                    with self.subTest(proof=proof.name), self.assertRaises(ValueError): module.request(root,'status')
                    proof.write_bytes(original)
                ready.write_bytes(ready.read_bytes()+b' ')
                self.assertTrue(module.request(root,'stop')['ok'])

    def test_extended_lifecycle_is_explicit_and_hard_capped(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for seconds, cap in ((61,60), (180,True), (180,180.0), (181,180), (180,181)):
                with self.subTest(seconds=seconds, cap=cap), self.assertRaises(ValueError):
                    boot.run_owned(['never'], {}, root/'invalid', seconds, max_seconds=cap)
            def fresh(output): output.mkdir(); return output
            with patch.object(boot, 'fresh_output', side_effect=fresh), \
                    patch.object(boot.subprocess, 'Popen', side_effect=OSError('synthetic no-spawn')):
                capture = boot.run_owned(['never'], {}, root/'extended', 180, max_seconds=180)
            self.assertEqual(capture['deadline_seconds'], 180)

    def test_extended_controller_binds_actor_go_and_retains_owned_stop_after_revocation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve(); executable = root/'native'; executable.write_bytes(b'synthetic native')
            ready = root/'ready.json'; ready.write_text(json.dumps(fixtures.ready_session()))
            mapping, handoff, log, pad = (root/name for name in ('mapping','handoff','console','pad'))
            for path in (mapping, handoff, log, pad): path.write_bytes(b'')
            digest = boot.sha256_file(ready)
            session = dict(nonce='a'*32, supervisor_pid=os.getpid(), executable=str(executable), elf='fixture.elf',
                binary_sha256=hashlib.sha256(executable.read_bytes()).hexdigest(), ownership=str(root/'ownership.json'),
                console=str(log), pad_file=str(pad), deadline_ms=121000, offline=False, actor='v212probe',
                owner_readiness_path=str(ready), owner_readiness_sha256=digest,
                mapping_path=str(mapping), mapping_sha256=boot.sha256_file(mapping),
                handoff_request_path=str(handoff), handoff_request_sha256=boot.sha256_file(handoff))
            owner = dict(pid=42, owner_pid=os.getpid(), ownership_verified=True, owned_process_group=42, session_id=42,
                target='retail-v2.12', image='mage_g', interactive_nonce='a'*32, actor='v212probe',
                owner_readiness_sha256=digest, command=[str(executable),'fixture.elf'])
            Path(session['ownership']).write_text(json.dumps(owner))
            Path(str(pad)+'.state').write_text(json.dumps(dict(version=1, protocol='D1', nonce='a'*32, pid=42,
                window_id=7, focus_generation=3, focused=True, osk_active=False, osk_focused=False,
                osk_token=0, clock_ms=1000)))
            status = dict(version=1, nonce='a'*32, request_id='b'*32, kind='status', issued_ms=1000)
            cancel = threading.Event()
            with patch.object(interactive, 'sdk_clock_ms', return_value=1000), \
                    patch.object(interactive, 'process_identity', return_value=(executable,'start1',42,42)):
                ordinary = interactive.Controller(session, cancel)
                self.assertFalse(ordinary.handle(status)['ok'])
                extended = interactive.Controller(session, cancel, max_seconds=180)
                self.assertTrue(extended.handle(status)['ok'])
                ready.write_bytes(ready.read_bytes()+b' ')
                self.assertFalse(extended.handle(dict(status,request_id='c'*32))['ok'])
                self.assertFalse(cancel.is_set())
                self.assertTrue(extended.handle(dict(status,request_id='d'*32,kind='stop'))['ok'])
                self.assertTrue(cancel.is_set())


if __name__ == '__main__':
    unittest.main()
