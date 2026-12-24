# Compile-and-link fixture for the retail 2.12 render adapter lab (tools/check_render_adapter_lab_link.py).
#
# Configures the real cmake/MagRetailTarget.cmake, cmake/MagRender.cmake and cmake/MagRenderAdapter.cmake
# against a synthetic prepared lift, with the engine's own runtime configuration (the runtime is added
# as a subdirectory, as CMakeLists.txt does, but never built). The target compiles every adapter source
# MagRenderAdapter.cmake lists, the native frontend's host bridge, the frame-end job free and the synthetic
# hooked lifted sources with the engine target's include directories, flags and the runtime's consumer definitions,
# and links them into one module. References to the runtime, the lifted program and the Rust archive
# stay unresolved (allowed at link), so a duplicate definition between these units is the failure it
# finds. Inputs: MAG_REPO, PS3RECOMP_DIR (the runtime-v212 checkout) and RECOMP_DIR (the synthetic lift).
cmake_minimum_required(VERSION 3.20)
include("${MAG_REPO}/cmake/MagRetailTarget.cmake")
project(mag_render_adapter_lab LANGUAGES C CXX)
if(NOT MAG_RETAIL_V212 OR NOT MAG_V212_RENDER_ADAPTER_LAB)
    message(FATAL_ERROR "This fixture builds the retail 2.12 render adapter lab only")
endif()
include("${MAG_REPO}/cmake/MagX86Level.cmake")
include("${MAG_REPO}/cmake/MagRender.cmake")

set(CMAKE_C_STANDARD 17)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(MAG_IMAGE "mage_g")
get_filename_component(PS3RECOMP_DIR "${PS3RECOMP_DIR}" ABSOLUTE)
get_filename_component(RECOMP_DIR "${RECOMP_DIR}" ABSOLUTE)

# The runtime exactly as the engine configures it (CMakeLists.txt), for its consumer settings only.
mag_x86_level_apply()
include("${MAG_REPO}/cmake/MagWindowsCTls.cmake")
mag_windows_c_tls_apply()
include("${MAG_REPO}/cmake/MagLinuxRuntime.cmake")
include("${MAG_REPO}/cmake/MagRuntimeOptions.cmake")
add_subdirectory("${PS3RECOMP_DIR}" "${CMAKE_BINARY_DIR}/ps3recomp_sdk" EXCLUDE_FROM_ALL)

file(GLOB RECOMP_SOURCES CONFIGURE_DEPENDS "${RECOMP_DIR}/*.cpp")
if(NOT RECOMP_SOURCES OR NOT EXISTS "${RECOMP_DIR}/ppu_recomp.h")
    message(FATAL_ERROR "RECOMP_DIR has no synthetic lift: run tools/check_render_adapter_lab_link.py")
endif()
add_library(mag_render_adapter_lab MODULE EXCLUDE_FROM_ALL ${RECOMP_SOURCES})
mag_render_adapter_apply(mag_render_adapter_lab "${MAG_REPO}")
# mag_enable_render_frontend adds the host bridge with the native frontend.
target_sources(mag_render_adapter_lab PRIVATE "${MAG_REPO}/src/mag_render_host_bridge.cpp")
# The 2.12 engine always links the frame-end job free, which shares the Main phase with the stages.
target_sources(mag_render_adapter_lab PRIVATE "${MAG_REPO}/src/mag_frame_end_free.cpp")

# The engine target's own settings (CMakeLists.txt, "The game executable" onwards).
target_compile_definitions(mag_render_adapter_lab PRIVATE MAG_RETAIL_V212=1)
target_include_directories(mag_render_adapter_lab PRIVATE
    "${MAG_REPO}/src"
    "${RECOMP_DIR}"
    "${PS3RECOMP_DIR}/include"
    "${PS3RECOMP_DIR}/runtime/ppu"
    "${PS3RECOMP_DIR}/runtime/spu"
    "${PS3RECOMP_DIR}/runtime/memory"
    "${PS3RECOMP_DIR}/runtime/syscalls"
    "${PS3RECOMP_DIR}/runtime/platform"
    "${PS3RECOMP_DIR}/libs/video"
    "${MAG_REPO}"
    # The native frontend archive's interface (cmake/MagRender.cmake).
    "${MAG_REPO}/crates/mag-render-native/native")
if(WIN32)
    include("${MAG_REPO}/cmake/MagWin32Posix.cmake")
    mag_win32_posix_target(mag_render_adapter_lab)
endif()
if(CMAKE_CXX_COMPILER_ID MATCHES "Clang|GNU")
    target_compile_options(mag_render_adapter_lab PRIVATE -Wall -Wextra -Wno-unused-parameter -fno-strict-aliasing)
elseif(MSVC)
    target_compile_options(mag_render_adapter_lab PRIVATE /W3 /wd4100 /wd4244 /wd4267 /Zc:__cplusplus
        /experimental:c11atomics)
    target_compile_definitions(mag_render_adapter_lab PRIVATE _CRT_SECURE_NO_WARNINGS)
endif()
if(MSVC)
    set_source_files_properties(${RECOMP_SOURCES} PROPERTIES COMPILE_OPTIONS "/w;/bigobj;/O1")
else()
    set_source_files_properties(${RECOMP_SOURCES} PROPERTIES COMPILE_OPTIONS "-w;-ffp-contract=off;-O1")
endif()
# What linking ps3recomp_runtime gives a consumer, without building or linking it.
foreach(_property COMPILE_DEFINITIONS COMPILE_OPTIONS INCLUDE_DIRECTORIES)
    get_target_property(_value ps3recomp_runtime INTERFACE_${_property})
    if(_value)
        set_property(TARGET mag_render_adapter_lab APPEND PROPERTY ${_property} ${_value})
    endif()
endforeach()

# Leave references outside these units unresolved; duplicate definitions still fail the link.
function(mag_render_adapter_lab_link target)
    if(MSVC)
        target_link_options(${target} PRIVATE /FORCE:UNRESOLVED)
    elseif(APPLE)
        target_link_options(${target} PRIVATE -Wl,-undefined,dynamic_lookup)
    endif()
endfunction()
mag_render_adapter_lab_link(mag_render_adapter_lab)

# The canary: two units defining one symbol. It must fail to link with the same link options, which
# shows they still reject a duplicate definition.
foreach(_unit first second)
    file(WRITE "${CMAKE_BINARY_DIR}/canary_${_unit}.cpp"
        "extern \"C\" int mag_render_adapter_lab_canary_duplicate = 1;\n")
endforeach()
add_library(mag_render_adapter_lab_canary MODULE EXCLUDE_FROM_ALL
    "${CMAKE_BINARY_DIR}/canary_first.cpp" "${CMAKE_BINARY_DIR}/canary_second.cpp")
mag_render_adapter_lab_link(mag_render_adapter_lab_canary)

get_target_property(_sources mag_render_adapter_lab SOURCES)
file(WRITE "${CMAKE_BINARY_DIR}/lab-sources.txt" "${_sources}\n")
