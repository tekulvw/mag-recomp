cmake_minimum_required(VERSION 3.20)
include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagRetailTarget.cmake")
project(MagRecomp
    VERSION 0.1.0
    LANGUAGES C CXX
    DESCRIPTION "Recompiled PS3 game project (ps3recomp)"
)

# Working data (inputs, generated sources, per-machine profiles) and an optional SDK pin overlay
# live in the workspace, which defaults to this source tree. Build extensions are listed in
# MAG_EXTENSIONS (cmake/MagExtensions.cmake).
set(MAG_WORKSPACE "${CMAKE_CURRENT_SOURCE_DIR}" CACHE PATH "Directory holding working data and per-machine profiles")
get_filename_component(MAG_WORKSPACE "${MAG_WORKSPACE}" ABSOLUTE)
set(MAG_TOOL_ENV "${CMAKE_COMMAND}" -E env "MAG_WORKSPACE=${MAG_WORKSPACE}")
set(MAG_FRAMEWORK_FILE "${CMAKE_CURRENT_SOURCE_DIR}/profiles/framework.json")
if(NOT MAG_WORKSPACE STREQUAL CMAKE_CURRENT_SOURCE_DIR AND EXISTS "${MAG_WORKSPACE}/profiles/framework.json")
    set(MAG_FRAMEWORK_FILE "${MAG_WORKSPACE}/profiles/framework.json")
endif()
if(NOT MAG_RETAIL_V212)
    include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagExtensions.cmake")
    include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagInput.cmake")
    include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagControls.cmake")
    include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagRender.cmake")
    include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagX86Level.cmake")
    include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagNativeEdgeGeom.cmake")
    include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagVoice.cmake")
else()
    include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagX86Level.cmake")
    # Image-agnostic opt-in services and the 2.12-qualified controls adapter only
    # (docs/retail-v2.12-branch.md, "Ported extensions").
    include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagInput.cmake")
    include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagControls.cmake")
    include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagVoice.cmake")
    # The Edge geometry job's 2.12 module identity is qualified (docs/native-edgegeom.md).
    include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagNativeEdgeGeom.cmake")
    # The render frontend: options only, refused on 2.12 unless MAG_V212_RENDER_ADAPTER_LAB
    # (cmake/MagRetailTarget.cmake, docs/render-frontend/retail-v2.12.md).
    include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagRender.cmake")
endif()

# ---------------------------------------------------------------------------
# Standards
# ---------------------------------------------------------------------------
set(CMAKE_C_STANDARD 17)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

set(MAG_IMAGE "EBOOT" CACHE STRING "Retail image to build: EBOOT launcher or mage_g engine")
set_property(CACHE MAG_IMAGE PROPERTY STRINGS EBOOT mage_g)
if(NOT MAG_IMAGE STREQUAL "EBOOT" AND NOT MAG_IMAGE STREQUAL "mage_g")
    message(FATAL_ERROR "MAG_IMAGE must be EBOOT or mage_g")
endif()
set(MAG_FIRMWARE_DIR "" CACHE PATH "Audited queue firmware lift directory")

# Prefer Ninja if available
if(NOT CMAKE_GENERATOR MATCHES "Ninja" AND NOT DEFINED ENV{CMAKE_GENERATOR})
    message(STATUS "Tip: use -G Ninja for faster builds")
endif()

