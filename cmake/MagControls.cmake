# Opt-in game controls adapter (docs/native-controls.md): keyboard and mouse play through the
# portable input engine, connected to the engine image by the `controls` lift hook stage.
# With MAG_GAME_CONTROLS off (the default) this file defines the option only: no file is read, no
# source, definition or library is added and receipts are unchanged.
option(MAG_GAME_CONTROLS "Build the game controls adapter into the mage_g engine" OFF)

# Adds the adapter to `target` and returns its receipt entries in MAG_GAME_CONTROLS_RECEIPT_EXTRA.
function(mag_enable_game_controls target)
    set(MAG_GAME_CONTROLS_RECEIPT_EXTRA "" PARENT_SCOPE)
    if(NOT MAG_GAME_CONTROLS)
        return()
    endif()
    get_filename_component(_root "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/.." ABSOLUTE)
    set(_src "${_root}/src")
    set(_controls "${_src}/game_controls")
    if(NOT MAG_IMAGE STREQUAL "mage_g")
        # Only macOS runs setup in the launcher. Give its existing Rust-backed editor
        # the engine's catalog, without attaching gameplay hooks or reading a lift.
        if(APPLE AND MAG_INPUT_RUST)
            target_sources(${target} PRIVATE "${_controls}/mag_game_controls_catalog.cpp")
            set_property(SOURCE "${_src}/player_settings_runtime.mm" TARGET_DIRECTORY ${target}
                APPEND PROPERTY COMPILE_DEFINITIONS MAG_CONTROLS_SETUP=1)
            set(MAG_GAME_CONTROLS_RECEIPT_EXTRA
                "controls-catalog=${_controls}/mag_game_controls_catalog.cpp"
                "controls-setup-build=${CMAKE_CURRENT_FUNCTION_LIST_DIR}/MagControls.cmake"
                PARENT_SCOPE)
        endif()
        return()
    endif()
    if(NOT MAG_INPUT_RUST)
        message(FATAL_ERROR "MAG_GAME_CONTROLS requires MAG_INPUT_RUST=ON (the portable input engine)")
    endif()

    # The lift must carry the controls hook stage, prepared by the current hook tools. The 2.12
    # engine has its own stage and record (tools/v212_controls_hooks.py, docs/native-controls.md 3.1).
    if(MAG_RETAIL_V212)
        set(_prepare "tools/v212_controls_hooks.py --base <2.12 lift> --output <new directory>")
        set(_key v212_controls_hooks)
        set(_tools tools/render_hooks/common.py tools/render_hooks/controls.py tools/v212_controls_hooks.py)
    else()
        set(_prepare "tools/render_hooks/prepare.py --base <lift> --output <new directory> --stage controls")
        set(_key render_adapter_hooks)
        file(GLOB _tools RELATIVE "${_root}" CONFIGURE_DEPENDS "${_root}/tools/render_hooks/*.py")
    endif()
    set(_record "{}")
    if(EXISTS "${RECOMP_DIR}/provenance.json")
        file(READ "${RECOMP_DIR}/provenance.json" _record)
    endif()
    string(JSON _hooks ERROR_VARIABLE _error GET "${_record}" ${_key})
    if(_error)
        message(FATAL_ERROR "MAG_GAME_CONTROLS needs a lift prepared with the controls hooks; run\n  ${_prepare}\nand point RECOMP_DIR at the output.")
    endif()
    string(JSON _schema ERROR_VARIABLE _error GET "${_hooks}" schema_version)
    if(_error OR NOT _schema EQUAL 1)
        message(FATAL_ERROR "RECOMP_DIR hook record has an unsupported schema; prepare the lift again")
    endif()
    if(MAG_RETAIL_V212)
        string(JSON _target ERROR_VARIABLE _error GET "${_hooks}" target)
        if(_error OR NOT _target STREQUAL "retail-v2.12")
            message(FATAL_ERROR "RECOMP_DIR controls hooks are not for retail-v2.12; prepare the lift again")
        endif()
    endif()
    set(_found FALSE)
    string(JSON _count LENGTH "${_hooks}" stages)
    if(_count GREATER 0)
        math(EXPR _last "${_count} - 1")
        foreach(_index RANGE ${_last})
            string(JSON _stage GET "${_hooks}" stages ${_index})
            if(_stage STREQUAL "controls")
                set(_found TRUE)
            endif()
        endforeach()
    endif()
    if(NOT _found)
        message(FATAL_ERROR "RECOMP_DIR was prepared without the controls hook stage; run\n  ${_prepare}")
    endif()
    foreach(_tool IN LISTS _tools)
        string(JSON _expected ERROR_VARIABLE _error GET "${_hooks}" tools "${_tool}")
        file(SHA256 "${_root}/${_tool}" _actual)
        if(_error OR NOT _actual STREQUAL _expected)
            message(FATAL_ERROR "RECOMP_DIR was prepared by a different ${_tool}; prepare it again")
        endif()
    endforeach()
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${RECOMP_DIR}/provenance.json")

    # Only the rewritten lifted files see the hook header and guard.
    string(JSON _count LENGTH "${_hooks}" changed_outputs)
    set(_changed "")
    if(_count GREATER 0)
        math(EXPR _last "${_count} - 1")
        foreach(_index RANGE ${_last})
            string(JSON _name GET "${_hooks}" changed_outputs ${_index})
            list(APPEND _changed "${RECOMP_DIR}/${_name}")
        endforeach()
    endif()
    if(_changed)
        set_property(SOURCE ${_changed} TARGET_DIRECTORY ${target} APPEND PROPERTY INCLUDE_DIRECTORIES "${_controls}")
        set_property(SOURCE ${_changed} TARGET_DIRECTORY ${target} APPEND PROPERTY COMPILE_DEFINITIONS MAG_GAME_CONTROLS_HOOKS=1)
    endif()

    set(_sources
        "${_controls}/mag_game_controls_adapter.cpp" "${_controls}/mag_game_controls_catalog.cpp"
        "${_controls}/mag_game_controls_aim_marker.cpp"
        "${_controls}/mag_game_controls_guest.cpp" "${_controls}/mag_game_controls_hooks.cpp"
        "${_controls}/mag_game_controls_mouse_aim.cpp" "${_controls}/mag_game_controls_runtime.cpp")
    if(NOT APPLE)
        # macOS adds the portable player-controls module with its settings UI and its desktop
        # capture backend (MagPlayerSettings.cmake). Elsewhere add the module here.
        foreach(_name player_controls_rust player_controls_store player_controls_settings
                player_input_capture player_preferences_file)
            list(APPEND _sources "${_src}/${_name}.cpp")
        endforeach()
    endif()
    # Keyboard/mouse desktop capture: "macos" (MagPlayerSettings.cmake), "win32" for the Win32 game
    # window of Windows, "sdl" for the SDL2 game window of Linux and other non-Apple, non-Windows
    # hosts, "none" (refuses visibly) for a host without a backend.
    # MAG_GAME_CONTROLS_DESKTOP overrides the choice for configure-only fixtures.
    if(DEFINED MAG_GAME_CONTROLS_DESKTOP)
        set(_desktop "${MAG_GAME_CONTROLS_DESKTOP}")
    elseif(APPLE)
        set(_desktop macos)
    elseif(WIN32)
        set(_desktop win32)
    else()
        set(_desktop sdl)
    endif()
    if(_desktop STREQUAL "sdl")
        if(DEFINED PS3RECOMP_PAD_SDL_KEYBOARD AND NOT PS3RECOMP_PAD_SDL_KEYBOARD)
            message(FATAL_ERROR "MAG_GAME_CONTROLS needs PS3RECOMP_PAD_SDL_KEYBOARD=ON: the SDL desktop capture "
                                "runs from the window pump's keyboard sample")
        endif()
        list(APPEND _sources "${_src}/player_desktop_capture_core.cpp" "${_src}/player_input_desktop_sdl.cpp")
        # The SDK's SDL seams, renamed on its own sources only: cellPad's GameController calls reach
        # the capture layer (shared with macOS), and the window pump's keyboard-pad sample and state
        # pass through player_input_sdl_keyboard.c.
        set(_sdk_seams "${_src}/player_input_sdl_pad.c" "${_src}/player_input_sdl_keyboard.c")
        target_sources(ps3recomp_runtime PRIVATE ${_sdk_seams})
        set_source_files_properties(${_sdk_seams} DIRECTORY "${PS3RECOMP_DIR}"
            PROPERTIES INCLUDE_DIRECTORIES "${PS3RECOMP_DIR}")
        set_property(SOURCE "${PS3RECOMP_DIR}/libs/input/cellPad.c" DIRECTORY "${PS3RECOMP_DIR}"
            APPEND PROPERTY COMPILE_DEFINITIONS SDL_GameControllerGetButton=mag_player_controller_button
            SDL_GameControllerGetAxis=mag_player_controller_axis
            SDL_GameControllerUpdate=mag_player_controller_update SDL_GameControllerOpen=mag_player_controller_open
            SDL_GameControllerClose=mag_player_controller_close SDL_GameControllerGetAttached=mag_player_controller_attached
            SDL_GameControllerSetPlayerIndex=mag_player_controller_set_player_index)
        set_property(SOURCE "${PS3RECOMP_DIR}/libs/input/pad_sdl_keyboard.c" DIRECTORY "${PS3RECOMP_DIR}"
            APPEND PROPERTY COMPILE_DEFINITIONS ps3recomp_pad_sdl_keyboard_sample=mag_sdk_pad_sdl_keyboard_sample
            ps3recomp_pad_sdl_keyboard_state=mag_sdk_pad_sdl_keyboard_state)
        # The runtime already requires SDL2 here and links it; the backend needs its headers too.
        find_package(SDL2 QUIET)
        if(TARGET SDL2::SDL2)
            target_link_libraries(${target} PRIVATE SDL2::SDL2)
        elseif(SDL2_FOUND)
            target_include_directories(${target} PRIVATE ${SDL2_INCLUDE_DIRS})
            target_link_libraries(${target} PRIVATE ${SDL2_LIBRARIES})
        endif()
    elseif(_desktop STREQUAL "win32")
        if(DEFINED PS3RECOMP_NATIVE_OSK_WINDOWS AND NOT PS3RECOMP_NATIVE_OSK_WINDOWS)
            message(FATAL_ERROR "MAG_GAME_CONTROLS needs PS3RECOMP_NATIVE_OSK_WINDOWS=ON: the Win32 desktop capture "
                                "runs from the window pump calls the native on-screen keyboard shares")
        endif()
        list(APPEND _sources "${_src}/player_desktop_capture_core.cpp" "${_src}/player_input_desktop_win32.cpp"
            "${_src}/player_input_win32_map.c")
        # The SDK's Win32 seams, renamed on its own sources only: cellPad's controller readings reach
        # the capture layer and its keyboard fallback goes quiet while the adapter owns the keyboard
        # (player_input_win32_pad.c); the game window's pump calls shared with the on-screen keyboard
        # pass through player_input_win32_window.c, in the Vulkan and the D3D12 backend alike.
        # Controllers come through XInput, or through SDL2's GameController API when the runtime
        # reads them that way (PS3RECOMP_PAD_USE_SDL2, cmake/MagRuntimeOptions.cmake): then the SDL
        # seam shared with macOS and Linux (player_input_sdl_pad.c) takes them, and
        # player_input_win32_pad.c keeps only the keyboard fallback.
        set(_sdk_seams "${_src}/player_input_win32_pad.c" "${_src}/player_input_win32_window.c")
        if(PS3RECOMP_PAD_USE_SDL2)
            list(APPEND _sdk_seams "${_src}/player_input_sdl_pad.c")
        endif()
        target_sources(ps3recomp_runtime PRIVATE ${_sdk_seams})
        set_source_files_properties(${_sdk_seams} DIRECTORY "${PS3RECOMP_DIR}"
            PROPERTIES INCLUDE_DIRECTORIES "${PS3RECOMP_DIR}")
        if(PS3RECOMP_PAD_USE_SDL2)
            set_property(SOURCE "${_src}/player_input_win32_pad.c" DIRECTORY "${PS3RECOMP_DIR}"
                APPEND PROPERTY COMPILE_DEFINITIONS MAG_PAD_SDL2=1)
            set_property(SOURCE "${PS3RECOMP_DIR}/libs/input/cellPad.c" DIRECTORY "${PS3RECOMP_DIR}"
                APPEND PROPERTY COMPILE_DEFINITIONS SDL_GameControllerGetButton=mag_player_controller_button
                SDL_GameControllerGetAxis=mag_player_controller_axis
                SDL_GameControllerUpdate=mag_player_controller_update SDL_GameControllerOpen=mag_player_controller_open
                SDL_GameControllerClose=mag_player_controller_close SDL_GameControllerGetAttached=mag_player_controller_attached
                SDL_GameControllerSetPlayerIndex=mag_player_controller_set_player_index
                GetAsyncKeyState=mag_player_get_async_key_state)
        else()
            set_property(SOURCE "${PS3RECOMP_DIR}/libs/input/cellPad.c" DIRECTORY "${PS3RECOMP_DIR}"
                APPEND PROPERTY COMPILE_DEFINITIONS XInputGetState=mag_player_xinput_get_state
                GetAsyncKeyState=mag_player_get_async_key_state)
        endif()
        foreach(_video rsx_vulkan_backend.c rsx_d3d12_backend.c)
            set_property(SOURCE "${PS3RECOMP_DIR}/libs/video/${_video}" DIRECTORY "${PS3RECOMP_DIR}"
                APPEND PROPERTY COMPILE_DEFINITIONS osk_native_win32_set_window=mag_player_win32_set_window
                osk_native_win32_pump=mag_player_win32_pump osk_native_win32_handle_message=mag_player_win32_message)
        endforeach()
        # Raw Input, the cursor and the foreground window.
        target_link_libraries(${target} PRIVATE user32)
    elseif(_desktop STREQUAL "none")
        list(APPEND _sources "${_controls}/mag_game_controls_desktop_none.cpp")
    elseif(NOT _desktop STREQUAL "macos")
        message(FATAL_ERROR "MAG_GAME_CONTROLS_DESKTOP must be macos, win32, sdl or none")
    endif()
    # Keyboard and mouse button prompts (docs/native-controls.md, section 12), with the key names of
    # the host's keyboard layout: AppKit's text input sources on macOS, Win32 on Windows, SDL on Linux.
    list(APPEND _sources "${_controls}/mag_game_controls_prompts.cpp" "${_controls}/mag_game_controls_icons.cpp"
        "${_controls}/mag_game_controls_prompts_runtime.cpp" "${_src}/player_prompt_labels.cpp"
        "${_src}/player_prompt_image.cpp" "${_controls}/mag_game_controls_shapes.cpp"
        "${_controls}/mag_game_controls_shape_identities.cpp" "${_src}/player_prompt_art.cpp"
        "${_src}/player_prompt_lettering.cpp")
    if(NOT MAG_PLAYER_PORTABLE_SETTINGS_ENABLED AND (APPLE OR MAG_RETAIL_V212))
        # The icon identities are SHA-256 digests; elsewhere the v1.0 player settings already build it.
        list(APPEND _sources "${_src}/player_sha256.cpp")
    endif()
    if(MAG_RETAIL_V212 AND NOT MAG_PLAYER_PORTABLE_SETTINGS_ENABLED AND _desktop MATCHES "^(win32|sdl)$")
        # Standalone adapter configurations can omit the portable settings window.
        list(APPEND _sources "${_controls}/mag_game_controls_settings_none.cpp")
    endif()
    if(_desktop STREQUAL "macos")
        list(APPEND _sources "${_src}/player_prompt_labels_macos.mm")
        set_source_files_properties("${_src}/player_prompt_labels_macos.mm" TARGET_DIRECTORY ${target}
            PROPERTIES COMPILE_OPTIONS "-fobjc-arc")
        target_link_libraries(${target} PRIVATE "-framework Carbon" "-framework Foundation")
    elseif(_desktop STREQUAL "win32")
        list(APPEND _sources "${_src}/player_prompt_labels_win32.cpp")
    elseif(_desktop STREQUAL "sdl")
        list(APPEND _sources "${_src}/player_prompt_labels_sdl.cpp")
    else()
        list(APPEND _sources "${_src}/player_prompt_labels_none.cpp")
    endif()
    if(NOT APPLE)
        # The Windows/Linux settings window gets the Controls pages, holds gameplay input while it
        # is open, and opens on F10 from the pump seams below (src/player_settings_session.h).
        set_property(SOURCE "${_src}/player_settings_form.cpp" "${_src}/player_settings_session.cpp"
            TARGET_DIRECTORY ${target} APPEND PROPERTY COMPILE_DEFINITIONS MAG_PLAYER_SETTINGS_CONTROLS=1)
        set_property(SOURCE "${_src}/player_settings_session.cpp"
            TARGET_DIRECTORY ${target} APPEND PROPERTY COMPILE_DEFINITIONS MAG_PLAYER_INPUT_HOLD=1)
    endif()
    target_sources(${target} PRIVATE ${_sources})
    set_source_files_properties(${_sources} TARGET_DIRECTORY ${target} PROPERTIES
        INCLUDE_DIRECTORIES "${RECOMP_DIR};${PS3RECOMP_DIR}/runtime;${PS3RECOMP_DIR};${PS3RECOMP_DIR}/include;${_src};${_controls}")
    set(MAG_GAME_CONTROLS_RECEIPT_EXTRA
        "game-controls-sources=${_controls}"
        "game-controls-build=${CMAKE_CURRENT_FUNCTION_LIST_DIR}/MagControls.cmake"
        PARENT_SCOPE)
endfunction()
