#pragma once

// Read-only frontend command observer for the exact retail 2.12 engine image.
// Inert unless MAG_TRACE_FRONTEND is set; prints the v1 "[mag-frontend]" lines.
extern "C" void mag_v212_frontend_register();
