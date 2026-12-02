# Local Game Inputs Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Accept local game files only and present the agreed personal-use description.

**Architecture:** Keep the identity catalog and verified private copies; delete its
remote provider and require a selected update directory at preparation entry points.
Share the description through installer presentation code and restate it in docs.

**Tech Stack:** Python standard library, unittest, Tkinter, Markdown.

**Spec:** `docs/superpowers/specs/2026-12-02-local-game-inputs.md`

## Global Constraints

- Local game files only; downloads of project source and build tools remain available.
- Preserve original inputs, existing caches, unrelated work and native indices.
- Keep v1.0 the default and 2.12 explicit and separate; local DLC support remains.
- No game files, native launches, deployment changes or releases.
- Use the freshly fetched 2.12 integration baseline for the user's existing 2.12 scope;
  current main was fetched and checked separately without merging unrelated changes.

## Review Focus

- Missing selection must fail even when all five cache blobs exist.
- Missing, wrong-size and corrupt local inputs must never invoke a network fallback.
- Cancellation and simultaneous local copies must preserve bounded verified cache behavior.
- CLI and GUI must reject omitted update folders before starting preparation.
- Existing local DLC, v1.0 defaults and build-tool acquisition must remain usable.

### Task 1: Enforce local acquisition and consistent presentation

**Files:** `installer/mag_installer/{game_updates,v212_prepare,gui,__main__,ux}.py`,
`installer/profiles/retail-v2.12-updates.json`, affected installer tests,
`README.md`, `installer/README.md`, `docs/retail-v2.12-preparation.md`.

**Interfaces:** Preserve `acquire_updates(..., local_dir=None)` with a clear
InstallerError for omitted inputs; remove test-only network provider arguments.
Keep preparation and GUI controller signatures, but reject absent folders early.

- [x] Add synthetic local-only/cache/missing-input tests and CLI/controller regressions.
- [x] Run the affected tests and observe failures caused by the current fallback.
- [x] Remove update HTTP transport/provider, require local selection, preserve identity checks.
- [x] Add the agreed description and local-only notices to GUI, CLI and READMEs.
- [x] Run the installer suite and public-tree/whitespace checks; review the complete diff.
- [ ] Commit only scoped files and open a focused PR into `codex/retail-v2.12`.
