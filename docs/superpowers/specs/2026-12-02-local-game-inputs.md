# Local game inputs

The user selected local game files only, the agreed personal-use description,
and the same notice in the README. This implements that selected design.

> **MAG local preparation and research tool**
>
> Inspect supported MAG game files, verify update and DLC inputs, and build a
> separate installation for personal use. Preparation preserves your original
> files and records the inputs used. Research references document package
> provenance and version history.

Game-content preparation accepts only explicit local inputs. Remove the update
download transport and bucket URL, require the update folder in GUI and CLI, and
retain strict identities, private caching, cancellation and separate outputs.
An existing cache cannot substitute for selecting the local input folder.
Missing or invalid local sources never cause a game-content network request.
Project-source and build-tool acquisition remain available and are described
separately. Existing local DLC recipes remain supported. No new digital input
profile, acquisition provider, research UI, runtime change or release is in scope.

Display the description in the installer and restate it in both repository and
installer READMEs. Keep v1.0 the default and 2.12 explicit and separate.
