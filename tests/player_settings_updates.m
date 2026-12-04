#import "player_settings_macos.h"
#include <assert.h>
@interface MAGSettingsController (UpdateTests)
- (void)startUpdates:(BOOL)setup;
- (void)updateSkip:(id)sender;
- (void)restorePrevious:(id)sender;
- (BOOL)confirmRestore:(NSString *)version;
@end
@interface FakeUpdates : NSObject
@property BOOL setup, skipped, prepared, confirmed;
@end
@implementation FakeUpdates
- (void)useSetup:(BOOL)setup enabled:(BOOL)enabled changed:(void (^)(void))changed {_setup=setup;}
- (void)setEnabled:(BOOL)enabled {}
- (void)cancelDownload {}
- (BOOL)downloadReady {return NO;}
- (BOOL)banner {return _setup&&!_skipped;}
- (BOOL)available {return YES;}
- (BOOL)canUpdate {return _setup;}
- (BOOL)canCheckNow {return _setup;}
- (BOOL)canRestore {return _setup;}
- (NSString *)restoreVersion {return @"0.14.0";}
- (NSString *)title {return @"MAG 0.16.0 is available";}
- (NSString *)detail {return @"You have 0.15.1.";}
- (NSString *)updateLabel {return @"Update now (about 20 minutes)";}
- (NSString *)status {return @"MAG 0.16.0 is available (you have 0.15.1).";}
- (NSString *)takeUpdateNotice {return @"";}
- (void)skipVersion {_skipped=YES;}
- (NSString *)prepareRestore {_prepared=YES;return @"";}
@end
@interface TestController : MAGSettingsController
@property BOOL consent;
@property NSString *warningVersion;
@end
@implementation TestController
- (BOOL)confirmRestore:(NSString *)version {self.warningVersion=version;return self.consent;}
@end
static NSView *find(NSView *v,NSString *name) {
    if([v.identifier isEqual:name])return v;
    for(NSView *child in v.subviews){NSView *match=find(child,name);if(match)return match;}
    return nil;
}
int main(int argc,char **argv){@autoreleasepool{
    assert(argc==2);[NSApplication sharedApplication];
    TestController *c=[[TestController alloc] initWithPath:[[NSString stringWithUTF8String:argv[1]] stringByAppendingPathComponent:@"settings.json"] settings:MAGSettingsDefaults() error:nil];
    FakeUpdates *u=[FakeUpdates new];[c setUpdateChecker:(MAGUpdateChecker *)u];
    NSView *content=c.window.contentView;
    assert(find(content,@"update_row").hidden&&find(content,@"restore_previous").hidden);
    [c setValue:@YES forKey:@"startup"];[c startUpdates:YES];
    assert(!find(content,@"update_banner").hidden&&!find(content,@"update_skip").hidden);
    assert(!find(content,@"update_row").hidden&&!find(content,@"restore_previous").hidden);
    [c updateSkip:nil];assert(u.skipped&&find(content,@"update_banner").hidden&&!find(content,@"update_row").hidden);
    NSDictionary *before=c.settings;
    [c restorePrevious:nil];assert([c.warningVersion isEqual:@"0.14.0"]&&!u.prepared&&!c.updateRequested);
    c.consent=YES;[c restorePrevious:nil];assert(u.prepared&&c.updateRequested&&[c.settings isEqual:before]);
    [c setValue:@NO forKey:@"startup"];[c startUpdates:NO];u.prepared=NO;
    [c restorePrevious:nil];assert(!u.prepared&&find(content,@"restore_previous").hidden);
    puts("native update controls passed");
}}
