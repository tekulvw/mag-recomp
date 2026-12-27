#import "player_settings_runtime.h"
#import "player_settings_macos.h"
#ifdef MAG_V212_WIDE_VIEW
#include "v212_wide_view.h"
#endif
#import "player_server_overlay.h"
#import "player_portal_macos.h"
#include "player_portal.h"
#include "player_settings_text.h"
#include "mag_edge_smoothing.h"
#include "mag_field_of_view.h"
#include "player_input_desktop.h"
#ifdef MAG_INPUT_RUST
#import "player_controls_macos.h"
#include "player_controls_settings.h"
#ifdef MAG_CONTROLS_SETUP
#include "game_controls/mag_game_controls_catalog.h"
#include "mag_picture_marker.h"
#endif
static MAGControlsSettingsController *controlsController;
#endif
#ifdef MAG_RETAIL_V212
#include "player_server_overlay_portable.h"
#include "player_settings_portable.h"
#endif
#import <QuartzCore/CAMetalLayer.h>
#include <cstring>
#include <cstdlib>
// The rendering-resolution adapter comes with the Metal player settings (cmake/MagPlayerSettings.cmake);
// a retail 2.12 build has none, as on Windows and Linux.
#ifndef MAG_PLAYER_RENDER_SCALE_SUPPORTED
#define MAG_PLAYER_RENDER_SCALE_SUPPORTED 1
#endif

static MAGSettingsController *controller;
static BOOL attached;
#ifdef MAG_V212_WIDE_VIEW
// Direct engine launches have no settings panel. Reuse just the layer
// attachment and fitting, without creating a menu or changing the window.
static MAGSettingsController *displayOnly;
#endif
#ifndef MAG_RETAIL_V212
// Retail v1.0 identity, not game content. Preserve the original script and
// append the selected community-server profile; account settings are unchanged.
static NSString *const memberSHA256=@"220ea0f1cfff8dfac86d4ea72fb68200a092304cbf51a1a3046fcf4783af8cfe";
#endif

static NSString *environment(const char *key) {
    const char *value=getenv(key);return value&&*value?[NSString stringWithUTF8String:value]:nil;
}
#ifdef MAG_RETAIL_V212
// Retail 2.12 reads its settings from the installed HDD archive, not the disc. The connection
// override goes into a private copy of that one archive, which the runtime reads in its place
// (PS3_HDD0_OVERLAY), as on Windows and Linux (src/player_settings_portable.cpp); the disc and HDD
// roots never change. The identity of the 2.12 settings member, not game content; the synthetic
// tests build with their own made-up member's identity.
#ifndef MAG_PLAYER_SETTINGS_MEMBER_SHA256
#define MAG_PLAYER_SETTINGS_MEMBER_SHA256 "825e035b898970abebcfb161b621fda6dec889ad9a82fe93782ef84058245e0c"
#endif
static NSString *serverOverlay(NSDictionary *settings,BOOL npTicket,NSError **error) {
    NSString *root=environment("PS3_HDD0_ROOT"),*owned=environment("MAG_PLAYER_OVERLAY_ROOT");
    // A blank TCP port on the 2.12 public server is that world's MAPS port, as on Windows and
    // Linux (mag::maps_tcp_port, src/player_servers.h).
    const std::string server=[settings[@"server_address"] UTF8String];
    mag::ServerChoice choice{server,mag::maps_tcp_port(server,[settings[@"tcp_port"] intValue]),
                             [settings[@"udp_port"] intValue],npTicket?true:false};
    const auto result=mag::create_server_overlay(root?root.fileSystemRepresentation:"",
        owned?[owned stringByAppendingPathComponent:@"server-v212"].fileSystemRepresentation:"",choice,MAG_PLAYER_SETTINGS_MEMBER_SHA256);
    if(result.status==mag::OverlayStatus::Ready)return [NSString stringWithUTF8String:result.root.c_str()];
    if(error)*error=[NSError errorWithDomain:@"MAGSettings" code:result.status==mag::OverlayStatus::ArchiveError?MAGServerOverlayArchiveError:2
                                    userInfo:@{NSLocalizedDescriptionKey:[NSString stringWithUTF8String:result.message.c_str()]}];
    return nil;
}
#endif
static void showError(NSString *message) {
    NSAlert *alert=[NSAlert new];alert.messageText=@"MAG could not apply settings";alert.informativeText=message;
    [alert addButtonWithTitle:@"OK"];[NSApp activateIgnoringOtherApps:YES];[alert runModal];
}
static void showNotice(NSString *message) {
    NSAlert *alert=[NSAlert new];alert.messageText=@"MAG account";alert.informativeText=message;
    [alert addButtonWithTitle:@"OK"];[NSApp activateIgnoringOtherApps:YES];[alert runModal];
}
// The game's settings archive cannot take the server setting. Changing settings
// cannot fix that, so offer to play offline for this launch or to quit.
static BOOL offerOffline(NSString *message) {
    NSAlert *alert=[NSAlert new];alert.messageText=@"MAG cannot connect to the selected server";
    alert.informativeText=[message stringByAppendingString:@"\n\nThe game files in this installation are not the unmodified retail copy. "
#ifdef MAG_RETAIL_V212
        "Rebuild MAG from unmodified copies of your disc and the 2.12 update to play online. You can still play offline now."];
#else
        "Rebuild MAG from an unmodified copy of your disc to play online. You can still play offline now."];