# ---------------------------------------------------------------------------
# The two directories this project is built from
# ---------------------------------------------------------------------------
# PS3RECOMP_DIR is the toolkit checkout: include/, runtime/, libs/, tools/.
# RECOMP_DIR is where the lifter's output for THIS game lives. They are
# separate on purpose -- a port keeps its generated code in its own tree and
# points at whatever toolkit checkout it is building against:
#
#   cmake -B build -G Ninja \
#         -DPS3RECOMP_DIR=/path/to/ps3recomp \
#         -DRECOMP_DIR=/path/to/my_game/recompiled
#
if(NOT DEFINED PS3RECOMP_DIR)
    # Default: this project is still sitting inside ps3recomp/templates/project/
    get_filename_component(PS3RECOMP_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../../" ABSOLUTE)
endif()
get_filename_component(PS3RECOMP_DIR "${PS3RECOMP_DIR}" ABSOLUTE)

set(RECOMP_DIR "${CMAKE_CURRENT_SOURCE_DIR}/recompiled" CACHE PATH
    "Directory holding the lifter's output: ppu_recomp.h and the lifted sources")
get_filename_component(RECOMP_DIR "${RECOMP_DIR}" ABSOLUTE)

message(STATUS "ps3recomp SDK:   ${PS3RECOMP_DIR}")
message(STATUS "Lifted output:   ${RECOMP_DIR}")

if(NOT EXISTS "${RECOMP_DIR}/ppu_recomp.h")
    message(FATAL_ERROR
        "No ppu_recomp.h in ${RECOMP_DIR}.\n"
        "That header and the lifted sources beside it are what "
        "tools/ppu_lifter.py writes. Run the lifter, drop its output there, "
        "or point -DRECOMP_DIR= at wherever it already is.")
endif()

# The lifted translation units. A game's lift is hundreds of generated files,
# so they are globbed rather than listed; re-run CMake after a fresh lift.
file(GLOB RECOMP_SOURCES CONFIGURE_DEPENDS
    "${RECOMP_DIR}/*.c"
    "${RECOMP_DIR}/*.cpp"
)
if(NOT RECOMP_SOURCES)
    message(FATAL_ERROR
        "${RECOMP_DIR} has a ppu_recomp.h but no .c or .cpp beside it. The "
        "lifted functions and the function table live in those; without them "
        "there is nothing to run.")
endif()
list(LENGTH RECOMP_SOURCES RECOMP_SOURCE_COUNT)
message(STATUS "Lifted sources:  ${RECOMP_SOURCE_COUNT} file(s)")

if(MAG_RETAIL_V212)
    set(SPU_DIR "${MAG_WORKSPACE}/generated/retail-v2.12/spu-original" CACHE PATH
        "Checked original-code 2.12 SPU preparation directory")
else()
    set(SPU_DIR "${CMAKE_CURRENT_SOURCE_DIR}/spu" CACHE PATH
        "Directory holding the lifted SPU images (<SPU_DIR>/<image>/spu_recomp.c)")
endif()
option(PORT_ENABLE_SPU "Compile and register the title's lifted SPU images" ON)

# Fail before compiling if the selected executable and lifted sources disagree.
find_package(Python3 3.11 COMPONENTS Interpreter REQUIRED)
set(MAG_RUNTIME_CANDIDATE_MANIFEST "" CACHE FILEPATH
    "Explicit experimental SDK revision/tree manifest; leaves normal framework pins unchanged")
set(MAG_RUNTIME_CANDIDATE_ARGS "")
if(MAG_RUNTIME_CANDIDATE_MANIFEST)
    if(NOT MAG_RENDER_FRONTEND_RUST AND NOT MAG_RETAIL_V212)
        message(FATAL_ERROR "A candidate SDK requires an explicit non-default Rust frontend or experimental 2.12 build")
    endif()
    list(APPEND MAG_RUNTIME_CANDIDATE_ARGS --runtime-candidate "${MAG_RUNTIME_CANDIDATE_MANIFEST}")
endif()
if(MAG_RUNTIME_CANDIDATE_MANIFEST OR MAG_RETAIL_V212)
    execute_process(
        COMMAND ${MAG_TOOL_ENV} "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tools/provenance.py"
            --validate-runtime --target "${MAG_RETAIL_TARGET}" --image "${MAG_IMAGE}" --sdk "${PS3RECOMP_DIR}" --recomp "${RECOMP_DIR}" ${MAG_RUNTIME_CANDIDATE_ARGS}
        RESULT_VARIABLE MAG_RUNTIME_CANDIDATE_RESULT ERROR_VARIABLE MAG_RUNTIME_CANDIDATE_ERROR)
    if(NOT MAG_RUNTIME_CANDIDATE_RESULT EQUAL 0)
        message(FATAL_ERROR "Runtime SDK validation failed: ${MAG_RUNTIME_CANDIDATE_ERROR}")
    endif()
endif()
set(MAG_MODULE_VALIDATION_ARGS "")
if(MAG_FIRMWARE_DIR)
    list(APPEND MAG_MODULE_VALIDATION_ARGS --firmware "${MAG_FIRMWARE_DIR}")
endif()
if(PORT_ENABLE_SPU AND MAG_RETAIL_V212)
    list(APPEND MAG_MODULE_VALIDATION_ARGS --spu "${SPU_DIR}")
elseif(PORT_ENABLE_SPU)
    file(GLOB MAG_VALIDATED_SPU_SOURCES "${SPU_DIR}/*/spu_recomp.c")
    if(MAG_VALIDATED_SPU_SOURCES)
        list(APPEND MAG_MODULE_VALIDATION_ARGS --spu "${SPU_DIR}")
    endif()
endif()
execute_process(
    COMMAND ${MAG_TOOL_ENV} "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tools/provenance.py"
            --validate-image --target "${MAG_RETAIL_TARGET}" --image "${MAG_IMAGE}" --recomp "${RECOMP_DIR}" ${MAG_MODULE_VALIDATION_ARGS}
    RESULT_VARIABLE MAG_IMAGE_VALIDATION_RESULT
    ERROR_VARIABLE MAG_IMAGE_VALIDATION_ERROR)
if(NOT MAG_IMAGE_VALIDATION_RESULT EQUAL 0)
    message(FATAL_ERROR "Selected image/lift validation failed: ${MAG_IMAGE_VALIDATION_ERROR}")
endif()
message(STATUS "Retail image:   ${MAG_IMAGE}")

# ---------------------------------------------------------------------------
# ps3recomp runtime library
# ---------------------------------------------------------------------------
# Built from source as a subdirectory rather than imported as a prebuilt
# archive. A static library carries none of its own link requirements, so an
# imported one arrives without SDL2, pthreads, the Metal frameworks or the
# Winsock/XInput imports -- the link then fails on every platform for a
# different reason. add_subdirectory hands all of that over with the target.
#
# The x86-64 code generation level (cmake/MagX86Level.cmake) is chosen first: its options reach
# every C and C++ unit of the runtime and of the game executable alike.
mag_x86_level_apply()
# Windows clang-cl: no thread-local access guards in C units (cmake/MagWindowsCTls.cmake).
include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagWindowsCTls.cmake")
mag_windows_c_tls_apply()
include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagLinuxRuntime.cmake")
include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagRuntimeOptions.cmake")
add_subdirectory("${PS3RECOMP_DIR}" "${CMAKE_BINARY_DIR}/ps3recomp_sdk"
                 EXCLUDE_FROM_ALL)
if(WIN32)
    include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagWin32Posix.cmake")
    mag_win32_posix_runtime("${PS3RECOMP_DIR}")
elseif(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagLinuxCompat.cmake")
    mag_linux_compat_runtime("${PS3RECOMP_DIR}")
endif()

# ---------------------------------------------------------------------------
# The HLE NID table
# ---------------------------------------------------------------------------
# Maps each firmware import NID onto the handler in the runtime that answers
# it. A port may keep a hand-curated one beside its lift; otherwise generate
# the canonical every-module table, which is what the toolkit's own boot
# harness uses.
if(EXISTS "${RECOMP_DIR}/ppu_hle_nids.cpp")
    set(HLE_NID_TABLE "${RECOMP_DIR}/ppu_hle_nids.cpp")
    message(STATUS "HLE NID table:   ${HLE_NID_TABLE}")
else()
    find_package(Python3 COMPONENTS Interpreter REQUIRED)
    set(HLE_NID_TABLE "${CMAKE_CURRENT_BINARY_DIR}/ppu_hle_nids.cpp")
    file(GLOB_RECURSE HLE_NID_INPUTS CONFIGURE_DEPENDS "${PS3RECOMP_DIR}/libs/*.c")
    add_custom_command(
        OUTPUT "${HLE_NID_TABLE}"
        COMMAND "${Python3_EXECUTABLE}"
                "${PS3RECOMP_DIR}/tools/gen_hle_nids.py"
                --out "${HLE_NID_TABLE}" --all
        DEPENDS "${PS3RECOMP_DIR}/tools/gen_hle_nids.py"
                "${PS3RECOMP_DIR}/tools/nid_database.py" ${HLE_NID_INPUTS}
        COMMENT "Generating the HLE NID -> handler table")
    message(STATUS "HLE NID table:   generated (every module)")
endif()

# ---------------------------------------------------------------------------
# The game executable
# ---------------------------------------------------------------------------
# The PPU boot scaffold is compiled here rather than taken from the runtime
# library: every one of these files #includes the lifter's per-game
# ppu_recomp.h, so they can only be built against a particular lift.
set(PS3RECOMP_SCAFFOLD
    "${PS3RECOMP_DIR}/runtime/ppu/ppu_loader.cpp"
    "${PS3RECOMP_DIR}/runtime/ppu/ppu_hle.cpp"
    "${PS3RECOMP_DIR}/runtime/ppu/ppu_fs.cpp"
    "${PS3RECOMP_DIR}/runtime/ppu/ppu_sysprx.cpp"
)

# ---------------------------------------------------------------------------
# Lifted SPU images (optional)
# ---------------------------------------------------------------------------
# A title that runs SPU work gets its images lifted into <SPU_DIR>/<image>/ by
# tools/spu_lifter.py, with a registration TU generated by
# tools/build_spu_workloads.py. cellSpurs dispatches them by content
# fingerprint, so the generated table is keyed to the images THIS build ships:
# a table generated from another release registers signatures that can never
# match, which is worse than shipping none. Both the table and the job-module
# registry self-register from constructors and are therefore optional -- a tree
# that has not lifted its SPU images yet configures and links without them.

set(SPU_SOURCES "")
if(PORT_ENABLE_SPU AND MAG_RETAIL_V212)
    execute_process(
        COMMAND ${MAG_TOOL_ENV} "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_spu_prepare.py"
            --check "${SPU_DIR}" --sources-out "${CMAKE_BINARY_DIR}/mag-v212-spu-sources.cmake"
        RESULT_VARIABLE MAG_V212_SPU_RESULT ERROR_VARIABLE MAG_V212_SPU_ERROR)
    if(NOT MAG_V212_SPU_RESULT EQUAL 0)
        message(FATAL_ERROR "2.12 original SPU preparation failed validation: ${MAG_V212_SPU_ERROR}")
    endif()
    include("${CMAKE_BINARY_DIR}/mag-v212-spu-sources.cmake")
    list(APPEND SPU_SOURCES ${MAG_V212_SPU_SOURCES} "${PS3RECOMP_DIR}/runtime/spu/spu_dispatch_mt.c")
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
        "${SPU_DIR}/provenance.json" "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-spu-programs.json")
elseif(PORT_ENABLE_SPU)
    file(GLOB SPU_LIFTED CONFIGURE_DEPENDS "${SPU_DIR}/*/spu_recomp.c")
    if(SPU_LIFTED)
        list(LENGTH SPU_LIFTED SPU_IMAGE_COUNT)
        message(STATUS "Lifted SPU:      ${SPU_IMAGE_COUNT} image(s)")
        # The musttail indirect-branch fast path. Excluded from the runtime
        # library on purpose (see the SDK root CMakeLists): it must be built
        # here, by clang, or the tail call degrades to a plain call and a guest
        # loop that branches indirectly walks the thread stack off its guard
        # page a few thousand iterations in.
        list(APPEND SPU_SOURCES ${SPU_LIFTED}
             "${PS3RECOMP_DIR}/runtime/spu/spu_dispatch_mt.c")
        # Generated beside the lift; each is present only once its generator
        # has been run, so each is included only if it is actually here.
        foreach(gen IN ITEMS spu_workloads.c engine_policy_workload.c jobmods_register.c jobmods_residency_register.c taskset_policy_bytes.c)
            if(EXISTS "${SPU_DIR}/${gen}")
                list(APPEND SPU_SOURCES "${SPU_DIR}/${gen}")
            else()
                message(STATUS "  (no ${gen} -- not registered)")
            endif()
        endforeach()
    else()
        message(STATUS "Lifted SPU:      none found in ${SPU_DIR}")
    endif()
    # Every embedded SPU program of the engine ELF: registered by the
    # automatic discovery lift (tools/spu_programs_lift.py) or listed in
    # profiles/retail-v1.0-spu-programs.json as handled by another path. A
    # program in neither fails here, before compiling, instead of being
    # dropped at dispatch with nothing waiting on it ever completing.
    if(MAG_IMAGE STREQUAL "mage_g")
        set(MAG_SPU_PROGRAMS_DIR "" CACHE PATH
            "Output of tools/spu_programs_lift.py (every embedded engine SPU program)")
        if(NOT MAG_SPU_PROGRAMS_DIR)
            message(FATAL_ERROR "MAG_SPU_PROGRAMS_DIR is required for mage_g: run tools/spu_programs_lift.py")
        endif()
        execute_process(
            COMMAND ${MAG_TOOL_ENV} "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tools/spu_programs_lift.py"
                    --check "${MAG_SPU_PROGRAMS_DIR}"
                    --sources-out "${CMAKE_BINARY_DIR}/mag-spu-program-sources.cmake"
            RESULT_VARIABLE MAG_SPU_PROGRAMS_RESULT
            OUTPUT_VARIABLE MAG_SPU_PROGRAMS_OUTPUT
            ERROR_VARIABLE MAG_SPU_PROGRAMS_ERROR)
        if(NOT MAG_SPU_PROGRAMS_RESULT EQUAL 0)
            message(FATAL_ERROR "Engine SPU program coverage check failed: ${MAG_SPU_PROGRAMS_ERROR}")
        endif()
        string(STRIP "${MAG_SPU_PROGRAMS_OUTPUT}" MAG_SPU_PROGRAMS_OUTPUT)
        message(STATUS "${MAG_SPU_PROGRAMS_OUTPUT}")
        # The checked directory's own files, not the paths recorded where it was lifted.
        include("${CMAKE_BINARY_DIR}/mag-spu-program-sources.cmake")
        list(APPEND SPU_SOURCES ${SPU_GENERATED_SOURCES})
        set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
            "${MAG_SPU_PROGRAMS_DIR}/inventory.json"
            "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v1.0-spu-programs.json"
            "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v1.0-spu-coverage.json")
    endif()
