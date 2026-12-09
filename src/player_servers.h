#pragma once
/* The public game servers MAG plays on by default (docs/player-settings.md). Each hostname is named
 * here once: the settings defaults, the account portal's official servers, the report sender and
 * the messages all use these. Plain C, so the C supervisor and Objective-C include it too.
 *
 * Retail v1.0 and retail 2.12 have separate public worlds. A build is a 2.12 build when it is
 * compiled with MAG_RETAIL_V212 (the 2.12 engine, and every source of a 2.12 package's supervisor:
 * installer/mag_installer/native_package_target.py, PackageInputs.supervisor_definitions). */
#define MAG_SERVER_HOST_V1 "play.magtest.online"
#define MAG_SERVER_HOST_V212 "play212.magtest.online"

/* This build's public server: the default for a new settings file. */
#ifdef MAG_RETAIL_V212
#define MAG_DEFAULT_SERVER_HOST MAG_SERVER_HOST_V212
#else
#define MAG_DEFAULT_SERVER_HOST MAG_SERVER_HOST_V1
#endif

/* The public worlds' MAPS (lobby) TCP ports; the server advertises every other port. Both worlds
 * share one public address, so the 2.12 world listens on a shifted port. The v1.0 world uses the
 * game's own default, which its settings archive already holds, so a v1.0 build writes no port. */
#define MAG_SERVER_MAPS_PORT_V1 10073
#define MAG_SERVER_MAPS_PORT_V212 11073

/* This build's public server's MAPS TCP port: what a blank TCP port means on that server
 * (mag::maps_tcp_port in player_settings_portable.h). */
#ifdef MAG_RETAIL_V212
#define MAG_DEFAULT_SERVER_MAPS_PORT MAG_SERVER_MAPS_PORT_V212
#else
#define MAG_DEFAULT_SERVER_MAPS_PORT MAG_SERVER_MAPS_PORT_V1
#endif
