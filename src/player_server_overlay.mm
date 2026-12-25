#import "player_server_overlay.h"
#include "player_server_lookup.h"
#import <CommonCrypto/CommonDigest.h>
#include "player_archive.h"
#include "sdata_decrypt.h"
#include <arpa/inet.h>
#include <netdb.h>
#include <stdexcept>
#include <cstring>

static NSString *const archivePath=@"PS3_GAME/USRDIR/run/mag/ps3/game.psarc.sdat";
static NSString *const installedArchivePath=@"game/BCUS98110/USRDIR/game.psarc.sdat";
static const std::string settingsMember="/run/mag/ps3/settings/maglocalsettings.lua";
static NSString *sha(NSData *data) {
    unsigned char digest[CC_SHA256_DIGEST_LENGTH];CC_SHA256(data.bytes,(CC_LONG)data.length,digest);
    NSMutableString *text=[NSMutableString string];for(unsigned char value:digest)[text appendFormat:@"%02x",value];return text;
}
static void require(BOOL ok,NSString *message){if(!ok)throw std::runtime_error(message.UTF8String);}
// A problem with the game's own settings archive, which no setting can fix.
struct ArchiveError:std::runtime_error{using std::runtime_error::runtime_error;};
static void requireArchive(BOOL ok,NSString *message){if(!ok)throw ArchiveError(message.UTF8String);}
static NSString *ipv4(NSString *host) {
    struct in_addr address;
    if(inet_pton(AF_INET,host.UTF8String,&address)==1)return host;
    const std::string name=host.UTF8String;
    const std::string found=mag::look_up_server(name,[&]()->std::string{
        struct addrinfo hints={},*result=NULL;hints.ai_family=AF_INET;hints.ai_socktype=SOCK_STREAM;
        if(getaddrinfo(name.c_str(),NULL,&hints,&result)!=0||!result)return {};
        struct in_addr resolved=((struct sockaddr_in*)result->ai_addr)->sin_addr;char text[INET_ADDRSTRLEN];
        const char *converted=inet_ntop(AF_INET,&resolved,text,sizeof text);freeaddrinfo(result);
        require(converted!=NULL,@"The server address could not be converted to IPv4.");
        return text;
    });
    return [NSString stringWithUTF8String:found.c_str()];
}
static BOOL ordinary(NSString *path) {
    NSDictionary *attributes=[NSFileManager.defaultManager attributesOfItemAtPath:path error:NULL];
    return [attributes[NSFileType] isEqual:NSFileTypeRegular];
}

static std::vector<uint8_t> decodedArchive(NSData *raw) {
    if(!raw.length)return {};
    if(raw.length<4||memcmp(raw.bytes,"NPD\0",4)){
        const auto *begin=(const uint8_t*)raw.bytes;return {begin,begin+raw.length};
    }
    size_t length=0;uint8_t *plain=sdata_decrypt((const uint8_t*)raw.bytes,raw.length,&length);
    const bool valid=plain&&length<=512ull*1024*1024;
    std::vector<uint8_t> result;if(valid)result.assign(plain,plain+length);free(plain);
    requireArchive(valid,@"The supported SDATA settings archive could not be decoded.");return result;
}

// Only ancestors of replacement files are private directories; unrelated data remains linked.
static void linkView(NSFileManager *fm,NSString *source,NSString *target,NSArray<NSString*> *replacements,NSError **error){
    NSArray *children=[fm contentsOfDirectoryAtPath:source error:error];
    require(children!=nil,@"The original game folder could not be read.");
    for(NSString *name in children){
        NSMutableArray<NSString*> *tails=[NSMutableArray array];BOOL replaced=NO;
        for(NSString *path in replacements){
            if([path isEqual:name])replaced=YES;
            else if([path hasPrefix:[name stringByAppendingString:@"/"]])
                [tails addObject:[path substringFromIndex:name.length+1]];
        }
        if(replaced)continue;
        NSString *next=[target stringByAppendingPathComponent:name],*original=[source stringByAppendingPathComponent:name];
        if(tails.count){
            require([fm createDirectoryAtPath:next withIntermediateDirectories:NO attributes:@{NSFilePosixPermissions:@0700} error:error],@"The private archive folder could not be created.");
            linkView(fm,original,next,tails,error);
        }else require([fm createSymbolicLinkAtPath:next withDestinationPath:original error:error],@"The private game view could not be linked.");
    }
}

