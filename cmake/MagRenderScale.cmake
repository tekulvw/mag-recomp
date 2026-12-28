# Intercept registration in the one SDK backend source, leaving the engine
# unchanged. Both retail targets get the scale adapter, which passes the backend through
# at 100%. The marker sits inside it and sees physical pixels.
# Live 2.12 controls need target dimensions even before the player selects Marker.
function(mag_enable_player_render_scale target sdk backend)
    get_filename_component(player_src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../src" ABSOLUTE)
    set(_marker "${player_src}/mag_picture_marker.cpp")
    target_sources(${target} PRIVATE "${_marker}")
    set_source_files_properties("${_marker}" TARGET_DIRECTORY ${target}
        PROPERTIES INCLUDE_DIRECTORIES "${sdk}")
    if(backend STREQUAL "metal")
        set(_backend_source "${sdk}/libs/video/rsx_metal_backend.m")
    elseif(backend STREQUAL "vulkan")
        set(_backend_source "${sdk}/libs/video/rsx_vulkan_backend.c")
    else()
        message(FATAL_ERROR "mag_enable_player_render_scale: no adapter for the ${backend} backend")
    endif()
    set_property(SOURCE "${_backend_source}" DIRECTORY "${sdk}"
        APPEND PROPERTY COMPILE_DEFINITIONS rsx_draw_engine_set_backend=mag_picture_marker_set_backend)

    if(MAG_RETAIL_V212)
        target_compile_definitions(${target} PRIVATE MAG_GUN_MARKER_PROVIDER=1)
        if(MAG_GAME_CONTROLS AND MAG_IMAGE STREQUAL "mage_g")
            # Setup can edit the choice, but only the engine can switch during play.
            set_property(SOURCE "${_marker}" TARGET_DIRECTORY ${target}
                APPEND PROPERTY COMPILE_DEFINITIONS MAG_PICTURE_MARKER_LIVE=1)
        endif()
    endif()

    # main.cpp decides what the scale means for the game's own smoothing (src/mag_edge_smoothing.h).
    set_property(SOURCE "${player_src}/main.cpp" TARGET_DIRECTORY ${target}
        APPEND PROPERTY COMPILE_DEFINITIONS MAG_PLAYER_RENDER_SCALE_SUPPORTED=1)
    set(_adapter "${player_src}/player_render_scale.cpp")
    target_sources(${target} PRIVATE "${_adapter}")
    set_source_files_properties("${_adapter}" TARGET_DIRECTORY ${target}
        PROPERTIES INCLUDE_DIRECTORIES "${sdk}")
    set_property(SOURCE "${_marker}" TARGET_DIRECTORY ${target}
        APPEND PROPERTY COMPILE_DEFINITIONS MAG_PICTURE_MARKER_SCALE=1)
    if(backend STREQUAL "vulkan")
        set_property(SOURCE "${_adapter}" TARGET_DIRECTORY ${target}
            APPEND PROPERTY COMPILE_DEFINITIONS MAG_PLAYER_RENDER_SCALE_VULKAN=1)
    endif()
endfunction()
