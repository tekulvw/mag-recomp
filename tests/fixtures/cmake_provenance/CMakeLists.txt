cmake_minimum_required(VERSION 3.20)
project(mag_provenance_fixture C)
find_package(Python3 3.11 COMPONENTS Interpreter REQUIRED)
set(MAG_TOOL_ENV "${CMAKE_COMMAND}" -E env "MAG_WORKSPACE=${CMAKE_CURRENT_SOURCE_DIR}")
include("${MAG_REPO}/cmake/MagProvenance.cmake")
set(MAG_PROVENANCE_TOOL "${CMAKE_CURRENT_SOURCE_DIR}/record.py")
add_executable(MagRecomp main.c)
# Two steps, as the Windows build has: CMake then runs them from one batch file when they are long.
add_custom_command(TARGET MagRecomp POST_BUILD
    COMMAND "${CMAKE_COMMAND}" -E copy_if_different "${CMAKE_CURRENT_SOURCE_DIR}/main.c" "$<TARGET_FILE_DIR:MagRecomp>"
    VERBATIM)
set(extras "")
foreach(i RANGE 1 ${ENTRIES})
    list(APPEND extras --receipt-extra "fixture-entry-${i}=${CMAKE_CURRENT_SOURCE_DIR}/src/fixture_entry_${i}.cpp")
endforeach()
mag_record_build(MagRecomp ARGUMENTS --sdk "${CMAKE_CURRENT_SOURCE_DIR}/sdk" --recomp "${CMAKE_CURRENT_SOURCE_DIR}/lift" ${extras})
