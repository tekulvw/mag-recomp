#import "player_settings_store.h"
#include "player_settings_text.h"
#include "mag_field_of_view.h"
#import <CoreFoundation/CoreFoundation.h>
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <time.h>
#include <unistd.h>

static id invalid(NSError **error, NSString *message) {
    if (error) *error = [NSError errorWithDomain:@"MAGSettings" code:1
                                      userInfo:@{NSLocalizedDescriptionKey:message}];
    return nil;
}

NSDictionary *MAGSettingsDefaults(void) {
    return @{@"schema_version":@1, @"server_address":@MAG_DEFAULT_SERVER_HOST, @"tcp_port":@0, @"udp_port":@0,
             @"display_mode":@"windowed", @"output_width":@1280, @"output_height":@720,
             @"render_scale":@100, @"anti_aliasing":@"off", @"player_name":@""};
}

static BOOL integer(id value, NSInteger low, NSInteger high) {
    return [value isKindOfClass:NSNumber.class] &&
           CFGetTypeID((__bridge CFTypeRef)value) != CFBooleanGetTypeID() &&
           isfinite([value doubleValue]) && [value doubleValue] == [value longLongValue] &&
           [value longLongValue] >= low && [value longLongValue] <= high;
}

BOOL MAGSettingsVoiceInputValid(id value) {
    // As src/player_settings_file.cpp: UTF-8 of at most MAG_SETTINGS_VOICE_INPUT_LIMIT bytes, no
    // control characters (U+0000 to U+001F, U+007F to U+009F) and no lone surrogates.
    if (![value isKindOfClass:NSString.class]) return NO;
    NSString *name = value;
    NSData *bytes = [name dataUsingEncoding:NSUTF8StringEncoding allowLossyConversion:NO];
    if (!bytes || bytes.length > MAG_SETTINGS_VOICE_INPUT_LIMIT) return NO;
    for (NSUInteger i = 0; i < name.length; ++i) {
        unichar c = [name characterAtIndex:i];
        if (c < 0x20 || (c >= 0x7F && c < 0xA0)) return NO;
    }
    return YES;
}

NSDictionary<NSString *, NSString *> *MAGSettingsVoiceEnvironment(NSDictionary *settings) {
    if (![settings[@"voice_chat"] isEqual:@"ptt"]) return @{};
    NSMutableDictionary *out = [NSMutableDictionary dictionaryWithDictionary:@{@"MAG_VOICE_MODE":@"ptt",
        @"MAG_VOICE_VOLUME":[(settings[@"voice_volume"] ?: @100) stringValue]}];
    if ([settings[@"voice_input"] length]) out[@"MAG_VOICE_INPUT"] = settings[@"voice_input"];
    return out;
}

