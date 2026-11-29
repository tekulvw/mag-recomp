#!/usr/bin/env python3
"""Bounded visible offline 2.12 client with the original Mac keyboard path.

This tool sends no input and performs no UI actions. The SDK clears keyboard
state on focus loss. Any CUA operator must independently verify the owned PID,
foreground window and fresh observation before input, and pause on focus loss.
"""
import argparse
import json
import math
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys

if __package__ in (None,''):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools.prepare_inputs import ROOT, data_path, sha256_file, verify_hash
from tools.v212_boot_probe import (TARGET, ARCHIVE, ClosedLoopback, clean_environment,
    validate_inputs, run_owned)
from tools.targets import get_target

# Source identities from the clean reviewed runtime candidate87b271e8. These
# files prove focus release, keyboard polling and the actual Metal PadView link.
CAPABILITY_SOURCES={
    'libs/input/pad_macos.m':'e88d6caa8e593270de913411f723fbe0246fd3b850255d0bb268210797fbf4f8',
    'libs/input/cellPad.c':'2cf376f67601c5bb151c371d997b51e844af4201fa97419f6b0be96b2cd65c01',
    'libs/video/rsx_metal_backend.m':'444922b1f3fef40e03340d5c90aff1a54b0c6f49a21bd0cd0be1fbac1308713f',
}
PLIST={'CFBundleExecutable':'MAG','CFBundleName':'MAG','CFBundleDisplayName':'MAG',
       'CFBundleIdentifier':'local.mag.native','CFBundlePackageType':'APPL',
       'CFBundleShortVersionString':'0.1','LSMinimumSystemVersion':'12.0',
       'NSHighResolutionCapable':True}


def visible_environment(source,disc_root,hdd_root,output,loopback_sockets=False,
                        image='mage_g',latest_frame=True,movies=True):
    env=clean_environment(source,disc_root,hdd_root,output,loopback_sockets,image,latest_frame,movies)
    # PAD_NO_KEYBOARD disables by presence, including the string "0".
    for name in ('PS3RECOMP_METAL_HEADLESS','SDL_VIDEODRIVER','PAD_NO_KEYBOARD'):
        env.pop(name,None)
    return env


def validate_focus_capability(runtime):
    sdk=Path(runtime['sdk_path'])
    for relative,expected in CAPABILITY_SOURCES.items():
        path=sdk/relative
        if path.is_symlink() or not path.is_file() or sha256_file(path)!=expected:
            raise ValueError('Visible keyboard capability source identity mismatch: '+relative)
    return dict(route='original Mac PS3RecompPadView / cellPad polling',
                source_sha256=dict(CAPABILITY_SOURCES),
                clears_on_focus_loss=True, accepts_unfocused_keys=False,
                cua_foreground_observation_required=True, automated_input=False)


def assert_not_running(paths):
    wanted={str(Path(path).resolve()) for path in paths}
    rows=subprocess.check_output(['/bin/ps','-axo','pid=,comm='],text=True,timeout=2,
                                 env={'PATH':os.defpath,'LC_ALL':'C'})
    for line in rows.splitlines():
        parts=line.strip().split(None,1)
        if len(parts)==2 and parts[0].isdigit() and parts[1] in wanted:
            raise ValueError('Selected native client is already running; preserve its session')


def ensure_bundle(binary,expected_hash,*,workspace=ROOT):
    """Prepare only our marked direct-native bundle; never a v1 supervisor."""
    workspace=Path(workspace).resolve(strict=True)
    binary=Path(binary).resolve(strict=True)
    verify_hash(binary,expected_hash)
    bundle=workspace/'build/retail-v2.12/MAG.app'
    executable=bundle/'Contents/MacOS/MAG'
    plist=bundle/'Contents/Info.plist'
    marker=bundle/'Contents/Resources/v212-probe-bundle.json'
    if not bundle.resolve().is_relative_to(workspace):
        raise ValueError('Native bundle must remain in the selected workspace')
    assert_not_running([binary,executable])
    for path in (bundle,bundle/'Contents',executable.parent,marker.parent,executable,plist,marker):
        if path.is_symlink():
            raise ValueError('Native bundle paths must not be symlinks')
    if bundle.exists():
        if not marker.is_file() or not plist.is_file():
            raise ValueError('Refusing to replace an unowned bundle')
        old=json.loads(marker.read_text())
        if old.get('owner')!='v212_visible_probe' or old.get('target')!=TARGET or plistlib.loads(plist.read_bytes())!=PLIST:
            raise ValueError('Refusing to replace an unowned bundle')
    proof=dict(owner='v212_visible_probe',target=TARGET,bundle=str(bundle),
               executable=str(executable),source_binary=str(binary),binary_sha256=expected_hash,
               bundle_identifier='local.mag.native',supervisor=False)
    executable.parent.mkdir(parents=True,exist_ok=True)
    marker.parent.mkdir(parents=True,exist_ok=True)
    if not executable.is_file() or sha256_file(executable)!=expected_hash:
        temporary=executable.with_name('MAG.tmp.'+str(os.getpid()))
        if temporary.exists() or temporary.is_symlink():
            raise ValueError('Native bundle temporary path already exists')
        try:
            shutil.copy2(binary,temporary);temporary.chmod(0o755)
            verify_hash(temporary,expected_hash);temporary.replace(executable)
        finally:
            temporary.unlink(missing_ok=True)
    plist.write_bytes(plistlib.dumps(PLIST,sort_keys=True))
    marker.write_text(json.dumps(proof,indent=2)+'\n')
    return executable,proof


