#!/usr/bin/env python3
"""Real-GPU Metal check of the native scene V6 occlusion queries (macOS only).

Builds crates/mag-render-native/tests/native/test_metal_occlusion_gpu.m with the
frontend's own native sources and runs it headless on the system default Metal
device: a synthetic host owner, authored quads in an 8x8 target, and exact
slot-ordered sample counts taken after each terminal event, once with the
ordinary encoding and once with the opt-in chunked reserved encoding. No SDK owner,
window, game data or presentation. Not part of CI, like the other GPU checks.
"""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "crates/mag-render-native/native"
FIXTURE = ROOT / "crates/mag-render-native/tests/native/test_metal_occlusion_gpu.m"
C_SOURCES = ["mag_render_native.c", "mag_render_scene_validate.c", "mag_render_stencil_validate.c",
             "mag_render_image_validate.c", "mag_render_raster_validate.c", "mag_render_sampler_validate.c",
             "mag_render_sampler_registry.c"]


def run(command, env=None):
    result = subprocess.run([str(c) for c in command], capture_output=True, text=True, timeout=300, env=env)
    if result.returncode:
        raise RuntimeError(f"{Path(str(command[0])).name} exited {result.returncode}:\n{result.stdout}{result.stderr}")
    return result.stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "build/metal-occlusion")
    parser.add_argument("--compiler", default="clang")
    args = parser.parse_args()
    if sys.platform != "darwin":
        raise SystemExit("the Metal occlusion check needs macOS")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    objects = []
    for name in C_SOURCES:
        obj = args.output_dir / (name + ".o")
        run([args.compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", "-DMAG_RENDER_NATIVE_METAL",
             f"-I{NATIVE}", "-c", NATIVE / name, "-o", obj])
        objects.append(obj)
    binary = args.output_dir / "metal_occlusion"
    run([args.compiler, "-fobjc-arc", "-Wall", "-Wextra", "-Werror", "-DMAG_RENDER_NATIVE_METAL", f"-I{NATIVE}",
         FIXTURE, NATIVE / "mag_render_metal.m", *objects, "-framework", "Metal", "-framework", "Foundation",
         "-o", binary])
    print(run([binary]), end="")
    # Again with the opt-in chunked reserved encoding: one command buffer per
    # pass, so no query may leave its pass's encoder.
    chunked = {**os.environ, "MAG_RENDER_MAIN_CHUNKED_COMMIT": "1", "MAG_RENDER_MAIN_CHUNKS": "2"}
    print(run([binary], env=chunked), end="")


if __name__ == "__main__":
    main()