endif()

set(MAG_TITLE_SOURCES "")
if(MAG_RETAIL_V212)
    set(MAG_STUB_SOURCE src/v212_stubs.cpp)
else()
    set(MAG_STUB_SOURCE src/stubs.cpp)
    list(APPEND MAG_TITLE_SOURCES src/mag_jobio_selector.cpp src/mag_timer_gcm_pump_diagnostics.cpp)
endif()
set(MAG_FIRMWARE_SOURCES "")
if(MAG_FIRMWARE_DIR)
    file(GLOB MAG_FIRMWARE_SOURCES CONFIGURE_DEPENDS
        "${MAG_FIRMWARE_DIR}/*.cpp" "${MAG_FIRMWARE_DIR}/*.c")
    set(MAG_STUB_DEFINITIONS MAG_QUEUE_FIRMWARE)
    if(MAG_IMAGE STREQUAL "EBOOT" AND NOT MAG_RETAIL_V212)
        list(APPEND MAG_STUB_DEFINITIONS MAG_LAUNCHER_HOOKS)
    endif()
    set_source_files_properties(${MAG_STUB_SOURCE} PROPERTIES COMPILE_DEFINITIONS "${MAG_STUB_DEFINITIONS}")
    # clang-cl ignores -O0 (and would keep the Release /O2); MSVC spells it /Od.
    if(MSVC)
        set(MAG_FIRMWARE_OPTIONS "/Od;/w")
    else()
        set(MAG_FIRMWARE_OPTIONS "-O0;-w")
    endif()
    set_source_files_properties(${MAG_FIRMWARE_SOURCES} PROPERTIES
        INCLUDE_DIRECTORIES "${MAG_FIRMWARE_DIR};${PS3RECOMP_DIR}/runtime/prx"
        COMPILE_OPTIONS "${MAG_FIRMWARE_OPTIONS}")
endif()
add_executable(${PROJECT_NAME}
    src/main.cpp
    src/mag_runtime_defaults_early.cpp
    src/mag_extension.cpp
    src/game_cache_delete.cpp
    src/mag_session_monitor.cpp
    src/mag_session_network.cpp
    src/mag_session_host.cpp
    src/mag_display_info.cpp
    src/mag_stall_reporter.cpp
    src/mag_stall_probe.cpp
    ${MAG_TITLE_SOURCES}
    ${MAG_STUB_SOURCE}
    ${PS3RECOMP_SCAFFOLD}
    ${HLE_NID_TABLE}
    ${RECOMP_SOURCES}
    ${SPU_SOURCES}
    ${MAG_FIRMWARE_SOURCES}
)

