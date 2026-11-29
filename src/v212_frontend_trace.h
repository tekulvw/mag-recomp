#pragma once

// Read-only frontend command observer for the exact retail 2.12 engine image.
// MAG_TRACE_FRONTEND prints the v1 "[mag-frontend]" lines. The single-use ticket
// profile (PS3RECOMP_NP_TICKET_REFILL=1 with PS3RECOMP_NP_TICKET_FILE) installs the
// start command alone for the sign-in watch. With neither, nothing is installed.
extern "C" void mag_v212_frontend_register();