NSDictionary *MAGSettingsValidate(id value, NSError **error) {
    if (error) *error = nil;
    if (![value isKindOfClass:NSDictionary.class]) return invalid(error, @"Settings must contain an object.");
    NSDictionary *d = value;
    if (!integer(d[@"schema_version"],1,1)) return invalid(error, @"This settings version is not supported.");
    // Keep newer options out of drafts and snapshots, as the portable reader does.
    // Copy only fields present in the file so missing required fields still fail validation.
    NSMutableDictionary *normalized = [NSMutableDictionary dictionary];
    for (NSString *key in MAGSettingsDefaults())
        if (d[key]) normalized[key] = d[key];
    for (NSString *key in @[@"ticket_file", @"portal_url", @"send_reports", @"check_updates",
                            @"voice_chat", @"voice_volume", @"voice_input", @"edge_smoothing", @"vertical_fov_degrees"])
        if (d[key]) normalized[key] = d[key];
    // Some schema 1 files predate rendering resolution and player names. The portable writer
    // (format_portable_settings), which also carries v1.0 settings over to 2.12 on macOS, leaves
    // out every graphics choice at its default.
    for (NSString *key in @[@"player_name", @"display_mode", @"output_width", @"output_height", @"render_scale", @"anti_aliasing"])
        if (!normalized[key]) normalized[key] = MAGSettingsDefaults()[key];
    // Older readers reject unknown keys, so omit both graphics options at their defaults.
    id smoothing = normalized[@"edge_smoothing"];
    if (smoothing && ![@[@"on",@"off"] containsObject:smoothing])
        return invalid(error, @"Choose On or Off for edge smoothing.");
    if ([smoothing isEqual:@"on"]) [normalized removeObjectForKey:@"edge_smoothing"];
    id fov = normalized[@"vertical_fov_degrees"];
    if (fov && !integer(fov, MAG_FOV_DEFAULT, MAG_FOV_MAX)) return invalid(error, @MAG_SETTINGS_FOV_RULE);
    if ([fov intValue] == MAG_FOV_DEFAULT) [normalized removeObjectForKey:@"vertical_fov_degrees"];
    else if (fov) normalized[@"vertical_fov_degrees"] = @([fov intValue]);
    // Optional, and never written unless set: sign in with this file's ticket.
    id ticket = normalized[@"ticket_file"];
    if (ticket && (![ticket isKindOfClass:NSString.class] || ([ticket length] && (![ticket hasPrefix:@"/"] ||
        [ticket lengthOfBytesUsingEncoding:NSUTF8StringEncoding] > 1024 ||
        [ticket rangeOfCharacterFromSet:NSCharacterSet.controlCharacterSet].location != NSNotFound))))
        return invalid(error, @"The ticket file must be an absolute path of at most 1024 bytes.");
    if (ticket && ![ticket length]) [normalized removeObjectForKey:@"ticket_file"];
    // Optional, and never written unless set: the account portal (src/player_portal.h has the
    // same rule). https, or plain http for localhost in tests; no user, query or fragment.
    id portal = normalized[@"portal_url"];
    if (portal && ![portal isKindOfClass:NSString.class]) return invalid(error, @"The portal address must be an https:// URL.");
    if (portal) {
        NSString *url = [portal stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
        if (url.length) {
            NSURLComponents *parts = [NSURLComponents componentsWithString:url];
            NSString *scheme = parts.scheme.lowercaseString, *host = parts.host.lowercaseString;
            NSCharacterSet *hostCharacters = [NSCharacterSet characterSetWithCharactersInString:@"abcdefghijklmnopqrstuvwxyz0123456789-."];
            BOOL ok = parts && url.length <= 256 && host.length && host.length <= 253 && !parts.user && !parts.password && !parts.query &&
                      !parts.fragment && [host rangeOfCharacterFromSet:hostCharacters.invertedSet].location == NSNotFound &&
                      ![host hasPrefix:@"."] && ![host hasSuffix:@"."] && ![host hasPrefix:@"-"] &&
                      [url rangeOfCharacterFromSet:[NSCharacterSet characterSetWithCharactersInString:@" \\?#"]].location == NSNotFound &&
                      (!parts.port || (parts.port.integerValue >= 1 && parts.port.integerValue <= 65535)) &&
                      ([scheme isEqual:@"https"] || ([scheme isEqual:@"http"] && ([host isEqual:@"localhost"] || [host isEqual:@"127.0.0.1"])));
            if (!ok) return invalid(error, @"The portal address must be an https:// URL without a query, such as https://magtest.online.");
            NSInteger port = parts.port ? parts.port.integerValue : 0;
            if (port == ([scheme isEqual:@"https"] ? 443 : 80)) port = 0;
            NSString *path = parts.percentEncodedPath ?: @"";
            while ([path hasSuffix:@"/"]) path = [path substringToIndex:path.length - 1];
            normalized[@"portal_url"] = [NSString stringWithFormat:@"%@://%@%@%@", scheme, host,
                                         port ? [NSString stringWithFormat:@":%ld", (long)port] : @"", path];
        } else [normalized removeObjectForKey:@"portal_url"];
    }
    // Optional, and written only when off: send performance and error reports (no field: on).
    id reports = normalized[@"send_reports"];
    if (reports && (![reports isKindOfClass:NSNumber.class] || CFGetTypeID((__bridge CFTypeRef)reports) != CFBooleanGetTypeID()))
        return invalid(error, @"Setting \"send_reports\" must be true or false.");
    if (reports && [reports boolValue]) [normalized removeObjectForKey:@"send_reports"];
    else if (reports) normalized[@"send_reports"] = @NO;
    // Optional, and written only when off: check for updates when MAG starts (no field: on).
    id updates = normalized[@"check_updates"];
    if (updates && (![updates isKindOfClass:NSNumber.class] || CFGetTypeID((__bridge CFTypeRef)updates) != CFBooleanGetTypeID()))
        return invalid(error, @"Setting \"check_updates\" must be true or false.");
    if (updates && [updates boolValue]) [normalized removeObjectForKey:@"check_updates"];
    else if (updates) normalized[@"check_updates"] = @NO;
    // Optional, and each written only when not the default: voice chat ("off" or "ptt"), its volume
    // (a whole percentage, 0 to 200) and the microphone's name (no field: the system default).
    id voice = normalized[@"voice_chat"];
    if (voice && (![voice isKindOfClass:NSString.class] || ![@[@"off",@"ptt"] containsObject:voice]))
        return invalid(error, @"Choose Off or Push to talk for voice chat.");
    if ([voice isEqual:@"off"]) [normalized removeObjectForKey:@"voice_chat"];
    id volume = normalized[@"voice_volume"];
    if (volume && !integer(volume,0,MAG_SETTINGS_VOICE_VOLUME_MAX))
        return invalid(error, @"The voice volume must be a whole percentage from 0 to 200.");
    if (volume && [volume integerValue] == 100) [normalized removeObjectForKey:@"voice_volume"];
    id input = normalized[@"voice_input"];
    if (input && !MAGSettingsVoiceInputValid(input)) return invalid(error, @MAG_SETTINGS_VOICE_INPUT_RULE);
    if (input && ![input length]) [normalized removeObjectForKey:@"voice_input"];
    d = normalized;
    if (![d[@"server_address"] isKindOfClass:NSString.class]) return invalid(error, @"Enter a server hostname or IPv4 address.");
    NSString *host = [d[@"server_address"] stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet].lowercaseString;
    if (host.length > 253) return invalid(error, @"The server address is too long.");
    if (host.length) {
        struct in_addr address;
        if (inet_pton(AF_INET,host.UTF8String,&address) != 1) {
            NSCharacterSet *allowed = [NSCharacterSet characterSetWithCharactersInString:@"abcdefghijklmnopqrstuvwxyz0123456789-."];
            NSCharacterSet *numeric = [NSCharacterSet characterSetWithCharactersInString:@"0123456789."];
            if ([host rangeOfCharacterFromSet:allowed.invertedSet].location != NSNotFound ||
                [host rangeOfCharacterFromSet:numeric.invertedSet].location == NSNotFound)
                return invalid(error, @"Use a hostname or IPv4 address, without a URL, path or port.");
            for (NSString *label in [host componentsSeparatedByString:@"."])
                if (!label.length || label.length > 63 || [label hasPrefix:@"-"] || [label hasSuffix:@"-"])
                    return invalid(error, @"Enter a valid server hostname.");
        }
    }
    if (!integer(d[@"tcp_port"],0,65535) || !integer(d[@"udp_port"],0,65535))
        return invalid(error, @"Ports must be between 1 and 65535, or blank for the game default.");
    if (![@[@"windowed",@"borderless"] containsObject:d[@"display_mode"]])
        return invalid(error, @"Choose windowed or borderless fullscreen.");
    if (!integer(d[@"output_width"],1,3840) || !integer(d[@"output_height"],1,2160))
        return invalid(error, @"Choose a supported output size.");
    NSString *size = [NSString stringWithFormat:@"%@x%@",d[@"output_width"],d[@"output_height"]];
    if (![@[@"1280x720",@"1920x1080",@"2560x1440",@"3840x2160"] containsObject:size])
        return invalid(error, @"Choose a supported output size.");
    if (![@[@"off",@"fxaa"] containsObject:d[@"anti_aliasing"]])
        return invalid(error, @"Choose Off or FXAA for anti-aliasing.");
    if (!integer(d[@"render_scale"],100,300) || ![@[@100,@150,@200,@300] containsObject:d[@"render_scale"]])
        return invalid(error, @"Choose a supported rendering resolution.");
    if (![d[@"player_name"] isKindOfClass:NSString.class]) return invalid(error, @"Enter a player name, or leave it blank.");
    NSString *name = [d[@"player_name"] stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    if (name.length) {
        // The online ID rule, within the 15 characters the launcher's sign-in name holds.
        NSCharacterSet *letters = [NSCharacterSet characterSetWithCharactersInString:@"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"];
        NSMutableCharacterSet *allowed = letters.mutableCopy; [allowed addCharactersInString:@"0123456789-_"];
        if (name.length < 3 || name.length > 15 || ![letters characterIsMember:[name characterAtIndex:0]] ||
            [name rangeOfCharacterFromSet:allowed.invertedSet].location != NSNotFound)
            return invalid(error, @"A player name has 3 to 15 letters, digits, - or _, and starts with a letter.");
    }
    normalized[@"server_address"] = host;
    normalized[@"player_name"] = name;
    return normalized.copy;
}

BOOL MAGSettingsSetupWanted(BOOL launcherPhase, BOOL damaged) {
    const char *show = getenv("MAG_PLAYER_SHOW_SETTINGS"), *skip = getenv("MAG_SKIP_SETUP");
    if (damaged || (show && *show)) return YES;
    return launcherPhase && !(skip && *skip && strcmp(skip, "0"));
}

NSDictionary *MAGSettingsLoad(NSString *path, BOOL *exists, NSError **error) {
    if (error) *error = nil;
    if (exists) *exists = YES;
    int fd = open(path.fileSystemRepresentation,O_RDONLY|O_NOFOLLOW|O_NONBLOCK);
    if (fd < 0) {
        if (errno == ENOENT) { if (exists) *exists = NO; return MAGSettingsDefaults(); }
        return invalid(error, @"Settings could not be opened. Check the file and its permissions.");
    }
    struct stat st;
    if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_size > 65536) {
        close(fd); return invalid(error, @"The settings file is invalid or too large.");
    }
    NSMutableData *data = [NSMutableData data]; unsigned char buffer[4096]; ssize_t n;
    while ((n=read(fd,buffer,sizeof buffer))>0) {
        [data appendBytes:buffer length:(NSUInteger)n];
        if (data.length > 65536) { close(fd); return invalid(error, @"The settings file is too large."); }
    }
    close(fd);
    if (n<0) return invalid(error, @"The settings file could not be read.");
    id object = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
    if (!object) return invalid(error, @"The settings file is damaged. Review these defaults and Apply to replace it.");
    return MAGSettingsValidate(object,error);
}

BOOL MAGSettingsSave(NSString *path, NSDictionary *settings, NSError **error) {
    NSDictionary *normalized = MAGSettingsValidate(settings,error);
    if (!normalized) return NO;
    NSData *data = [NSJSONSerialization dataWithJSONObject:normalized options:NSJSONWritingPrettyPrinted|NSJSONWritingSortedKeys error:error];
    if (!data) return NO;
    NSFileManager *fm = NSFileManager.defaultManager;
    if (![fm createDirectoryAtPath:path.stringByDeletingLastPathComponent withIntermediateDirectories:YES
                       attributes:@{NSFilePosixPermissions:@0700} error:error]) return NO;
    struct stat st;
    if (!lstat(path.fileSystemRepresentation,&st) && !S_ISREG(st.st_mode)) {
        invalid(error,@"Settings must be an ordinary file."); return NO;
    }
    NSString *pattern = [path stringByAppendingString:@".next.XXXXXX"];
    char *name = strdup(pattern.fileSystemRepresentation); int fd = mkstemp(name);
    if (fd<0) { free(name); invalid(error,@"Cannot create the settings file. Check folder permissions."); return NO; }
    const unsigned char *bytes = data.bytes; NSUInteger left = data.length;
    BOOL ok = YES;
    while (left) { ssize_t n = write(fd,bytes,left); if (n<0 && errno==EINTR) continue;
        if (n<=0) { ok=NO; break; } bytes+=n;left-=(NSUInteger)n; }
    if (ok && fsync(fd)) ok=NO;
    if (close(fd)) ok=NO;
    if (ok && rename(name,path.fileSystemRepresentation)) ok=NO;
    if (!ok) { unlink(name); invalid(error,@"Settings could not be saved. Your previous settings were kept."); }
    free(name); return ok;
}

NSString *MAGReportRequestBlocker(BOOL linked) {
    const char *path = getenv("MAG_REPORT_REQUEST");
    if (!path || !*path) return @MAG_SETTINGS_REPORT_UNAVAILABLE;
    return linked ? nil : @MAG_SETTINGS_REPORT_NEEDS_LINK;
}

NSString *MAGReportCommentClip(NSString *text) {
    NSString *s = [[text ?: @"" stringByReplacingOccurrencesOfString:@"\r\n" withString:@"\n"]
                   stringByReplacingOccurrencesOfString:@"\r" withString:@"\n"];
    NSMutableString *out = [NSMutableString string];
    NSUInteger points = 0, n = s.length;
    for (NSUInteger i = 0; i < n && points < MAG_SETTINGS_REPORT_COMMENT_LIMIT;) {
        unichar c = [s characterAtIndex:i];
        NSUInteger length = 1;
        UTF32Char point = c;
        if (CFStringIsSurrogateHighCharacter(c) && i + 1 < n && CFStringIsSurrogateLowCharacter([s characterAtIndex:i + 1])) {
            point = CFStringGetLongCharacterForSurrogatePair(c, [s characterAtIndex:i + 1]);
            length = 2;
        } else if (CFStringIsSurrogateHighCharacter(c) || CFStringIsSurrogateLowCharacter(c)) { ++i; continue; }
        if ((point < 0x20 && point != '\n' && point != '\t') || (point >= 0x7F && point < 0xA0)) { i += length; continue; }
        [out appendString:[s substringWithRange:NSMakeRange(i, length)]];
        i += length;
        ++points;
    }
    return out;
}

NSUInteger MAGReportCommentLength(NSString *text) {
    NSUInteger points = 0, n = text.length;
    for (NSUInteger i = 0; i < n; ++i) {
        if (CFStringIsSurrogateHighCharacter([text characterAtIndex:i]) && i + 1 < n &&
            CFStringIsSurrogateLowCharacter([text characterAtIndex:i + 1])) ++i;
        ++points;
    }
    return points;
}

BOOL MAGReportRequestWrite(NSString **reportId, NSString *comment, NSError **error) {
    NSString *identifier = NSUUID.UUID.UUIDString.lowercaseString;  // version 4
    if (reportId) *reportId = identifier;
    const char *path = getenv("MAG_REPORT_REQUEST");
    if (!path || !*path) { invalid(error, @MAG_SETTINGS_REPORT_UNAVAILABLE); return NO; }
    struct stat st;
    if (!lstat(path, &st) && S_ISLNK(st.st_mode)) unlink(path);  // never follow a planted link
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0) { invalid(error, @MAG_SETTINGS_REPORT_FAILED); return NO; }
    fchmod(fd, 0600);
    NSMutableData *line = [[NSJSONSerialization dataWithJSONObject:@{@"requested_at":@((long long)time(NULL)), @"report_id":identifier,
                                                                      @"comment":MAGReportCommentClip(comment)}
                                                            options:NSJSONWritingSortedKeys error:nil] mutableCopy];
    [line appendBytes:"\n" length:1];
    BOOL ok = line.length > 1 && write(fd, line.bytes, line.length) == (ssize_t)line.length;
    if (close(fd)) ok = NO;
    if (!ok) invalid(error, @MAG_SETTINGS_REPORT_FAILED);
    return ok;
}
