#pragma once
// Retail 2.12 add-on packs, as this MAG folder holds them.
//
// The game decides whether the player owns a pack from one file: at start it asks the NP DRM
// library whether the pack's licence file, /dev_hdd0/game/BCUS98110/USRDIR/edat/<licence>, is
// available. It asks with MAGClientNetConfig.CheckEntitlements = true, the retail value, which
// the player settings keep (src/player_server_overlay_portable.cpp). The runtime answers for the
// file, so a pack whose licence is not installed is not owned, and the game locks its mode as
// retail did. The installer copies a pack's licence and maps together
// (installer/mag_installer/native_dlc.py, profiles/retail-v2.12-dlc.json).
//
// This header only reports what the game will see, so a launch log shows which entitlements the
// game is granted. It changes nothing. See docs/retail-v2.12-branch.md, "Entitlements".
#include <array>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <string>
#include <system_error>
#include <vector>

namespace mag {
struct V212AddonPack {
    const char* name;        // the pack's name in the game
    const char* content_id;  // its PSN content ID
    const char* licence;     // its licence-only EDAT under USRDIR/edat/
    std::array<const char*, 3> maps;  // its level archives under USRDIR/run/mag/ps3/levels/
    std::array<std::uint64_t, 3> map_bytes;  // their sizes, in the same order
};

inline constexpr std::array<V212AddonPack, 2> v212_addon_packs{{
    {"Interdiction", "UP9000-BCUS98110_00-MAGPOWERPACK0001", "power_pack_1.edat",
     {"mag_interdiction_raven_final.psarc", "mag_interdiction_sver_final.psarc",
      "mag_interdiction_valor_final.psarc"},
     {138507960, 141569014, 149335557}},
    {"Escalation", "UP9000-BCUS98110_00-MAGPOWERPACK0002", "power_pack_2.edat",
     {"mag_3f_sabotage_sver_final.psarc", "mag_3fsabotage_raven_final.psarc",
      "mag_3fsabotage_valor_final.psarc"},
     {136659124, 107809699, 151473361}},
}};

enum class V212AddonState {
    Granted,       // licence and maps present: owned, and its mode plays
    NotInstalled,  // no licence: not owned; the game locks its mode
    Incomplete,    // licence present, maps missing: owned, but its maps cannot load
    WrongMaps,     // licence and maps present, but a map is not the size of the original
};

struct V212AddonStatus {
    const V212AddonPack* pack;
    V212AddonState state;
    std::vector<std::string> missing_maps;
    std::vector<std::string> wrong_maps;  // "<map> is <n> bytes, expected <m>"
};

inline bool v212_addon_file(const std::filesystem::path& path) {
    std::error_code error;
    return std::filesystem::is_regular_file(path, error);
}

// A map's size costs one file query, so every launch checks it; the installer compares the contents
// (installer/mag_installer/pkg_import.py). A map of another size is damaged, incomplete or another
// version, and the game may load it without its ground.
// hdd_root is the folder /dev_hdd0 maps to (PS3_HDD0_ROOT).
inline std::vector<V212AddonStatus> v212_addon_status(const std::filesystem::path& hdd_root) {
    const auto usrdir = hdd_root / "game" / "BCUS98110" / "USRDIR";
    std::vector<V212AddonStatus> result;
    for (const auto& pack : v212_addon_packs) {
        V212AddonStatus status{&pack, V212AddonState::NotInstalled, {}, {}};
        for (std::size_t i = 0; i < pack.maps.size(); ++i) {
            const auto path = usrdir / "run" / "mag" / "ps3" / "levels" / pack.maps[i];
            if (!v212_addon_file(path)) {
                status.missing_maps.push_back(pack.maps[i]);
                continue;
            }
            std::error_code error;
            const std::uint64_t bytes = std::filesystem::file_size(path, error);
            if (!error && bytes != pack.map_bytes[i])
                status.wrong_maps.push_back(std::string(pack.maps[i]) + " is " + std::to_string(bytes) + " bytes, expected " +
                                            std::to_string(pack.map_bytes[i]));
        }
        if (v212_addon_file(usrdir / "edat" / pack.licence))
            status.state = !status.missing_maps.empty() ? V212AddonState::Incomplete
                           : !status.wrong_maps.empty() ? V212AddonState::WrongMaps
                                                        : V212AddonState::Granted;
        result.push_back(std::move(status));
    }
    return result;
}

// One log line per pack, then the granted set.
inline std::vector<std::string> v212_addon_report(const std::vector<V212AddonStatus>& statuses) {
    std::vector<std::string> lines;
    std::string granted;
    for (const auto& status : statuses) {
        const std::string pack = std::string(status.pack->name) + " (" + status.pack->content_id + ")";
        std::string line = "add-on " + pack + ": ";
        switch (status.state) {
        case V212AddonState::Granted:
            line += "installed; entitlement granted (licence edat/" + std::string(status.pack->licence) + ")";
            break;
        case V212AddonState::NotInstalled:
            line += "not installed; no entitlement, so the game locks its mode";
            if (status.missing_maps.size() < status.pack->maps.size())
                line += " (its maps are present, but its licence edat/" + std::string(status.pack->licence) + " is not)";
            break;
        case V212AddonState::Incomplete: {
            line += "INCOMPLETE; its licence is present, so the game offers its mode, but its maps are missing (";
            for (size_t i = 0; i < status.missing_maps.size(); ++i) line += (i ? ", " : "") + status.missing_maps[i];
            line += ") and cannot load. Add the pack again with the MAG installer.";
            break;
        }
        case V212AddonState::WrongMaps:
            line += "WRONG MAP FILES; its entitlement is granted, but ";
            for (size_t i = 0; i < status.wrong_maps.size(); ++i) line += (i ? ", " : "") + status.wrong_maps[i];
            line += ". The files are damaged, incomplete or a different version, and the mode may load without working ground. "
                    "Add the pack again with the MAG installer, from a good copy of its PKG.";
            break;
        }
        if (status.state != V212AddonState::NotInstalled) granted += (granted.empty() ? "" : ", ") + std::string(status.pack->name);
        lines.push_back(line);
    }
    lines.push_back("add-on entitlements granted: " + (granted.empty() ? std::string("none") : granted));
    return lines;
}
}
