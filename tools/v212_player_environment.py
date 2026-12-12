"""Mac player recipe with explicit isolated-server and owned-input lab conditions.

Runtime tuning comes from the compiled shared defaults, never inherited shell
variables. This does not enable the unported v1 controls or geometry adapters.
"""
import json
from pathlib import Path
from tools.boot import movie_environment
from tools.prepare_inputs import ROOT,sha256_file

SOURCES=('src/mag_runtime_defaults.h','tools/boot.py',
         'tools/v212_player_environment.py')
GUEST_PATHS={'EBOOT':'/dev_hdd0/game/BCUS98110/USRDIR/EBOOT.BIN',
             'mage_g':'/dev_hdd0/game/BCUS98110/USRDIR/bin/mage_g.self'}


def playback_environment(records):
    # Same receipt condition as the packaged player, using the source-kit helper.
    return movie_environment(dict(movie_playback=any(records[name].get('movie_playback') is True
        for name in ('launcher','engine'))))


def capability(launcher,engine):
    records={}
    expected=sha256_file(ROOT/SOURCES[0])
    for name,binary in (('launcher',launcher),('engine',engine)):
        try:
            record=json.loads(Path(binary).with_suffix('.receipt.json').read_text())
            if record['extensions']['v212-player-runtime-defaults']['sha256']!=expected:
                raise ValueError('compiled defaults differ')
        except (OSError,ValueError,KeyError,TypeError) as error:
            raise ValueError('Player baseline requires both receipts bound to the shared runtime defaults') from error
        records[name]=record
    return dict(mode='compiled_player_defaults',source_sha256={name:sha256_file(ROOT/name) for name in SOURCES},
        movie_environment=playback_environment(records),shell_environment_inherited=False,
        # Native Edge geometry runs by default wherever the engine links it (its receipt names
        # the sources; docs/native-edgegeom.md, "Retail 2.12").
        game_controls=False,rust_input=False,
        native_edge_geometry='native-edgegeom-sources' in records['engine'].get('extensions',{}),
        version_exceptions='Unported v1 address adapters stay rejected; this is not full shipping-player parity',
        lab_exceptions='Private HOME/gamedata, dummy audio clock, isolated no-ticket identity/network, owner HTTP policy and focused D1/OSK transport')


def environment(disc,hdd,output,userdata,*,image,records):
    if image not in GUEST_PATHS:raise ValueError('Unknown player image')
    disc,hdd,output,userdata=(Path(p).absolute() for p in (disc,hdd,output,userdata))
    home=userdata/'home'
    # Same empty Mac player environment, strict unresolved policy and receipt-
    # conditional movie settings as native_package.py. No rendering probe knobs.
    env=dict(PATH='/usr/bin:/bin',HOME=str(home),LANG='en_US.UTF-8',
        PS3_VFS_ROOT=str(disc),PS3_HDD0_ROOT=str(hdd),PS3_BOOT_PATH=GUEST_PATHS[image],
        PS3_HLE_UNRESOLVED='halt',PS3_SYSCALL_UNRESOLVED='halt',
        PS3_GAMEDATA_ROOT=str(home/'gamedata'),TMPDIR=str(output/'tmp'))
    env.update(playback_environment(records))
    # Required Mac lab safety and isolated server/identity admission. These are
    # declared exceptions, not substitutions for the compiled player defaults.
    env.update(SDL_AUDIODRIVER='dummy',PS3RECOMP_AUDIO_DUMMY_CLOCK='1',
        MAG_LOCAL_ACCOUNT_NAME='v212probe',MAG_LOCAL_NO_TICKET='1',PS3_NET_ONLINE='1',
        SDL_JOYSTICK_HIDAPI='0',SDL_JOYSTICK_IOKIT='0',SDL_JOYSTICK_MFI='0',
        SDL_GAMECONTROLLER_IGNORE_DEVICES_EXCEPT='0xFFFF/0xFFFF',SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS='0')
    return env