NSString *MAGCreateServerOverlay(NSString *sourceRoot,NSString *ownedRoot,NSDictionary *settings,
                                 BOOL npTicket,NSString *expectedMemberSHA256,NSError **error) {
    if(error)*error=nil;
    if(![settings[@"server_address"] length])return sourceRoot;
    NSString *stage=nil;
    @try { try {
        NSFileManager *fm=NSFileManager.defaultManager;
        require(sourceRoot.length&&ownedRoot.length,@"The private server overlay location is unavailable.");
        sourceRoot=sourceRoot.stringByStandardizingPath;
        NSString *destination=[ownedRoot stringByAppendingPathComponent:@"vfs"];
        NSString *markerPath=[ownedRoot stringByAppendingPathComponent:@"server-overlay.json"];
        NSString *installedSource=[sourceRoot stringByAppendingPathComponent:installedArchivePath];
        NSData *installedRaw=nil;
        if([fm fileExistsAtPath:installedSource]){
            requireArchive(ordinary(installedSource),@"The installed game settings archive is not an ordinary file.");
            NSDictionary *attributes=[fm attributesOfItemAtPath:installedSource error:error];
            requireArchive([attributes[NSFileSize] unsignedLongLongValue]<=512ull*1024*1024,@"The installed game settings archive exceeds its supported size.");
            installedRaw=[NSData dataWithContentsOfFile:installedSource options:0 error:error];
            requireArchive(installedRaw!=nil,@"The installed game settings archive could not be read.");
        }
        NSDictionary *identity=@{@"layout":@2,@"installed_source_sha256":installedRaw?sha(installedRaw):@"absent",@"source":sourceRoot,@"server_address":settings[@"server_address"],
            @"tcp_port":settings[@"tcp_port"],@"udp_port":settings[@"udp_port"],@"member_sha256":expectedMemberSHA256,
            @"connection_profile":npTicket?@"portal-ticket-v1":@"community-no-ticket-v1"};
        if([fm fileExistsAtPath:destination]){
            NSData *markerData=[NSData dataWithContentsOfFile:markerPath];
            NSDictionary *marker=markerData?[NSJSONSerialization JSONObjectWithData:markerData options:0 error:NULL]:nil;
            require([marker isKindOfClass:NSDictionary.class]&&[marker[@"identity"] isKindOfClass:NSDictionary.class]&&
                    [marker[@"identity"][@"source"] isEqual:sourceRoot]&&[marker[@"identity"][@"layout"] isEqual:@2],
                    @"The existing private server overlay belongs to different settings.");
            if([marker[@"identity"] isEqual:identity]){
                NSString *target=[destination stringByAppendingPathComponent:archivePath];
                require(ordinary(target)&&[marker[@"archive_sha256"] isEqual:sha([NSData dataWithContentsOfFile:target])],@"The private server overlay changed unexpectedly. Relaunch MAG.");
                if(installedRaw){
                    target=[destination stringByAppendingPathComponent:installedArchivePath];
                    require(ordinary(target)&&[marker[@"installed_archive_sha256"] isEqual:sha([NSData dataWithContentsOfFile:target])],@"The private installed settings changed unexpectedly. Relaunch MAG.");
                }
                return destination;
            }
            // This is our own view for the same source. Rebuild after linking or installation.
            require([fm removeItemAtPath:destination error:error],@"The previous private server settings could not be refreshed.");
            require([fm removeItemAtPath:markerPath error:error],@"The previous private server settings marker could not be refreshed.");
        }
        NSString *source=[sourceRoot stringByAppendingPathComponent:archivePath];
        requireArchive(ordinary(source),@"The supported game settings archive is missing.");
        NSDictionary *attributes=[fm attributesOfItemAtPath:source error:NULL];
        requireArchive([attributes[NSFileSize] unsignedLongLongValue]<=512ull*1024*1024,@"The game settings archive exceeds its supported size.");
        NSData *raw=[NSData dataWithContentsOfFile:source options:0 error:error];
        requireArchive(raw!=nil,@"The game settings archive could not be read.");
        auto archive=decodedArchive(raw);
        std::vector<uint8_t> original;
        try{original=mag::read_psarc_member(archive,settingsMember);}
        catch(const std::exception& failure){throw ArchiveError(failure.what());}
        NSData *originalData=[NSData dataWithBytes:original.data() length:original.size()];
        requireArchive([sha(originalData) isEqual:expectedMemberSHA256],@"The settings archive does not match the supported retail version. The original was kept.");
        NSString *host=ipv4(settings[@"server_address"]);
        NSMutableString *overrides=[NSMutableString stringWithFormat:@"\n-- MAG player connection override\nMAGClientNetConfig = MAGClientNetConfig or {}\nMAGClientNetConfig.EnableNetwork = true\nMAGClientNetConfig.MAPSServerAddr = \"%@\"\n",host];
        [overrides appendString:@"MAGClientNetConfig.EnableServerOnClient = false\nMAGClientNetConfig.UseTestClient = false\n"];
        [overrides appendString:npTicket?@"MAGClientNetConfig.UseNPTicket = true\n":@"MAGClientNetConfig.UseNPTicket = false\n"];
        if([settings[@"tcp_port"] intValue])[overrides appendFormat:@"MAGClientNetConfig.MAPSServerTCPPort = %@\n",settings[@"tcp_port"]];
        if([settings[@"udp_port"] intValue])[overrides appendFormat:@"MAGClientNetConfig.MAPSServerUDPPort = %@\n",settings[@"udp_port"]];
        NSData *extra=[overrides dataUsingEncoding:NSUTF8StringEncoding];
        std::vector<uint8_t> replacement=original;
        replacement.insert(replacement.end(),(const uint8_t*)extra.bytes,(const uint8_t*)extra.bytes+extra.length);
        auto changed=mag::rewrite_psarc_member(archive,settingsMember,replacement);
        NSData *output=[NSData dataWithBytesNoCopy:changed.bytes.data() length:changed.bytes.size() freeWhenDone:NO];
        std::vector<uint8_t> installedChanged;
        if(installedRaw){
            try{installedChanged=mag::rewrite_psarc_member(decodedArchive(installedRaw),settingsMember,replacement).bytes;}
            catch(const std::exception& failure){throw ArchiveError(failure.what());}
        }
        require([fm createDirectoryAtPath:ownedRoot withIntermediateDirectories:YES attributes:@{NSFilePosixPermissions:@0700} error:error],@"The private server overlay folder could not be created.");
        stage=[ownedRoot stringByAppendingPathComponent:[@".vfs-" stringByAppendingString:NSUUID.UUID.UUIDString]];
        require([fm createDirectoryAtPath:stage withIntermediateDirectories:NO attributes:@{NSFilePosixPermissions:@0700} error:error],@"The private server overlay could not be staged.");
        linkView(fm,sourceRoot,stage,installedRaw?@[archivePath,installedArchivePath]:@[archivePath],error);
        NSString *target=[stage stringByAppendingPathComponent:archivePath];
        require([output writeToFile:target options:NSDataWritingWithoutOverwriting error:error],@"The private server settings could not be written.");
        require([fm setAttributes:@{NSFilePosixPermissions:@0600} ofItemAtPath:target error:error],@"The private server settings permissions could not be set.");
        NSMutableDictionary *marker=[@{@"identity":identity,@"archive_sha256":sha(output)} mutableCopy];
        if(installedRaw){
            NSData *installedOutput=[NSData dataWithBytes:installedChanged.data() length:installedChanged.size()];
            target=[stage stringByAppendingPathComponent:installedArchivePath];
            require([installedOutput writeToFile:target options:NSDataWritingWithoutOverwriting error:error],@"The private installed settings could not be written.");
            require([fm setAttributes:@{NSFilePosixPermissions:@0600} ofItemAtPath:target error:error],@"The private installed settings permissions could not be set.");
            marker[@"installed_archive_sha256"]=sha(installedOutput);
        }
        NSData *markerData=[NSJSONSerialization dataWithJSONObject:marker options:0 error:error];
        require(markerData&&[markerData writeToFile:markerPath options:NSDataWritingAtomic error:error],@"The private server overlay marker could not be saved.");
        require([fm moveItemAtPath:stage toPath:destination error:error],@"The private server overlay could not be completed.");
        stage=nil;return destination;
    }catch(const ArchiveError& failure){
        if(error)*error=[NSError errorWithDomain:@"MAGSettings" code:MAGServerOverlayArchiveError userInfo:@{NSLocalizedDescriptionKey:[NSString stringWithUTF8String:failure.what()]}];
    }catch(const std::exception& failure){
        if(error)*error=[NSError errorWithDomain:@"MAGSettings" code:2 userInfo:@{NSLocalizedDescriptionKey:[NSString stringWithUTF8String:failure.what()]}];
    }}@catch(NSException *exception){
        if(error)*error=[NSError errorWithDomain:@"MAGSettings" code:2 userInfo:@{NSLocalizedDescriptionKey:exception.reason?:@"The server settings could not be prepared."}];
    }
    if(stage)[NSFileManager.defaultManager removeItemAtPath:stage error:NULL];return nil;
}