if(MAG_RETAIL_V212)
    target_compile_definitions(${PROJECT_NAME} PRIVATE MAG_RETAIL_V212=1)
    file(STRINGS "${PS3RECOMP_DIR}/runtime/prx/prx_loader.h" MAG_V212_TYPED_PRX_API
        REGEX "^#define PRX_LOADED_EXPORT_LIMIT ")
    if(NOT MAG_V212_TYPED_PRX_API)
        message(FATAL_ERROR "2.12 original PACE linkage requires the typed loaded-library API from ps3recomp PR192; provide its explicit source-bound runtime candidate")
    endif()
    set(MAG_V212_PACE_DIR "${MAG_WORKSPACE}/generated/retail-v2.12/pace-native" CACHE PATH
        "Checked original 2.12 libpace preparation directory")
    execute_process(
        COMMAND ${MAG_TOOL_ENV} "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_pace_prepare.py"
            --check "${MAG_V212_PACE_DIR}" --sources-out "${CMAKE_BINARY_DIR}/mag-v212-pace-sources.cmake"
        RESULT_VARIABLE MAG_V212_PACE_RESULT ERROR_VARIABLE MAG_V212_PACE_ERROR)
    if(NOT MAG_V212_PACE_RESULT EQUAL 0)
        message(FATAL_ERROR "2.12 original libpace preparation rejected: ${MAG_V212_PACE_ERROR}")
    endif()
    include("${CMAKE_BINARY_DIR}/mag-v212-pace-sources.cmake")
    target_sources(${PROJECT_NAME} PRIVATE src/v212_pace.cpp ${MAG_V212_PACE_SOURCES})
    set_source_files_properties(src/v212_pace.cpp ${MAG_V212_PACE_SOURCES} PROPERTIES
        INCLUDE_DIRECTORIES "${MAG_V212_PACE_INCLUDE_DIRS};${PS3RECOMP_DIR}/runtime/prx")
    set_property(SOURCE src/v212_stubs.cpp APPEND PROPERTY COMPILE_DEFINITIONS MAG_V212_PACE_PREPARED=1)
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
        "${MAG_V212_PACE_DIR}/provenance.json"
        "${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_pace_prepare.py"
        "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-pace.json")
    list(APPEND MAG_RECEIPT_EXTRA
        "v212-pace-prepared=${MAG_V212_PACE_DIR}"
        "v212-pace-profile=${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-pace.json"
        "v212-pace-adapter=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_pace.cpp")
    set_property(TARGET ${PROJECT_NAME} APPEND PROPERTY LINK_DEPENDS
        "${MAG_V212_PACE_DIR}/provenance.json"
        "${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_pace_prepare.py"
        "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-pace.json")
    if(MAG_IMAGE STREQUAL "EBOOT")
        file(READ "${MAG_WORKSPACE}/profiles/retail-v2.12.json" MAG_V212_IMAGE_PROFILE)
        string(JSON MAG_V212_LAUNCHER_ELF GET "${MAG_V212_IMAGE_PROFILE}" images EBOOT elf)
        execute_process(
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_launcher_profile.py" "${MAG_V212_LAUNCHER_ELF}"
            RESULT_VARIABLE MAG_V212_LAUNCHER_RESULT OUTPUT_QUIET ERROR_VARIABLE MAG_V212_LAUNCHER_ERROR)
        if(NOT MAG_V212_LAUNCHER_RESULT EQUAL 0)
            message(FATAL_ERROR "2.12 launcher semantic profile rejected: ${MAG_V212_LAUNCHER_ERROR}")
        endif()
        target_sources(${PROJECT_NAME} PRIVATE src/v212_launcher_hooks.cpp)
        set_property(SOURCE src/v212_stubs.cpp APPEND PROPERTY COMPILE_DEFINITIONS MAG_V212_LAUNCHER=1)
        set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
            "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-launcher.json"
            "${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_launcher_profile.py")
        list(APPEND MAG_RECEIPT_EXTRA
            "v212-launcher-profile=${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-launcher.json"
            "v212-launcher-hooks=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_launcher_hooks.cpp"
            "v212-retail-handoff=${CMAKE_CURRENT_SOURCE_DIR}/src/retail_handoff.cpp")
    else()
        file(READ "${MAG_WORKSPACE}/profiles/retail-v2.12.json" MAG_V212_IMAGE_PROFILE)
        string(JSON MAG_V212_ENGINE_ELF GET "${MAG_V212_IMAGE_PROFILE}" images mage_g elf)
        execute_process(
            COMMAND "${Python3_EXECUTABLE}" -m tools.v212_engine_profile "${MAG_V212_ENGINE_ELF}"
            WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
            RESULT_VARIABLE MAG_V212_ENGINE_RESULT OUTPUT_QUIET ERROR_VARIABLE MAG_V212_ENGINE_ERROR)
        if(NOT MAG_V212_ENGINE_RESULT EQUAL 0)
            message(FATAL_ERROR "2.12 engine network profile rejected: ${MAG_V212_ENGINE_ERROR}")
        endif()
        target_sources(${PROJECT_NAME} PRIVATE src/v212_engine_hooks.cpp src/v212_movie_picture_hooks.cpp
            src/v212_frontend_trace.cpp)
        # The career statistics service (docs/stats-service.md); off unless MAG_V212_STATS_SERVICE=1.
        # Its HTTPS is the player portal's, which the player settings below link on every platform.
        target_sources(${PROJECT_NAME} PRIVATE src/v212_stats_hooks.cpp src/mag_stats_service.cpp)
        # A timer-table observer needs only this small TU and main's startup seam;
        # generated PPU compile definitions and source bodies remain unchanged.
        set(MAG_V212_WWS_FENCE_GUARD "${CMAKE_CURRENT_BINARY_DIR}/mag_v212_wws_fence_guards.h")
        execute_process(
            COMMAND "${Python3_EXECUTABLE}" -m tools.v212_wws_fence_profile
                "${MAG_V212_ENGINE_ELF}" --header "${MAG_V212_WWS_FENCE_GUARD}"
            WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
            RESULT_VARIABLE MAG_V212_WWS_FENCE_RESULT OUTPUT_QUIET ERROR_VARIABLE MAG_V212_WWS_FENCE_ERROR)
        if(NOT MAG_V212_WWS_FENCE_RESULT EQUAL 0)
            message(FATAL_ERROR "2.12 WWS fence observer source rejected: ${MAG_V212_WWS_FENCE_ERROR}")
        endif()
        target_sources(${PROJECT_NAME} PRIVATE src/v212_wws_fence_observer.cpp)
        set_property(SOURCE src/main.cpp APPEND PROPERTY COMPILE_DEFINITIONS MAG_V212_WWS_FENCE_OBSERVER=1)
        set_source_files_properties(src/v212_wws_fence_observer.cpp PROPERTIES
            INCLUDE_DIRECTORIES "${PS3RECOMP_DIR};${CMAKE_CURRENT_BINARY_DIR}")
        set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
            "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-wws-fence.json"
            "${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_wws_fence_profile.py")
        set_property(TARGET ${PROJECT_NAME} APPEND PROPERTY LINK_DEPENDS
            "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-wws-fence.json"
            "${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_wws_fence_profile.py")
        list(APPEND MAG_RECEIPT_EXTRA
            "v212-wws-fence-adapter=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_wws_fence_observer.cpp"
            "v212-wws-fence-header=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_wws_fence_observer.h"
            "v212-wws-fence-profile=${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-wws-fence.json"
            "v212-wws-fence-tool=${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_wws_fence_profile.py"
            "v212-wws-fence-guard=${MAG_V212_WWS_FENCE_GUARD}")
        # Query capability is optional: normal older SDKs compile the inert path.
        set(MAG_V212_GCM_REF_GUARD "${CMAKE_CURRENT_BINARY_DIR}/mag_v212_gcm_ref_guards.h")
        execute_process(
            COMMAND "${Python3_EXECUTABLE}" -m tools.v212_gcm_ref_profile
                "${MAG_V212_ENGINE_ELF}" --header "${MAG_V212_GCM_REF_GUARD}"
            WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
            RESULT_VARIABLE MAG_V212_GCM_REF_RESULT OUTPUT_QUIET ERROR_VARIABLE MAG_V212_GCM_REF_ERROR)
        if(NOT MAG_V212_GCM_REF_RESULT EQUAL 0)
            message(FATAL_ERROR "2.12 GCM reference observer source rejected: ${MAG_V212_GCM_REF_ERROR}")
        endif()
        target_sources(${PROJECT_NAME} PRIVATE src/v212_gcm_ref_observer.cpp)
        set_property(SOURCE src/main.cpp APPEND PROPERTY COMPILE_DEFINITIONS MAG_V212_GCM_REF_OBSERVER=1)
        set_source_files_properties(src/v212_gcm_ref_observer.cpp PROPERTIES
            INCLUDE_DIRECTORIES "${PS3RECOMP_DIR};${CMAKE_CURRENT_BINARY_DIR}")
        set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
            "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-gcm-ref.json"
            "${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_gcm_ref_profile.py")
        set_property(TARGET ${PROJECT_NAME} APPEND PROPERTY LINK_DEPENDS
            "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-gcm-ref.json"
            "${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_gcm_ref_profile.py")
        list(APPEND MAG_RECEIPT_EXTRA
            "v212-gcm-ref-adapter=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_gcm_ref_observer.cpp"
            "v212-gcm-ref-header=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_gcm_ref_observer.h"
            "v212-gcm-ref-profile=${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-gcm-ref.json"
            "v212-gcm-ref-tool=${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_gcm_ref_profile.py"
            "v212-gcm-ref-guard=${MAG_V212_GCM_REF_GUARD}")
        if(EXISTS "${PS3RECOMP_DIR}/libs/video/gcm_read_snapshot.h")
            list(APPEND MAG_RECEIPT_EXTRA
                "v212-gcm-ref-sdk-api=${PS3RECOMP_DIR}/libs/video/gcm_read_snapshot.h")
        endif()
        # Deferred recorder is inert without its explicit flag. Old SDKs still
        # compile the default-off adapter; requesting it requires the API receipt.
        set(MAG_V212_RENDERER_ATOMIC_GUARD "${CMAKE_CURRENT_BINARY_DIR}/mag_v212_renderer_atomic_guards.h")
        execute_process(
            COMMAND "${Python3_EXECUTABLE}" -m tools.v212_renderer_atomics
                "${MAG_V212_ENGINE_ELF}" --header "${MAG_V212_RENDERER_ATOMIC_GUARD}"
            WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
            RESULT_VARIABLE MAG_V212_RENDERER_ATOMIC_RESULT OUTPUT_QUIET ERROR_VARIABLE MAG_V212_RENDERER_ATOMIC_ERROR)
        if(NOT MAG_V212_RENDERER_ATOMIC_RESULT EQUAL 0)
            message(FATAL_ERROR "2.12 producer atomic source rejected: ${MAG_V212_RENDERER_ATOMIC_ERROR}")
        endif()
        target_sources(${PROJECT_NAME} PRIVATE src/v212_renderer_atomics.cpp)
        set_source_files_properties(src/v212_renderer_atomics.cpp PROPERTIES
            INCLUDE_DIRECTORIES "${PS3RECOMP_DIR};${CMAKE_CURRENT_BINARY_DIR}")
        set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
            "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-renderer-atomics.json"
            "${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_renderer_atomics.py")
        set_property(TARGET ${PROJECT_NAME} APPEND PROPERTY LINK_DEPENDS
            "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-renderer-atomics.json"
            "${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_renderer_atomics.py")
        list(APPEND MAG_RECEIPT_EXTRA
            "v212-renderer-atomics-adapter=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_renderer_atomics.cpp"
            "v212-renderer-atomics-header=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_renderer_atomics.h"
            "v212-renderer-atomics-profile=${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-renderer-atomics.json"
            "v212-renderer-atomics-tool=${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_renderer_atomics.py"
            "v212-renderer-atomics-guard=${MAG_V212_RENDERER_ATOMIC_GUARD}")
        if(EXISTS "${PS3RECOMP_DIR}/runtime/spu/spu_atomic_record.h")
            list(APPEND MAG_RECEIPT_EXTRA
                "v212-renderer-atomics-sdk-api=${PS3RECOMP_DIR}/runtime/spu/spu_atomic_record.h")
        endif()
        # The level check: one line, and a report, for a level that loaded without its ground
        # (src/v212_level_check.h). Read only, and bound to this exact engine image.
        set(MAG_V212_LEVEL_CHECK_PROFILE_HEADER "${CMAKE_CURRENT_BINARY_DIR}/mag_v212_level_check_profile.h")
        execute_process(
            COMMAND "${Python3_EXECUTABLE}" -m tools.v212_level_check_profile
                "${MAG_V212_ENGINE_ELF}" --header "${MAG_V212_LEVEL_CHECK_PROFILE_HEADER}"
            WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
            RESULT_VARIABLE MAG_V212_LEVEL_CHECK_RESULT OUTPUT_QUIET ERROR_VARIABLE MAG_V212_LEVEL_CHECK_ERROR)
        if(NOT MAG_V212_LEVEL_CHECK_RESULT EQUAL 0)
            message(FATAL_ERROR "2.12 level check profile rejected: ${MAG_V212_LEVEL_CHECK_ERROR}")
        endif()
        target_sources(${PROJECT_NAME} PRIVATE src/v212_level_check.cpp)
        set_property(SOURCE src/main.cpp APPEND PROPERTY COMPILE_DEFINITIONS MAG_V212_LEVEL_CHECK=1)
        mag_client_identity(MAG_CLIENT_VERSION MAG_CLIENT_COMMIT)
        set_source_files_properties(src/v212_level_check.cpp PROPERTIES
            INCLUDE_DIRECTORIES "${CMAKE_CURRENT_BINARY_DIR}"
            COMPILE_DEFINITIONS "MAG_CLIENT_VERSION=\"${MAG_CLIENT_VERSION}\";MAG_CLIENT_COMMIT=\"${MAG_CLIENT_COMMIT}\"")
        set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
            "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-level-check.json"
            "${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_level_check_profile.py")
        list(APPEND MAG_RECEIPT_EXTRA
            "v212-level-check-adapter=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_level_check.cpp"
            "v212-level-check-core=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_level_check.h"
            "v212-level-check-peek=${CMAKE_CURRENT_SOURCE_DIR}/src/mag_guest_peek.h"
            "v212-level-check-profile=${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-level-check.json"
            "v212-level-check-tool=${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_level_check_profile.py"
            "v212-level-check-guard=${MAG_V212_LEVEL_CHECK_PROFILE_HEADER}")
        # Lab-only entity pool census (docs/v212-pool-census.md). Off by default: without the
        # option this target, its sources and its receipt are unchanged.
        if(MAG_V212_POOL_CENSUS)
            set(MAG_V212_POOL_CENSUS_PROFILE_HEADER "${CMAKE_CURRENT_BINARY_DIR}/mag_v212_pool_census_profile.h")
            execute_process(
                COMMAND "${Python3_EXECUTABLE}" -m tools.v212_pool_census_profile
                    "${MAG_V212_ENGINE_ELF}" --header "${MAG_V212_POOL_CENSUS_PROFILE_HEADER}"
                WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
                RESULT_VARIABLE MAG_V212_POOL_CENSUS_RESULT OUTPUT_QUIET ERROR_VARIABLE MAG_V212_POOL_CENSUS_ERROR)
            if(NOT MAG_V212_POOL_CENSUS_RESULT EQUAL 0)
                message(FATAL_ERROR "2.12 pool census profile rejected: ${MAG_V212_POOL_CENSUS_ERROR}")
            endif()
            target_sources(${PROJECT_NAME} PRIVATE src/v212_pool_census.cpp)
            set_property(SOURCE src/main.cpp APPEND PROPERTY COMPILE_DEFINITIONS MAG_V212_POOL_CENSUS_OBSERVER=1)
            set_source_files_properties(src/v212_pool_census.cpp PROPERTIES
                INCLUDE_DIRECTORIES "${CMAKE_CURRENT_BINARY_DIR}")
            set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
                "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-pool-census.json"
                "${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_pool_census_profile.py")
            list(APPEND MAG_RECEIPT_EXTRA
                "v212-pool-census-adapter=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_pool_census.cpp"
                "v212-pool-census-core=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_pool_census_core.h"
                "v212-pool-census-profile=${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-pool-census.json"
                "v212-pool-census-tool=${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_pool_census_profile.py"
                "v212-pool-census-guard=${MAG_V212_POOL_CENSUS_PROFILE_HEADER}")
        endif()
        set_property(SOURCE src/v212_stubs.cpp src/main.cpp APPEND PROPERTY COMPILE_DEFINITIONS MAG_V212_ENGINE=1)
        set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
            "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-engine-network.json"
            "${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_engine_profile.py")
        set_property(TARGET ${PROJECT_NAME} APPEND PROPERTY LINK_DEPENDS
            "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-engine-network.json"
            "${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_engine_profile.py"
            "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-movie-picture.json"
            "${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_movie_picture_hooks.py")
        list(APPEND MAG_RECEIPT_EXTRA
            "v212-engine-network-profile=${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-engine-network.json"
            "v212-engine-network-hooks=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_engine_hooks.cpp"
            "v212-stats-hooks=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_stats_hooks.cpp"
            "v212-stats-service=${CMAKE_CURRENT_SOURCE_DIR}/src/mag_stats_service.cpp"
            "v212-movie-picture-profile=${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-movie-picture.json"
            "v212-movie-picture-tool=${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_movie_picture_hooks.py"
            "v212-movie-picture-adapter=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_movie_picture_hooks.cpp")
    endif()
    if(SPU_SOURCES)
        target_compile_definitions(${PROJECT_NAME} PRIVATE MAG_V212_SPU_PREPARED=1)
    endif()
