# macOS player UI. Opt-in is selected by the packaged supervisor at runtime.
# Keep the module independent of generated title sources so it can also be
# built and exercised against the synthetic input/window fixture.
function(mag_enable_player_settings target sdk)
    get_filename_component(player_src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../src" ABSOLUTE)
    find_package(ZLIB REQUIRED)
    set(_controls_source "${player_src}/player_controls.cpp")
    if(MAG_INPUT_RUST)
        target_sources(${target} PRIVATE "${player_src}/player_controls_settings.cpp" "${player_src}/player_controls_macos.mm")
        set_property(SOURCE "${player_src}/player_settings_runtime.mm" TARGET_DIRECTORY ${target} APPEND PROPERTY COMPILE_DEFINITIONS MAG_INPUT_RUST=1)
        set_source_files_properties("${player_src}/player_controls_macos.mm" TARGET_DIRECTORY ${target} PROPERTIES COMPILE_OPTIONS "-fobjc-arc")
        set(_controls_source "${player_src}/player_controls_rust.cpp")
        set_property(SOURCE "${player_src}/player_input_desktop_macos.mm" TARGET_DIRECTORY ${target}
            APPEND PROPERTY COMPILE_DEFINITIONS MAG_INPUT_RUST=1)
    endif()
    target_sources(${target} PRIVATE "${_controls_source}" "${player_src}/player_controls_store.cpp" "${player_src}/player_input_capture.cpp" "${player_src}/player_preferences_file.cpp")
    if(MAG_RETAIL_V212)
        # Retail 2.12 reads its settings from the installed HDD archive: the connection override is
        # a private copy of that archive that the runtime reads in its place (PS3_HDD0_OVERLAY), made
        # by the same code as on Windows and Linux. The disc view of retail v1.0 is not used.
        mag_v212_require_hdd_overlay("${sdk}")
        # player_settings_file.cpp: the 2.12 world's MAPS port for a blank port (mag::maps_tcp_port).
        set(_overlay_source "${player_src}/player_server_overlay_portable.cpp" "${player_src}/player_settings_file.cpp")
    else()
        set(_overlay_source "${player_src}/player_server_overlay.mm")
    endif()
    target_sources(${target} PRIVATE
        "${player_src}/player_settings_debug.cpp" "${player_src}/player_settings_store.m" "${player_src}/player_settings_macos.m"
        "${player_src}/player_settings_runtime.mm" ${_overlay_source} "${player_src}/player_input_desktop_macos.mm"
        "${player_src}/player_archive.cpp"
        "${player_src}/player_portal.cpp" "${player_src}/player_portal_macos.mm")
    # The panel's Updates row (src/player_update.h): the check, its SHA-256, and the vendored
    # Monocypher for Ed25519 and BLAKE2b (third-party C, built without warnings).
    target_sources(${target} PRIVATE "${player_src}/player_update.cpp" "${player_src}/player_update_download.cpp"
        "${player_src}/player_update_install.cpp" "${player_src}/player_update_restore.cpp" "${player_src}/player_update_ui.cpp" "${player_src}/player_update_macos.mm" "${player_src}/player_sha256.cpp"
        "${player_src}/third_party/monocypher/monocypher.c" "${player_src}/third_party/monocypher/monocypher-ed25519.c")
    set_source_files_properties("${player_src}/third_party/monocypher/monocypher.c" "${player_src}/third_party/monocypher/monocypher-ed25519.c"
        TARGET_DIRECTORY ${target} PROPERTIES COMPILE_OPTIONS "-w")
    set_property(SOURCE "${player_src}/main.cpp" TARGET_DIRECTORY ${target}
        APPEND PROPERTY COMPILE_DEFINITIONS MAG_PLAYER_SETTINGS=1)
    set_source_files_properties("${player_src}/player_settings_store.m" "${player_src}/player_settings_macos.m"
        "${player_src}/player_settings_runtime.mm" "${player_src}/player_server_overlay.mm" "${player_src}/player_input_desktop_macos.mm"
        "${player_src}/player_portal_macos.mm" "${player_src}/player_update_macos.mm"
        TARGET_DIRECTORY ${target} PROPERTIES COMPILE_OPTIONS "-fobjc-arc")
    set_source_files_properties(${_overlay_source} TARGET_DIRECTORY ${target}
        PROPERTIES INCLUDE_DIRECTORIES "${sdk}/runtime/ppu")
    set_property(TARGET ${target} PROPERTY OBJCXX_STANDARD 20)
    target_link_libraries(${target} PRIVATE ZLIB::ZLIB "-framework AppKit" "-framework QuartzCore" "-framework GameController" "-framework CoreGraphics")

    # Forward the SDK's existing input unchanged unless the panel owns input.
    # The SDL controller seam (player_input_sdl_pad.c) is shared with the Linux controls adapter.
    target_sources(ps3recomp_runtime PRIVATE "${player_src}/player_input_macos.m" "${player_src}/player_input_sdl_pad.c")
    set_source_files_properties("${player_src}/player_input_macos.m" "${player_src}/player_input_sdl_pad.c"
        DIRECTORY "${sdk}" PROPERTIES INCLUDE_DIRECTORIES "${sdk}")
    set_property(SOURCE "${sdk}/libs/input/cellPad.c" DIRECTORY "${sdk}"
        APPEND PROPERTY COMPILE_DEFINITIONS SDL_GameControllerGetButton=mag_player_controller_button
        SDL_GameControllerGetAxis=mag_player_controller_axis
        SDL_GameControllerUpdate=mag_player_controller_update SDL_GameControllerOpen=mag_player_controller_open
        SDL_GameControllerClose=mag_player_controller_close SDL_GameControllerGetAttached=mag_player_controller_attached
        SDL_GameControllerSetPlayerIndex=mag_player_controller_set_player_index)
    set_property(SOURCE "${sdk}/libs/input/pad_macos.m" DIRECTORY "${sdk}"
        APPEND PROPERTY COMPILE_DEFINITIONS ps3recomp_pad_macos_state=mag_sdk_pad_macos_state
        ps3recomp_pad_macos_buttons=mag_sdk_pad_macos_buttons)
    if(MAG_RETAIL_V212)
        # No rendering-resolution adapter for retail 2.12, as on Windows and Linux: the window shows
        # the row disabled and the game renders at 100%.
        set_property(SOURCE "${player_src}/player_settings_macos.m" "${player_src}/player_settings_runtime.mm"
            TARGET_DIRECTORY ${target} APPEND PROPERTY COMPILE_DEFINITIONS MAG_PLAYER_RENDER_SCALE_SUPPORTED=0)
        return()
    endif()
    # Intercept only Metal's backend registration. The SDK draw engine and its
    # original backend remain intact, and native scale returns that exact backend.
    include("${CMAKE_CURRENT_FUNCTION_LIST_DIR}/MagRenderScale.cmake")
    mag_enable_player_render_scale(${target} "${sdk}" metal)
endfunction()
