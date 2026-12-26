#pragma once
/* The portal account link for the packaged Windows supervisor (a C program): the link dialog and
 * the ticket fetched before each phase. Implemented in player_portal_win32.cpp on player_portal.h. */
#include <wchar.h>
#ifdef __cplusplus
extern "C" {
#endif

/* 1 when an account portal applies to these settings and the --server choice (may be NULL). */
int mag_portal_applies(const wchar_t *settings_file, const wchar_t *server_choice);
/* A small modal window: shows the portal's code, opens the link page, waits for approval and
 * stores the device token. Returns 1 once linked. */
int mag_portal_link_dialog(const wchar_t *settings_file, const wchar_t *server_choice);
/* --link-token: read a device token (minted on the portal for a service account) from standard
 * input, store it for the portal that applies to the settings with the --server and --portal-url
 * choices (either may be NULL; given ones are saved to the settings file), and check it by fetching
 * one ticket. Returns 1 once linked and checked; `message` says as whom, or why not. */
int mag_portal_link_token(const wchar_t *settings_file, const wchar_t *server_choice, const wchar_t *portal_choice,
                          wchar_t *message, int capacity);
/* Forget the link on this computer; `message` (capacity in characters) says what happened. */
int mag_portal_unlink(const wchar_t *settings_file, wchar_t *message, int capacity);

enum { MAG_PORTAL_NONE = 0, MAG_PORTAL_READY = 1, MAG_PORTAL_FALL_BACK = 2, MAG_PORTAL_STOP = 3 };
/* Before a phase: put a ticket into `ticket_file` when linked (this run's, or a new one). READY: the ticket is there,
 * and a background refill keeps the file filled with a fresh one for every later sign-in of the
 * phase (the game runs with PS3RECOMP_NP_TICKET_REFILL=1);
 * in the launcher phase `name` is set to the account's player name when it differs from the
 * settings (empty otherwise). FALL_BACK: sign in by name this time; STOP: the launch must stop.
 * `message`, when not empty, is for the player. */
int mag_portal_phase(const wchar_t *settings_file, const wchar_t *server_choice, const wchar_t *ticket_file, int launcher,
                     wchar_t *name, int name_capacity, wchar_t *message, int message_capacity);
/* After the game exits (and once before a launch, to drop an earlier note): stop the refill and
 * take the note it left when a sign-in was refused or expired and never recovered. 1: `message`
 * holds it ("Your MAG sign-in expired ... Restart MAG to sign in again."); 0: nothing to say. */
int mag_portal_take_notice(const wchar_t *ticket_file, wchar_t *message, int capacity);
/* The same for a problem the game found with its own files (game-notice.txt beside the ticket). */
int mag_portal_take_game_notice(const wchar_t *ticket_file, wchar_t *message, int capacity);
/* At each start: remove a ticket that an earlier session left waiting because it ended without its
 * cleanup (player_portal.h, remove_waiting_ticket). Never a file the ticket_file setting names.
 * `players_lock` is held (shared) for the process's life; another MAG holding it keeps the ticket. */
void mag_portal_clean_start(const wchar_t *settings_file, const wchar_t *ticket_file, const wchar_t *players_lock);
/* Before a failed launch ends: stop the refill and remove the waiting ticket. */
void mag_portal_stop(void);

/* Friends and presence while the engine runs (docs/player-social.md): when this computer is linked
 * to the portal that applies to the settings, prepare the spool folder `spool_dir`, run the portal
 * worker here with the device token, and set MAG_SOCIAL_SPOOL for the game. `log_file` (may be
 * NULL) receives the worker's lines. Returns 1 when started; 0 (quietly) when not linked, when the
 * portal does not apply, or when `off`. */
int mag_social_start(const wchar_t *settings_file, const wchar_t *server_choice, const wchar_t *spool_dir, const wchar_t *log_file,
                     int off);
/* After the game: mark the player offline and stop (waits a few seconds at most). */
void mag_social_stop(void);

#ifdef __cplusplus
}
#endif
