# Local PKG Folder Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Import local PKGs, including game-data replacements, through a generic folder.

**Architecture:** A package-import module owns scanning, bounded extraction,
verified workspace payloads and final overlays. Build/recipe entry points pass
the folder; all desktop packages share the final overlay through package targets.

**Tech Stack:** Python standard library, existing pinned PKG extractor, unittest, Tkinter.

**Spec:** `docs/superpowers/specs/2026-12-02-local-package-folder.md`

## Global Constraints

- Local files only; v1.0 defaults and absent-option output stay unchanged.
- Preserve original base/PKGs and exact executable/recomp identities.
- Stage replacements only in the final private package; retain ordered receipts.
- No native game, account, server, SDK, release or arbitrary archive-import changes.

## Review Focus

- Two packages replacing the same data must have deterministic precedence and receipts.
- Traversal, case collisions, code payloads and wrong titles must fail before final output changes.
- Cancellation/source changes must never publish unverified imported payloads.
- Retry/update must bind the actual selected package bytes and preserve or remove selection explicitly.
- GUI/CLI/recipe routes must reach common staging; no-option and v1.0 behavior remain stable.

### Task 1: Package importer and shared staging

**Files:** new `installer/mag_installer/pkg_import.py`, synthetic tests,
`native_build.py`, `native_recipe.py`, `native_package_target.py`.

**Interfaces:** `scan(folder, token)` yields ordered source identities;
`prepare(config, workspace, token, events)` creates verified owned import data;
`load(config, workspace, base_files, token)` returns overlay files and metadata;
`stage(files, metadata, game, token, events=None)` applies atomic independent copies.

- [x] Add and run failing synthetic extraction/replacement/order/protection/cancellation tests.
- [x] Implement scanner, pinned bounded extraction, metadata checks and verified overlays.
- [x] Wire native configuration, precompile import and shared package staging; run affected tests.

### Task 2: Player entry points, continuity and documentation

**Files:** `player_build.py`, `gui.py`, `__main__.py`, `ux.py`, installer tests and README.

**Interfaces:** optional `package_folder` on player install/update/controller;
`--packages DIR` selects a folder and `--no-packages` explicitly removes selection.

- [x] Add failing CLI/controller/update-binding tests and implement folder propagation.
- [x] Add generic picker and accurate precedence/local-input instructions.
- [x] Run affected checks, installer suite, public-tree check and focused source review.
- [ ] Publish a focused PR into the 2.12 integration branch; releases remain manual.
