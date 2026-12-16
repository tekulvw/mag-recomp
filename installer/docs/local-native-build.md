# Developer native builds

The wizard's **Build MAG** supplies its configuration internally. For troubleshooting, the same
build can run against tools you already have:

```sh
python3 -m mag_installer native-preflight --config local-build.json --output /path/to/new-workspace
python3 -m mag_installer native-build --config local-build.json --output /path/to/new-workspace
```

`native-build` copies the source tree and your inputs into a new private workspace, clones each
ps3recomp checkout to its pinned path inside it, and runs the [BUILDING.md](../../BUILDING.md)
steps. It never launches the game.

## Configuration

Relative paths resolve beside the JSON file. Building runs the configured tools and source with
your permissions; use only ones you trust.

```json
{
  "schema_version": 1,
  "source_tree": "path/to/mag-recomp",
  "disc_root": "path/to/PS3_GAME",
  "eboot_elf": "path/to/PS3_GAME/USRDIR/EBOOT.elf",
  "engine_elf": "path/to/PS3_GAME/USRDIR/bin/mage_g.elf",
  "firmware": "path/to/firmware/libsre.prx",
  "python": "path/to/python3",
  "cmake": "path/to/cmake",
  "ninja": "path/to/ninja",
  "git": "path/to/git",
  "sdks": {
    "runtime":      {"path": "path/to/mag-recomp/local/ps3recomp-runtime", "revision": "<pinned commit>"},
    "lifter-spu":   {"path": "path/to/mag-recomp/local/ps3recomp-lifter-5244db9", "revision": "<pinned commit>"},
    "lifter-ppu":   {"path": "path/to/mag-recomp/local/ps3recomp-lifter-dfa7073", "revision": "<pinned commit>"},
    "spu-programs": {"path": "path/to/mag-recomp/local/ps3recomp-spu-programs", "revision": "<pinned commit>"}
  },
  "ffmpeg": {
    "include": "path/to/ffmpeg-9/include",
    "avcodec": "path/to/libavcodec.63.dylib",
    "avformat": "path/to/libavformat.63.dylib",
    "avutil": "path/to/libavutil.61.dylib",
    "swscale": "path/to/libswscale.10.dylib"
  },
  "jobs": 2
}
```

The `sdks` roles and commits must match the `ps3recomp` table in `profiles/framework.json`
exactly; `tools/fetch_ps3recomp.py` creates those checkouts. Each must be clean. The `lifter-ppu`
checkout must also hold the tags named by its `splice_after` pins (the dispatcher and CTR splices
read those commits by revision). `python` must be 3.11 or later with the modules from the runtime's
`requirements.txt`; preflight imports them.

Host differences:

- **Linux** (Ubuntu 24.04 or later, x86_64): add `"host": "linux-x86_64"` and
  `"linux_toolchain": {"cc": "/usr/bin/clang", "cxx": "/usr/bin/clang++"}`, and name the FFmpeg
  libraries `libavcodec.so.63`, `libavformat.so.63`, `libavutil.so.61` and `libswscale.so.10`.
  Preflight checks that every package in the installer's Ubuntu list is installed. The compiler
  paths are used as written, not resolved through links, because a clang driver picks C or C++
  from the name it is run as.
- **Windows**: replace `ffmpeg` with
  `"msvc": {"vcvars": ".../VC/Auxiliary/Build/vcvars64.bat", "clang_cl": ".../VC/Tools/Llvm/x64/bin/clang-cl.exe"}`.
  `ffmpeg` is optional there; it names the prebuilt's `include` directory and its `avcodec.lib`,
  `avformat.lib`, `avutil.lib` and `swscale.lib` import libraries. `sdl2` (optional, Windows
  only) names the official SDL2 development package's `cmake_dir` (holding `sdl2-config.cmake`),
  its x64 `dll` and its `license`; the build then reads controllers through SDL2
  (`-DPS3RECOMP_PAD_USE_SDL2=ON`), and without it through XInput. The output path must be ASCII
  and at most 100 characters.

`managed_prefix` (optional) names a directory of built dependencies, such as the installer's
managed prefix, which is passed as `CMAKE_PREFIX_PATH`. On Windows it also selects the
Vulkan backend, with the Vulkan headers from its `include` directory; without it, Windows builds
the D3D12 backend.

