"""Synthetic launcher/engine supervisors only; never run the native game."""
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import v212_session_probe as session
from tools import v212_connected_probe as connected
from tools import v212_boot_probe as offline
from tests import test_v212_connected_probe as fixtures


def ready_session():
    record = fixtures.readiness()
    record.update(auth_only=False, engine=True, character_actions=True, actor='v212probe')
    return record


class SessionProbeTests(unittest.TestCase):
    def fixture(self, launcher_tail='', engine_code='raise SystemExit(0)', request_token=None):
        factory = fixtures.ConnectedProbeTests()
        self.addCleanup(factory.doCleanups)
        fixture = factory.fixture()
        fixture.ready.write_text(json.dumps(ready_session()))
        payload = fixtures.SETTINGS+'MAGCharacterData = {\n PlayerName = "v212probe",\n}\n'
        fixture.archive.write_bytes(fixtures.fixtures.synthetic_archive(payload.encode()))
        settings = json.loads(fixture.settings.read_text())
        settings.update(output_sha256=offline.sha256_file(fixture.archive),
                        after_member_sha256=hashlib.sha256(payload.encode()).hexdigest())
        fixture.settings.write_text(json.dumps(settings))
        # Exercise actual handoff provision/mapping with synthetic identities.
        fixture.elf.write_bytes(bytes(range(16)))
        fixture.manifest['images']['EBOOT']['elf_sha256'] = offline.sha256_file(fixture.elf)
        (fixture.root/'profiles/retail-v2.12.json').write_text(json.dumps(fixture.manifest))
        fixture.receipt['elf_sha256'] = offline.sha256_file(fixture.elf)
        from tools import targets
        selected = targets.get_target('retail-v2.12')
        identities = dict(selected.executables)
        identities['EBOOT.BIN'] = (identities['EBOOT.BIN'][0], offline.sha256_file(fixture.elf))
        self.enterContext(patch('tools.targets._TARGETS', {**targets._TARGETS,
            'retail-v2.12': replace(selected, executables=identities)}))
        fixture.engine_binary = fixture.root/'engine'
        fixture.engine_binary.write_text('#!'+os.sys.executable+'\n'+engine_code+'\n')
        fixture.engine_binary.chmod(0o700)
        fixture.engine_elf = fixture.root/'mage_g.elf'
        engine_receipt = dict(fixture.receipt, image_name='mage_g', movie_playback=True,
            binary_sha256=offline.sha256_file(fixture.engine_binary),
            elf_sha256=offline.sha256_file(fixture.engine_elf))
        fixture.engine_binary.with_suffix('.receipt.json').write_text(json.dumps(engine_receipt))
        token = 'os.environ["MAG_HANDOFF_TOKEN"]' if request_token is None else repr(request_token)
        fixture.binary.write_text('#!'+os.sys.executable+'\nimport json,os,pathlib,time\n'
            'record=dict(version=1,token='+token+',kind="mage_g",'
            'guest_path="/dev_hdd0/game/BCUS98110/USRDIR/bin/mage_g.self")\n'
            'pathlib.Path(os.environ["MAG_HANDOFF_REQUEST"]).write_text(json.dumps(record))\n'
            +launcher_tail+'\nraise SystemExit(90)\n')
        fixture.receipt['binary_sha256'] = offline.sha256_file(fixture.binary)
        fixture.binary.with_suffix('.receipt.json').write_text(json.dumps(fixture.receipt))
        key_hash = hashlib.sha256(bytes(range(16))).hexdigest()
        self.enterContext(patch('tools.v212_launcher_profile.load_profile', return_value={
            'handoff': {'key_source': {'address': 0, 'sha256': key_hash}}}))
        self.enterContext(patch('tools.v212_launcher_profile.verify_launcher'))
        self.enterContext(patch('tools.handoff.validate_ppu_elf', return_value={
            'load_segments': [dict(vaddr=0, offset=0, filesz=16)]}))
        # Original source-bound extension behavior has dedicated tests; this
        # synthetic ELF contains no original guest unwind implementation.
        fixture.extension_guard = self.enterContext(patch('tools.v212_boot_probe.validate_v212_lift_extensions'))
        self.enterContext(patch('tools.provenance.validate_v212_lift_extensions'))
        return fixture

    def run_fixture(self, fixture, **kwargs):
        return session.probe(fixture.binary, fixture.elf, fixture.engine_binary,
            fixture.engine_elf, fixture.disc, fixture.hdd, fixture.settings, fixture.ready,
            fixture.root/'session', **kwargs)

    def test_session_requires_distinct_engine_character_go_and_actor(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'ready.json'
            path.write_text(json.dumps(ready_session()))
            self.assertFalse(session.load_readiness(path)['auth_only'])
            with self.assertRaises(ValueError): connected.load_readiness(path)
            for field, value in [('auth_only', True), ('engine', False), ('character_actions', False),
                                 ('actor', 'another-account'), ('target', 'retail-v1.0')]:
                record = ready_session(); record[field] = value
                path.write_text(json.dumps(record))
                with self.subTest(field=field), self.assertRaises(ValueError):
                    session.load_readiness(path)
            record = fixtures.readiness(); record.update(engine=True, character_actions=True)
            path.write_text(json.dumps(record))
            with self.assertRaises(ValueError): connected.load_readiness(path)

    def test_bad_scope_and_budget_reject_before_process_or_output(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); path = root/'ready.json'
            path.write_text(json.dumps(fixtures.readiness()))
            with patch.object(session, 'run_owned') as run, patch('socket.socket', side_effect=AssertionError('no preflight')):
                for seconds in [0, 61, True, float('nan'), 30]:
                    with self.assertRaises(ValueError):
                        session.probe(*(root/name for name in ('launcher','launcher.elf','engine','engine.elf','disc','hdd','settings')),
                                      path, root/'output', seconds=seconds)
                run.assert_not_called()
            self.assertFalse((root/'output').exists())

    def test_exact_request_starts_fresh_engine_context_and_preserves_owned_groups(self):
        code = '''import os
assert os.environ['MAG_LOCAL_ACCOUNT_NAME']=='v212probe'
assert os.environ['MAG_LOCAL_NO_TICKET']=='1'
assert os.environ['PS3_BOOT_PATH']=='/dev_hdd0/game/BCUS98110/USRDIR/bin/mage_g.self'
assert os.environ['PS3_NET_ONLINE']=='1'
assert os.environ['PS3RECOMP_SAIL_TIMED_THX']=='1'
assert os.environ['PS3RECOMP_SAIL_ATRAC_AUDIO']=='1'
assert os.environ['PS3RECOMP_GCM_CHECKED_REF']=='1'
assert os.environ['PAD_NO_KEYBOARD']=='1'
assert not any(k.startswith(('MAG_HANDOFF_','MAG_ENGINE_')) for k in os.environ)
assert 'PS3_ARGV' not in os.environ and 'PS3_NETCTL_IPV4_OVERRIDE' not in os.environ
print('synthetic engine only')
'''
        fixture = self.fixture(engine_code=code)
        with patch('socket.socket', side_effect=AssertionError('no preflight')):
            result = self.run_fixture(fixture, seconds=4, movies=True)
        self.assertTrue(result['engine_process_started']); self.assertEqual(result['exit_code'], 0)
        self.assertTrue(result['launcher_spawn_requested']); self.assertTrue(result['movies'])
        first, engine = result['launcher_capture'], result['engine_capture']
        for child in (first, engine):
            self.assertTrue(child['ownership_verified']); self.assertTrue(child['group_cleanup_verified'])
            self.assertTrue(child['reaped'])
        self.assertNotEqual(first['owned_process_group'], engine['owned_process_group'])
        self.assertEqual(result['input_changes_after_run'], [])
        self.assertTrue((fixture.root/'session/handoff-request.json').is_file())
        self.assertTrue(any(call.kwargs.get('require_nonlocal') for call in fixture.extension_guard.call_args_list))

    def test_stale_token_and_tampered_self_never_start_engine(self):
        cases = [dict(request_token='b'*32), dict(launcher_tail='pathlib.Path(os.environ["MAG_ENGINE_SELF"]).write_bytes(b"changed")')]
        for case in cases:
            with self.subTest(case=case):
                fixture = self.fixture(**case)
                result = self.run_fixture(fixture, seconds=4)
                self.assertFalse(result['engine_process_started'])
                self.assertTrue(result['errors'])
                self.assertTrue(result['launcher_capture']['reaped'])
                self.doCleanups()

    def test_request_rejects_malformed_duplicate_oversize_or_linked_records(self):
        with tempfile.TemporaryDirectory() as td:
            request = Path(td)/'request.json'
            mapping = dict(request=str(request), token='a'*32)
            valid = dict(version=1, token=mapping['token'], kind='mage_g',
                guest_path='/dev_hdd0/game/BCUS98110/USRDIR/bin/mage_g.self')
            payloads = [json.dumps(dict(valid, version=True)), json.dumps(dict(valid, extra=True)),
                json.dumps(dict(valid, guest_path='/dev_bdvd/PS3_GAME/USRDIR/bin/mage_g.self')),
                '{"version":1,"version":1}', ' '*4097, 'not json']
            for payload in payloads:
                request.write_text(payload)
                with self.subTest(payload=payload[:80]), self.assertRaises(ValueError):
                    session.read_request(mapping)
            stored = request.with_name('stored.json'); stored.write_text(json.dumps(valid))
            request.unlink(); request.symlink_to(stored)
            with self.assertRaises(OSError): session.read_request(mapping)

    def test_handoff_request_remains_hash_bound_after_engine_exit(self):
        fixture = self.fixture(engine_code='''import os,pathlib
pathlib.Path(os.environ['TMPDIR']).parent.parent.joinpath('handoff-request.json').write_text('{}')
raise SystemExit(0)''')
        result = self.run_fixture(fixture, seconds=4)
        self.assertTrue(result['engine_process_started'])
        self.assertIn(str(fixture.root/'session/handoff-request.json'), result['input_changes_after_run'])
        self.assertTrue(result['errors'])

    def test_remaining_deadline_prevents_second_phase(self):
        fixture = self.fixture(launcher_tail='time.sleep(1.2)')
        result = self.run_fixture(fixture, seconds=2)
        self.assertFalse(result['engine_process_started'])
        self.assertEqual(result['stop_reason'], 'deadline_budget')
        self.assertTrue(result['launcher_capture']['group_cleanup_verified'])

    def test_total_console_budget_is_shared(self):
        fixture = self.fixture(launcher_tail='print("a"*399,flush=True)',
            engine_code='import os\nwhile True: os.write(1,b"x"*4096)')
        result = self.run_fixture(fixture, seconds=4, log_limit=1024)
        self.assertTrue(result['engine_process_started'])
        self.assertTrue(result['engine_capture']['log_limit_reached'])
        self.assertEqual(result['log_bytes_total'], 1024)
        self.assertTrue(result['engine_capture']['group_cleanup_verified'])

    def test_movies_require_verified_engine_capability_before_launcher(self):
        fixture = self.fixture()
        path = fixture.engine_binary.with_suffix('.receipt.json')
        record = json.loads(path.read_text()); record.pop('movie_playback'); path.write_text(json.dumps(record))
        with patch.object(session, 'run_owned') as run:
            with self.assertRaisesRegex(ValueError, 'movie_playback'):
                self.run_fixture(fixture, seconds=4, movies=True)
            run.assert_not_called()
