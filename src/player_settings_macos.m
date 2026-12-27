#import "player_settings_macos.h"
#ifdef MAG_V212_WIDE_VIEW
#include "v212_wide_view.h"
#endif
#include "player_settings_text.h"
#include "player_settings_debug.h"
#import <QuartzCore/CAMetalLayer.h>
#import <QuartzCore/CATransaction.h>

@interface MAGSettingsContentView : NSView
@end
@implementation MAGSettingsContentView
- (BOOL)isOpaque {return YES;}
- (void)drawRect:(NSRect)rect {[NSColor.windowBackgroundColor setFill];NSRectFill(rect);}
@end
// The pages' document: flipped, so it starts scrolled to the top and grows downwards.
@interface MAGSettingsFlippedView : NSView
@end
@implementation MAGSettingsFlippedView
- (BOOL)isFlipped {return YES;}
@end

// Tab (or full keyboard access) can land on a control scrolled out of the pages' view: bring it
// in, through any box of its own that scrolls (the report comment, the controls' bindings list).
@interface MAGSettingsWindow : NSWindow
@property(nonatomic,weak) NSScrollView *pages;
@end
@implementation MAGSettingsWindow
- (BOOL)makeFirstResponder:(NSResponder *)responder {
    if(![super makeFirstResponder:responder])return NO;
    id delegate=[responder isKindOfClass:NSText.class]?((NSText *)responder).delegate:nil;  // a field editor stands for its field
    NSView *view=[delegate isKindOfClass:NSView.class]?delegate:[responder isKindOfClass:NSView.class]?(NSView *)responder:nil;
    NSView *document=self.pages.documentView;
    if(!view||!document||view==document||![view isDescendantOf:document])return YES;
    NSScrollView *inner=view.enclosingScrollView;
    if(inner!=self.pages&&inner.documentView==view)view=inner;  // a text area shows its whole box; it keeps its own caret in view
    for(;view;){
        NSScrollView *scroll=view.enclosingScrollView;[view scrollRectToVisible:view.bounds];
        if(!scroll||scroll==self.pages)break;
        view=scroll;
    }
    return YES;
}
@end

static NSRect testingVisibleFrame;  // NSZeroRect: the window's real screen
void MAGSettingsSetVisibleFrameForTesting(NSRect frame) {testingVisibleFrame=frame;}

// The shared definitions (player_settings_text.h) as AppKit takes them.
static NSArray<NSString *> *titles(const char *const *labels, int count) {
    NSMutableArray *out = [NSMutableArray new];
    for (int i = 0; i < count; ++i) [out addObject:@(labels[i])];
    return out;
}
static NSArray<NSNumber *> *numbers(const int *values, int count) {
    NSMutableArray *out = [NSMutableArray new];
    for (int i = 0; i < count; ++i) [out addObject:@(values[i])];
    return out;
}
static NSTextField *label(NSString *text, CGFloat size, BOOL secondary) {
    NSTextField *field=[NSTextField wrappingLabelWithString:text];
    field.font=[NSFont systemFontOfSize:size];
    field.textColor=secondary?NSColor.secondaryLabelColor:NSColor.labelColor;
    return field;
}
static NSStackView *stack(NSUserInterfaceLayoutOrientation orientation,CGFloat spacing) {
    NSStackView *view=[NSStackView new];view.orientation=orientation;view.spacing=spacing;
    view.distribution=NSStackViewDistributionFill;
    view.alignment=orientation==NSUserInterfaceLayoutOrientationVertical?NSLayoutAttributeLeading:NSLayoutAttributeCenterY;
    view.detachesHiddenViews=YES;return view;
}
static void add(NSStackView *stackView,NSView *view) {
    [stackView addArrangedSubview:view];
    if(stackView.orientation==NSUserInterfaceLayoutOrientationVertical)
        [view.widthAnchor constraintEqualToAnchor:stackView.widthAnchor].active=YES;
}
static NSBox *separator(void) {NSBox *box=[NSBox new];box.boxType=NSBoxSeparator;return box;}
static NSBox *group(NSStackView *content) {
    NSBox *box=[NSBox new];box.boxType=NSBoxCustom;box.titlePosition=NSNoTitle;
    box.cornerRadius=8;box.borderWidth=1;box.borderColor=NSColor.separatorColor;
    box.fillColor=NSColor.controlBackgroundColor;box.contentViewMargins=NSMakeSize(12,10);
    box.contentView=content;return box;
}
static NSStackView *row(NSString *title,NSString *hint,NSView *control) {
    NSStackView *view=stack(NSUserInterfaceLayoutOrientationHorizontal,16);
    NSStackView *labels=stack(NSUserInterfaceLayoutOrientationVertical,2);
    [labels addArrangedSubview:label(title,13,NO)];
    if(hint.length)[labels addArrangedSubview:label(hint,11,YES)];
    [view addArrangedSubview:labels];[view addArrangedSubview:control];
    [control.widthAnchor constraintEqualToConstant:MAG_SETTINGS_CONTROL_WIDTH].active=YES;
    [labels setContentHuggingPriority:NSLayoutPriorityDefaultLow forOrientation:NSLayoutConstraintOrientationHorizontal];
    [view.heightAnchor constraintGreaterThanOrEqualToConstant:MAG_SETTINGS_ROW_HEIGHT].active=YES;
    return view;
}

// The voice rows need the voice service in this build (cmake/MagVoice.cmake defines it); without
// it they stay visible, disabled, and the saved values are kept.
#ifndef MAG_PLAYER_VOICE_SUPPORTED
#define MAG_PLAYER_VOICE_SUPPORTED 0
#endif
// The rendering resolution needs the Metal render-scale adapter, which every retail v1.0 build has
// (cmake/MagPlayerSettings.cmake). A retail 2.12 build has none, as on Windows and Linux: the row
// stays visible, disabled, and the saved value is kept.
#ifndef MAG_PLAYER_RENDER_SCALE_SUPPORTED
#define MAG_PLAYER_RENDER_SCALE_SUPPORTED 1
#endif

@interface MAGSettingsController () <NSTextViewDelegate>
@property(nonatomic,readwrite) NSDictionary *settings;
@property(nonatomic,readwrite) BOOL editing;
@property(nonatomic,readwrite) BOOL updateRequested;
@end

@implementation MAGSettingsController {
    NSString *_path;
    NSStackView *_root,*_pages,*_general,*_ports,*_confirmation,*_debug;
    NSScrollView *_pagesScroll;
    NSLayoutConstraint *_pagesHeight;
    id _screenObserver;
    NSMutableArray<NSButton *> *_debugControls;
    NSMutableArray<NSTextField *> *_debugHints;
    NSSegmentedControl *_section;
    NSView *_controlsHost;
    id<MAGControlsSettingsPane> _controlsPane;
    NSTextField *_server,*_name,*_tcp,*_udp,*_errorLabel,*_status,*_countdown;
    NSPopUpButton *_mode,*_resolution,*_rendering,*_aa,*_edge,*_fov,*_voice,*_voiceVolume;
    NSButton *_applyButton,*_cancelButton,*_playButton,*_advancedButton,*_accountButton;
    NSStackView *_accountRow;
    NSBox *_accountSeparator;
    NSTextField *_accountStatus;
    NSButton *_sendReports,*_reportButton;
    NSTextField *_reportStatus,*_reportCounter;
    NSTextView *_reportComment;
    NSString *_reportRequested;
    // Updates: the banner at the top of General and the Updates group at its end.
    MAGUpdateChecker *_updates;
    NSBox *_banner;
    NSTextField *_bannerTitle,*_bannerDetail,*_updateStatus;
    NSButton *_updateNow,*_checkUpdates,*_checkNow,*_updateRowButton,*_restorePrevious;
    NSStackView *_updateRow,*_restoreRow;
    id<MAGAccountLinking> _linker;
    BOOL _linking;
    NSArray<NSControl*> *_fields;
    BOOL _startup,_needsSave,_firstDisplay,_recovery;
    NSDictionary *_pending;
    NSTimer *_timer;
    NSTimeInterval _deadline;
    __weak NSWindow *_gameWindow;
    NSWindow *_preview;
    CAMetalLayer *_metal;
    CALayer *_container;
    id _resizeObserver;
    NSWindowStyleMask _normalStyle,_oldStyle;
    NSWindowTitleVisibility _normalTitleVisibility;
    NSArray<NSNumber*> *_normalButtons;
    BOOL _borderless,_normalTransparent,_normalMovable,_normalShadow;
    NSRect _normalFrame,_oldFrame;
    NSApplicationPresentationOptions _oldPresentation,_normalPresentation;
    CGSize _oldDrawable;
}