def probe(binary,elf,image,disc_root,hdd_root,settings_receipt,output,seconds=60,
          loopback_sockets=False,latest_frame=True,movies=True):
    if sys.platform!='darwin':
        raise ValueError('Visible focus-checked keyboard probe currently requires macOS')
    if (isinstance(seconds,bool) or not isinstance(seconds,(int,float)) or
            not math.isfinite(seconds) or not 1<=seconds<=60):
        raise ValueError('Visible probe deadline must be1-60 seconds')
    if type(movies) is not bool or (movies and image!='mage_g'):
        raise ValueError('Visible movie mode requires explicit engine selection')
    binary,elf=Path(binary).resolve(strict=True),Path(elf).resolve(strict=True)
    disc_root,hdd_root=Path(disc_root).resolve(strict=True),Path(hdd_root).resolve(strict=True)
    output=Path(output)
    if output.exists() or output.is_symlink():
        raise ValueError('Visible probe requires a fresh output directory')
    identity=validate_inputs(binary,elf,image,disc_root,hdd_root,settings_receipt)
    if movies and identity.get('movie_playback_available') is not True:
        raise ValueError('Visible movies require verified movie_playback=true receipt')
    capability=validate_focus_capability(identity['runtime_validation'])
    settings=identity['settings']['values']
    retained={str(path):sha256_file(path) for path in
        (binary,elf,binary.with_suffix('.receipt.json'),settings_receipt,hdd_root/ARCHIVE,
         hdd_root/'game/BCUS98110/PARAM.SFO',data_path(get_target(TARGET).profile))}
    with ClosedLoopback(settings['MAPSServerTCPPort'],settings['MAPSServerUDPPort']) as held:
        executable,bundle=ensure_bundle(binary,identity['binary_sha256'])
        contents=executable.parents[1]
        retained.update({str(path):sha256_file(path) for path in
            (executable,contents/'Info.plist',contents/'Resources/v212-probe-bundle.json')})
        identity.update(movies=movies,loopback_reservations=held.proof(),
            loopback_sockets=loopback_sockets,bundle=bundle,keyboard_capability=capability,
            retained_input_sha256=retained,
            foreground_observed=False,
            input_policy='CUA operator must verify owned foreground window before each input sequence; pause on focus loss',
            frame_capture_mode='periodic_latest' if latest_frame else 'first_nonblack',
            network_scope='verified loopback settings; non-serving reservations; no OS egress sandbox')
        verify_hash(binary,identity['binary_sha256']);verify_hash(elf,identity['elf_sha256'])
        verify_hash(executable,identity['binary_sha256'])
        env=visible_environment(os.environ,disc_root,hdd_root,output.resolve(),
                                loopback_sockets,image,latest_frame,movies)
        result=run_owned([str(executable),str(elf)],env,output,seconds,identity,
                         headless=False,input_mode='focus_checked_keyboard')
    result['reservations_released']=True
    result['input_changes_after_run']=[path for path,expected in retained.items()
        if not Path(path).is_file() or sha256_file(Path(path))!=expected]
    if result['input_changes_after_run']:
        result['errors'].append('Validated inputs changed during visible probe')
    (output/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('binary','elf','disc-root','hdd-root','settings-receipt','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--image',choices=['EBOOT','mage_g'],default='mage_g')
    parser.add_argument('--seconds',type=float,default=60)
    parser.add_argument('--loopback-sockets',action='store_true')
    args=parser.parse_args()
    result=probe(args.binary,args.elf,args.image,args.disc_root,args.hdd_root,
                 args.settings_receipt,args.output,args.seconds,args.loopback_sockets,
                 movies=(args.image=='mage_g'))
    print(json.dumps(result,indent=2))
    return 0 if result['reaped'] and result.get('group_cleanup_verified') and not result['errors'] else 1


if __name__=='__main__':
    raise SystemExit(main())