else()
    set_source_files_properties(src/mag_timer_gcm_pump_diagnostics.cpp src/mag_jobio_selector.cpp PROPERTIES INCLUDE_DIRECTORIES "${PS3RECOMP_DIR}")
endif()

# Source-scoped includes avoid rebuilding untouched generated PPU units.
if(MAG_IMAGE STREQUAL "mage_g" AND NOT MAG_RETAIL_V212)
    # Give the exact SDK prepare body a private name so an opt-in MAG-only
    # wrapper can measure both screen arms without changing its arithmetic.
    set_property(SOURCE "${PS3RECOMP_DIR}/libs/video/rsx_vertex_compact.c"
        DIRECTORY "${PS3RECOMP_DIR}" APPEND PROPERTY COMPILE_DEFINITIONS
        rsx_vertex_fetch_plan_prepare=mag_sdk_vertex_fetch_plan_prepare)
    target_sources(${PROJECT_NAME} PRIVATE src/mag_sdk_prepare_screen.c)
    set_source_files_properties(src/mag_sdk_prepare_screen.c PROPERTIES
        INCLUDE_DIRECTORIES "${PS3RECOMP_DIR};${PS3RECOMP_DIR}/runtime")
    target_sources(${PROJECT_NAME} PRIVATE src/mag_jobio_capture.c src/mag_graphics_trace.cpp)
    set_source_files_properties(src/mag_jobio_capture.c src/mag_graphics_trace.cpp PROPERTIES INCLUDE_DIRECTORIES "${PS3RECOMP_DIR}/runtime;${PS3RECOMP_DIR}")
    foreach(_graphics_unit 000 004 005 007)
        set_property(SOURCE "${RECOMP_DIR}/ppu_recomp_${_graphics_unit}.cpp" APPEND PROPERTY INCLUDE_DIRECTORIES "${CMAKE_CURRENT_SOURCE_DIR}/src")
    endforeach()
endif()
# The frame-end job free (docs/frame-end-job-free.md), retail 2.12 only: tools/lift.py adds the
# calls to the lift. A lift made before it did still builds, with the original call and its freeze.
if(MAG_IMAGE STREQUAL "mage_g" AND MAG_RETAIL_V212)
    target_sources(${PROJECT_NAME} PRIVATE src/mag_frame_end_free.cpp)
    list(APPEND MAG_RECEIPT_EXTRA "frame-end-job-free=${CMAKE_CURRENT_SOURCE_DIR}/src/mag_frame_end_free.cpp")
    target_sources(${PROJECT_NAME} PRIVATE src/mag_anim_post_list_wait.cpp)
    list(APPEND MAG_RECEIPT_EXTRA "anim-post-list-wait=${CMAKE_CURRENT_SOURCE_DIR}/src/mag_anim_post_list_wait.cpp")
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${RECOMP_DIR}/provenance.json")
    file(READ "${RECOMP_DIR}/provenance.json" _mag_lift_record)
    target_sources(${PROJECT_NAME} PRIVATE src/v212_field_of_view.cpp)
    list(APPEND MAG_RECEIPT_EXTRA
        "v212-edge-smoothing=${CMAKE_CURRENT_SOURCE_DIR}/src/mag_edge_smoothing.h"
        "v212-fov-tool=${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_fov_hooks.py"
        "v212-fov-setting=${CMAKE_CURRENT_SOURCE_DIR}/src/mag_field_of_view.h"
        "v212-fov-map=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_field_of_view.h"
        "v212-fov-adapter=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_field_of_view.cpp")
    string(JSON _mag_fov_hooks ERROR_VARIABLE _mag_fov_missing GET "${_mag_lift_record}" v212_fov_hooks)
    if(_mag_fov_missing)
        message(WARNING "This engine lift lacks the field of view hook. Lift again to enable wider views.")
    else()
        set_property(SOURCE src/v212_field_of_view.cpp APPEND PROPERTY COMPILE_DEFINITIONS MAG_V212_FOV_SITE=1)
    endif()
    set(_mag_wide_host "")
    string(JSON _mag_wide_hooks ERROR_VARIABLE _mag_wide_missing GET "${_mag_lift_record}" v212_wide_hooks)
    if(NOT _mag_wide_missing AND NOT _mag_fov_missing)
        if(APPLE)
            set(_mag_wide_host metal)
        elseif(PS3RECOMP_RSX_VULKAN)
            if(WIN32 AND PS3RECOMP_NATIVE_OSK_WINDOWS)
                set(_mag_wide_host win32)
            elseif(CMAKE_SYSTEM_NAME STREQUAL "Linux" AND PS3RECOMP_NATIVE_OSK_SDL)
                set(_mag_wide_host sdl)
            endif()
        endif()
    endif()
    if(_mag_wide_host)
        target_sources(${PROJECT_NAME} PRIVATE src/v212_wide_view.cpp)
        target_compile_definitions(${PROJECT_NAME} PRIVATE MAG_V212_WIDE_VIEW=1)
        list(APPEND MAG_RECEIPT_EXTRA
            "v212-wide-tool=${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_wide_hooks.py"
            "v212-wide-header=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_wide_view.h"
            "v212-wide-adapter=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_wide_view.cpp")
        if(APPLE)
            list(APPEND MAG_RECEIPT_EXTRA
                "v212-wide-metal=${CMAKE_CURRENT_SOURCE_DIR}/src/player_settings_macos.m"
                "v212-wide-attach=${CMAKE_CURRENT_SOURCE_DIR}/src/player_settings_runtime.mm")
        else()
            # Forward the native keyboard's window registration, including
            # when the controls adapter also forwards it on Windows.
            set_property(SOURCE "${PS3RECOMP_DIR}/libs/misc/osk_${_mag_wide_host}.c" DIRECTORY "${PS3RECOMP_DIR}"
                APPEND PROPERTY COMPILE_DEFINITIONS osk_native_${_mag_wide_host}_set_window=mag_sdk_set_game_window)
            target_sources(${PROJECT_NAME} PRIVATE src/v212_wide_window.cpp)
            target_compile_definitions(${PROJECT_NAME} PRIVATE MAG_WIDE_VULKAN=1)
            list(APPEND MAG_RECEIPT_EXTRA "v212-wide-window=${CMAKE_CURRENT_SOURCE_DIR}/src/v212_wide_window.cpp")
        endif()
    endif()
    string(JSON _mag_anim_hooks ERROR_VARIABLE _mag_anim_missing GET "${_mag_lift_record}" anim_post_list_wait_hooks)
    if(_mag_anim_missing)
        message(WARNING "This engine lift lacks the AnimPost list wait hook. Lift again to protect the free after reset.")
    endif()
    string(JSON _mag_frame_end_hooks ERROR_VARIABLE _mag_frame_end_missing GET "${_mag_lift_record}" frame_end_free_hooks)
    if(_mag_frame_end_missing)
        message(WARNING "This engine lift lacks the frame-end job free hook (tools/lift.py): lift again to include the start-up freeze fix")
    endif()
