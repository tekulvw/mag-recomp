# Portable Rust frontend infrastructure. Existing rendering stays the default.
option(MAG_RENDER_FRONTEND_RUST "Build and link the portable Rust rendering frontend" OFF)
option(MAG_RENDER_FRONTEND_NATIVE "Link the frontend-owned native renderer and host bridge" OFF)
if(MAG_RENDER_FRONTEND_NATIVE AND NOT MAG_RENDER_FRONTEND_RUST)
    message(FATAL_ERROR "MAG_RENDER_FRONTEND_NATIVE requires MAG_RENDER_FRONTEND_RUST")
endif()
include("${CMAKE_CURRENT_LIST_DIR}/MagRenderAdapter.cmake")

function(mag_enable_render_frontend target)
    set(MAG_RENDER_RECEIPT_EXTRA "" PARENT_SCOPE)
    if(NOT MAG_RENDER_FRONTEND_RUST)
        return()
    endif()
    get_filename_component(_root "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/.." ABSOLUTE)
    find_program(MAG_RENDER_CARGO cargo REQUIRED)
    find_program(MAG_RENDER_RUSTC rustc REQUIRED)
    file(READ "${_root}/rust-toolchain.toml" _toolchain)
    string(REGEX MATCH "channel[ \t]*=[ \t]*\"([^\"]+)\"" _match "${_toolchain}")
    set(_channel "${CMAKE_MATCH_1}")
    if(NOT _channel MATCHES "^[0-9]+[.][0-9]+[.][0-9]+$")
        message(FATAL_ERROR "Rust rendering needs an exact versioned toolchain")
    endif()
    execute_process(COMMAND "${CMAKE_COMMAND}" -E env "RUSTUP_TOOLCHAIN=${_channel}"
        "${MAG_RENDER_RUSTC}" --version WORKING_DIRECTORY "${_root}"
        OUTPUT_VARIABLE _version RESULT_VARIABLE _rc OUTPUT_STRIP_TRAILING_WHITESPACE)
    string(FIND "${_version}" "rustc ${_channel} " _version_prefix)
    if(NOT _rc EQUAL 0 OR NOT _version_prefix EQUAL 0)
        message(FATAL_ERROR "Install Rust ${_channel} before enabling MAG_RENDER_FRONTEND_RUST")
    endif()
    if(CMAKE_CROSSCOMPILING)
        message(FATAL_ERROR "Rust rendering currently requires a native host build")
    endif()
    set(_crate "${_root}/crates/mag-render")
    set(_library_name mag_render)
    set(_cargo_features "")
    set(_native_environment "")
    if(MAG_RENDER_FRONTEND_NATIVE)
        set(_crate "${_root}/crates/mag-render-native")
        set(_library_name mag_render_native)
        if(APPLE)
            set(_backend metal)
        elseif(WIN32)
            # D3D12 by default; Vulkan when the runtime is built with its opt-in Vulkan
            # backend (PS3RECOMP_RSX_VULKAN), whose device the native renderer then borrows.
            if(PS3RECOMP_RSX_VULKAN)
                set(_backend vulkan)
                if(NOT PS3RECOMP_VULKAN_INCLUDE_DIR)
                    message(FATAL_ERROR "The Windows Vulkan frontend needs PS3RECOMP_VULKAN_INCLUDE_DIR")
                endif()
                list(APPEND _native_environment "MAG_RENDER_VULKAN_INCLUDE_DIR=${PS3RECOMP_VULKAN_INCLUDE_DIR}")
            else()
                set(_backend d3d12)
            endif()
            # build.rs configures the native C/C++ sources with CMake. Left alone it picks the
            # Visual Studio generator and cl.exe, which lacks the C11 atomics they use; hand it
            # this build's own compilers and generator instead.
            set(_native_cc "${CMAKE_C_COMPILER}")
            if(NOT _native_cc)
                set(_native_cc "${CMAKE_CXX_COMPILER}")
            endif()
            list(APPEND _native_environment "CC=${_native_cc}" "CXX=${CMAKE_CXX_COMPILER}"
                "CMAKE_GENERATOR=${CMAKE_GENERATOR}")
            if(MAG_RENDER_DXC_INCLUDE_DIR AND _backend STREQUAL "d3d12")
                list(APPEND _native_environment "MAG_RENDER_DXC_INCLUDE_DIR=${MAG_RENDER_DXC_INCLUDE_DIR}")
            endif()
        elseif(CMAKE_SYSTEM_NAME STREQUAL "Linux")
            set(_backend vulkan)
        else()
            message(FATAL_ERROR "No frontend native backend for ${CMAKE_SYSTEM_NAME}")
        endif()
        set(_cargo_features --features "${_backend}")
    endif()
    # With the adapter, Cargo builds one archive holding the native frontend and the adapter crates.
    set(_build_crate "${_crate}")
    if(MAG_RENDER_ADAPTER)
        set(_build_crate "${_root}/crates/mag-render-adapter-link")
        set(_library_name mag_render_adapter_link)
    endif()
    set(_cargo_output "${CMAKE_CURRENT_BINARY_DIR}/rust-render")
    if(WIN32)
        set(_library "${_cargo_output}/release/${_library_name}.lib")
    else()
        set(_library "${_cargo_output}/release/lib${_library_name}.a")
    endif()
    file(GLOB_RECURSE _rust_sources CONFIGURE_DEPENDS "${_crate}/src/*.rs")
    file(GLOB_RECURSE _abi_sources CONFIGURE_DEPENDS "${_root}/crates/mag-render-abi/src/*.rs")
    set(_extra_dependencies ${_abi_sources} "${_root}/crates/mag-render-abi/Cargo.toml")
    if(MAG_RENDER_FRONTEND_NATIVE)
        file(GLOB_RECURSE _native_sources CONFIGURE_DEPENDS "${_crate}/native/*" "${_root}/crates/mag-render/src/*.rs")
        file(GLOB_RECURSE _shader_sources CONFIGURE_DEPENDS "${_root}/crates/mag-render-shaders/src/*.rs")
        list(APPEND _extra_dependencies ${_native_sources} "${_crate}/build.rs" "${_crate}/CMakeLists.txt"
            ${_shader_sources} "${_root}/crates/mag-render-shaders/Cargo.toml"
            "${_root}/shaders/render_frontend/scene_vertex.wgsl"
            "${_root}/shaders/render_frontend/scene_fragment.wgsl"
            "${_root}/src/mag_render_client.h" "${_root}/src/mag_render_scene_packet.h"
            "${_root}/crates/mag-render/Cargo.toml" "${_root}/crates/mag-render/Cargo.lock")
    endif()
    if(MAG_RENDER_ADAPTER)
        # Cargo cannot notice changed transitive sources if the outer build
        # never invokes it. Track the same inputs in the adapter receipt.
        foreach(_part IN ITEMS adapter-scene behavior behavior-glue programs)
            set(_part_root "${_root}/crates/mag-render-${_part}")
            file(GLOB_RECURSE _part_sources CONFIGURE_DEPENDS "${_part_root}/src/*.rs")
            list(APPEND _extra_dependencies ${_part_sources} "${_part_root}/Cargo.toml")
        endforeach()
        set(_programs "${_root}/crates/mag-render-programs")
        file(GLOB_RECURSE _planner_native CONFIGURE_DEPENDS
            "${_programs}/native/*" "${_root}/shaders/render_frontend/*.wgsl")
        list(APPEND _extra_dependencies ${_planner_native} "${_programs}/build.rs")
        # Spelled out, and the same for every adapter build: the 2.12 lab recipe requires exactly
        # these names (installer/mag_installer/native_v212.py, RENDER_RECEIPT).
        set(_planner_receipt
            "rust-render-adapter-scene-sources=${_root}/crates/mag-render-adapter-scene/src"
            "rust-render-adapter-scene-manifest=${_root}/crates/mag-render-adapter-scene/Cargo.toml"
            "rust-render-behavior-sources=${_root}/crates/mag-render-behavior/src"
            "rust-render-behavior-manifest=${_root}/crates/mag-render-behavior/Cargo.toml"
            "rust-render-behavior-glue-sources=${_root}/crates/mag-render-behavior-glue/src"
            "rust-render-behavior-glue-manifest=${_root}/crates/mag-render-behavior-glue/Cargo.toml"
            "rust-render-programs-sources=${_root}/crates/mag-render-programs/src"
            "rust-render-programs-manifest=${_root}/crates/mag-render-programs/Cargo.toml"
            "rust-render-programs-native=${_root}/crates/mag-render-programs/native"
            "rust-render-programs-build=${_root}/crates/mag-render-programs/build.rs"
            "rust-render-program-compiler=${CMAKE_CURRENT_FUNCTION_LIST_DIR}/MagRenderPrograms.cmake"
            "rust-render-adapter-shaders=${_root}/shaders/render_frontend")
        file(GLOB_RECURSE _adapter_sources CONFIGURE_DEPENDS
            "${_root}/crates/mag-render-adapter-core/src/*.rs" "${_build_crate}/src/*.rs")
        list(APPEND _extra_dependencies ${_adapter_sources} "${_root}/crates/mag-render-adapter-core/Cargo.toml"
            "${_build_crate}/Cargo.toml" "${_build_crate}/Cargo.lock")
    endif()
    add_library(mag_render STATIC IMPORTED GLOBAL)
    if(MAG_RENDER_ADAPTER AND MAG_RETAIL_V212 AND MAG_RENDER_ADAPTER_MAIN_SUBMISSION_PACKET
       AND _backend STREQUAL "vulkan")
        set(_compiler_module "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/MagRenderPrograms.cmake")
        include("${_compiler_module}")
        mag_render_link_program_compiler(mag_render)
        set(_cargo_features --features "vulkan,v212-vulkan")
        list(APPEND _native_environment "MAG_RENDER_GLSLANG_DIR=${MAG_RENDER_GLSLANG_DIR}")
        list(APPEND _extra_dependencies "${_compiler_module}")
    endif()
    add_custom_command(OUTPUT "${_library}"
        COMMAND "${CMAKE_COMMAND}" -E env "RUSTUP_TOOLCHAIN=${_channel}"
            "CARGO_TARGET_DIR=${_cargo_output}" "RUSTC=${MAG_RENDER_RUSTC}" ${_native_environment}
            "${MAG_RENDER_CARGO}" build --manifest-path "${_build_crate}/Cargo.toml" --lib --release --locked --offline ${_cargo_features}
        WORKING_DIRECTORY "${_root}"
        DEPENDS ${_rust_sources} ${_extra_dependencies} "${_crate}/Cargo.toml" "${_crate}/Cargo.lock" "${_root}/rust-toolchain.toml"
        VERBATIM)
    add_custom_target(mag_render_build DEPENDS "${_library}")
    set_target_properties(mag_render PROPERTIES IMPORTED_LOCATION "${_library}"
        INTERFACE_INCLUDE_DIRECTORIES "${_root}/src")
    add_dependencies(mag_render mag_render_build)
    find_package(Threads REQUIRED)
    set_property(TARGET mag_render APPEND PROPERTY INTERFACE_LINK_LIBRARIES Threads::Threads ${CMAKE_DL_LIBS})
    if(APPLE)
        set_property(TARGET mag_render APPEND PROPERTY INTERFACE_LINK_LIBRARIES
            "-framework Security" "-framework SystemConfiguration" iconv resolv)
    elseif(WIN32)
        set_property(TARGET mag_render APPEND PROPERTY INTERFACE_LINK_LIBRARIES
            userenv ws2_32 bcrypt ntdll advapi32 dbghelp)
    else()
        set_property(TARGET mag_render APPEND PROPERTY INTERFACE_LINK_LIBRARIES m rt util)
    endif()
    if(MAG_RENDER_FRONTEND_NATIVE)
        set_property(TARGET mag_render APPEND PROPERTY INTERFACE_INCLUDE_DIRECTORIES "${_crate}/native")
        if(APPLE)
            set_property(TARGET mag_render APPEND PROPERTY INTERFACE_LINK_LIBRARIES "-framework Metal" "-framework Foundation")
        endif()
        target_sources(${target} PRIVATE "${_root}/src/mag_render_host_bridge.cpp")
    endif()
    target_link_libraries(${target} PRIVATE mag_render)
    # Append only after mag_apply_extensions has initialized MAG_RECEIPT_EXTRA.
    set(_native_receipt "")
    if(MAG_RENDER_FRONTEND_NATIVE)
        set(_native_receipt
            "rust-render-native-sources=${_crate}/native"
            "rust-render-native-build=${_crate}/CMakeLists.txt"
            "rust-render-native-builder=${_crate}/build.rs"
            "rust-render-native-core=${_root}/crates/mag-render/src"
            "rust-render-host-bridge=${_root}/src/mag_render_host_bridge.cpp"
            "rust-render-host-header=${_root}/src/mag_render_host_bridge.h"
            "rust-render-client-header=${_root}/src/mag_render_client.h"
            "rust-render-packet-header=${_root}/src/mag_render_scene_packet.h"
            "rust-render-client-shader-generator=${_root}/crates/mag-render-shaders/src"
            "rust-render-client-shader-manifest=${_root}/crates/mag-render-shaders/Cargo.toml"
            "rust-render-client-vertex=${_root}/shaders/render_frontend/scene_vertex.wgsl"
            "rust-render-client-fragment=${_root}/shaders/render_frontend/scene_fragment.wgsl")
    endif()
    set(_adapter_receipt "")
    if(MAG_RENDER_ADAPTER)
        mag_render_adapter_apply(${target} "${_root}")
        set(_adapter_receipt ${MAG_RENDER_ADAPTER_RECEIPT_EXTRA} ${_planner_receipt}
            "rust-render-adapter-core-sources=${_root}/crates/mag-render-adapter-core/src"
            "rust-render-adapter-core-manifest=${_root}/crates/mag-render-adapter-core/Cargo.toml"
            "rust-render-adapter-link-sources=${_build_crate}/src"
            "rust-render-adapter-link-manifest=${_build_crate}/Cargo.toml"
            "rust-render-adapter-link-lock=${_build_crate}/Cargo.lock"
            "rust-render-adapter-build=${CMAKE_CURRENT_FUNCTION_LIST_DIR}/MagRenderAdapter.cmake")
    endif()
    set(MAG_RENDER_RECEIPT_EXTRA
        "rust-render-abi-sources=${_root}/crates/mag-render-abi/src"
        "rust-render-abi-manifest=${_root}/crates/mag-render-abi/Cargo.toml"
        "rust-render-sources=${_crate}/src"
        "rust-render-manifest=${_crate}/Cargo.toml"
        "rust-render-lock=${_crate}/Cargo.lock"
        "rust-render-toolchain=${_root}/rust-toolchain.toml"
        "rust-render-build=${CMAKE_CURRENT_FUNCTION_LIST_DIR}/MagRender.cmake"
        "rust-render-header=${_root}/src/mag_render_frontend.h"
        "rust-render-library=${_library}"
        ${_native_receipt}
        ${_adapter_receipt}
        PARENT_SCOPE)
endfunction()
