cmake_minimum_required(VERSION 3.16)

set(version_file "${CMAKE_CURRENT_SOURCE_DIR}/VERSION")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${version_file}")
file(READ "${version_file}" firmware_version)
string(STRIP "${firmware_version}" firmware_version)
if(NOT firmware_version MATCHES "^(0|[1-9][0-9]*)[.](0|[1-9][0-9]*)[.](0|[1-9][0-9]*)([.](0|[1-9][0-9]*))?$")
    message(FATAL_ERROR "VERSION must contain a MAJOR.MINOR.PATCH or MAJOR.MINOR.PATCH.BUILD version")
endif()
project(gp100 VERSION "${firmware_version}" LANGUAGES C)

include(CTest)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON) # tools/effect_map.py

set(GP100_ASSET_SOURCE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/assets")
set(GP100_GENERATED_DIR "${CMAKE_CURRENT_BINARY_DIR}/generated")
configure_file(app/version.h.in "${GP100_GENERATED_DIR}/gp100_version.h" @ONLY)
include(cmake/effect_profile.cmake)
include(cmake/core.cmake)

if(CMAKE_CROSSCOMPILING)
    if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
        set(CMAKE_BUILD_TYPE RelWithDebInfo CACHE STRING "Build type" FORCE)
    endif()
    enable_language(ASM)
    include(cmake/firmware.cmake)
elseif(BUILD_TESTING)
    add_subdirectory(tests)
endif()
