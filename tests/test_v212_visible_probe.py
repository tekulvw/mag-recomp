"""Synthetic fixtures only: no native game, window control or input injection."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import v212_boot_probe as boot


class VisibleProbeTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.v212_visible_probe'),
                             'visible offline probe is missing')
        from tools import v212_visible_probe
        return v212_visible_probe

    def test_visible_environment_unsets_presence_sensitive_disablers_and_retains_isolation(self):
        m=self.module()
        env=m.visible_environment({'PAD_NO_KEYBOARD':'0','PAD_FILE':'/injected',
            'PAD_SCRIPT':'injected','PS3RECOMP_METAL_HEADLESS':'0','SDL_VIDEODRIVER':'dummy',
            'PS3RECOMP_NP_TICKET_FILE':'/ticket','HOME':'/synthetic-home'},
            Path('/disc'),Path('/hdd'),Path('/out'),image='mage_g',movies=True)
        for key in ('PAD_NO_KEYBOARD','PAD_FILE','PAD_SCRIPT','PS3RECOMP_METAL_HEADLESS',
                    'SDL_VIDEODRIVER','PS3RECOMP_NP_TICKET_FILE'):
            self.assertNotIn(key,env)
        self.assertEqual(env['PS3_MUTE'],'1')
        self.assertEqual(env['SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS'],'0')
        self.assertEqual(env['SDL_GAMECONTROLLER_IGNORE_DEVICES_EXCEPT'],'0xFFFF/0xFFFF')
        self.assertEqual(env['PS3RECOMP_SAIL_TIMED_THX'],'1')
        self.assertEqual(env['PS3RECOMP_SAIL_ATRAC_AUDIO'],'1')
        self.assertEqual(env['PS3RECOMP_GCM_CHECKED_REF'],'1')
        self.assertNotIn('PS3_NET_ONLINE',env)

    def test_focus_capability_requires_exact_reviewed_sdk_sources(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as td:
            sdk=Path(td)
            for relative in m.CAPABILITY_SOURCES:
                path=sdk/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('synthetic')
            with self.assertRaisesRegex(ValueError,'capability source'):
                m.validate_focus_capability({'sdk_path':str(sdk)})

    def test_bundle_keeps_stable_identity_and_refuses_foreign_or_running_bundle(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);binary=root/'runner';binary.write_bytes(b'synthetic executable');binary.chmod(0o755)
            expected=hashlib.sha256(binary.read_bytes()).hexdigest()
            with patch.object(m,'assert_not_running'):
                executable,proof=m.ensure_bundle(binary,expected,workspace=root)
                self.assertEqual(executable,root.resolve()/'build/retail-v2.12/MAG.app/Contents/MacOS/MAG')
                self.assertEqual(executable.read_bytes(),binary.read_bytes())
                plist=plistlib.loads((executable.parents[1]/'Info.plist').read_bytes())
                self.assertEqual(plist['CFBundleName'],'MAG')
                self.assertEqual(plist['CFBundleIdentifier'],'local.mag.native')
                self.assertEqual(m.ensure_bundle(binary,expected,workspace=root),(executable,proof))
                marker=executable.parents[1]/'Resources/v212-probe-bundle.json';marker.unlink()
                with self.assertRaisesRegex(ValueError,'unowned bundle'):
                    m.ensure_bundle(binary,expected,workspace=root)
            with patch.object(m.subprocess,'check_output',return_value='123 '+str(executable)+'\n'):
                with self.assertRaisesRegex(ValueError,'already running'):
                    m.assert_not_running([executable,binary])

    def test_movie_and_platform_rejections_precede_bundle_or_run(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);files=[root/x for x in ('runner','mage_g.elf','settings.json')]
            for path in files:path.write_text('synthetic')
            disc=root/'disc';hdd=root/'hdd';disc.mkdir();hdd.mkdir()
            with patch.object(m.sys,'platform','darwin'), \
                 patch.object(m,'validate_inputs',return_value={'movie_playback_available':False}), \
                 patch.object(m,'ensure_bundle') as bundle,patch.object(m,'run_owned') as run:
                with self.assertRaisesRegex(ValueError,'movie_playback'):
                    m.probe(*files[:2],'mage_g',disc,hdd,files[2],root/'out')
                bundle.assert_not_called();run.assert_not_called()

    def test_launched_bundle_binary_plist_and_marker_are_retained_inputs(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();binary=root/'runner';elf=root/'mage_g.elf'
            settings=root/'settings.json';profile=root/'profile.json';disc=root/'disc';hdd=root/'hdd'
            for path in (binary,elf,settings,profile):path.write_text('synthetic')
            binary.with_suffix('.receipt.json').write_text('synthetic receipt')
            archive=hdd/boot.ARCHIVE;archive.parent.mkdir(parents=True);archive.write_text('synthetic archive')
            (hdd/'game/BCUS98110/PARAM.SFO').write_text('synthetic SFO');disc.mkdir()
            identity=dict(movie_playback_available=True,runtime_validation={},
                binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
                elf_sha256=hashlib.sha256(elf.read_bytes()).hexdigest(),
                settings={'values':{'MAPSServerTCPPort':0,'MAPSServerUDPPort':0}})
            prepare=m.ensure_bundle;changed=[]
            def run(command,env,output,seconds,identity,**kwargs):
                self.assertEqual(kwargs,{'headless':False,'input_mode':'focus_checked_keyboard'})
                executable=Path(command[0]);contents=executable.parents[1]
                for path in (executable,contents/'Info.plist',contents/'Resources/v212-probe-bundle.json'):
                    path.write_bytes(path.read_bytes()+b' ');changed.append(str(path))
                output.mkdir();return dict(identity,errors=[],reaped=True,group_cleanup_verified=True)
            with patch.object(m.sys,'platform','darwin'),patch.object(m,'validate_inputs',return_value=identity), \
                 patch.object(m,'validate_focus_capability',return_value={}),patch.object(m,'assert_not_running'), \
                 patch.object(m,'ensure_bundle',side_effect=lambda b,h:prepare(b,h,workspace=root)), \
                 patch.object(m,'data_path',return_value=profile),patch.object(m,'run_owned',side_effect=run):
                result=m.probe(binary,elf,'mage_g',disc,hdd,settings,root/'out')
            self.assertEqual(set(result['input_changes_after_run']),set(changed))
            self.assertTrue(result['errors']);self.assertTrue(result['reservations_released'])

    @unittest.skipUnless(os.name=='posix' and hasattr(os,'waitid'),'POSIX owned lifecycle')
    def test_visible_lifecycle_labels_and_invalid_modes(self):
        with tempfile.TemporaryDirectory() as td:
            output=Path(td)/'owned'
            result=boot.run_owned([sys.executable,'-c','print("synthetic visible")'],{},output,1,
                headless=False,input_mode='focus_checked_keyboard')
            self.assertFalse(result['headless']);self.assertTrue(result['visible'])
            self.assertEqual(result['input'],'focus_checked_keyboard')
            self.assertFalse(result['automated_input'])
            self.assertTrue(result['ownership_verified'] and result['reaped'] and result['group_cleanup_verified'])
            for kwargs in ({'headless':'false'},{'input_mode':'PAD_FILE'},
                           {'headless':True,'input_mode':'focus_checked_keyboard'}):
                with self.assertRaises(ValueError):
                    boot.run_owned(['not-started'],{},Path(td)/'rejected',1,**kwargs)
            self.assertFalse((Path(td)/'rejected').exists())


if __name__=='__main__':
    unittest.main()
