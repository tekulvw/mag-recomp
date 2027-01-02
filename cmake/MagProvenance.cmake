# The build receipt step (tools/provenance.py), run after the executable links.
#
# Its arguments name every recorded input by absolute path, so they grow with the build folder's
# path and with each new receipt entry. On Windows CMake puts such a command in a batch file, and
# cmd.exe loses track of quoted paths (a folder with a space) once the text after the program name
# passes 8191 characters: the step then gets the batch file's own error handling as arguments, and
# the build reports success although no receipt was written. So the arguments go into a file, one
# per line, and the command keeps the same few paths however many entries there are.
#
# mag_record_build(<target> ARGUMENTS <argument>...)
# Expects MAG_TOOL_ENV and Python3_EXECUTABLE. --binary stays on the command line: it is the one
# argument that depends on the build configuration.
get_filename_component(MAG_PROVENANCE_TOOL "${CMAKE_CURRENT_LIST_DIR}/../tools/provenance.py" ABSOLUTE)
function(mag_record_build target)
    cmake_parse_arguments(PARSE_ARGV 1 _record "" "" "ARGUMENTS")
    set(_file "${CMAKE_CURRENT_BINARY_DIR}/${target}.provenance-arguments.txt")
    string(JOIN "\n" _lines ${_record_ARGUMENTS})
    # Rewritten only when its content changes; the link dependency then runs this step again.
    file(GENERATE OUTPUT "${_file}" CONTENT "${_lines}\n" NEWLINE_STYLE UNIX)
    set_property(TARGET ${target} APPEND PROPERTY LINK_DEPENDS "${_file}")
    add_custom_command(TARGET ${target} POST_BUILD
        COMMAND ${MAG_TOOL_ENV} "${Python3_EXECUTABLE}" "${MAG_PROVENANCE_TOOL}"
                --binary "$<TARGET_FILE:${target}>" --arguments-file "${_file}"
        VERBATIM)
endfunction()
