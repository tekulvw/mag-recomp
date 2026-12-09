// Synthetic driver for the public-server defaults (player_servers.h) and the first-launch seeding
// of a retail 2.12 build's own settings folder (player_settings_seed.h). Built twice: as a v1.0
// build and with MAG_RETAIL_V212.
#include "player_portal.h"
#include "player_settings_portable.h"
#include "player_settings_seed.h"
#include "player_settings_text.h"
#include <iostream>
#include <string>

int main(int argc, char **argv) {
    if (argc < 2) return 2;
    const std::string mode = argv[1];
    if (mode == "defaults" && argc == 2) {  // one line each: the build's defaults and who has a portal
        std::cout << "default_server=" << mag::PortableSettings{}.server_address << "\n"
                  << "official_server=" << mag::portal::official_server << "\n"
                  << "account_no_portal=" << MAG_SETTINGS_ACCOUNT_NO_PORTAL << "\n"
                  << "portal_v1=" << mag::portal::portal_for(MAG_SERVER_HOST_V1, "") << "\n"
                  << "portal_v212=" << mag::portal::portal_for(MAG_SERVER_HOST_V212, "") << "\n"
                  << "portal_other=" << mag::portal::portal_for("test.example.org", "") << "\n"
                  << "ticket_audience=" << mag::portal::ticket_audience(mag::PortableSettings{}.server_address) << "\n"
                  << "controls_catalog_revision=" << mag::seed_controls_catalog_revision << "\n";
        return 0;
    }
    if (mode == "seed" && argc == 4) {  // seed <own settings.json> <v1.0 settings.json>, with this build's server
        const auto seed = mag::seed_settings_from_v1(argv[2], argv[3], mag::portal::official_server);
        std::cout << "settings=" << seed.settings << "\nlink=" << seed.link << "\ncontrols=" << seed.controls
                  << "\nnote=" << seed.note << "\n";
        return 0;
    }
    return 2;
}
