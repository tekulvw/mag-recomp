# Explicit 2.12 development build. The proven default remains retail v1.0.
set(MAG_RETAIL_TARGET "retail-v1.0" CACHE STRING "Retail build target")
set_property(CACHE MAG_RETAIL_TARGET PROPERTY STRINGS retail-v1.0 retail-v2.12)
option(MAG_V212_EXPERIMENTAL_BUILD "Permit the isolated unverified 2.12 native build" OFF)
option(MAG_V212_RENDER_ADAPTER_LAB
    "Lab only: admit the render frontend and its observer adapter on retail 2.12 to qualify its seams" OFF)
option(MAG_V212_POOL_CENSUS
    "Lab only: compile the retail 2.12 entity pool census (armed at run time by MAG_V212_POOL_CENSUS=<dir>)" OFF)
set(MAG_RETAIL_V212 FALSE)
if(NOT MAG_RETAIL_TARGET STREQUAL "retail-v1.0" AND NOT MAG_RETAIL_TARGET STREQUAL "retail-v2.12")
    message(FATAL_ERROR "MAG_RETAIL_TARGET must be retail-v1.0 or retail-v2.12")
endif()

# The portable 2.12 settings replace the installed HDD archive, which is separate
# from the disc root. Older SDKs accept the environment but cannot apply it.
function(mag_v212_require_hdd_overlay sdk)
    if(NOT MAG_RETAIL_V212)
        return()
    endif()
    set(_header "${sdk}/include/ps3emu/vfs_overlay.h")
    if(EXISTS "${_header}")
        file(STRINGS "${_header}" _capability
            REGEX "^#define[ \t]+PS3RECOMP_HDD0_OVERLAY_VERSION[ \t]+1([ \t]|$)")
    endif()
    if(NOT _capability)
        message(FATAL_ERROR "Retail 2.12 portable settings require reviewed SDK HDD file overlay version 1")
    endif()
endfunction()
if(MAG_V212_POOL_CENSUS AND NOT MAG_RETAIL_TARGET STREQUAL "retail-v2.12")
    message(FATAL_ERROR "MAG_V212_POOL_CENSUS applies only to MAG_RETAIL_TARGET=retail-v2.12")
endif()
if(MAG_V212_RENDER_ADAPTER_LAB AND NOT MAG_RETAIL_TARGET STREQUAL "retail-v2.12")
    message(FATAL_ERROR "MAG_V212_RENDER_ADAPTER_LAB applies only to MAG_RETAIL_TARGET=retail-v2.12")
endif()
# The stage-1 Main submission hook is a 2.12 lab seam (tools/v212_render_hooks.py, main-submission).
foreach(_switch MAG_RENDER_ADAPTER_MAIN_SUBMISSION MAG_RENDER_ADAPTER_MAIN_SUBMISSION_OWN
        MAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET)
    if(${_switch} AND NOT MAG_V212_RENDER_ADAPTER_LAB)
        message(FATAL_ERROR "${_switch} applies only to retail-v2.12 with MAG_V212_RENDER_ADAPTER_LAB=ON")
    endif()
endforeach()
if(MAG_RETAIL_TARGET STREQUAL "retail-v2.12")
    if(NOT MAG_V212_EXPERIMENTAL_BUILD)
        message(FATAL_ERROR
            "retail-v2.12 remains audit-only without MAG_V212_EXPERIMENTAL_BUILD=ON. "
            "Use tools/inventory.py and tools/lift.py --target retail-v2.12 for offline generation. "
            "Native acceptance is separate from the explicit experimental build.")
    endif()
    set(MAG_RETAIL_V212 TRUE)
    # Address-bound adapters stay rejected until a separately qualified 2.12 seam table exists.
    # MAG_VOICE is image-agnostic (HLE cellVoice handlers, no title addresses) and is accepted;
    # its push to talk needs MAG_GAME_CONTROLS. MAG_INPUT_RUST is image-agnostic. MAG_GAME_CONTROLS
    # has the 2.12 on-foot seam table (tools/v212_controls_hooks.py), checked by MagControls.cmake;
    # its keyboard and mouse capture is each host's own (macOS: with MAG Settings).
    # MAG_NATIVE_EDGEGEOM has the 2.12 module identity (edgegeom_runtime.cpp, qualified in
    # docs/render-frontend/behavior/edge-geometry-job-v212.md) and, linked, runs by default as on
    # v1.0 (MAG_NATIVE_EDGEGEOM=0 restores the lifted job).
    # The render frontend and its adapter have a 2.12 observer seam table (tools/v212_render_hooks.py,
    # docs/render-frontend/retail-v2.12.md) that is not yet confirmed in a game run. Only the explicit
    # lab option admits them, to qualify that table; the UI handoff has no 2.12 seams.
    set(_unported MAG_RENDER_ADAPTER_UI_HANDOFF)
    if(NOT MAG_V212_RENDER_ADAPTER_LAB)
        list(APPEND _unported MAG_RENDER_FRONTEND_RUST MAG_RENDER_FRONTEND_NATIVE MAG_RENDER_ADAPTER
            MAG_RENDER_ADAPTER_SHADOW_VIEW MAG_RENDER_ADAPTER_COHORT)
    endif()
    foreach(_switch IN LISTS _unported)
        if(${_switch})
            message(FATAL_ERROR "${_switch} is not ported to retail-v2.12")
        endif()
    endforeach()
    if(MAG_EXTENSIONS)
        message(FATAL_ERROR "MAG_EXTENSIONS are not ported to retail-v2.12")
    endif()
endif()
