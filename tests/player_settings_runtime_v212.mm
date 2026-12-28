// The macOS player settings of a retail 2.12 build (cmake/MagPlayerSettings.cmake with MAG_RETAIL_V212),
// headless: setup is skipped (MAG_SKIP_SETUP), no window is made or shown. A chosen server becomes a
// private copy of the installed HDD settings archive (PS3_HDD0_OVERLAY); the disc and HDD roots stay.
// argv: <work folder> <hdd0 root> <disc root>. Synthetic inputs only (tests/test_player_settings.py).
#import "player_settings_runtime.h"
#import "player_settings_macos.h"
#include "libs/input/pad_macos.h"
#include <SDL2/SDL.h>
#include <assert.h>
#include <cstring>

extern "C" {
Uint8 SDL_GameControllerGetButton(SDL_GameController*,SDL_GameControllerButton){return 1;}
Sint16 SDL_GameControllerGetAxis(SDL_GameController*,SDL_GameControllerAxis){return 4000;}
void SDL_GameControllerUpdate(void){}
SDL_GameController* SDL_GameControllerOpen(int){return nullptr;}
void SDL_GameControllerClose(SDL_GameController*){}
SDL_bool SDL_GameControllerGetAttached(SDL_GameController*){return SDL_FALSE;}
void SDL_GameControllerSetPlayerIndex(SDL_GameController*,int){}
}
static bool same(const char *name,NSString *value){const char *set=getenv(name);return set&&value&&!strcmp(set,value.fileSystemRepresentation);}
static NSData *bytes(NSString *path){return [NSData dataWithContentsOfFile:path];}

