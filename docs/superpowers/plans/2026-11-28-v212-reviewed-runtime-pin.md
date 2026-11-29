# Reviewed 2.12 Runtime Pin Implementation Plan

> For agentic workers: implement inline using the existing approved task scope and focused synthetic checks.

**Goal:** Select the reviewed native runtime for each explicit retail target without changing legacy or generation pins.

**Architecture:** Central helpers in `prepare_inputs` select a closed runtime role and strict revision authority. The optional `runtime-v212` role names a full source commit without a tag. Normal 2.12 provenance and handoff use that exact role; explicit candidate manifests retain the independent legacy baseline, strict intersection, ancestry and current framework hash requirements.

**Tech stack:** Python standard library, Git, synthetic local repositories and unittest.

**Spec:** The coordinating task approves SDK commit `87525643fd37721d9ce0825b8c5a972547ddb4fb` for the optional native runtime role only. Adoption requires separate installer compatibility review.

## Constraints and review focus

- Keep `runtime` and the three legacy runtime allowlists at `e01945ed11bb63989066e0be9e711b4d33621013`.
- Keep SPU generation on legacy runtime e019, PPU/PACE generation on `lifter-ppu-v212` e019, and firmware lifting on dfa7073.
- Reject unknown targets, missing selected roles, malformed commit pins, dirty source and mixed handoff authority.
- Keep tagged fetch validation unchanged; fetch the commit-only role explicitly and skip it in the default fetch.
- Retain candidate manifests' legacy strict baseline and ancestry checks, including exact current framework hashing.
- Do not edit installer, CMake, SDK, assets or the active integration workspace. No native builds, game runs or services.

## Task 1: Selection and fetch

- [x] Write and run failing target-matrix and local Git fetch tests.
- [x] Add `runtime_pin(framework, target=DEFAULT_TARGET)` returning `(role, pin)` and `strict_runtime_revisions(framework, target=DEFAULT_TARGET)` returning the authoritative revision set.
- [x] Add the exact optional, commit-only role and narrow fetch validation; test cold/warm fetch, missing local commit, dirty source, unknown role and existing tagged behavior.

## Task 2: Runtime and transition authority

- [x] Write and run failing normal-runtime, candidate-policy and mixed-handoff tests.
- [x] Apply exact selected-role validation to normal 2.12 builds and probes.
- [x] Bind 2.12 handoff authority to its role, framework hash and clean source; recompute strict authority instead of trusting caller-supplied revision lists.
- [x] Keep candidate validation separate and demonstrate rejection after framework or legacy strict-policy changes.

## Task 3: Focused verification and publication

- [x] Run affected pin, provenance, probe, handoff and generation checks with synthetic data.
- [x] Run public-tree and diff checks, reconcile current main/integration and publish a focused PR into `codex/retail-v2.12`.
- [x] Report source head and results; do not merge or adopt before coordinator review and installer compatibility.

The authorized installer compatibility patch is included with unchanged patch
identity from `f76b633b119595e72869b16161ba9f6d15a0937a`. Final integration still
requires full CI, the coordinator's actual five-role kit smoke and root review.