`jobs` is 1–64 (default 2); it sets `cmake --build --parallel` and `CMAKE_BUILD_PARALLEL_LEVEL` for the launcher and engine compiles only. The player installer writes the player's [compile job count](../README.md#compile-jobs). `cmake_args` accepts only `-DMAG_GENERATED_PPU_OPT=0|1|2`,
`-DMAG_X86_LEVEL=auto|v4|v3|baseline`, `-DMAG_VOICE=ON|OFF` and a numeric
`-DCMAKE_OSX_DEPLOYMENT_TARGET`. The player installer writes `cmake_args` only when `MAG_X86_LEVEL`
is set in its own environment (Windows and Linux), as a troubleshooting override of the x86-64 code
generation level, or when the player chose [voice chat](../README.md#voice-chat)
(`-DMAG_VOICE=ON`); otherwise it writes none.

`opus` (optional) is `{"root": "<Opus install prefix>"}`, a directory holding `include/opus/opus.h`
and `lib/libopus.a` (`lib/opus.lib` on Windows), passed to both configures as `-DMAG_OPUS_ROOT`.
Without it a `-DMAG_VOICE=ON` build looks for the system's Opus (pkg-config or `libopus-dev`; see
[voice-chat.md](../../docs/voice-chat.md)). The player installer writes it for a voice build: the
pinned static Opus it builds into `managed-tools/prefix-opus` (`managed_tools.opus_prefix`).

`build_cache` (optional) turns on the [build cache](../README.md#build-cache):
`{"root": "<installer cache>/build-cache", "ccache": "path/to/ccache", "base_dir": "<folder holding --output>"}`.
`root` must exist; `ccache` (optional; macOS and Linux) is the compiler launcher for every compile step; `base_dir` must be the
folder that holds the output, so that ccache passes paths below it relative to each build
directory and builds in different folders share results. Generation is then restored from, or
stored into, `root`. The player installer writes it unless `MAG_BUILD_CACHE=0` is set in its own
environment.

The player installer always writes `game_controls` (the pinned Rust `cargo` and `rustc` it
downloads, [native-controls.md](../../docs/native-controls.md) section 10), unless
`MAG_GAME_CONTROLS=0` is set in its own environment.

`v212_render_adapter_lab` (lab only, retail 2.12 only) builds the engine with the render frontend
and its observer adapter, to qualify the 2.12 seam table
([Lab build](../../docs/render-frontend/retail-v2.12.md#lab-build)). It is
`{"cargo": "...", "rustc": "..."}`, the pinned Rust toolchain, and needs
`"build_options": {"v212_render_adapter_lab": true}` with it; the packaged app records that option
as a lab build. On Windows it also needs `managed_prefix`, whose Vulkan headers the frontend uses.
With it the build:

- copies `crates/mag-render*` and `shaders/` into the workspace as well, and preflight checks the
  hook tools, CMake modules, bridges and crates it needs;
- prepares `generated/retail-v2.12/mage_g-render` with `tools/v212_render_hooks.py --candidate-seams`
  and the configuration, shadow-view, update-loop and cohort stages, on the controls lift when
  `game_controls` is set;
- fetches the adapter link crate's locked dependencies into the build's own Cargo home
  (`cargo fetch --locked`), then configures the engine from that lift with
  `-DMAG_V212_RENDER_ADAPTER_LAB=ON`, the frontend and adapter options and the toolchain
  (`MAG_RENDER_CARGO`, `MAG_RENDER_RUSTC`); Cargo builds offline;
- accepts the engine only if its receipt binds that lift, the hook tool's review and every frontend
  and adapter input of the source tree.

It refuses retail 1.0 and the UI handoff stage. With `game_controls` as well, it warns: the Rust
input library linked beside the adapter's is untested. Player builds set it only from a lab kit
(`installer/scripts/prepare_player_kit.py --v212-render-adapter-lab`) with
`MAG_V212_RENDER_ADAPTER_LAB=1` in the installer's environment; a release installer refuses it, and
a tagged release refuses a lab kit.

## Result

The workspace must stay at the chosen path: receipts record absolute paths. Completion means both
builds succeeded and their receipts match the ELF identities and the pinned runtime; it says
nothing about gameplay. Failed and cancelled work keeps its logs; choose a new destination for the
next attempt. Everything in the workspace is derived from your game files and must not be shared.