int main(int argc,char**argv){@autoreleasepool{
    assert(argc==4);
    NSString *root=[NSString stringWithUTF8String:argv[1]],*hdd=[NSString stringWithUTF8String:argv[2]],*disc=[NSString stringWithUTF8String:argv[3]];
    NSString *archive=@"game/BCUS98110/USRDIR/tpps.psarc.sdat";
    NSData *original=bytes([hdd stringByAppendingPathComponent:archive]);assert(original.length);
    NSString *path=[root stringByAppendingPathComponent:@"settings.json"],*owned=[root stringByAppendingPathComponent:@"owned"];
    NSError *error=nil;NSMutableDictionary *settings=MAGSettingsDefaults().mutableCopy;
    // The packaged supervisor makes this launch's private folder (mkdtemp) before the game starts.
    assert([NSFileManager.defaultManager createDirectoryAtPath:owned withIntermediateDirectories:YES attributes:nil error:&error]);
    // A 2.12 build names the 2.12 world (src/player_servers.h).
    assert([settings[@"server_address"] isEqual:@"play212.magtest.online"]);
    settings[@"server_address"]=@"127.0.0.1";settings[@"player_name"]=@"Rook_212";settings[@"render_scale"]=@200;
    settings[@"edge_smoothing"]=@"off";
    setenv("MAG_EDGE_SMOOTHING","0",1);
    settings[@"vertical_fov_degrees"]=@68;
    setenv("MAG_VERTICAL_FOV_DEGREES","75",1);
    assert(MAGSettingsSave(path,settings,&error));
    setenv("MAG_PLAYER_SETTINGS_PATH",path.fileSystemRepresentation,1);setenv("MAG_PLAYER_OVERLAY_ROOT",owned.fileSystemRepresentation,1);
    setenv("PS3_HDD0_ROOT",hdd.fileSystemRepresentation,1);setenv("PS3_VFS_ROOT",disc.fileSystemRepresentation,1);
    setenv("PS3_HDD0_OVERLAY","/stale/overlay",1);unsetenv("MAG_LOCAL_NO_TICKET");unsetenv("PS3_NET_ONLINE");
    setenv("MAG_PLAYER_SETUP","1",1);setenv("MAG_SKIP_SETUP","1",1);
    assert(mag_player_settings_prepare()==1);
    assert(!getenv("MAG_EDGE_SMOOTHING"));  // launcher
    assert(!getenv("MAG_VERTICAL_FOV_DEGREES"));  // launcher
    NSString *overlay=[owned stringByAppendingPathComponent:@"server-v212/overlay"];
    assert(same("PS3_HDD0_OVERLAY",overlay));
    assert(same("PS3_HDD0_ROOT",hdd)&&same("PS3_VFS_ROOT",disc));  // the game roots never move
    assert(!strcmp(getenv("PS3_NET_ONLINE"),"1")&&!strcmp(getenv("MAG_LOCAL_NO_TICKET"),"1"));
    assert(!strcmp(getenv("MAG_SERVER_ADDRESS"),"127.0.0.1"));
    assert(!strcmp(getenv("MAG_LOCAL_ACCOUNT_NAME"),"Rook_212")&&!strcmp(getenv("PS3_NP_ONLINE_ID"),"Rook_212"));
    assert(!strcmp(getenv("MAG_PLAYER_RENDER_SCALE"),"200"));
    // Only the HDD settings archive is in the overlay, rewritten; the installed one is unchanged.
    NSArray *files=[NSFileManager.defaultManager subpathsOfDirectoryAtPath:overlay error:nil];
    NSUInteger regular=0;for(NSString *file in files){BOOL folder=NO;[NSFileManager.defaultManager fileExistsAtPath:[overlay stringByAppendingPathComponent:file] isDirectory:&folder];if(!folder)regular++;}
    assert(regular==1&&[files containsObject:archive]);
    NSData *rewritten=bytes([overlay stringByAppendingPathComponent:archive]);
    assert(rewritten.length&&![rewritten isEqual:original]);
    assert([bytes([hdd stringByAppendingPathComponent:archive]) isEqual:original]);
    // The engine phase takes the launcher's snapshot and reuses the same overlay.
    NSDictionary *attributes=[NSFileManager.defaultManager attributesOfItemAtPath:[overlay stringByAppendingPathComponent:archive] error:nil];
    settings[@"edge_smoothing"]=@"on";
    settings[@"vertical_fov_degrees"]=@55;
    settings[@"server_address"]=@"";assert(MAGSettingsSave(path,settings,&error));  // a later edit is not this launch's
    unsetenv("MAG_PLAYER_SETUP");unsetenv("MAG_SKIP_SETUP");unsetenv("PS3_HDD0_OVERLAY");
    assert(mag_player_settings_prepare()==1);
    assert(same("PS3_HDD0_OVERLAY",overlay));
    assert(same("MAG_EDGE_SMOOTHING",@"0"));  // engine uses the snapshot
    assert(same("MAG_VERTICAL_FOV_DEGREES",@"68"));
    assert([[NSFileManager.defaultManager attributesOfItemAtPath:[overlay stringByAppendingPathComponent:archive] error:nil][NSFileSystemFileNumber]
            isEqual:attributes[NSFileSystemFileNumber]]);
    // No server: no overlay, and an inherited one is dropped.
    settings[@"server_address"]=@"";assert(MAGSettingsSave(path,settings,&error));
    setenv("MAG_PLAYER_SETUP","1",1);setenv("MAG_SKIP_SETUP","1",1);setenv("PS3_HDD0_OVERLAY","/stale/overlay",1);
    assert(mag_player_settings_prepare()==1);assert(!getenv("PS3_HDD0_OVERLAY"));
    assert(!getenv("MAG_EDGE_SMOOTHING"));
    assert(!getenv("MAG_VERTICAL_FOV_DEGREES"));
    // Edge smoothing On (the default): only the scale is passed on; the engine decides from it.
    setenv("MAG_EDGE_SMOOTHING","1",1);
    unsetenv("MAG_PLAYER_SETUP");unsetenv("MAG_SKIP_SETUP");
    assert(mag_player_settings_prepare()==1);
    assert(!strcmp(getenv("MAG_PLAYER_RENDER_SCALE"),"200")&&!getenv("MAG_EDGE_SMOOTHING"));
    settings[@"render_scale"]=@100;assert(MAGSettingsSave(path,settings,&error));
    setenv("MAG_PLAYER_SETUP","1",1);setenv("MAG_SKIP_SETUP","1",1);
    assert(mag_player_settings_prepare()==1);
    unsetenv("MAG_PLAYER_SETUP");unsetenv("MAG_SKIP_SETUP");
    assert(mag_player_settings_prepare()==1);
    assert(!strcmp(getenv("MAG_PLAYER_RENDER_SCALE"),"100")&&!getenv("MAG_EDGE_SMOOTHING"));
    puts("2.12 runtime snapshot and HDD settings overlay passed");
    fflush(stdout);
    return 0;
}}