endif()
# Retail 2.12 lab capture: job I/O recordings of selected WWS job modules under the native SPURS
# job manager. Inert unless MAG_JOB_IO_DIR and MAG_JOB_IO_MODULES are both set
# (docs/render-frontend/behavior/material-flush-job-v212.md, "Capture").
if(MAG_IMAGE STREQUAL "mage_g" AND MAG_RETAIL_V212)
    target_sources(${PROJECT_NAME} PRIVATE src/mag_jobio_wws.cpp)
    set_source_files_properties(src/mag_jobio_wws.cpp PROPERTIES
        INCLUDE_DIRECTORIES "${PS3RECOMP_DIR}/runtime/spu;${PS3RECOMP_DIR}/runtime;${PS3RECOMP_DIR}")
endif()

# The prepared-image handoff belongs only to the retail launcher.
if(MAG_IMAGE STREQUAL "EBOOT")
    target_sources(${PROJECT_NAME} PRIVATE src/retail_handoff.cpp)
    if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
        find_package(OpenSSL REQUIRED COMPONENTS Crypto)
        target_link_libraries(${PROJECT_NAME} PRIVATE OpenSSL::Crypto)
    endif()
endif()

# Cached getenv for every statically linked caller (src/mag_env_cache.cpp).
if(APPLE)
    target_sources(${PROJECT_NAME} PRIVATE src/mag_env_cache.cpp)
    # MAG Settings (setup at every launch, the game's Settings menu and F10), the account link and
    # the keyboard and mouse capture, in both retail targets. Inert unless the packaged supervisor
    # supplies MAG_PLAYER_SETTINGS_PATH. Retail 2.12 applies its server choice to the installed HDD
    # settings archive.
    enable_language(OBJC OBJCXX)
    include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagPlayerSettings.cmake")
    mag_enable_player_settings(${PROJECT_NAME} "${PS3RECOMP_DIR}")
else()
    set(MAG_PLAYER_PORTABLE_SETTINGS_ENABLED ON)
    mag_v212_require_hdd_overlay("${PS3RECOMP_DIR}")
    # Windows and Linux players choose their server and name in a settings file. Inert unless
    # the packaged supervisor supplies MAG_PLAYER_SETTINGS_PATH (src/player_settings_portable.cpp).
    # The supervisor fetches portal tickets (src/player_portal.cpp); the game only checks the
    # portal_url setting and applies the ticket file it is given.
    target_sources(${PROJECT_NAME} PRIVATE src/player_settings_portable.cpp src/player_settings_file.cpp
        src/player_portal.cpp src/player_server_overlay_portable.cpp
        src/player_archive.cpp src/player_inflate.cpp src/player_sha256.cpp)
    set_source_files_properties(src/player_archive.cpp TARGET_DIRECTORY ${PROJECT_NAME}
        PROPERTIES COMPILE_DEFINITIONS MAG_PLAYER_ARCHIVE_NO_ZLIB=1)
    set_source_files_properties(src/player_server_overlay_portable.cpp TARGET_DIRECTORY ${PROJECT_NAME}
        PROPERTIES INCLUDE_DIRECTORIES "${PS3RECOMP_DIR}/runtime/ppu")
    set_property(SOURCE src/main.cpp TARGET_DIRECTORY ${PROJECT_NAME}
        APPEND PROPERTY COMPILE_DEFINITIONS MAG_PLAYER_PORTABLE_SETTINGS=1)
    if(WIN32)
        target_link_libraries(${PROJECT_NAME} PRIVATE ws2_32)
    endif()
    # The settings window (F10, and setup at the first launch): its own process of this binary,
    # with Win32 controls on Windows and an SDL2 panel elsewhere (src/player_settings_session.h).
    # Also inert without MAG_PLAYER_SETTINGS_PATH. Its Controls pages and the F10 seams come with
    # MAG_GAME_CONTROLS (cmake/MagControls.cmake).
    target_sources(${PROJECT_NAME} PRIVATE src/player_settings_session.cpp src/player_settings_form.cpp
        src/player_report_request.cpp src/player_settings_debug.cpp)
    # Its Updates row: setup checks GitHub's latest release in the background and offers it only
    # once its signature verifies (src/player_update.h), with the vendored Monocypher's Ed25519.
    # Inert unless the packaged supervisor hands it an update configuration (release builds only).
    target_sources(${PROJECT_NAME} PRIVATE src/player_update.cpp src/player_update_download.cpp src/player_update_ui.cpp src/player_update_restore.cpp src/player_update_install.cpp
        src/third_party/monocypher/monocypher.c src/third_party/monocypher/monocypher-ed25519.c)
    if(MSVC AND NOT CMAKE_C_COMPILER_ID MATCHES "Clang")
        set_source_files_properties(src/third_party/monocypher/monocypher.c src/third_party/monocypher/monocypher-ed25519.c
            TARGET_DIRECTORY ${PROJECT_NAME} PROPERTIES COMPILE_OPTIONS "/w")
    else()
        set_source_files_properties(src/third_party/monocypher/monocypher.c src/third_party/monocypher/monocypher-ed25519.c
            TARGET_DIRECTORY ${PROJECT_NAME} PROPERTIES COMPILE_OPTIONS "-w")
    endif()
    if(WIN32)
        # The window's Account row links through the portal over WinHTTP, as MAG.exe --link does.
        target_sources(${PROJECT_NAME} PRIVATE src/player_settings_win32.cpp src/player_input_win32_map.c
            src/player_settings_account.cpp src/player_portal_winhttp.cpp)
        set_source_files_properties(src/player_settings_win32.cpp TARGET_DIRECTORY ${PROJECT_NAME}
            PROPERTIES COMPILE_DEFINITIONS "UNICODE;_UNICODE")
        target_link_libraries(${PROJECT_NAME} PRIVATE user32 gdi32 comctl32 xinput shell32 winhttp advapi32)
        if(PS3RECOMP_PAD_USE_SDL2)
            # Controller captures read controllers as the game does, through SDL2 (MagRuntimeOptions.cmake).
            set_property(SOURCE src/player_settings_win32.cpp TARGET_DIRECTORY ${PROJECT_NAME}
                APPEND PROPERTY COMPILE_DEFINITIONS MAG_PAD_SDL2=1)
            find_package(SDL2 REQUIRED)
            target_link_libraries(${PROJECT_NAME} PRIVATE SDL2::SDL2)
        endif()
    else()
        # The window's Account row links through the portal over OpenSSL, as ./MAG --link does.
        # player_settings_sdl_x11.cpp: the window's second activation request on X11, through the
        # libX11 SDL already loaded (dlopen), so the game links no X11 library itself.
        target_sources(${PROJECT_NAME} PRIVATE src/player_settings_sdl.cpp src/player_settings_sdl_x11.cpp src/player_settings_account.cpp
            src/player_portal_openssl.cpp)
        find_package(OpenSSL REQUIRED COMPONENTS SSL Crypto)
        target_link_libraries(${PROJECT_NAME} PRIVATE OpenSSL::SSL OpenSSL::Crypto ${CMAKE_DL_LIBS})
        # The panel draws with the SDK's public-domain bitmap font (libs/misc/osk_font8x8.h).
        set_source_files_properties(src/player_settings_sdl.cpp TARGET_DIRECTORY ${PROJECT_NAME}
            PROPERTIES INCLUDE_DIRECTORIES "${PS3RECOMP_DIR}")
        find_package(SDL2 REQUIRED)
        if(TARGET SDL2::SDL2)
            target_link_libraries(${PROJECT_NAME} PRIVATE SDL2::SDL2)
        else()
            target_include_directories(${PROJECT_NAME} PRIVATE ${SDL2_INCLUDE_DIRS})
            target_link_libraries(${PROJECT_NAME} PRIVATE ${SDL2_LIBRARIES})
        endif()
    endif()
    # Rendering resolution on the Vulkan backend (Linux, and Windows Vulkan builds): the same
    # adapter as Metal's, inert at 100%. The launch hook passes the setting on and the settings
    # window offers it only where this is built (MAG_PLAYER_RENDER_SCALE_SUPPORTED),
    # appended after the window sources set their own definitions.
    if(PS3RECOMP_RSX_VULKAN)
        include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagRenderScale.cmake")
        mag_enable_player_render_scale(${PROJECT_NAME} "${PS3RECOMP_DIR}" vulkan)
        set_property(SOURCE src/player_settings_portable.cpp src/player_settings_sdl.cpp src/player_settings_win32.cpp
            TARGET_DIRECTORY ${PROJECT_NAME} APPEND PROPERTY COMPILE_DEFINITIONS MAG_PLAYER_RENDER_SCALE_SUPPORTED=1)
    endif()
endif()

