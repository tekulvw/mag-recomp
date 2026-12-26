// The macOS panel's Rendering resolution row in a build without the render-scale adapter (retail
// 2.12: MAG_PLAYER_RENDER_SCALE_SUPPORTED=0), headless: the controller's window is never ordered
// front and the application may not activate, so nothing appears on screen. The row stays visible,
// disabled, with its hint, and Apply keeps the value the file holds. Anti-aliasing still edits.
#import "player_settings_macos.h"
#include "player_settings_text.h"
#include <assert.h>

static NSView *find(NSView *view, NSString *identifier) {
    if ([view.identifier isEqual:identifier]) return view;
    for (NSView *child in view.subviews) { NSView *match = find(child, identifier); if (match) return match; }
    return nil;
}
static BOOL shows(NSView *view, NSString *text) {
    if ([view isKindOfClass:NSTextField.class] && [((NSTextField *)view).stringValue isEqual:text]) return YES;
    for (NSView *child in view.subviews) if (shows(child, text)) return YES;
    return NO;
}

int main(int argc, char **argv) { @autoreleasepool {
    assert(argc == 2);
    [NSApplication sharedApplication];
    [NSApp setActivationPolicy:NSApplicationActivationPolicyProhibited];
    NSString *path = [[NSString stringWithUTF8String:argv[1]] stringByAppendingPathComponent:@"settings.json"];
    NSError *error = nil;
    NSMutableDictionary *stored = MAGSettingsDefaults().mutableCopy;
    stored[@"render_scale"] = @200;
    NSDictionary *settings = MAGSettingsValidate(stored, &error);
    assert(settings && MAGSettingsSave(path, settings, &error));
    MAGSettingsController *controller = [[MAGSettingsController alloc] initWithPath:path settings:settings error:nil];
    NSView *content = controller.window.contentView;
    assert(!controller.window.visible);
    NSPopUpButton *rendering = (NSPopUpButton *)find(content, @"render_scale");
    NSPopUpButton *aa = (NSPopUpButton *)find(content, @"anti_aliasing");
    NSPopUpButton *fov = (NSPopUpButton *)find(content, @"vertical_fov_degrees");
    assert(fov && fov.enabled && fov.numberOfItems == 21 && shows(content, @MAG_SETTINGS_FOV_HINT));
    assert([fov.titleOfSelectedItem isEqual:@"55° V / 86° H"]);
    [fov selectItemAtIndex:20]; [fov sendAction:fov.action to:fov.target];
    assert([fov.titleOfSelectedItem isEqual:@"75° V / 108° H"]);
    [controller apply:nil];
    assert([controller.settings[@"vertical_fov_degrees"] isEqual:@75] && find(content, @"display_confirmation").hidden);
    [fov selectItemAtIndex:0]; [fov sendAction:fov.action to:fov.target];
    [controller apply:nil];
    assert(!controller.settings[@"vertical_fov_degrees"]);
    assert(rendering && aa && !rendering.enabled && aa.enabled);
    assert(shows(content, @MAG_SETTINGS_SCALE_V212_HINT) && shows(content, @MAG_SETTINGS_GRAPHICS_NOTE_NO_SCALE));
    assert(!shows(content, @MAG_SETTINGS_GRAPHICS_NOTE));
    // Another edit, then Apply: the file keeps 200 and takes the anti-aliasing choice.
    [aa selectItemAtIndex:1]; [aa sendAction:aa.action to:aa.target];
    [controller apply:nil];
    assert(!rendering.enabled);  // apply re-enables the editable fields only
    BOOL exists = NO;
    NSDictionary *saved = MAGSettingsLoad(path, &exists, &error);
    assert(saved && [saved[@"render_scale"] isEqual:@200] && [saved[@"anti_aliasing"] isEqual:@"fxaa"]);
    assert(!controller.window.visible);
    puts("native panel render scale row passed");
} }
