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
