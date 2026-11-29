# Retail2.12 PPU Coherent Reads Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans for this approved scoped implementation. Steps use checkbox syntax.

**Goal:** Make the exact2.12 engine's generated inline readers use reviewed SDK MFC ownership.

**Architecture:** Keep e019 generation and add an explicit, source-qualified header postpass. Bind semantic SDK sources separately from whole-runtime authority. A verified fresh-copy operation changes only header/provenance.

**Tech Stack:** Python tooling/provenance, C/C++ synthetic fixtures, existing SDK C ABI.

**Spec:** `docs/superpowers/specs/2026-11-28-v212-ppu-coherent-reads.md`

## Global Constraints

- Engine705a only; generator e019 and v1 defaults unchanged.
- Previously marked lines only; raw stores unchanged; quadword is one16-byte call.
- Default/version ownership preserved; no new marking, notification or guest writes.
- No root generation/build/SDK/cache/game mutations. Source PR only; releases manual.

## Review Focus

- Unknown, duplicated or moved header fragments reject before writing.
- New whole-SDK candidates can retain exact201 semantics without matching201HEAD.
- Old framework candidate authority remains independently valid.
- A marked raw quadword must not split into independent locked64-bit reads.
- Fresh-copy application must preserve every CPP byte and existing review.

## Tasks

- [x] Write failing transform/profile and native route tests in `tests/test_v212_ppu_coherent_reads.py`; add only public generic SDK ABI fixtures. Implement `tools/v212_ppu_coherent_reads.py` plus exact metadata profile; verify marked/unmarked/error routes and format tamper.
- [x] Write failing fresh-copy/provenance tests. Implement canonical review validation and `apply_profile(base, output, elf, profile)`, verifying all inputs before writes and changing only header/provenance.
- [x] Write failing generation/runtime integration tests. Add optional profile selection in `tools/lift.py`; validate the new key and runtime semantic capability in `tools/provenance.py`, preserving default paths and whole-runtime validation.
- [x] Add the actual MFC partial-publication regression against the published SDK, document the reproducible header-only recipe, and run only affected synthetic/source checks. Verify source guards privately. Publish a focused integration PR with exact commit and test evidence; no merge/adoption.