- (instancetype)initWithPath:(NSString *)path settings:(NSDictionary *)settings error:(NSError *)error {
    MAGSettingsWindow *window=[[MAGSettingsWindow alloc] initWithContentRect:NSMakeRect(0,0,MAG_SETTINGS_WIDTH,550)
        styleMask:NSWindowStyleMaskTitled|NSWindowStyleMaskClosable backing:NSBackingStoreBuffered defer:NO];
    self=[super initWithWindow:window];if(!self)return nil;
    _path=path.copy;_settings=settings.copy;_recovery=error!=nil;_needsSave=error||![NSFileManager.defaultManager fileExistsAtPath:path];
    window.title=@MAG_SETTINGS_TITLE;window.delegate=self;window.releasedWhenClosed=NO;
    window.contentView=[[MAGSettingsContentView alloc] initWithFrame:window.contentView.bounds];
    _root=stack(NSUserInterfaceLayoutOrientationVertical,9);_root.translatesAutoresizingMaskIntoConstraints=NO;
    [window.contentView addSubview:_root];
    [NSLayoutConstraint activateConstraints:@[
        [_root.leadingAnchor constraintEqualToAnchor:window.contentView.leadingAnchor constant:MAG_SETTINGS_MARGIN],
        [_root.trailingAnchor constraintEqualToAnchor:window.contentView.trailingAnchor constant:-MAG_SETTINGS_MARGIN],
        [_root.topAnchor constraintEqualToAnchor:window.contentView.topAnchor constant:22]]];
    // General and Debug; Controls joins between them when an input integration registers its catalog.
    _section=[NSSegmentedControl segmentedControlWithLabels:@[@MAG_SETTINGS_PAGE_GENERAL,@MAG_SETTINGS_PAGE_DEBUG] trackingMode:NSSegmentSwitchTrackingSelectOne target:self action:@selector(sectionChanged:)];
    _section.selectedSegment=0;_section.identifier=@"settings_section";add(_root,_section);
    // The pages scroll when the screen is too short for them (-fit); the page picker above and the
    // error, confirmation and buttons below stay in view.
    _pages=stack(NSUserInterfaceLayoutOrientationVertical,9);_pages.translatesAutoresizingMaskIntoConstraints=NO;_pages.identifier=@"settings_pages_stack";
    NSView *document=[MAGSettingsFlippedView new];document.translatesAutoresizingMaskIntoConstraints=NO;[document addSubview:_pages];
    _pagesScroll=[NSScrollView new];_pagesScroll.identifier=@"settings_pages";_pagesScroll.borderType=NSNoBorder;_pagesScroll.drawsBackground=NO;
    _pagesScroll.hasVerticalScroller=YES;_pagesScroll.hasHorizontalScroller=NO;_pagesScroll.autohidesScrollers=YES;
    _pagesScroll.documentView=document;add(_root,_pagesScroll);
    NSClipView *clip=_pagesScroll.contentView;_pagesHeight=[_pagesScroll.heightAnchor constraintEqualToConstant:0];
    [NSLayoutConstraint activateConstraints:@[
        [_pages.leadingAnchor constraintEqualToAnchor:document.leadingAnchor],[_pages.trailingAnchor constraintEqualToAnchor:document.trailingAnchor],
        [_pages.topAnchor constraintEqualToAnchor:document.topAnchor],[_pages.bottomAnchor constraintEqualToAnchor:document.bottomAnchor],
        [document.leadingAnchor constraintEqualToAnchor:clip.leadingAnchor],[document.topAnchor constraintEqualToAnchor:clip.topAnchor],
        [document.widthAnchor constraintEqualToAnchor:clip.widthAnchor],_pagesHeight]];  // height: the pages'
    window.pages=_pagesScroll;
    _general=stack(NSUserInterfaceLayoutOrientationVertical,9);add(_pages,_general);
    _controlsHost=[NSView new];_controlsHost.hidden=YES;add(_pages,_controlsHost);
    // Debug: one row per mag_settings_debug_items entry (player_settings_text.h); switches act at once.
    _debug=stack(NSUserInterfaceLayoutOrientationVertical,9);_debug.hidden=YES;_debug.identifier=@"debug_page";add(_pages,_debug);
    {
        NSTextField *debugHeading=label(@MAG_SETTINGS_HEADING_DEBUG,14,NO);debugHeading.font=[NSFont boldSystemFontOfSize:14];add(_debug,debugHeading);
        NSStackView *rows=stack(NSUserInterfaceLayoutOrientationVertical,5);
        _debugControls=[NSMutableArray new];_debugHints=[NSMutableArray new];
        for(int i=0;i<MAG_SETTINGS_DEBUG_ITEMS;++i){
            const MagSettingsDebugItem *item=&mag_settings_debug_items[i];
            NSButton *control=item->kind==MAG_SETTINGS_DEBUG_SWITCH
                ?[NSButton checkboxWithTitle:@(item->control) target:self action:@selector(debugClicked:)]
                :[NSButton buttonWithTitle:@(item->control) target:self action:@selector(debugClicked:)];
            control.tag=i;control.identifier=[@"debug_" stringByAppendingString:@(item->id)];[_debugControls addObject:control];
            NSStackView *debugRow=row(@(item->title),@(item->hint),control);
            NSStackView *labels=(NSStackView *)debugRow.arrangedSubviews.firstObject;
            [_debugHints addObject:(NSTextField *)labels.arrangedSubviews.lastObject];
            if(i)add(rows,separator());
            add(rows,debugRow);
        }
        add(_debug,group(rows));add(_debug,label(@MAG_SETTINGS_DEBUG_NOTE,11,YES));
    }
    {   // The update banner: shown only while a verified release is on offer (setup).
        NSStackView *banner=stack(NSUserInterfaceLayoutOrientationVertical,5);
        _bannerTitle=label(@"",13,NO);_bannerTitle.font=[NSFont boldSystemFontOfSize:13];_bannerTitle.identifier=@"update_title";
        _bannerDetail=label(@"",11,YES);_bannerDetail.identifier=@"update_detail";
        add(banner,_bannerTitle);add(banner,_bannerDetail);add(banner,label(@MAG_UPDATE_NOW_HINT,11,YES));
        NSStackView *actions=stack(NSUserInterfaceLayoutOrientationHorizontal,8);
        _updateNow=[NSButton buttonWithTitle:@"" target:self action:@selector(updateNow:)];_updateNow.identifier=@"update_now";
        NSButton *later=[NSButton buttonWithTitle:@MAG_UPDATE_LATER target:self action:@selector(updateLater:)];later.identifier=@"update_later";
        NSButton *skip=[NSButton buttonWithTitle:@MAG_UPDATE_SKIP target:self action:@selector(updateSkip:)];skip.identifier=@"update_skip";
        [actions addArrangedSubview:_updateNow];[actions addArrangedSubview:later];[actions addArrangedSubview:skip];[banner addArrangedSubview:actions];
        _banner=group(banner);_banner.identifier=@"update_banner";_banner.hidden=YES;add(_general,_banner);
    }
    NSTextField *heading=label(@MAG_SETTINGS_HEADING_CONNECTION,14,NO);heading.font=[NSFont boldSystemFontOfSize:14];add(_general,heading);
    _server=[NSTextField textFieldWithString:@""];_server.placeholderString=@MAG_SETTINGS_SERVER_PLACEHOLDER;_server.identifier=@"server_address";_server.delegate=self;
    NSStackView *connection=stack(NSUserInterfaceLayoutOrientationVertical,5);
    add(connection,row(@MAG_SETTINGS_SERVER,@MAG_SETTINGS_SERVER_HINT,_server));add(connection,separator());
    _name=[NSTextField textFieldWithString:@""];_name.placeholderString=@MAG_SETTINGS_NAME_PLACEHOLDER;_name.identifier=@"player_name";_name.delegate=self;
    add(connection,row(@MAG_SETTINGS_NAME,@MAG_SETTINGS_NAME_HINT,_name));add(connection,separator());
    _accountStatus=label(@"",11,YES);_accountStatus.identifier=@"account_status";
    _accountButton=[NSButton buttonWithTitle:@MAG_SETTINGS_ACCOUNT_LINK target:self action:@selector(account:)];_accountButton.identifier=@"account_link";
    _accountRow=row(@MAG_SETTINGS_ACCOUNT,@"",_accountButton);
    [(NSStackView *)_accountRow.arrangedSubviews.firstObject addArrangedSubview:_accountStatus];
    add(connection,_accountRow);_accountSeparator=separator();add(connection,_accountSeparator);
    _accountRow.hidden=YES;_accountSeparator.hidden=YES;
    _advancedButton=[NSButton buttonWithTitle:@MAG_SETTINGS_ADVANCED_CLOSED target:self action:@selector(toggleAdvanced:)];
    _advancedButton.bordered=NO;_advancedButton.alignment=NSTextAlignmentLeft;_advancedButton.font=[NSFont systemFontOfSize:11];
    add(connection,_advancedButton);
    _ports=stack(NSUserInterfaceLayoutOrientationHorizontal,16);
    _tcp=[NSTextField textFieldWithString:@""];_udp=[NSTextField textFieldWithString:@""];
    _tcp.identifier=@"tcp_port";_udp.identifier=@"udp_port";_tcp.placeholderString=@MAG_SETTINGS_PORT_PLACEHOLDER;_udp.placeholderString=@MAG_SETTINGS_PORT_PLACEHOLDER;
    _tcp.delegate=self;_udp.delegate=self;
    for(NSArray *pair in @[@[@MAG_SETTINGS_TCP_PORT,_tcp],@[@MAG_SETTINGS_UDP_PORT,_udp]]){
        NSStackView *column=stack(NSUserInterfaceLayoutOrientationVertical,4);
        add(column,label(pair[0],11,YES));add(column,pair[1]);[_ports addArrangedSubview:column];
    }
    [_tcp.widthAnchor constraintEqualToAnchor:_udp.widthAnchor].active=YES;
    add(connection,_ports);_ports.hidden=YES;add(_general,group(connection));
    add(_general,label(@MAG_SETTINGS_CONNECTION_NOTE,11,YES));
    _errorLabel=label(@"",12,NO);_errorLabel.textColor=NSColor.systemRedColor;_errorLabel.identifier=@"settings_error";_errorLabel.hidden=YES;
    NSView *gap=[NSView new];[gap.heightAnchor constraintEqualToConstant:6].active=YES;add(_general,gap);
    heading=label(@MAG_SETTINGS_HEADING_GRAPHICS,14,NO);heading.font=[NSFont boldSystemFontOfSize:14];add(_general,heading);
    _mode=[NSPopUpButton new];[_mode addItemsWithTitles:titles(mag_settings_display_mode_labels,MAG_SETTINGS_DISPLAY_MODES)];_mode.identifier=@"display_mode";
    _resolution=[NSPopUpButton new];[_resolution addItemsWithTitles:titles(mag_settings_output_labels,MAG_SETTINGS_OUTPUT_SIZES)];_resolution.identifier=@"output_resolution";
    _rendering=[NSPopUpButton new];[_rendering addItemsWithTitles:titles(mag_settings_render_scale_labels,MAG_SETTINGS_RENDER_SCALES)];_rendering.identifier=@"render_scale";
    _aa=[NSPopUpButton new];[_aa addItemsWithTitles:titles(mag_settings_anti_aliasing_labels,MAG_SETTINGS_ANTI_ALIASING_MODES)];_aa.identifier=@"anti_aliasing";
    _edge=[NSPopUpButton new];[_edge addItemsWithTitles:titles(mag_settings_edge_smoothing_labels,MAG_SETTINGS_EDGE_SMOOTHING_MODES)];_edge.identifier=@"edge_smoothing";
    _edge.enabled=MAG_EDGE_SMOOTHING_SUPPORTED;
    _fov=[NSPopUpButton new];_fov.identifier=@"vertical_fov_degrees";_fov.enabled=MAG_FOV_SUPPORTED;
    for(int i=0;i<MAG_SETTINGS_FOV_CHOICES;++i){
        char title[32];mag_settings_fov_label(title,sizeof title,i);
        [_fov addItemWithTitle:[NSString stringWithUTF8String:title]];
    }
    for(NSPopUpButton *control in @[_mode,_resolution,_rendering,_aa,_edge,_fov]){control.target=self;control.action=@selector(changed:);}
    NSStackView *graphics=stack(NSUserInterfaceLayoutOrientationVertical,5);
    add(graphics,row(@MAG_SETTINGS_DISPLAY_MODE,@"",_mode));add(graphics,separator());
    add(graphics,row(@MAG_SETTINGS_OUTPUT,@MAG_SETTINGS_OUTPUT_HINT,_resolution));add(graphics,separator());
#if MAG_PLAYER_RENDER_SCALE_SUPPORTED
    add(graphics,row(@MAG_SETTINGS_RENDERING,@MAG_SETTINGS_NEXT_LAUNCH_HINT,_rendering));add(graphics,separator());
#else
    _rendering.enabled=NO;
    add(graphics,row(@MAG_SETTINGS_RENDERING,@MAG_SETTINGS_SCALE_V212_HINT,_rendering));add(graphics,separator());
#endif
    add(graphics,row(@MAG_SETTINGS_ANTI_ALIASING,@MAG_SETTINGS_ANTI_ALIASING_HINT,_aa));add(graphics,separator());
    add(graphics,row(@MAG_SETTINGS_EDGE_SMOOTHING,@MAG_SETTINGS_EDGE_SMOOTHING_HINT,_edge));add(graphics,separator());
    add(graphics,row(@MAG_SETTINGS_FOV,@MAG_SETTINGS_FOV_HINT,_fov));add(_general,group(graphics));
#if MAG_PLAYER_RENDER_SCALE_SUPPORTED
    add(_general,label(@MAG_SETTINGS_GRAPHICS_NOTE,11,YES));
#else
    add(_general,label(@MAG_SETTINGS_GRAPHICS_NOTE_NO_SCALE,11,YES));
#endif
    gap=[NSView new];[gap.heightAnchor constraintEqualToConstant:6].active=YES;add(_general,gap);
    heading=label(@MAG_SETTINGS_HEADING_VOICE,14,NO);heading.font=[NSFont boldSystemFontOfSize:14];add(_general,heading);
    _voice=[NSPopUpButton new];[_voice addItemsWithTitles:titles(mag_settings_voice_labels,MAG_SETTINGS_VOICE_MODES)];_voice.identifier=@"voice_chat";
    _voiceVolume=[NSPopUpButton new];[_voiceVolume addItemsWithTitles:titles(mag_settings_voice_volume_labels,MAG_SETTINGS_VOICE_VOLUMES)];_voiceVolume.identifier=@"voice_volume";
    for(NSPopUpButton *control in @[_voice,_voiceVolume]){control.target=self;control.action=@selector(changed:);control.enabled=MAG_PLAYER_VOICE_SUPPORTED;}
    NSStackView *voice=stack(NSUserInterfaceLayoutOrientationVertical,5);
    add(voice,row(@MAG_SETTINGS_VOICE_CHAT,MAG_PLAYER_VOICE_SUPPORTED?@MAG_SETTINGS_VOICE_CHAT_HINT:@MAG_SETTINGS_VOICE_UNSUPPORTED_HINT,_voice));add(voice,separator());
    add(voice,row(@MAG_SETTINGS_VOICE_VOLUME,@MAG_SETTINGS_VOICE_VOLUME_HINT,_voiceVolume));add(_general,group(voice));
    add(_general,label(@MAG_SETTINGS_VOICE_NOTE,11,YES));
    gap=[NSView new];[gap.heightAnchor constraintEqualToConstant:6].active=YES;add(_general,gap);
    heading=label(@MAG_SETTINGS_HEADING_REPORTS,14,NO);heading.font=[NSFont boldSystemFontOfSize:14];add(_general,heading);
    _sendReports=[NSButton checkboxWithTitle:@MAG_SETTINGS_SEND_REPORTS_ON target:self action:@selector(changed:)];_sendReports.identifier=@"send_reports";
    _reportButton=[NSButton buttonWithTitle:@MAG_SETTINGS_SEND_REPORT_NOW target:self action:@selector(sendReport:)];_reportButton.identifier=@"send_report";
    _reportStatus=label(@"",11,YES);_reportStatus.identifier=@"report_status";
    NSStackView *reports=stack(NSUserInterfaceLayoutOrientationVertical,5);
    add(reports,row(@MAG_SETTINGS_SEND_REPORTS,@MAG_SETTINGS_SEND_REPORTS_HINT,_sendReports));add(reports,separator());
    NSStackView *reportRow=row(@MAG_SETTINGS_SEND_REPORT_NOW,@"",_reportButton);
    [(NSStackView *)reportRow.arrangedSubviews.firstObject addArrangedSubview:_reportStatus];
    add(reports,reportRow);
    // Send report's comment: a few lines, at most MAG_SETTINGS_REPORT_COMMENT_LIMIT characters, counted.
    NSStackView *comment=stack(NSUserInterfaceLayoutOrientationVertical,4);
    [comment addArrangedSubview:label(@MAG_SETTINGS_REPORT_COMMENT,13,NO)];
    [comment addArrangedSubview:label(@MAG_SETTINGS_REPORT_COMMENT_HINT,11,YES)];
    NSScrollView *scroll=[NSScrollView new];scroll.hasVerticalScroller=YES;scroll.borderType=NSBezelBorder;
    _reportComment=[NSTextView new];_reportComment.identifier=@"report_comment";_reportComment.delegate=self;
    _reportComment.richText=NO;_reportComment.font=[NSFont systemFontOfSize:12];
    _reportComment.automaticQuoteSubstitutionEnabled=NO;_reportComment.automaticDashSubstitutionEnabled=NO;
    _reportComment.verticallyResizable=YES;_reportComment.horizontallyResizable=NO;
    _reportComment.autoresizingMask=NSViewWidthSizable;_reportComment.textContainer.widthTracksTextView=YES;
    scroll.documentView=_reportComment;
    [scroll.heightAnchor constraintEqualToConstant:66].active=YES;
    add(comment,scroll);
    _reportCounter=label(@"",11,YES);_reportCounter.identifier=@"report_counter";_reportCounter.alignment=NSTextAlignmentRight;
    add(comment,_reportCounter);
    add(reports,separator());add(reports,comment);add(_general,group(reports));
    gap=[NSView new];[gap.heightAnchor constraintEqualToConstant:6].active=YES;add(_general,gap);
    heading=label(@MAG_SETTINGS_HEADING_UPDATES,14,NO);heading.font=[NSFont boldSystemFontOfSize:14];add(_general,heading);
    _checkUpdates=[NSButton checkboxWithTitle:@MAG_SETTINGS_CHECK_UPDATES_ON target:self action:@selector(changed:)];_checkUpdates.identifier=@"check_updates";
    _checkNow=[NSButton buttonWithTitle:@MAG_SETTINGS_CHECK_NOW target:self action:@selector(checkNow:)];_checkNow.identifier=@"check_now";
    _updateStatus=label(@MAG_UPDATE_UNAVAILABLE,11,YES);_updateStatus.identifier=@"update_status";_checkNow.enabled=NO;
    NSStackView *updates=stack(NSUserInterfaceLayoutOrientationVertical,5);
    add(updates,row(@MAG_SETTINGS_CHECK_UPDATES,@MAG_SETTINGS_CHECK_UPDATES_HINT,_checkUpdates));add(updates,separator());
    NSStackView *checkRow=row(@MAG_SETTINGS_CHECK_NOW,@"",_checkNow);
    [(NSStackView *)checkRow.arrangedSubviews.firstObject addArrangedSubview:_updateStatus];
    add(updates,checkRow);
    _updateRowButton=[NSButton buttonWithTitle:@"Update now" target:self action:@selector(updateNow:)];_updateRowButton.identifier=@"update_row_button";
    _updateRow=row(@"Update MAG",@MAG_UPDATE_NOW_HINT,_updateRowButton);_updateRow.identifier=@"update_row";_updateRow.hidden=YES;add(updates,_updateRow);
    _restorePrevious=[NSButton buttonWithTitle:@MAG_UPDATE_RESTORE_CONFIRM target:self action:@selector(restorePrevious:)];_restorePrevious.identifier=@"restore_previous_button";
    _restoreRow=row(@MAG_UPDATE_RESTORE_TITLE,@MAG_UPDATE_RESTORE_HINT,_restorePrevious);_restoreRow.identifier=@"restore_previous";_restoreRow.hidden=YES;add(updates,_restoreRow);
    add(_general,group(updates));
    add(_root,_errorLabel);
    _confirmation=stack(NSUserInterfaceLayoutOrientationVertical,7);_confirmation.identifier=@"display_confirmation";
    add(_confirmation,label(@MAG_SETTINGS_CONFIRM_QUESTION,13,NO));_countdown=label(@"",11,YES);add(_confirmation,_countdown);
    NSStackView *confirmationActions=stack(NSUserInterfaceLayoutOrientationHorizontal,8);
    [confirmationActions addArrangedSubview:[NSButton buttonWithTitle:@MAG_SETTINGS_CONFIRM_REVERT target:self action:@selector(revertDisplay:)]];
    [confirmationActions addArrangedSubview:[NSButton buttonWithTitle:@MAG_SETTINGS_CONFIRM_KEEP target:self action:@selector(keepDisplay:)]];
    add(_confirmation,confirmationActions);add(_root,_confirmation);_confirmation.hidden=YES;
    add(_root,separator());
    NSStackView *footer=stack(NSUserInterfaceLayoutOrientationHorizontal,8);
    _status=label(@"",11,YES);[_status setContentHuggingPriority:NSLayoutPriorityDefaultLow forOrientation:NSLayoutConstraintOrientationHorizontal];
    [footer addArrangedSubview:_status];
    _cancelButton=[NSButton buttonWithTitle:@MAG_SETTINGS_CANCEL target:self action:@selector(cancel:)];_cancelButton.keyEquivalent=@"\e";_cancelButton.identifier=@"cancel";
    _applyButton=[NSButton buttonWithTitle:@MAG_SETTINGS_APPLY target:self action:@selector(apply:)];_applyButton.identifier=@"apply";
    _applyButton.keyEquivalent=@"\r";
    _playButton=[NSButton buttonWithTitle:@MAG_SETTINGS_PLAY target:self action:@selector(play:)];_playButton.keyEquivalent=@"\r";_playButton.hidden=YES;_playButton.enabled=!_recovery;_playButton.identifier=@"play";
    for(NSButton *button in @[_cancelButton,_applyButton,_playButton])[footer addArrangedSubview:button];
#if MAG_PLAYER_RENDER_SCALE_SUPPORTED
    add(_root,footer);_fields=@[_server,_name,_tcp,_udp,_mode,_resolution,_rendering,_aa,_sendReports,_checkUpdates,_section];
#else
    add(_root,footer);_fields=@[_server,_name,_tcp,_udp,_mode,_resolution,_aa,_sendReports,_checkUpdates,_section];
#endif
    if(MAG_EDGE_SMOOTHING_SUPPORTED)_fields=[_fields arrayByAddingObject:_edge];
    if(MAG_FOV_SUPPORTED)_fields=[_fields arrayByAddingObject:_fov];
    if(MAG_PLAYER_VOICE_SUPPORTED)_fields=[_fields arrayByAddingObjectsFromArray:@[_voice,_voiceVolume]];
    [self fill:settings];[self changed:nil];
    if(error)[self showError:error.localizedDescription];
    // The visible area changes with the Dock, the menu bar and display arrangement.
    __weak MAGSettingsController *weak=self;
    _screenObserver=[NSNotificationCenter.defaultCenter addObserverForName:NSApplicationDidChangeScreenParametersNotification object:nil queue:NSOperationQueue.mainQueue usingBlock:^(NSNotification *note){[weak fit];}];
    [self fit];[window center];[self keepOnScreen];return self;
}

