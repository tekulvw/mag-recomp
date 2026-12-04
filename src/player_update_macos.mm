// The macOS settings panel's update check (MAGUpdateChecker in player_settings_macos.h): the
// portable checker (src/player_update.h) over the NSURLSession transport, polled on the main run
// loop in every mode, so it also runs while setup is modal.
#import "player_settings_macos.h"
#include "player_update.h"
#include "player_update_ui.h"
#include <memory>

static NSString *text(const std::string &s) { return [NSString stringWithUTF8String:s.c_str()] ?: @""; }

@implementation MAGUpdateChecker {
    std::filesystem::path _settings;
    std::unique_ptr<mag::update::Checker> _checker;
    std::unique_ptr<mag::update::DownloadController> _download;
    mag::update::View _view;
    std::unique_ptr<mag::update::RestoreController> _restore;
    BOOL _setup;
    NSTimer *_timer;
    void (^_changed)(void);
}
- (instancetype)initWithSettingsPath:(NSString *)settingsPath {
    if (!(self = [super init])) return nil;
    _settings = settingsPath.fileSystemRepresentation;
    _download = std::make_unique<mag::update::DownloadController>();
    return self;
}
- (void)dealloc { [_timer invalidate]; }
- (void)useSetup:(BOOL)setup enabled:(BOOL)enabled changed:(void (^)(void))changed {
    _changed = [changed copy];
    _setup = setup;
    _restore = std::make_unique<mag::update::RestoreController>(setup);
    _checker = mag::update::checker_from_environment(_settings, setup, enabled);
    _checker->start();
    _view = _checker->current();
    if (!_timer) {
        __weak MAGUpdateChecker *weak = self;
        _timer = [NSTimer timerWithTimeInterval:0.25 repeats:YES block:^(NSTimer *) { [weak poll]; }];
        [NSRunLoop.mainRunLoop addTimer:_timer forMode:NSRunLoopCommonModes];
    }
}
- (void)poll {
    if (!_checker) return;
    bool fresh = false;
    _view = _checker->current(&fresh);
    if ((fresh || _download->current().phase != mag::update::DownloadPhase::Idle) && _changed) _changed();
}
- (void)setEnabled:(BOOL)enabled {
    if (!_checker) return;
    _checker->set_enabled(enabled);
    _view = _checker->current();
}
- (void)checkNow {
    if (!_checker) return;
    _checker->check_now();
    _view = _checker->current();
}
- (void)later {
    if (!_checker) return;
    _download->cancel();
    _checker->later();
    _view = _checker->current();
}
- (void)skipVersion {
    if (!_checker || !_setup) return;
    _download->cancel();
    _checker->skip_version(_view.offer_tag);
    _view = _checker->current();
}
- (NSString *)prepareRestore {
    if (!_restore || !_setup) return @"The previous MAG version is not available.";
    std::string error;
    if (!_restore->confirm(*_download, error)) return text(error);
    return @"";
}
- (BOOL)canRestore { return _setup && _restore && _restore->offer().available && !_download->current().active; }
- (NSString *)restoreVersion { return _setup && _restore && _restore->offer().available ? text(_restore->offer().version) : @""; }
- (BOOL)available { return _view.available; }
- (BOOL)canUpdate { return _setup && _view.available; }
- (void)updateNow {
    if (!_checker || !_setup) return;
    if (_download->current().active) _download->cancel();
    else _download->start_from_environment(*_checker);
    [self poll];
}
- (void)cancelDownload { _download->cancel(); }
- (BOOL)downloadReady { return _download->current().phase == mag::update::DownloadPhase::Ready; }
- (NSString *)takeUpdateNotice { return text(mag::update::take_update_notice_from_environment()); }
- (BOOL)banner { return _view.banner; }
- (BOOL)canCheckNow { return _view.can_check_now && !_download->current().active; }
- (NSString *)title { return text(_view.title); }
- (NSString *)detail { auto d=_download->current();return text(d.phase==mag::update::DownloadPhase::Idle?_view.detail:d.message()); }
- (NSString *)updateLabel { return _download->current().active?@"Cancel download":text(_view.update_label); }
- (NSString *)page { return text(_view.page); }
- (NSString *)status { auto d=_download->current();return text(d.phase==mag::update::DownloadPhase::Idle?_view.status:d.message()); }
@end