#endif
    [alert addButtonWithTitle:@"Play Offline"];[alert addButtonWithTitle:@"Quit"];
    [NSApp activateIgnoringOtherApps:YES];return [alert runModal]==NSAlertFirstButtonReturn;
}

int mag_player_settings_prepare(void) { @autoreleasepool {
    NSString *path=environment("MAG_PLAYER_SETTINGS_PATH");if(!path)return 1;
#ifdef MAG_RETAIL_V212
    unsetenv("PS3_HDD0_OVERLAY");  // only this launch's server choice decides the overlay (set below)
#endif
    [NSApplication sharedApplication];[NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
    BOOL exists=NO;NSError *error=nil;
    NSDictionary *settings=MAGSettingsLoad(path,&exists,&error);
    controller=[[MAGSettingsController alloc] initWithPath:path settings:settings?:MAGSettingsDefaults() error:error];
#ifdef MAG_INPUT_RUST
#ifdef MAG_CONTROLS_SETUP
    // Setup runs in the launcher. Apply saves controls for the engine to load at handoff.
    NSString *controlsPath=environment("MAG_GAME_CONTROLS_PATH")?:
        [path.stringByDeletingLastPathComponent stringByAppendingPathComponent:@"controls.json"];
    if(![environment("MAG_GAME_CONTROLS") isEqual:@"0"]){
        auto registration=mag_game_controls_settings(controlsPath.fileSystemRepresentation);
#if MAG_CONTROLS_GUN_MARKER_SUPPORTED
        registration.gun_marker_available=mag_picture_marker_supported;
#endif
        mag::mag_controls_settings_register(std::move(registration));
    }
#endif
    if(mag::mag_controls_settings_available()){
        controlsController=[MAGControlsSettingsController new];
        [controller setControlsPane:controlsController view:controlsController.view];
    }
#endif
    [controller setAccountLinker:[[MAGPortalAccount alloc] initWithSettingsPath:path]];
    [controller setUpdateChecker:[[MAGUpdateChecker alloc] initWithSettingsPath:path]];
    controller.editingChanged=^(BOOL editing){mag_player_set_input_blocked(editing);mag_input_desktop_refresh();};
    BOOL launcherPhase=environment("MAG_PLAYER_SETUP")!=nil;
    // Setup at every launch, filled with the saved settings (MAG_SKIP_SETUP for automation).
    BOOL setup=MAGSettingsSetupWanted(launcherPhase,error!=nil);
    for(;;){
        if(setup){[NSApp activateIgnoringOtherApps:YES];if(![controller runSetup])return controller.updateRequested?4:0;}
        settings=controller.settings;
        NSString *owned=environment("MAG_PLAYER_OVERLAY_ROOT");
        NSString *snapshot=[owned stringByAppendingPathComponent:@"launch-settings.json"];
        if(!snapshot){showError(@"The private launch settings folder is unavailable.");return -1;}
        if(launcherPhase){
            if(!MAGSettingsSave(snapshot,settings,&error)){showError(error.localizedDescription);return -1;}
        }else{
            BOOL snapshotExists=NO;settings=MAGSettingsLoad(snapshot,&snapshotExists,&error);
            if(!settings||!snapshotExists){showError(error.localizedDescription?:@"The launch settings snapshot is missing.");return -1;}
        }
        // A linked portal account: a fresh ticket for this phase, which signs in with the account's
        // name (src/player_portal.h). Not linked: the no-ticket profile, as before.
        NSString *accountName=nil,*accountMessage=nil;BOOL accountFailed=NO;
        NSString *portalTicket=MAGPortalLaunchTicket(path,owned,settings,&accountName,&accountMessage,&accountFailed);
        if(portalTicket&&![accountName isEqual:settings[@"player_name"]]){
            NSMutableDictionary *named=[settings mutableCopy];NSString *previous=settings[@"player_name"];named[@"player_name"]=accountName;
            if(launcherPhase){
                if(!MAGSettingsSave(path,named,&error)||!MAGSettingsSave(snapshot,named,&error)){showError(error.localizedDescription);return -1;}
                [controller adoptSettings:named];
                showNotice(previous.length?[NSString stringWithFormat:@"You play as %@, the name on your linked account (MAG had %@). MAG saved it as your player name.",accountName,previous]
                                          :[NSString stringWithFormat:@"You play as %@, the name on your linked account.",accountName]);
            }
            settings=named;
        }else if(accountFailed){
            if(!mag::portal::falls_back_to_name_sign_in([settings[@"server_address"] UTF8String]?:"")){showError(accountMessage);return -1;}
            showNotice([accountMessage stringByAppendingString:@" This time MAG signs in with your player name instead."]);
        }else if(accountMessage.length)fprintf(stderr,"[mag settings] %s\n",accountMessage.UTF8String);
        if(!portalTicket&&![settings[@"ticket_file"] length]&&
           mag::portal::server_requires_ticket([settings[@"server_address"] UTF8String]?:"")){
            // The official server refuses the no-ticket profile's name sign-in, and the game would
            // try it again without end (player_portal.h): ask for the account link instead.
            NSString *link=[NSString stringWithUTF8String:mag::portal::link_required_message(
                [settings[@"server_address"] UTF8String],"Click " MAG_SETTINGS_ACCOUNT_LINK " in the Account row of MAG Settings (MAG > Settings…).").c_str()];
            fprintf(stderr,"[mag settings] %s\n",link.UTF8String);
            showError(link);if(!launcherPhase)return -1;setup=YES;continue;
        }
        if(launcherPhase&&[settings[@"server_address"] length]&&![settings[@"player_name"] length]){
            // The server signs players in by this name; without one the launcher can never connect.
            showError(@"Enter a player name to play on a server. It is the name you sign in with.");setup=YES;continue;
        }
        if([settings[@"player_name"] length]){
            // The runtime takes the online ID from this, and the sign-in keyboard opens with it typed in.
            setenv("PS3_NP_ONLINE_ID",[settings[@"player_name"] UTF8String],1);
            setenv("PS3RECOMP_OSK_INITIAL_TEXT",[settings[@"player_name"] UTF8String],1);
        }
#ifndef MAG_RETAIL_V212
        NSString *root=environment("PS3_VFS_ROOT");
#endif
        if([settings[@"server_address"] length]){
            // The ticket profile when a ticket file is set or the linked account supplied one.
            NSString *ticket=[settings[@"ticket_file"] length]?settings[@"ticket_file"]:portalTicket;
#ifdef MAG_RETAIL_V212
            NSString *overlay=serverOverlay(settings,ticket.length>0,&error);
#else
            NSString *overlay=MAGCreateServerOverlay(root,environment("MAG_PLAYER_OVERLAY_ROOT"),settings,ticket.length>0,memberSHA256,&error);
#endif
            if(!overlay&&launcherPhase&&[error.domain isEqual:@"MAGSettings"]&&error.code==MAGServerOverlayArchiveError){
                // No setting can fix the game's own archive, so never loop back into
                // setup for it: offer this launch offline, or quit.
                if(!offerOffline(error.localizedDescription))return 0;
                NSMutableDictionary *offline=[settings mutableCopy];offline[@"server_address"]=@"";
                if(!MAGSettingsSave(snapshot,offline,&error)){showError(error.localizedDescription);return -1;}
                settings=offline;
            }else if(!overlay){
                showError(error.localizedDescription);if(!launcherPhase)return -1;setup=YES;continue;
            }else{
#ifdef MAG_RETAIL_V212
                setenv("PS3_HDD0_OVERLAY",overlay.fileSystemRepresentation,1);
#else
                setenv("PS3_VFS_ROOT",overlay.fileSystemRepresentation,1);
#endif
                setenv("PS3_NET_ONLINE","1",1);
                // For the note when the sign-in keeps failing (player_sign_in_refusal.h).
                setenv("MAG_SERVER_ADDRESS",[settings[@"server_address"] UTF8String],1);
                if(ticket.length){
                    // Opt-in portal ticket profile (player_sign_in.h): the game keeps the NP
                    // ticket setting its init turns on, and the runtime returns this file's bytes.
                    setenv("PS3RECOMP_NP_LOCAL_TICKET","1",1);
                    setenv("PS3RECOMP_NP_TICKET_FILE",ticket.fileSystemRepresentation,1);
                    // A linked account's ticket file serves one sign-in each; MAGPortalLaunchTicket's
                    // refill puts a fresh one back. A ticket_file setting is a fixed file, read each time.
                    if([ticket isEqual:portalTicket])setenv("PS3RECOMP_NP_TICKET_REFILL","1",1);
                    else unsetenv("PS3RECOMP_NP_TICKET_REFILL");
                    if(portalTicket&&!launcherPhase){
                        // Friends and presence while the engine runs (docs/player-social.md): the
                        // game process holds the account link on macOS, so the portal worker runs
                        // here (src/mag_social_bridge.cpp). These name the link; never the token.
                        setenv("MAG_SOCIAL_PORTAL",mag::portal::portal_for([settings[@"server_address"] UTF8String],
                                                                           [settings[@"portal_url"] UTF8String]?:"").c_str(),1);
                        setenv("MAG_SOCIAL_LINK_FILE",mag::portal::link_path(path.fileSystemRepresentation).string().c_str(),1);
                    }
                }else{
                    // The existing retail compatibility hook honors the configured
                    // no-ticket setting after the launcher's own ticket override.
                    setenv("MAG_LOCAL_NO_TICKET","1",1);
                }
            }
        }
        setenv("PS3_AA",[settings[@"anti_aliasing"] UTF8String],1);
        if(mag::edge_smoothing_disabled([settings[@"edge_smoothing"] UTF8String],launcherPhase))
            setenv("MAG_EDGE_SMOOTHING","0",1);
        else unsetenv("MAG_EDGE_SMOOTHING");
        NSNumber *fov=settings[@"vertical_fov_degrees"];
        if(MAG_FOV_SUPPORTED&&!launcherPhase&&fov.intValue>MAG_FOV_DEFAULT)
            setenv("MAG_VERTICAL_FOV_DEGREES",fov.stringValue.UTF8String,1);
        else unsetenv("MAG_VERTICAL_FOV_DEGREES");
        // In the community no-ticket profile the launcher signs in to the server with this name.
        if(environment("MAG_LOCAL_NO_TICKET")&&[settings[@"player_name"] length])
            setenv("MAG_LOCAL_ACCOUNT_NAME",[settings[@"player_name"] UTF8String],1);
#if MAG_PLAYER_RENDER_SCALE_SUPPORTED
        setenv("MAG_PLAYER_RENDER_SCALE",[settings[@"render_scale"] stringValue].UTF8String,1);
#else
        if([settings[@"render_scale"] intValue]!=100)
            fprintf(stderr,"[mag settings] Rendering resolution %d%% is not available in this build; it renders at 100%%.\n",
                    [settings[@"render_scale"] intValue]);
#endif
#if MAG_PLAYER_VOICE_SUPPORTED
        // The voice service (docs/player-settings.md, "Voice"): nothing at all with voice chat off.
        NSDictionary<NSString*,NSString*> *voice=MAGSettingsVoiceEnvironment(settings);
        for(NSString *name in voice)setenv(name.UTF8String,voice[name].UTF8String,1);
#else
        if([settings[@"voice_chat"] isEqual:@"ptt"])fprintf(stderr,"[mag settings] Voice chat needs a build with the voice service; this build has none.\n");
#endif
        return 1;
    }
} }

static void installMenu(NSWindow *game) {
    NSMenu *menu=NSApp.mainMenu;
    if(!menu){menu=[NSMenu new];NSApp.mainMenu=menu;}
    NSMenuItem *appItem=menu.itemArray.firstObject;
    if(!appItem){appItem=[[NSMenuItem alloc] initWithTitle:@"MAG" action:NULL keyEquivalent:@""];[menu addItem:appItem];}
    if(!appItem.submenu)appItem.submenu=[[NSMenu alloc] initWithTitle:@"MAG"];
    NSMenuItem *settings=[[NSMenuItem alloc] initWithTitle:@"Settings…" action:@selector(showSettings:) keyEquivalent:@","];
    settings.target=controller;[appItem.submenu insertItem:settings atIndex:0];
    // F10 in the game window also opens settings, as on Windows and Linux (Fn-F10 where the
    // function keys control media). The monitor sees the key before the window's pad view.
    static id f10;
    if(!f10){
        __weak NSWindow *weakGame=game;__weak MAGSettingsController *weakController=controller;
        f10=[NSEvent addLocalMonitorForEventsMatchingMask:NSEventMaskKeyDown handler:^NSEvent*(NSEvent *event){
            if(event.keyCode!=109||event.window!=weakGame)return event;  // 109: kVK_F10
            if(!event.isARepeat)[weakController showSettings:nil];
            return nil;
        }];
    }
    if(![appItem.submenu itemWithTitle:@"Quit MAG"]){
        [appItem.submenu addItem:NSMenuItem.separatorItem];
        NSMenuItem *quit=[[NSMenuItem alloc] initWithTitle:@"Quit MAG" action:@selector(performClose:) keyEquivalent:@"q"];
        quit.target=game;[appItem.submenu addItem:quit];
    }
}

void mag_player_settings_attach(void) {
    if(attached)return;
    void (^attach)(void)=^{
        for(NSWindow *window in NSApp.windows)if(window!=controller.window&&[window.contentView.layer isKindOfClass:CAMetalLayer.class]){
            if(controller){[controller attachGameWindow:window];installMenu(window);}
#ifdef MAG_V212_WIDE_VIEW
            else if(mag_wide_enabled()){
                displayOnly=[[MAGSettingsController alloc] initWithWindow:nil];
                [displayOnly attachGameWindow:window];
            }
#endif
            mag_input_desktop_attach_window((__bridge void*)window);attached=YES;break;
        }
    };
    if(NSThread.isMainThread)attach();else dispatch_sync(dispatch_get_main_queue(),attach);
}

void mag_player_settings_poll(void) {
    if(!attached)return;
    mag_input_desktop_refresh();
#ifdef MAG_V212_WIDE_VIEW
    if(!controller&&!displayOnly)return;
#else
    if(!controller)return;
#endif
    // The backend can reset the drawable when the guest changes display buffers.
    // Keep output dimensions separate from those guest render targets.
    void (^refresh)(void)=^{
#ifdef MAG_V212_WIDE_VIEW
        if(displayOnly){[displayOnly refreshOutput];return;}
#endif
#ifdef MAG_INPUT_RUST
        if(!controlsController && mag::mag_controls_settings_available()) {
            controlsController=[MAGControlsSettingsController new];
            [controller setControlsPane:controlsController view:controlsController.view];
        }
#endif
        [controller refreshOutput];
    };
    if(NSThread.isMainThread)refresh();else dispatch_sync(dispatch_get_main_queue(),refresh);
}