- (void)setControlsPane:(id<MAGControlsSettingsPane>)pane view:(NSView *)view {
    _controlsPane=pane;view.translatesAutoresizingMaskIntoConstraints=NO;
    if(_section.segmentCount==2){
        _section.segmentCount=3;
        [_section setLabel:@MAG_SETTINGS_PAGE_GENERAL forSegment:0];[_section setLabel:@MAG_SETTINGS_PAGE_CONTROLS forSegment:1];
        [_section setLabel:@MAG_SETTINGS_PAGE_DEBUG forSegment:2];
    }
    [_controlsHost addSubview:view];
    [NSLayoutConstraint activateConstraints:@[[view.leadingAnchor constraintEqualToAnchor:_controlsHost.leadingAnchor],[view.trailingAnchor constraintEqualToAnchor:_controlsHost.trailingAnchor],[view.topAnchor constraintEqualToAnchor:_controlsHost.topAnchor],[view.bottomAnchor constraintEqualToAnchor:_controlsHost.bottomAnchor]]];
    __weak MAGSettingsController *weakSelf=self;pane.controlsChanged=^{[weakSelf changed:nil];};[self fit];
}
// The page shown, by its segment's label: Controls exists only with an input integration.
- (BOOL)onControls {return [[_section labelForSegment:_section.selectedSegment] isEqual:@MAG_SETTINGS_PAGE_CONTROLS];}
- (BOOL)onDebug {return [[_section labelForSegment:_section.selectedSegment] isEqual:@MAG_SETTINGS_PAGE_DEBUG];}
- (void)sectionChanged:(id)sender {
    [_controlsPane cancelBindingCapture];
    const BOOL controls=[self onControls],debug=[self onDebug];
    _general.hidden=controls||debug;_controlsHost.hidden=!controls;_debug.hidden=!debug;
    if(debug)[self refreshDebug];
    _applyButton.title=controls?@MAG_SETTINGS_APPLY_CONTROLS:@MAG_SETTINGS_APPLY;_errorLabel.hidden=YES;[self changed:nil];[self fit];
    [_pagesScroll.documentView scrollPoint:NSZeroPoint];  // a page opens at its top
}
// Debug: the switches show whether their file exists; Open logs folder needs the supervisor's folder.
- (void)refreshDebug {
    char folder[4096];const BOOL logs=mag_settings_logs_folder(folder,sizeof folder);
    for(int i=0;i<MAG_SETTINGS_DEBUG_ITEMS;++i){
        const MagSettingsDebugItem *item=&mag_settings_debug_items[i];
        if(item->kind==MAG_SETTINGS_DEBUG_SWITCH)
            _debugControls[i].state=mag_settings_debug_switch(item->id,_path.fileSystemRepresentation)?NSControlStateValueOn:NSControlStateValueOff;
        else if(!strcmp(item->id,"open_logs")){_debugControls[i].enabled=logs;_debugHints[i].stringValue=logs?@(item->hint):@MAG_SETTINGS_DEBUG_NO_LOGS;}
    }
}
- (void)debugClicked:(NSButton *)sender {
    if(sender.tag<0||sender.tag>=MAG_SETTINGS_DEBUG_ITEMS)return;
    const MagSettingsDebugItem *item=&mag_settings_debug_items[sender.tag];
    if(item->kind==MAG_SETTINGS_DEBUG_SWITCH){
        const BOOL on=sender.state==NSControlStateValueOn;
        if(!mag_settings_set_debug_switch(item->id,_path.fileSystemRepresentation,on))[self showError:[@"Cannot change " stringByAppendingString:@(item->title)]];
        else{_errorLabel.hidden=YES;_status.stringValue=on?@MAG_SETTINGS_DEBUG_SWITCH_ON:@MAG_SETTINGS_DEBUG_SWITCH_OFF;}
    }else if(!strcmp(item->id,"open_logs")){
        char folder[4096];
        if(mag_settings_logs_folder(folder,sizeof folder)){
            NSString *path=[NSString stringWithUTF8String:folder];
            [NSFileManager.defaultManager createDirectoryAtPath:path withIntermediateDirectories:YES attributes:nil error:nil];
            [NSWorkspace.sharedWorkspace openURL:[NSURL fileURLWithPath:path isDirectory:YES]];
        }
    }
    [self refreshDebug];[self fit];
}
- (void)dealloc {
    [_timer invalidate];if(_resizeObserver)[NSNotificationCenter.defaultCenter removeObserver:_resizeObserver];
    if(_screenObserver)[NSNotificationCenter.defaultCenter removeObserver:_screenObserver];
}
- (NSRect)visibleArea {
    if(!NSIsEmptyRect(testingVisibleFrame))return testingVisibleFrame;
    NSScreen *screen=self.window.screen?:NSScreen.mainScreen;return screen?screen.visibleFrame:NSZeroRect;
}
// As tall as the content, as before the pages could scroll, unless the screen's visible area is
// shorter: then the pages scroll (at least MAG_SETTINGS_MIN_PAGE_HEIGHT) and
// MAG_SETTINGS_WORK_AREA_MARGIN stays free above and below the window.
- (void)fit {
    NSWindow *window=self.window;NSView *content=window.contentView;
    // At most twice: a scroller appearing or going changes the pages' width, so their wrapped height.
    for(int pass=0;pass<2;++pass){
        [content layoutSubtreeIfNeeded];
        const CGFloat natural=_pages.fittingSize.height,others=_root.fittingSize.height-_pagesHeight.constant;
        CGFloat height=natural;const NSRect area=[self visibleArea];
        if(!NSIsEmptyRect(area)){
            const CGFloat frame=[window frameRectForContentRect:NSMakeRect(0,0,MAG_SETTINGS_WIDTH,others+natural+44)].size.height;
            const CGFloat room=area.size.height-2*MAG_SETTINGS_WORK_AREA_MARGIN;
            if(frame>room)height=MIN(natural,MAX(MAG_SETTINGS_MIN_PAGE_HEIGHT,natural-(frame-room)));
        }
        if(height==_pagesHeight.constant)break;
        _pagesHeight.constant=height;
    }
    [content layoutSubtreeIfNeeded];
    NSRect frame=window.frame,target=[window frameRectForContentRect:NSMakeRect(0,0,MAG_SETTINGS_WIDTH,_root.fittingSize.height+44)];
    target.origin=NSMakePoint(frame.origin.x,NSMaxY(frame)-target.size.height);  // keeps its top, as setContentSize: did
    if(!NSEqualRects(target,frame))[window setFrame:target display:YES];
    [self keepOnScreen];[content layoutSubtreeIfNeeded];
}
// Back inside the visible area when resizing or a screen change left it partly outside; the
// title bar first when even the least height does not fit.
- (void)keepOnScreen {
    NSRect area=[self visibleArea],frame=self.window.frame,moved=frame;
    if(NSIsEmptyRect(area)||NSContainsRect(area,frame))return;
    if(frame.size.height<=area.size.height-2*MAG_SETTINGS_WORK_AREA_MARGIN)area=NSInsetRect(area,0,MAG_SETTINGS_WORK_AREA_MARGIN);
    if(NSMaxY(moved)>NSMaxY(area))moved.origin.y=NSMaxY(area)-moved.size.height;
    if(moved.origin.y<NSMinY(area))moved.origin.y=MIN(NSMinY(area),NSMaxY(area)-moved.size.height);
    if(NSMaxX(moved)>NSMaxX(area))moved.origin.x=NSMaxX(area)-moved.size.width;
    if(moved.origin.x<NSMinX(area))moved.origin.x=NSMinX(area);
    if(!NSEqualPoints(moved.origin,frame.origin))[self.window setFrameOrigin:moved.origin];
}
- (void)windowDidChangeScreen:(NSNotification *)note {[self fit];}
- (void)windowDidChangeBackingProperties:(NSNotification *)note {[self fit];}
- (void)showError:(NSString *)message { _errorLabel.stringValue=message;_errorLabel.hidden=NO;[self fit]; }
- (void)fill:(NSDictionary *)settings {
    _server.stringValue=settings[@"server_address"];_name.stringValue=settings[@"player_name"]?:@"";
    _tcp.stringValue=[settings[@"tcp_port"] intValue]?[settings[@"tcp_port"] stringValue]:@"";
    _udp.stringValue=[settings[@"udp_port"] intValue]?[settings[@"udp_port"] stringValue]:@"";
    [_mode selectItemAtIndex:[settings[@"display_mode"] isEqual:@"borderless"]?1:0];
    NSInteger index=[numbers(mag_settings_output_widths,MAG_SETTINGS_OUTPUT_SIZES) indexOfObject:settings[@"output_width"]];
    [_resolution selectItemAtIndex:index==NSNotFound?0:index];
    index=[numbers(mag_settings_render_scales,MAG_SETTINGS_RENDER_SCALES) indexOfObject:settings[@"render_scale"]?:@100];
    [_rendering selectItemAtIndex:index==NSNotFound?0:index];
    [_aa selectItemAtIndex:[settings[@"anti_aliasing"] isEqual:@"fxaa"]?1:0];
    [_edge selectItemAtIndex:[settings[@"edge_smoothing"] isEqual:@"off"]?1:0];
    NSInteger vertical=[settings[@"vertical_fov_degrees"] integerValue];
    [_fov selectItemAtIndex:MAG_FOV_SUPPORTED&&vertical?vertical-MAG_FOV_DEFAULT:0];
    _sendReports.state=[settings[@"send_reports"] isEqual:@NO]?NSControlStateValueOff:NSControlStateValueOn;
    _checkUpdates.state=[settings[@"check_updates"] isEqual:@NO]?NSControlStateValueOff:NSControlStateValueOn;
    [_voice selectItemAtIndex:[settings[@"voice_chat"] isEqual:@"ptt"]?1:0];
    [_voiceVolume selectItemAtIndex:mag_settings_voice_volume_step([settings[@"voice_volume"]?:@100 intValue])];
}
- (NSDictionary *)draft:(NSError **)error {
    NSMutableDictionary *draft=MAGSettingsDefaults().mutableCopy;draft[@"server_address"]=_server.stringValue;draft[@"player_name"]=_name.stringValue;
    if(_settings[@"ticket_file"])draft[@"ticket_file"]=_settings[@"ticket_file"];  // no control for it yet; keep it
    if(_settings[@"portal_url"])draft[@"portal_url"]=_settings[@"portal_url"];    // edited in the file; keep it
    for(NSArray *pair in @[@[@"tcp_port",_tcp],@[@"udp_port",_udp]]) {
        NSString *text=[((NSTextField*)pair[1]).stringValue stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceCharacterSet];
        if(text.length&&[text rangeOfCharacterFromSet:[NSCharacterSet characterSetWithCharactersInString:@"0123456789"].invertedSet].location!=NSNotFound){
            if(error)*error=[NSError errorWithDomain:@"MAGSettings" code:1 userInfo:@{NSLocalizedDescriptionKey:@MAG_SETTINGS_PORT_DIGITS}];return nil;
        }
        if(text.length&&text.longLongValue==0){if(error)*error=[NSError errorWithDomain:@"MAGSettings" code:1 userInfo:@{NSLocalizedDescriptionKey:@MAG_SETTINGS_PORT_RANGE}];return nil;}
        draft[pair[0]]=@(text.longLongValue);
    }
    draft[@"display_mode"]=_mode.indexOfSelectedItem==1?@"borderless":@"windowed";
    NSInteger index=_resolution.indexOfSelectedItem;
    draft[@"output_width"]=@(mag_settings_output_widths[index]);draft[@"output_height"]=@(mag_settings_output_heights[index]);
#if MAG_PLAYER_RENDER_SCALE_SUPPORTED
    draft[@"render_scale"]=@(mag_settings_render_scales[_rendering.indexOfSelectedItem]);
#else
    if(_settings[@"render_scale"])draft[@"render_scale"]=_settings[@"render_scale"];  // no adapter here; keep it
#endif
    draft[@"anti_aliasing"]=_aa.indexOfSelectedItem==1?@"fxaa":@"off";
    if(MAG_EDGE_SMOOTHING_SUPPORTED)draft[@"edge_smoothing"]=_edge.indexOfSelectedItem==1?@"off":@"on";
    else if(_settings[@"edge_smoothing"])draft[@"edge_smoothing"]=_settings[@"edge_smoothing"];
    if(MAG_FOV_SUPPORTED)draft[@"vertical_fov_degrees"]=@(MAG_FOV_DEFAULT+_fov.indexOfSelectedItem);
    else if(_settings[@"vertical_fov_degrees"])draft[@"vertical_fov_degrees"]=_settings[@"vertical_fov_degrees"];
    if(_sendReports.state==NSControlStateValueOff)draft[@"send_reports"]=@NO;  // no field: on
    if(_checkUpdates.state==NSControlStateValueOff)draft[@"check_updates"]=@NO;  // no field: on
    // Defaults are dropped by validation. A saved volume between the menu's steps is kept until
    // another step is picked.
    draft[@"voice_chat"]=_voice.indexOfSelectedItem==1?@"ptt":@"off";
    NSNumber *volume=self.settings[@"voice_volume"]?:@100;
    draft[@"voice_volume"]=_voiceVolume.indexOfSelectedItem==mag_settings_voice_volume_step(volume.intValue)?volume
                           :@(mag_settings_voice_volumes[_voiceVolume.indexOfSelectedItem]);
    if(_settings[@"voice_input"])draft[@"voice_input"]=_settings[@"voice_input"];  // edited in the file; keep it
    return MAGSettingsValidate(draft,error);
}
- (void)controlTextDidChange:(NSNotification *)note {[self changed:nil];}
- (void)changed:(id)sender {
    if(_pending)return;
    NSDictionary *draft=[self draft:NULL];BOOL dirty=[self onDebug]?NO:[self onControls]?[_controlsPane controlsDirty]:(_needsSave||![draft isEqual:self.settings]);
    _applyButton.enabled=dirty;_resolution.enabled=_mode.indexOfSelectedItem==0;
    _status.stringValue=dirty?@MAG_SETTINGS_STATUS_DIRTY:@MAG_SETTINGS_STATUS_CLEAN;
    [self refreshAccount];[self refreshReport];[_updates setEnabled:_checkUpdates.state==NSControlStateValueOn];[self refreshUpdates];
}
// The banner and the Updates row, from the checker.
- (void)refreshUpdates {
    if(!_updates)return;
    if(_startup&&_updates.downloadReady){self.updateRequested=YES;if(NSApp.modalWindow==self.window)[NSApp stopModalWithCode:4];return;}
    BOOL banner=_updates.banner;
    _bannerTitle.stringValue=_updates.title;_bannerDetail.stringValue=_updates.detail;_updateNow.title=_updates.updateLabel;
    _updateStatus.stringValue=_updates.status;_checkNow.enabled=_updates.canCheckNow&&!_pending;
    BOOL update=_startup&&_updates.available,restore=_startup&&_updates.restoreVersion.length>0;
    _updateRowButton.title=_updates.updateLabel;_updateRowButton.enabled=_updates.canUpdate&&!_pending;
    _restorePrevious.title=[@MAG_UPDATE_RESTORE stringByAppendingString:_updates.restoreVersion];_restorePrevious.enabled=_updates.canRestore&&!_pending;
    BOOL resized=_banner.hidden==banner||_updateRow.hidden==update||_restoreRow.hidden==restore;
    _banner.hidden=!banner;_updateRow.hidden=!update;_restoreRow.hidden=!restore;
    if(resized)[self fit];
}
- (void)setUpdateChecker:(MAGUpdateChecker *)checker {
    _updates=checker;
    [self startUpdates:NO];
}
- (void)startUpdates:(BOOL)setup {
    __weak MAGSettingsController *weak=self;
    [_updates useSetup:setup enabled:_checkUpdates.state==NSControlStateValueOn changed:^{[weak refreshUpdates];}];
    [self refreshUpdates];
    if(setup){NSString *notice=[_updates takeUpdateNotice];if(notice.length)[self showError:notice];}
}
- (void)checkNow:(id)sender {[_updates checkNow];[self refreshUpdates];}
- (void)updateLater:(id)sender {[_updates later];[self refreshUpdates];}
- (void)updateSkip:(id)sender {if(_startup){[_updates skipVersion];[self refreshUpdates];}}
- (BOOL)confirmRestore:(NSString *)version {
    NSAlert *alert=[NSAlert new];
    alert.messageText=[[@MAG_UPDATE_RESTORE stringByAppendingString:version] stringByAppendingString:@"?"];
    NSString *controls=[_controlsPane controlsRestoreWarning:version];
    NSString *general=[NSString stringWithUTF8String:
        mag_settings_restore_warning(version.UTF8String,[_settings[@"edge_smoothing"] isEqual:@"off"],
                                     [_settings[@"vertical_fov_degrees"] intValue])];
    if(!controls)alert.informativeText=general;
    else if([general isEqual:@MAG_UPDATE_RESTORE_WARNING])alert.informativeText=controls;
    else alert.informativeText=[NSString stringWithFormat:@"%@\n\n%@",general,controls];
    [alert addButtonWithTitle:@"Cancel"];[alert addButtonWithTitle:@MAG_UPDATE_RESTORE_CONFIRM];
    return [alert runModal]==NSAlertSecondButtonReturn;
}
- (void)restorePrevious:(id)sender {
    if(!_startup||_pending||!_updates.canRestore)return;
    NSString *version=[_updates.restoreVersion copy];
    if(![self confirmRestore:version])return;
    NSString *error=[_updates prepareRestore];
    if(error.length){[self showError:error];[self refreshUpdates];return;}
    self.updateRequested=YES;
    if(NSApp.modalWindow==self.window)[NSApp stopModalWithCode:4];
}
- (void)updateNow:(id)sender {
    if(_startup){[_updates updateNow];[self refreshUpdates];}
}
// The Send report row: a request needs the supervisor's MAG_REPORT_REQUEST and a linked account.
- (BOOL)linked {
    NSString *portal=_linker?[self accountPortal]:nil;
    return portal&&[_linker linkedNameForPortal:portal]!=nil;
}
- (void)refreshReport {
    NSString *blocker=MAGReportRequestBlocker([self linked]);
    _reportButton.enabled=!blocker&&!_pending;
    _reportComment.editable=!blocker&&!_pending;_reportComment.selectable=_reportComment.editable;
    _reportCounter.stringValue=[NSString stringWithFormat:@MAG_SETTINGS_REPORT_COMMENT_COUNTER,
                                (int)MAGReportCommentLength(MAGReportCommentClip(_reportComment.string)),MAG_SETTINGS_REPORT_COMMENT_LIMIT];
    _reportStatus.stringValue=_reportRequested?:blocker?:@MAG_SETTINGS_SEND_REPORT_HINT;
}
- (void)sendReport:(id)sender {
    if(MAGReportRequestBlocker([self linked]))return;
    NSString *identifier=nil;
    BOOL ok=MAGReportRequestWrite(&identifier,_reportComment.string,NULL);
    _reportRequested=ok?[NSString stringWithFormat:@MAG_SETTINGS_REPORT_REQUESTED,[identifier substringToIndex:8].UTF8String]:@MAG_SETTINGS_REPORT_FAILED;
    if(ok)_reportComment.string=@"";  // sent with that report; the next one starts empty
    [self refreshReport];[self fit];
}
// The comment box keeps to the limit as the player types or pastes, and its counter follows.
- (void)textDidChange:(NSNotification *)notification {
    if(notification.object!=_reportComment)return;
    NSString *text=_reportComment.string;
    if(MAGReportCommentLength(text)>MAG_SETTINGS_REPORT_COMMENT_LIMIT)_reportComment.string=MAGReportCommentClip(text);
    [self refreshReport];
}
- (void)setAccountLinker:(id<MAGAccountLinking>)linker {_linker=linker;[self refreshAccount];[self refreshReport];[self fit];}
- (void)adoptSettings:(NSDictionary *)settings {self.settings=settings;[self fill:settings];[self changed:nil];}
- (NSString *)accountPortal {
    NSString *server=[_server.stringValue stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    return [_linker portalForServer:server portalURL:_settings[@"portal_url"]?:@""];
}
// The Account row: the link to the portal of the server being edited, or why there is none.
- (void)refreshAccount {
    BOOL shown=_linker!=nil;
    if(_accountRow.hidden==shown){_accountRow.hidden=!shown;_accountSeparator.hidden=!shown;}
    if(!shown||_linking)return;
    NSString *portal=[self accountPortal],*name=portal?[_linker linkedNameForPortal:portal]:nil;
    _accountButton.enabled=portal!=nil;
    _accountButton.title=name?@MAG_SETTINGS_ACCOUNT_UNLINK:@MAG_SETTINGS_ACCOUNT_LINK;
    if(!portal)_accountStatus.stringValue=@MAG_SETTINGS_ACCOUNT_NO_PORTAL;
    else if(!name)_accountStatus.stringValue=[@MAG_SETTINGS_ACCOUNT_SIGN_IN stringByAppendingString:portal];
    else if(!name.length)_accountStatus.stringValue=@MAG_SETTINGS_ACCOUNT_NO_NAME;
    else _accountStatus.stringValue=[@MAG_SETTINGS_ACCOUNT_LINKED stringByAppendingString:name];
}
- (void)account:(id)sender {
    if(_linking){[_linker cancelLink];return;}
    NSString *portal=[self accountPortal];if(!portal)return;
    if([_linker linkedNameForPortal:portal]){
        NSString *message=nil;
        if(![_linker unlink:&message])[self showError:message];
        else{_errorLabel.hidden=YES;_accountStatus.stringValue=message;_accountButton.title=@MAG_SETTINGS_ACCOUNT_LINK;}
        [self refreshReport];
        [self fit];return;
    }
    _linking=YES;_accountButton.title=@MAG_SETTINGS_ACCOUNT_CANCEL;_errorLabel.hidden=YES;_accountStatus.stringValue=@MAG_SETTINGS_ACCOUNT_CONTACTING;
    __weak MAGSettingsController *weak=self;
    [_linker startLinkWithPortal:portal progress:^(NSString *message){
        MAGSettingsController *me=weak;if(me){me->_accountStatus.stringValue=message;[me fit];}
    } finished:^(BOOL linked,NSString *message){
        MAGSettingsController *me=weak;if(!me)return;
        me->_linking=NO;[me refreshAccount];[me refreshReport];
        if(!linked){if(message.length)[me showError:message];return;}
        // The account's name is the one MAG signs in with; offer it in the field for Apply.
        NSString *name=[me->_linker linkedNameForPortal:portal];
        if(name.length&&![name isEqual:me->_name.stringValue]){me->_name.stringValue=name;[me changed:nil];}
        [me fit];
    }];
}
- (void)toggleAdvanced:(id)sender {
    _ports.hidden=!_ports.hidden;_advancedButton.title=_ports.hidden?@MAG_SETTINGS_ADVANCED_CLOSED:@MAG_SETTINGS_ADVANCED_OPEN;[self fit];
}
- (void)setEditing:(BOOL)editing {_editing=editing;if(self.editingChanged)self.editingChanged(editing);}
- (void)showSettings:(id)sender {if(!self.editing)[_controlsPane reloadControls];[self changed:nil];self.editing=YES;[self.window makeKeyAndOrderFront:nil];[NSApp activateIgnoringOtherApps:YES];}
- (BOOL)runSetup {
    self.updateRequested=NO;
    _startup=YES;_playButton.hidden=NO;_applyButton.keyEquivalent=@"";[self startUpdates:YES];[self fit];[self showSettings:nil];
    NSModalResponse result=[NSApp runModalForWindow:self.window];[self.window orderOut:nil];self.editing=NO;_startup=NO;_playButton.hidden=YES;
    [self startUpdates:NO];  // in game (F10) the row only reports what setup found
    _applyButton.keyEquivalent=@"\r";return result==NSModalResponseOK;
}
- (void)play:(id)sender {
    [_updates cancelDownload];
    if(_pending)return;
    if(_recovery){[self showError:@MAG_SETTINGS_RECOVERY_PLAY];return;}
    NSError *error=nil;NSDictionary *draft=[self draft:&error];
    if(!draft){[self showError:error.localizedDescription];return;}
    if([_controlsPane controlsDirty]){NSError *controlsError=nil;if(![_controlsPane applyControls:&controlsError]){[self showError:controlsError.localizedDescription];return;}}
    if(_needsSave||![draft isEqual:self.settings]){_section.selectedSegment=0;[self sectionChanged:nil];[self apply:nil];if(_pending||_needsSave||![draft isEqual:self.settings])return;}
    [NSApp stopModalWithCode:NSModalResponseOK];
}
- (BOOL)windowShouldClose:(NSWindow *)sender {[self cancel:nil];return NO;}
- (void)cancel:(id)sender {
    [_updates cancelDownload];
    [_controlsPane cancelBindingCapture];[_controlsPane discardControls];
    if(_pending)[self revertDisplay:nil];[self fill:self.settings];[self changed:nil];_errorLabel.hidden=YES;
    if(_startup)[NSApp stopModalWithCode:NSModalResponseCancel];
    else{[self.window orderOut:nil];self.editing=NO;if(_gameWindow)[_gameWindow makeKeyAndOrderFront:nil];}
}

- (void)resizeLayer {
    if(!_metal||!_gameWindow)return;
    NSRect bounds=_gameWindow.contentView.bounds;CGFloat scale=_gameWindow.backingScaleFactor;
    CGFloat width=bounds.size.width,height=bounds.size.height;
    CGFloat ratio=16.0/9.0;
#ifdef MAG_V212_WIDE_VIEW
    if(mag_wide_enabled()){
        // Use the parent in backing pixels, before fitting the child.
        ratio=(_gameWindow.miniaturized||!_gameWindow.visible) ? mag_wide_drawable(0,0) :
            mag_wide_drawable((int)round(width*scale),(int)round(height*scale));
    }
#endif
    if(width<=0||height<=0)return;
    if(width/height>ratio)width=height*ratio;else height=width/ratio;
    CGRect frame=CGRectMake((bounds.size.width-width)/2,(bounds.size.height-height)/2,width,height);
    CGSize size=CGSizeMake(MAX(1,round(width*scale)),MAX(1,round(height*scale)));
    if(CGRectEqualToRect(_metal.frame,frame)&&CGSizeEqualToSize(_metal.drawableSize,size))return;
    [CATransaction begin];[CATransaction setDisableActions:YES];
    _metal.frame=frame;_metal.drawableSize=size;
    [CATransaction commit];
}
- (void)refreshOutput {[self resizeLayer];}
- (void)attachGameWindow:(NSWindow *)window {
    _gameWindow=window;_normalStyle=window.styleMask;_normalFrame=window.frame;_normalPresentation=NSApp.presentationOptions;
    _borderless=NO;_normalTitleVisibility=window.titleVisibility;_normalTransparent=window.titlebarAppearsTransparent;
    _normalMovable=window.movable;_normalShadow=window.hasShadow;
    _normalButtons=@[@([window standardWindowButton:NSWindowCloseButton].hidden),
        @([window standardWindowButton:NSWindowMiniaturizeButton].hidden),@([window standardWindowButton:NSWindowZoomButton].hidden)];
    CALayer *layer=window.contentView.layer;
    if([layer isKindOfClass:CAMetalLayer.class]){
        _metal=(CAMetalLayer *)layer;_container=[CALayer layer];_container.backgroundColor=NSColor.blackColor.CGColor;
        window.contentView.layer=_container;[_container addSublayer:_metal];
    }
    if(_resizeObserver)[NSNotificationCenter.defaultCenter removeObserver:_resizeObserver];
    __weak MAGSettingsController *weak=self;
    _resizeObserver=[NSNotificationCenter.defaultCenter addObserverForName:NSWindowDidResizeNotification object:window queue:nil usingBlock:^(NSNotification *note){[weak resizeLayer];}];
#ifdef MAG_V212_WIDE_VIEW
    if(!self.settings){[self resizeLayer];return;} // Direct launch keeps the SDK window.
#endif
    _firstDisplay=YES;[self setDisplay:self.settings];_firstDisplay=NO;
}
- (void)setDisplay:(NSDictionary *)settings {
    NSWindow *window=_gameWindow;if(!window)return;
    BOOL borderless=[settings[@"display_mode"] isEqual:@"borderless"];
    NSScreen *screen=window.screen?:NSScreen.mainScreen;
    if(borderless){
        if(!_borderless)_normalFrame=window.frame;
        // A plain borderless NSWindow cannot become key. Retain its native
        // capabilities and extend the content under an invisible titlebar.
        window.styleMask=_normalStyle|NSWindowStyleMaskTitled|NSWindowStyleMaskFullSizeContentView;
        window.titleVisibility=NSWindowTitleHidden;window.titlebarAppearsTransparent=YES;
        window.movable=NO;window.hasShadow=NO;
        for(NSNumber *kind in @[@(NSWindowCloseButton),@(NSWindowMiniaturizeButton),@(NSWindowZoomButton)])
            [window standardWindowButton:kind.integerValue].hidden=YES;
        _borderless=YES;
        [window setFrame:screen.frame display:YES];
        NSApp.presentationOptions=NSApplicationPresentationAutoHideDock|NSApplicationPresentationAutoHideMenuBar;
    }else{
        BOOL wasBorderless=_borderless;_borderless=NO;
        window.styleMask=_normalStyle;
        window.titleVisibility=_normalTitleVisibility;window.titlebarAppearsTransparent=_normalTransparent;
        window.movable=_normalMovable;window.hasShadow=_normalShadow;
        NSArray *kinds=@[@(NSWindowCloseButton),@(NSWindowMiniaturizeButton),@(NSWindowZoomButton)];
        for(NSUInteger index=0;index<kinds.count;++index)
            [window standardWindowButton:[kinds[index] integerValue]].hidden=_normalButtons[index].boolValue;
        if(wasBorderless)[window setFrame:_normalFrame display:NO];
        NSApp.presentationOptions=_normalPresentation;
        CGFloat scale=window.backingScaleFactor?:1;
        [window setContentSize:NSMakeSize([settings[@"output_width"] doubleValue]/scale,[settings[@"output_height"] doubleValue]/scale)];
        if(_firstDisplay)[window center];
        // AppKit constrains very large windows to the screen. The drawable is
        // scaled to the actual owned view rather than changing guest targets.
    }
    [self resizeLayer];
}
- (BOOL)save:(NSDictionary *)draft {
    NSError *error=nil;
    if(!MAGSettingsSave(_path,draft,&error)){[self showError:error.localizedDescription];return NO;}
    self.settings=draft;_needsSave=NO;_recovery=NO;_playButton.enabled=YES;_errorLabel.hidden=YES;[self changed:nil];
    _status.stringValue=@MAG_SETTINGS_STATUS_SAVED;return YES;
}
- (void)apply:(id)sender {
    if(_pending||[self onDebug])return;
    if([self onControls]){
        NSError *error=nil;[_controlsPane cancelBindingCapture];
        if(![_controlsPane applyControls:&error]){[self showError:error.localizedDescription];return;}
        _errorLabel.hidden=YES;[self changed:nil];return;
    }
    NSError *error=nil;NSDictionary *draft=[self draft:&error];
    if(!draft){[self showError:error.localizedDescription];return;}
    BOOL displayChanged=![draft[@"display_mode"] isEqual:self.settings[@"display_mode"]]||
        (![draft[@"display_mode"] isEqual:@"borderless"]&&(![draft[@"output_width"] isEqual:self.settings[@"output_width"]]||![draft[@"output_height"] isEqual:self.settings[@"output_height"]]));
    if(!displayChanged){[self save:draft];return;}
    if([draft[@"display_mode"] isEqual:@"windowed"]){
        NSWindow *target=_gameWindow?:self.window;NSScreen *screen=target.screen?:NSScreen.mainScreen;
        CGFloat scale=target.backingScaleFactor?:1;
        NSRect content=NSMakeRect(0,0,[draft[@"output_width"] doubleValue]/scale,[draft[@"output_height"] doubleValue]/scale);
        NSRect frame=[NSWindow frameRectForContentRect:content styleMask:_gameWindow?_normalStyle:NSWindowStyleMaskTitled];
        if(screen&&(frame.size.width>screen.visibleFrame.size.width||frame.size.height>screen.visibleFrame.size.height)){
            [self showError:@MAG_SETTINGS_OUTPUT_TOO_BIG];return;
        }
    }
    if(!_gameWindow){
        _preview=[[NSWindow alloc] initWithContentRect:NSMakeRect(0,0,640,360) styleMask:NSWindowStyleMaskTitled backing:NSBackingStoreBuffered defer:NO];
        _preview.title=@MAG_SETTINGS_PREVIEW_TITLE;_preview.backgroundColor=NSColor.windowBackgroundColor;
        NSTextField *previewLabel=label(@MAG_SETTINGS_PREVIEW_LABEL,24,YES);previewLabel.translatesAutoresizingMaskIntoConstraints=NO;
        [_preview.contentView addSubview:previewLabel];
        [NSLayoutConstraint activateConstraints:@[[previewLabel.centerXAnchor constraintEqualToAnchor:_preview.contentView.centerXAnchor],[previewLabel.centerYAnchor constraintEqualToAnchor:_preview.contentView.centerYAnchor]]];
        [self attachGameWindow:_preview];[_preview orderFront:nil];
    }
    _oldFrame=_gameWindow.frame;_oldStyle=_gameWindow.styleMask;_oldDrawable=_metal.drawableSize;_oldPresentation=NSApp.presentationOptions;
    _pending=draft;[self setDisplay:draft];_confirmation.hidden=NO;
    for(NSControl *field in _fields)field.enabled=NO;
    _applyButton.enabled=NO;_playButton.enabled=NO;_cancelButton.enabled=NO;_reportButton.enabled=NO;
    _deadline=NSProcessInfo.processInfo.systemUptime+MAG_SETTINGS_CONFIRM_SECONDS;[self tick:nil];
    _timer=[NSTimer timerWithTimeInterval:.2 target:self selector:@selector(tick:) userInfo:nil repeats:YES];
    [NSRunLoop.mainRunLoop addTimer:_timer forMode:NSRunLoopCommonModes];
    [self fit];[self.window makeKeyAndOrderFront:nil];
}
- (void)tick:(NSTimer *)timer {
    NSInteger seconds=(NSInteger)ceil(_deadline-NSProcessInfo.processInfo.systemUptime);
    if(seconds<=0){[self revertDisplay:nil];return;}
    _countdown.stringValue=[NSString stringWithFormat:@MAG_SETTINGS_CONFIRM_COUNTDOWN,(long)seconds];
}
- (void)endConfirmation {
    [_timer invalidate];_timer=nil;_pending=nil;_confirmation.hidden=YES;
    for(NSControl *field in _fields)field.enabled=YES;
    _playButton.enabled=!_recovery;_cancelButton.enabled=YES;[self changed:nil];
    if(_preview){
        NSApp.presentationOptions=_normalPresentation;
        if(_resizeObserver){[NSNotificationCenter.defaultCenter removeObserver:_resizeObserver];_resizeObserver=nil;}
        [_preview orderOut:nil];_gameWindow=nil;_preview=nil;_metal=nil;_container=nil;
    }
    [self fit];
}
- (void)restoreDisplay {
    [self setDisplay:self.settings];
    _gameWindow.styleMask=_oldStyle;[_gameWindow setFrame:_oldFrame display:YES];NSApp.presentationOptions=_oldPresentation;
    [self resizeLayer];
#ifdef MAG_V212_WIDE_VIEW
    if(mag_wide_enabled())return;
#endif
    if(_metal)_metal.drawableSize=_oldDrawable;
}
- (void)keepDisplay:(id)sender {
    if(!_pending)return;NSDictionary *draft=_pending;
    if(![self save:draft])[self restoreDisplay];
    [self endConfirmation];
}
- (void)revertDisplay:(id)sender {
    if(!_pending)return;[self restoreDisplay];[self fill:self.settings];[self endConfirmation];_status.stringValue=@MAG_SETTINGS_DISPLAY_REVERTED;
}
@end