# Friends and presence in the engine (docs/player-social.md): the runtime's NP social provider,
# fed from the portal. Installed at start only for a linked account (MAG_SOCIAL_SPOOL from the
# Linux and Windows supervisors, the account link on macOS); MAG_SOCIAL=0 leaves it out.
if(MAG_IMAGE STREQUAL "mage_g" AND NOT MAG_RETAIL_V212)
    set_property(SOURCE src/main.cpp APPEND PROPERTY COMPILE_DEFINITIONS MAG_V1_ENGINE=1)
    target_sources(${PROJECT_NAME} PRIVATE src/mag_social_bridge.cpp src/player_social.cpp)
    set_property(SOURCE src/main.cpp TARGET_DIRECTORY ${PROJECT_NAME}
        APPEND PROPERTY COMPILE_DEFINITIONS MAG_SOCIAL_BRIDGE=1)
endif()

# The lifted SPU sources use bare #include "spu_context.h". Scope that include
# directory (and their flags) to those TUs alone: adding it to the whole target
# changes the compile command of every lifted PPU TU, and those are large enough
# that the needless rebuild is measured in tens of minutes.
#   SPU_USE_DISPATCH_MT -- route SPU_IB_DISPATCH through the musttail path.
#   -O2                 -- the target-wide -O1 exists for the huge PPU TUs; the
#                          SPU sources are small and decode-hot, so they get
#                          full optimization. The last -O on the line wins.
#   -w / /w             -- generated code, like the lifted PPU TUs below: no
#                          warnings. Under clang-cl the target's -Wall means
#                          -Weverything, which costs one large job image tens of
#                          thousands of warnings (tens of MB of build log) and
#                          several times its warning-free compile time.
if(SPU_SOURCES)
    set(MAG_SPU_INCLUDE_DIRS "${PS3RECOMP_DIR}/runtime/spu")
    if(MAG_RETAIL_V212)
        list(APPEND MAG_SPU_INCLUDE_DIRS ${MAG_V212_SPU_INCLUDE_DIRS})
    endif()
    set_source_files_properties(${SPU_SOURCES} PROPERTIES
        INCLUDE_DIRECTORIES "${MAG_SPU_INCLUDE_DIRS}"
        COMPILE_DEFINITIONS SPU_USE_DISPATCH_MT)
    if(NOT MSVC OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
        set_source_files_properties(${SPU_SOURCES} PROPERTIES COMPILE_OPTIONS "-O2;-w")
    else()
        set_source_files_properties(${SPU_SOURCES} PROPERTIES COMPILE_OPTIONS "/w")
    endif()
endif()

# app.rc carries the icon, the version block and the manifest, and needs a
# resource compiler. Listing it as a source on a host that has none is not a
# link error, it is a "no rule to make" for a file nothing can consume.
if(WIN32 AND EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/app.rc")
    target_sources(${PROJECT_NAME} PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/app.rc")
endif()

target_include_directories(${PROJECT_NAME} PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/src"
    "${RECOMP_DIR}"                            # the generated ppu_recomp.h
    "${PS3RECOMP_DIR}/include"
    "${PS3RECOMP_DIR}/runtime/ppu"
    "${PS3RECOMP_DIR}/runtime/spu"
    "${PS3RECOMP_DIR}/runtime/memory"
    "${PS3RECOMP_DIR}/runtime/syscalls"
    "${PS3RECOMP_DIR}/runtime/platform"        # win32_compat.h and friends
    "${PS3RECOMP_DIR}/libs/video"
    "${CMAKE_CURRENT_SOURCE_DIR}"
)

target_link_libraries(${PROJECT_NAME} PRIVATE
    ps3recomp_runtime
)

# The runtime is C++, and on Apple also Objective-C. Letting CMake infer the
# link language from the generated C would leave the C++ standard library out.
set_target_properties(${PROJECT_NAME} PROPERTIES LINKER_LANGUAGE CXX)

# Windows system import libraries. dbghelp symbolizes crash-handler addresses
# against the PDB, user32 and gdi32 are what the backend's window and its GDI
# present are made of, and winmm is timeBeginPeriod. None of the four names
# anything a POSIX linker can find; the D3D12 backend's own imports come in
# through the #pragma comment(lib) in libs/video/rsx_d3d12_backend.c.
if(WIN32)
    target_link_libraries(${PROJECT_NAME} PRIVATE
        dbghelp
        user32
        gdi32
        winmm
        bcrypt      # SHA-256 of the prepared engine files (src/retail_handoff.cpp)
    )
    mag_win32_posix_target(${PROJECT_NAME})
    if(PS3RECOMP_PAD_USE_SDL2)
        # cellPad's controllers come through SDL2 (cmake/MagRuntimeOptions.cmake): SDL2.dll beside
        # the executable, so the build directory's copy runs as the packaged one does.
        find_package(SDL2 REQUIRED)
        get_target_property(_mag_sdl2_type SDL2::SDL2 TYPE)
        if(_mag_sdl2_type STREQUAL "SHARED_LIBRARY")
            add_custom_command(TARGET ${PROJECT_NAME} POST_BUILD
                COMMAND "${CMAKE_COMMAND}" -E copy_if_different "$<TARGET_FILE:SDL2::SDL2>" "$<TARGET_FILE_DIR:${PROJECT_NAME}>"
                VERBATIM)
        endif()
    endif()
endif()

# ---------------------------------------------------------------------------
# Compiler-specific flags
# ---------------------------------------------------------------------------
if(CMAKE_CXX_COMPILER_ID MATCHES "Clang|GNU")
    target_compile_options(${PROJECT_NAME} PRIVATE
        -Wall -Wextra -Wno-unused-parameter
        -fno-strict-aliasing
    )
elseif(MSVC)
    target_compile_options(${PROJECT_NAME} PRIVATE
        /W3 /wd4100 /wd4244 /wd4267
        /Zc:__cplusplus         # report correct __cplusplus value
        # ppu_recomp.h defines PPU_FENCE, the lowering of the guest's
        # sync/lwsync/eieio/isync, and in C that is <stdatomic.h>. The lifter
        # writes C++ by default, but --single-file writes ppu_recomp.c, and a
        # port that took it would not compile without this. The runtime's own
        # build already carries the same flag for the same reason.
        /experimental:c11atomics
    )
    target_compile_definitions(${PROJECT_NAME} PRIVATE
        _CRT_SECURE_NO_WARNINGS
    )
endif()

# The lifted translation units are machine-generated and can run to hundreds of
# thousands of lines each, so they get their own flags:
#
#   - warnings off. They are about generated code and nobody will act on them,
#     and at this volume they bury the diagnostics that matter.
#   - no floating-point contraction. arm64 fuses a multiply and an add by
#     default, and so does x86-64 once MAG_X86_LEVEL selects x86-64-v3 or v4 (which
#     then turns contraction off for every unit); a PPC fmadd is spelt as one
#     where the lifter means one.
#   - /bigobj on MSVC. A single lifted file routinely passes the 65,536-section
#     limit of the default object format.
#   - the same MAG_GENERATED_PPU_OPT level everywhere. MSVC-style drivers spell
#     it /Od, /O1, /O2 (clang-cl ignores -O0 and would keep the Release /O2).
#     Baseline x86-64 has no FMA instruction to contract into, so no contraction
#     switch there.
set(MAG_GENERATED_PPU_OPT "1" CACHE STRING "Generated title PPU optimization level (0 for diagnostics)")
set_property(CACHE MAG_GENERATED_PPU_OPT PROPERTY STRINGS 0 1 2)
set(MAG_GENERATED_PPU_SOURCES ${RECOMP_SOURCES})
foreach(_pace_source IN LISTS MAG_V212_PACE_SOURCES)
    if(_pace_source MATCHES "/ppu_recomp_[0-9]+\\.cpp$")
        list(APPEND MAG_GENERATED_PPU_SOURCES "${_pace_source}")
    endif()
endforeach()
if(NOT MAG_GENERATED_PPU_OPT MATCHES "^[012]$")
    message(FATAL_ERROR "MAG_GENERATED_PPU_OPT must be0,1,or2")
endif()
if(MSVC)
    if(MAG_GENERATED_PPU_OPT STREQUAL "0")
        set(MAG_GENERATED_PPU_MSVC_OPT "/Od")
    else()
        set(MAG_GENERATED_PPU_MSVC_OPT "/O${MAG_GENERATED_PPU_OPT}")
    endif()
    set_source_files_properties(${MAG_GENERATED_PPU_SOURCES} PROPERTIES
        COMPILE_OPTIONS "/w;/bigobj;${MAG_GENERATED_PPU_MSVC_OPT}")
else()
    set_source_files_properties(${MAG_GENERATED_PPU_SOURCES} PROPERTIES
        COMPILE_OPTIONS "-w;-ffp-contract=off;-O${MAG_GENERATED_PPU_OPT}")
endif()

# Cached getenv on Windows (src/mag_env_cache_win.cpp). The static CRT's getenv
# locks and scans the whole environment on every call, and the runtime polls its
# switches from hot paths. The force-included header routes getenv and the CRT's
# environment writes through the cache in the runtime and in MAG's own sources.
# Lifted PPU and firmware units call neither and keep their compile commands.
if(WIN32 AND MSVC)
    target_sources(${PROJECT_NAME} PRIVATE src/mag_env_cache_win.cpp)
    set(MAG_ENV_CACHE_INCLUDE "/FI${CMAKE_CURRENT_SOURCE_DIR}/src/mag_env_cache_win.h")
    target_compile_options(ps3recomp_runtime PRIVATE "${MAG_ENV_CACHE_INCLUDE}")
    get_target_property(MAG_ENV_CACHE_SOURCES ${PROJECT_NAME} SOURCES)
    list(REMOVE_ITEM MAG_ENV_CACHE_SOURCES ${MAG_GENERATED_PPU_SOURCES} ${MAG_FIRMWARE_SOURCES})
    set_property(SOURCE ${MAG_ENV_CACHE_SOURCES} APPEND PROPERTY COMPILE_OPTIONS "${MAG_ENV_CACHE_INCLUDE}")
endif()

# The shader cache warm-up (docs/shader-warm.md): finds the game's RSX programs in the player's
# archives and has this same runtime translate them into the SPIR-V cache, so the files carry the
# engine's translator key and glslang version. Vulkan engine builds only, retail v1.0 and 2.12
# (2.12 passes its HDD patch archives as overlays); not built by default (the installer builds it
# after MagRecomp). Only the runtime's decompilers, text builders, translator and SDATA reader are
# linked in.
if(PS3RECOMP_RSX_VULKAN AND MAG_IMAGE STREQUAL "mage_g" AND EXISTS "${PS3RECOMP_DIR}/libs/video/rsx_shader_prewarm.h")
    add_executable(MagShaderWarm EXCLUDE_FROM_ALL
        src/mag_shader_warm.cpp src/mag_shader_programs.cpp src/player_inflate.cpp)
    target_include_directories(MagShaderWarm PRIVATE
        "${CMAKE_CURRENT_SOURCE_DIR}/src"
        "${PS3RECOMP_DIR}/include"
        "${PS3RECOMP_DIR}/libs/video"
        "${PS3RECOMP_DIR}/runtime/ppu")
    target_link_libraries(MagShaderWarm PRIVATE ps3recomp_runtime)
    set_target_properties(MagShaderWarm PROPERTIES LINKER_LANGUAGE CXX)
    if(WIN32 AND MSVC)
        # The runtime is compiled with the cached getenv (above), so the tool carries it too.
        target_sources(MagShaderWarm PRIVATE src/mag_env_cache_win.cpp)
        target_compile_options(MagShaderWarm PRIVATE "${MAG_ENV_CACHE_INCLUDE}")
    endif()
endif()

# ---------------------------------------------------------------------------
# Install
# ---------------------------------------------------------------------------
install(TARGETS ${PROJECT_NAME} RUNTIME DESTINATION bin)

# Refuse to record a runnable diagnostic unless image, lift and runtime agree.
find_package(Python3 3.11 COMPONENTS Interpreter REQUIRED)
include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/MagProvenance.cmake")
set_property(TARGET ${PROJECT_NAME} APPEND PROPERTY LINK_DEPENDS
    "${CMAKE_CURRENT_SOURCE_DIR}/tools/provenance.py"
    "${MAG_WORKSPACE}/profiles/${MAG_RETAIL_TARGET}.json"
    "${MAG_FRAMEWORK_FILE}"
    "${RECOMP_DIR}/provenance.json")
if(NOT MAG_RETAIL_V212)
    set_property(TARGET ${PROJECT_NAME} APPEND PROPERTY LINK_DEPENDS
        "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v1.0-engine-modules.json")
endif()
set(MAG_SPU_RECEIPT_ARGS "")
if(SPU_SOURCES)
    set(MAG_SPU_RECEIPT_ARGS --spu "${SPU_DIR}")
    set_property(TARGET ${PROJECT_NAME} APPEND PROPERTY LINK_DEPENDS
        "${SPU_DIR}/provenance.json")
    if(MAG_RETAIL_V212)
        set_property(TARGET ${PROJECT_NAME} APPEND PROPERTY LINK_DEPENDS
            "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-spu-programs.json"
            "${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_spu_prepare.py"
            "${CMAKE_CURRENT_SOURCE_DIR}/tools/targets.py")
    else()
        set_property(TARGET ${PROJECT_NAME} APPEND PROPERTY LINK_DEPENDS
            "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v1.0-spu.json")
    endif()
    if(MAG_IMAGE STREQUAL "mage_g" AND NOT MAG_RETAIL_V212)
        set_property(TARGET ${PROJECT_NAME} APPEND PROPERTY LINK_DEPENDS
            "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v1.0-engine-spu.json")
    endif()
endif()
if(MAG_FIRMWARE_SOURCES)
    list(APPEND MAG_SPU_RECEIPT_ARGS --firmware "${MAG_FIRMWARE_DIR}")
    set_property(TARGET ${PROJECT_NAME} APPEND PROPERTY LINK_DEPENDS
        "${MAG_FIRMWARE_DIR}/provenance.json"
        "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v1.0-firmware.json")
endif()
if(NOT MAG_RETAIL_V212)
    mag_enable_input(${PROJECT_NAME})
    mag_enable_render_frontend(${PROJECT_NAME})
    mag_enable_game_controls(${PROJECT_NAME})
    mag_enable_voice(${PROJECT_NAME} "${PS3RECOMP_DIR}" "${MAG_IMAGE}")
    mag_apply_extensions(${PROJECT_NAME})
else()
    mag_enable_input(${PROJECT_NAME})
    # Returns at once unless the lab option admitted MAG_RENDER_FRONTEND_RUST.
    mag_enable_render_frontend(${PROJECT_NAME})
    mag_enable_game_controls(${PROJECT_NAME})
    mag_enable_voice(${PROJECT_NAME} "${PS3RECOMP_DIR}" "${MAG_IMAGE}")
endif()
# Both retail targets: the module identity follows MAG_RETAIL_V212 (docs/native-edgegeom.md).
mag_enable_native_edgegeom(${PROJECT_NAME} "${PS3RECOMP_DIR}" "${SPU_DIR}" "${MAG_IMAGE}")
if(MAG_RETAIL_V212)
    list(APPEND MAG_RECEIPT_EXTRA "v212-player-runtime-defaults=${CMAKE_CURRENT_SOURCE_DIR}/src/mag_runtime_defaults.h")
endif()
if(MAG_RUNTIME_CANDIDATE_MANIFEST)
    set_property(TARGET ${PROJECT_NAME} APPEND PROPERTY LINK_DEPENDS "${MAG_RUNTIME_CANDIDATE_MANIFEST}")
endif()
if(MAG_RETAIL_V212 AND MAG_IMAGE STREQUAL "mage_g")
    set_property(TARGET ${PROJECT_NAME} APPEND PROPERTY LINK_DEPENDS
        "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-nonlocal.json"
        "${CMAKE_CURRENT_SOURCE_DIR}/profiles/retail-v2.12-nonlocal-config.json"
        "${CMAKE_CURRENT_SOURCE_DIR}/tools/v212_nonlocal_profile.py")
endif()
list(APPEND MAG_RECEIPT_EXTRA ${MAG_INPUT_RECEIPT_EXTRA})
list(APPEND MAG_RECEIPT_EXTRA ${MAG_RENDER_RECEIPT_EXTRA})
list(APPEND MAG_RECEIPT_EXTRA ${MAG_GAME_CONTROLS_RECEIPT_EXTRA})
list(APPEND MAG_RECEIPT_EXTRA ${MAG_NATIVE_EDGEGEOM_RECEIPT_EXTRA})
list(APPEND MAG_RECEIPT_EXTRA ${MAG_VOICE_RECEIPT_EXTRA})
set(MAG_EXTENSION_RECEIPT_ARGS "")
if(MAG_X86_LEVEL_SELECTED)
    list(APPEND MAG_EXTENSION_RECEIPT_ARGS --x86-level "${MAG_X86_LEVEL_SELECTED}")
endif()
if(PS3RECOMP_SAIL_FFMPEG)
    # Runners turn on movie playback only for binaries built with the decoder.
    list(APPEND MAG_EXTENSION_RECEIPT_ARGS --movie-playback)
endif()
foreach(extra IN LISTS MAG_RECEIPT_EXTRA)
    list(APPEND MAG_EXTENSION_RECEIPT_ARGS --receipt-extra "${extra}")
endforeach()
mag_record_build(${PROJECT_NAME} ARGUMENTS
    --sdk "${PS3RECOMP_DIR}" --recomp "${RECOMP_DIR}"
    --target "${MAG_RETAIL_TARGET}" --image "${MAG_IMAGE}"
    ${MAG_SPU_RECEIPT_ARGS} ${MAG_EXTENSION_RECEIPT_ARGS} ${MAG_RUNTIME_CANDIDATE_ARGS})

if(APPLE)
    # CoreGraphics: the display's refresh rate for the session summary (src/mag_display_info.cpp).
    target_link_libraries(MagRecomp PRIVATE "-framework CoreFoundation" "-framework CoreGraphics")
endif()
