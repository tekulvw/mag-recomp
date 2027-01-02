#pragma once

// Connects the 2.12 engine's own HTTPS client to src/mag_stats_service.h (docs/stats-service.md).
// Does nothing unless MAG_V212_STATS_SERVICE=1. The entries it replaces are reached only through
// their original guest descriptors (profiles/retail-v2.12-engine-network.json, "stats_service");
// connections to any other address run the original code.
extern "C" void mag_v212_stats_register();
