"""Synthetic player-environment parity; no game, window or network tests."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tools import v212_player_environment as player


class PlayerEnvironmentTests(unittest.TestCase):
    def test_empty_environment_uses_player_recipe_and_private_lab_paths(self):
        records={'launcher':{'movie_playback':False},'engine':{'movie_playback':True}}
        env=player.environment(Path('/private/disc'),Path('/private/hdd'),Path('/private/run'),
            Path('/private/userdata'),image='mage_g',records=records)
        self.assertEqual(env['PS3RECOMP_GCM_CHECKED_REF'],'1')
        self.assertEqual(env['PS3RECOMP_SAIL_TIMED_THX'],'1')
        self.assertEqual(env['PS3RECOMP_SAIL_ATRAC_AUDIO'],'1')
        self.assertEqual(env['PS3_HLE_UNRESOLVED'],'halt')
        self.assertEqual(env['PS3_SYSCALL_UNRESOLVED'],'halt')
        self.assertEqual(env['HOME'],'/private/userdata/home')
        self.assertEqual(env['PS3_GAMEDATA_ROOT'],str(Path('/private/userdata')/'home'/'gamedata'))
        self.assertEqual(env['SDL_AUDIODRIVER'],'dummy')
        self.assertEqual(env['PS3RECOMP_AUDIO_DUMMY_CLOCK'],'1')
        for name in ('MAG_NATIVE_CONSUMER','PPU_WWATCH','MAG_TRACE_NETWORK','PS3_NET_TRACE',
                'PS3RECOMP_METAL_HEADLESS','SDL_VIDEODRIVER','PS3RECOMP_METAL_FRAME_DUMP',
                'PS3RECOMP_METAL_FRAME_DUMP_FIRST_NONBLACK','MAG_V212_GCM_REF_TRACE','PS3_VERBOSE'):
            self.assertNotIn(name,env)
        records['engine']['movie_playback']=False
        env=player.environment(Path('/private/disc'),Path('/private/hdd'),Path('/private/run'),
            Path('/private/userdata'),image='EBOOT',records=records)
        self.assertNotIn('PS3RECOMP_GCM_CHECKED_REF',env)
        self.assertEqual(env['PS3_BOOT_PATH'],'/dev_hdd0/game/BCUS98110/USRDIR/EBOOT.BIN')

    def test_movie_environment_matches_packaged_player_for_each_receipt_pair(self):
        from installer.mag_installer.native_package import playback_environment
        for launcher,engine in ((False,False),(False,True),(True,False),(True,True)):
            records=dict(launcher=dict(movie_playback=launcher),engine=dict(movie_playback=engine))
            self.assertEqual(player.playback_environment(records),playback_environment(records))

    def test_environment_imports_from_curated_source_without_installer_package(self):
        from installer.mag_installer.native_build import _source_files
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            for source in _source_files(player.ROOT):
                target=root/source.relative_to(player.ROOT);target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)
            self.assertFalse((root/'installer').exists())
            result=subprocess.run([sys.executable,'-I','-c','import sys;sys.path.insert(0,'+repr(str(root))+');import tools.v212_player_environment'],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)

    def test_baseline_binds_both_default_headers_and_movie_receipts(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);binaries=[]
            digest=player.sha256_file(player.ROOT/'src/mag_runtime_defaults.h')
            for name,movie in (('EBOOT',False),('mage_g',True)):
                binary=root/name;binary.write_bytes(b'synthetic')
                binary.with_suffix('.receipt.json').write_text(json.dumps(dict(movie_playback=movie,
                    extensions={'v212-player-runtime-defaults':{'sha256':digest}})))
                binaries.append(binary)
            proof=player.capability(*binaries)
            self.assertEqual(proof['mode'],'compiled_player_defaults')
            self.assertEqual(proof['movie_environment']['PS3RECOMP_GCM_CHECKED_REF'],'1')
            self.assertFalse(proof['game_controls'] or proof['native_edge_geometry'])
            # An engine that links native Edge geometry runs it by default, and the proof says so.
            binaries[1].with_suffix('.receipt.json').write_text(json.dumps(dict(movie_playback=True,
                extensions={'v212-player-runtime-defaults':{'sha256':digest},'native-edgegeom-sources':{'sha256':'0'*64}})))
            self.assertTrue(player.capability(*binaries)['native_edge_geometry'])
            binaries[1].with_suffix('.receipt.json').write_text('{}')
            with self.assertRaises(ValueError):player.capability(*binaries)

class ConnectedPlayerTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'posix' and all(hasattr(os, name) for name in ('waitid', 'WNOWAIT')), 'POSIX waitid/WNOWAIT required')
    def test_source_bound_player_mode_both_phases_without_diagnostic_overrides(self):
        from tests import test_v212_connected_harness as fixtures
        owner=fixtures.ConnectedHarnessTests();self.addCleanup(owner.doCleanups)
        checks="""import os
from pathlib import Path
assert 'PS3RECOMP_METAL_FRAME_DUMP' not in os.environ
assert 'MAG_NATIVE_CONSUMER' not in os.environ
assert 'PPU_WWATCH' not in os.environ
assert 'MAG_TRACE_NETWORK' not in os.environ and 'PS3_NET_TRACE' not in os.environ
assert os.environ['PS3RECOMP_AUDIO_DUMMY_CLOCK']=='1'
assert os.environ['PS3RECOMP_GCM_CHECKED_REF']=='1'
assert '/connected/userdata/home' in os.environ['HOME']
assert os.environ['PS3_GAMEDATA_ROOT'].endswith(str(Path('/')/'home'/'gamedata'))
"""
        f=owner.fixture(engine_code=checks,launcher_tail=checks)
        digest=player.sha256_file(player.ROOT/'src/mag_runtime_defaults.h')
        for binary in (f.binary,f.engine_binary):
            path=binary.with_suffix('.receipt.json');record=json.loads(path.read_text())
            record.setdefault('extensions',{})['v212-player-runtime-defaults']={'sha256':digest}
            path.write_text(json.dumps(record))
        with patch('socket.socket',side_effect=AssertionError('no host network preflight')):
            result=owner.run_fixture(f,seconds=4,player_baseline=True)
        self.assertEqual(result['errors'],[]);self.assertTrue(result['player_baseline'])
        self.assertEqual(result['player_baseline_capability']['mode'],'compiled_player_defaults')
        session=json.loads((f.root/'connected/session.json').read_text())
        self.assertTrue(session['player_baseline']);self.assertTrue(result['engine_capture']['group_cleanup_verified'])
        self.assertIsNone(result['quiet_high_volume_capability'])

    def test_player_mode_rejects_diagnostic_combinations_before_launch(self):
        from tests import test_v212_connected_harness as fixtures
        owner=fixtures.ConnectedHarnessTests();self.addCleanup(owner.doCleanups);f=owner.fixture()
        for options in ({'trace_gcm_ref_wait':True},{'trace_renderer_producer_atomics':True},
                {'ppu_store_fallback':True},{'movies':False}):
            with self.subTest(options=options),patch('tools.v212_connected_harness.run_owned') as start:
                with self.assertRaises(ValueError):owner.run_fixture(f,seconds=4,player_baseline=True,**options)
                start.assert_not_called()

if __name__=='__main__':unittest.main()
