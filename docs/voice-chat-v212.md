# Voice chat on retail 2.12

This page covers what in-match [voice chat](voice-chat.md) needs on the retail 2.12 target
([retail-v2.12-branch.md](retail-v2.12-branch.md)) and what changed from retail v1.0. The client
half (the MAG voice service in `src/voice/`, push to talk, the settings rows) is the same code on
both targets. The relay belongs to the game server (mag-recomp-server). Its 2.12 requirements are
below so that both halves agree.

The facts below are interface facts: library imports, message type numbers, wire layouts and the
relay group numbers the client sends. They were read from the two engines by comparing the v1.0
and 2.12 code paths that use them. Only identities (addresses, hashes, numbers) are recorded. No
game code or data is in this repository.

## What is the same as v1.0

- **The voice library.** The 2.12 engine imports the same thirteen cellVoice functions as v1.0
  (by NID). It builds the same port graph and drives it the same way: it reads the encoded output
  once a frame, polls the microphone port's signal-state attribute 11, writes talkers into
  sixteen talker slots, and checks a write against the port's frame size and free space. The MAG
  service binds no title address, so it answers 2.12 unchanged.
- **Recording starts and stops** at the same points: joining or leaving the game server, the
  game's own self-mute, and an open-mic start that the same engine flag as on v1.0 can block. There is one new
  caller. 2.12 asks once whether the microphone port answers, for a "headset present" flag in its
  replication. The service answers that call like any other port-info call.
- **The voice transport.** The game's network library code for voice through the server is the
  same in both engines, apart from addresses. The rest of that library differs only in register
  allocation and scheduling. So the wire forms in the server's relay specification
  (`docs/superpowers/specs/2026-11-25-voice-relay-design.md` in mag-recomp-server) still hold:
  - a group-addressed send on transport message 53 (or 54);
  - an address block: mask-byte count and flag, an optional little-endian base group, then the
    mask;
  - then a network-library message of type 47 with a ten-byte voice header: group low byte, media
    type, little-endian data length, little-endian sequence, two reserved bytes;
  - then at most 248 data bytes;
  - delivery to listeners as a client-app message carrying the talker's DME client index.
- **The codec bytes** are the service's Opus blocks, 37 bytes per 40 ms at the game's 7300 bit/s
  port rate. The game never reads them.
- **Talk channels** keep their wire values: 0 none, 1 squad, 2 platoon, 3 company, 4 platoon
  broadcast, 5 team broadcast, 6 proximity, 7 party. Squad is the default.

## What changed in 2.12

1. **The talk-channel message moved.** The one-byte channel selection is game message `0x0271` on
   2.12 (`0x0259` on v1.0), with the same body. The names "AcquireVoiceChannel" and
   "ReleaseVoiceChannel" appear in 2.12's message name lists at the freed numbers, but no message
   class or sender uses them. Nothing needs to handle them.
2. **Relay group numbers now allow three teams.** The client computes the group it transmits to
   from its talk channel, its team and its squad identifier, as on v1.0, but with new bases:

   | Channel | v1.0 group | 2.12 group |
   | --- | --- | --- |
   | Team broadcast | team (0, 1) | team (0, 1, 2) |
   | Company | 2 + team | 3 + team |
   | Platoon | 4 + squad / 4 | 6 + squad / 4 |
   | Platoon broadcast | 12 + squad / 4 | 18 + squad / 4 |
   | Squad | 20 + squad | 30 + squad |
   | (party, never relayed) | 52 to 82 | 78 to 125 |
   | Proximity (own copy) | 83 + DME client index | 126 + DME client index |
   | No group | 339 | 382 |

   So 2.12 has 3 team groups, 3 company groups, 12 platoon and 12 platoon-broadcast groups, 48
   squad groups, 48 party groups and 256 proximity groups. "Team" is the team value the server
   gives the character, and "squad" is the squad identifier the client holds (a platoon is four
   consecutive squads). Every frame still goes out twice: once to the channel's group and once to
   the talker's own proximity group.

## Server requirements (mag-recomp-server)

The client needs no other change. On a 2.12 world, the relay drops every 2.12 packet as
`not_allowed_group` until the server does the following:

- **Gameplay (`voice_routing`):** for a 2.12 world, compute listen and transmit sets with the 2.12
  bases above (team, 3 + team, 6 + platoon, 18 + platoon, 30 + squad). Use the same team value and
  squad identifier the server sends that client. Allow up to three teams and 48 squads. Keep the
  v1.0 numbering for v1.0 worlds. The role rules (who hears and may use each channel) are
  unchanged. The channel record decodes `0x0271`, which the 2.12 protocol table already maps.
- **DME relay:** for a 2.12 world, recognise 0 to 77 as the static tiers. Squad is 30 to 77
  (`squad` tier). Never serve party groups 78 to 125. The talker's own proximity group is
  126 + its DME client index, valid for groups 126 to 381. Transport messages 53 and 54, the
  address block, message type 47, the header, the 248-byte limit, the byte budget and the
  listener form are unchanged.
- **Switches:** a 2.12 deployment needs the same voice switches as v1.0 (`MAG_VOICE_RELAY=1` for
  the DME and `voice_routing` for gameplay). Without them, voice traffic is logged and dropped as
  on v1.0.

## Client switches on 2.12

The same as v1.0 ([voice-chat.md](voice-chat.md)). On 2.12 the installer offers **Voice chat:
Include** (`build --voice`, `MAG_VOICE=1`) on **Windows and macOS**. Such a build passes `-DMAG_VOICE=ON`
and the pinned Opus (`MAG_OPUS_ROOT`) to both 2.12 images. Only the engine links the service; the
launcher image gets the settings rows. The player then turns on **Voice chat: Push to talk** in MAG
Settings and holds K. Push to talk needs the 2.12 controls adapter, which the Windows and macOS
2.12 builds include unless `MAG_GAME_CONTROLS=0`; without it voice is receive-only. The macOS 2.12
build uses the v1.0 macOS voice path unchanged: SDL2 capture and playback, the AVFoundation
microphone request, and the app's microphone usage description (`NSMicrophoneUsageDescription`,
which every macOS package carries). Linux 2.12 builds still refuse voice: `install` and the 2.12
recipe stop with "offered on Windows and macOS only".
With voice not chosen, a 2.12 build, its outputs and its receipts are unchanged.

## Not yet confirmed

- A two-client game run on 2.12 (Windows, and a macOS client) with the server changes above. It should show: a
  talker's packets reaching the DME on 2.12 groups, a listener's `write` events and
  `samples_played` in the voice trace, and the talk indicators.
- Groups 256 and above (proximity for DME client index 130 and above) carry only their low byte in
  the voice header. This matters only once proximity chat exists.
