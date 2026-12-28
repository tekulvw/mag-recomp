// The macOS panel's graphics rows in a retail 2.12 build, headless: the controller's window is never
// ordered front and the application may not activate, so nothing appears on screen. Rendering
// resolution edits and saves, and its hint says that it turns edge smoothing off.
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
    NSPopUpButton *edge = (NSPopUpButton *)find(content, @"edge_smoothing");
    assert(edge.enabled && edge.numberOfItems == 2 && shows(content, @MAG_SETTINGS_EDGE_SMOOTHING_HINT));
    [edge selectItemAtIndex:1]; [edge sendAction:edge.action to:edge.target];
    NSPopUpButton *fov = (NSPopUpButton *)find(content, @"vertical_fov_degrees");
    assert(fov && fov.enabled && fov.numberOfItems == 21 && shows(content, @MAG_SETTINGS_FOV_HINT));
    assert([fov.titleOfSelectedItem isEqual:@"86° (game default)"]);
    [fov selectItemAtIndex:20]; [fov sendAction:fov.action to:fov.target];
    assert([fov.titleOfSelectedItem isEqual:@"108°"]);
    [controller apply:nil];
    assert([controller.settings[@"vertical_fov_degrees"] isEqual:@75] && find(content, @"display_confirmation").hidden);
    [fov selectItemAtIndex:0]; [fov sendAction:fov.action to:fov.target];
    [controller apply:nil];
    assert(!controller.settings[@"vertical_fov_degrees"] && [controller.settings[@"edge_smoothing"] isEqual:@"off"]);
    assert(rendering && aa && rendering.enabled && aa.enabled && rendering.indexOfSelectedItem == 2);
    assert(shows(content, @MAG_SETTINGS_SCALE_HINT) && shows(content, @MAG_SETTINGS_GRAPHICS_NOTE));
    [aa selectItemAtIndex:1]; [aa sendAction:aa.action to:aa.target];
    [controller apply:nil];
    BOOL exists = NO;
    NSDictionary *saved = MAGSettingsLoad(path, &exists, &error);
    assert(saved && [saved[@"render_scale"] isEqual:@200] && [saved[@"anti_aliasing"] isEqual:@"fxaa"]);
    [rendering selectItemAtIndex:3]; [rendering sendAction:rendering.action to:rendering.target];
    [controller apply:nil];
    assert([MAGSettingsLoad(path, &exists, &error)[@"render_scale"] isEqual:@300]);
    assert(!controller.window.visible);
    puts("native panel render scale row passed");
} }
