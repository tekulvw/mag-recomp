# Owned Windows 2.12 session implementation plan

> For agentic workers: use superpowers:executing-plans inline. The user approved autonomous 2.12 source preparation and requires startup, inputs, observation and cleanup to be verified before runtime use. The cancelled scratch work must not resume.

**Goal:** Prepare and verify a dedicated Windows 2.12 functional-test path, then use it for native character creation and saved-character login.

**Architecture:** Reuse normal package/recipe validation and the packaged supervisor. A small native Windows controller owns one Job Object, exact child handles, explicit foreground input, owned-window capture and bounded cleanup. It has no legacy driver or navigation dependency.

**Tech stack:** Python standard library, Windows C++ APIs, existing native package validators and Windows CI with invented fixtures.

**Spec:** `docs/superpowers/specs/2026-12-01-v212-windows-session-design.md`.

## Constraints

- Default v1 target/pins and player behavior remain unchanged; tools are opt-in.
- No original assets, generated game sources, logs or native captures in public Git.
- No game launch before all four path capabilities have Windows fixture evidence.
- Preserve existing processes, sessions, accounts, source indices and cancelled evidence.
- Normal close first; fallback cleanup addresses only the created owned Job Object.
- No sampler, FPS claim, guest memory edit, v1 menu route or automatic navigation.
- Shared Windows tooling is read-only; use an independent owned startup action.
- Server chat retains all server/admin actions and supplies a fresh readiness window.
- Source PRs target the 2.12 integration branch; releases are manual.

## Review focus

A replaced PID, unrelated same-name process, focus loss, a changed package, startup failure or deadline must never select another session or produce a success claim.

## Tasks

- [x] Add source-only 2.12 session preparation using normal recipe/package validation; reject mixed images/pins, changed packaged bytes and non-2.12 inputs. Record readiness as unverified.
- [x] Add native Windows job ownership and a synthetic supervisor/engine fixture; verify exact paths, ancestry/job membership and deadline/normal cleanup.
- [ ] Add explicit bounded keyboard input and owned-window BMP capture; verify focus pause, neutral release and actual window evidence with fixtures.
- [ ] Add independent task/action preparation and verify its startup/cleanup with synthetic programs. Never call the historical game driver.
- [ ] Run affected portable and Windows checks; publish the focused source PR with remaining native acceptance explicit.
- [ ] Only after those checks, obtain a fresh bounded owned Windows/server window and test create, normal exit and same-character login. Preserve the original installation and private evidence.
