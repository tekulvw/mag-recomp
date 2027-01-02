# Career statistics service (retail 2.12)

Retail 2.12 fills its STATS page and the medals and ribbons page from a web service that the game
server names after the sign-in. The engine's own HTTPS client speaks only a protocol version that
no current server accepts, so with today's servers the pages have no data. With this service
switched on, MAG sends the engine's finished requests over the computer's own HTTPS (the transport
the account portal uses) and hands the replies back to the engine, which reads them as always.

It is **off by default** and then changes nothing: no engine function is replaced. It opens no
listening port and changes no game file.

| Environment | Meaning |
| --- | --- |
| `MAG_V212_STATS_SERVICE=1` | Switches the service on. Any other value, or none, leaves it off. |
| `MAG_LAB_STATS_HOST=name[:port]` | Test servers only: the host to use in place of the player's game server. HTTPS, the certificate check and every other rule stay the same. An invalid value switches the service off; it never falls back. |

Neither is a player setting, and no server message can set either.

## What a server announces

Exactly `https://mag-stats.invalid:443/svo/`. The name is reserved and never resolves, so it only
means "use the statistics service of the server this player chose". MAG takes over connections to
that name and no other; a server that announces any other address, or none, gets the engine's
original behaviour. The port and the final slash are required by the engine. With the service on,
the engine never looks the reserved name up itself (some networks answer for names that do not
exist): when the player's server cannot be used, or the scheme or port differs, the connection fails.

## Where requests go

To the game server in the player's own settings (`MAG_SERVER_ADDRESS`), port 443, decided in one
place (`resolve_target` in `src/mag_stats_service.cpp`). It must be a full host name: an IP address
or a one-word name cannot carry a publicly trusted certificate, and the service then stays off. The
certificate must be trusted by the computer and valid for that name. Redirects are refused.

## What is sent

Each request is built from scratch out of this table. Nothing else the engine adds (other fields,
names, signatures, its own headers and cookies) leaves the computer. Every field is a whole number,
and a request with a missing or repeated field, or for another path, is refused.

| Request (after `/svo/`) | Fields |
| --- | --- |
| `POST account/SP_Login_Submit_MAG.do` | none; the body is the sign-in ticket, at most 4096 bytes |
| `GET account/Account_Logout.do` | none |
| `GET stats/Stats_CareerStatsByID.do`, `Stats_MonthlyStatsByID.do`, `Stats_WeeklyStatsByID.do` | `PlayerID`, `gameMode` |
| `GET stats/Stats_ClanStatsByID.do` | `clanID`, `gameMode` |
| `GET stats/Stats_BinaryStatsDownload_Submit.do` | `accountID`, `gameMode`, `blobType` |

The session is one cookie from the sign-in's reply; a reply with none or with several is an error.
MAG keeps it, and the ticket of that sign-in, in memory only, for that server only, and forgets both
at a sign-out, a new sign-in or another server, also when that sign-out or sign-in never reached the
server. The engine never sees the cookie. Only `401` means "not signed in" (the session lasts an
hour at most): MAG then signs in once more with the same ticket and repeats the request once. If the
repeat is not answered with `200`, it does not try again until the game itself signs in.

## Limits and failures

One worker thread sends the requests in order; the game's threads only hand over and pick up bytes
and never wait for the network. A request may take 15 seconds in all, however slowly the server
answers (on Linux, the system's name lookup can add to that), and the game's wait ends after 25.
Replies are limited to 64 KiB (16 KiB for the sign-in and sign-out). When the server cannot be
reached, everything already waiting fails with that one attempt. To the game any failure is a
failed connection, which the pages show as they do without the service. At exit MAG waits at most
half a second for a request in progress.

## The log

One line per request in the engine's log, with no field values, ticket, cookie or server name:

```
[mag-stats] on
[mag-stats] #1 at=42.1s POST account/SP_Login_Submit_MAG.do status=200 ms=180 bytes=412
[mag-stats] #2 at=42.3s GET stats/Stats_CareerStatsByID.do status=200 ms=95 bytes=18230
```

`at` is the time since the service's first use, and `(again)` marks a repeat after a `401`.
`status=0` comes with `error=` and one of: name not found, cannot connect, certificate refused,
secure connection failed, timed out, connection lost, reply too large, invalid reply, other.
`refused ...` says why MAG itself turned a request or reply down, and `off: <why>` appears once when
the server address cannot be used.

## Code and tests

- `src/mag_stats_service.cpp`: the rules above; knows nothing of guest memory.
- `src/v212_stats_hooks.cpp`: the engine side. It replaces six entry points of the engine's HTTP
  library, which are reached only through their descriptors. Their identities are in
  `profiles/retail-v2.12-engine-network.json` (`stats_service`), and `tools/v212_engine_profile.py`
  checks them against the engine at build time. On an unexpected engine the service stays off.
- `tests/test_stats_service.py`: both parts with made-up data, and real TLS against a local server
  (on Linux), including bad certificates, redirects, stalled, dripped and oversized replies and a
  process exit during a request. It prints whether the thread sanitizer ran, which Linux CI requires.
