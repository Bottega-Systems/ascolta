cmake_minimum_required(VERSION 3.20)

# The SDK is not vendored: clone it next to this directory (see plugin/README.md).
# Keeping a third-party SDK out of the repository keeps the clone small and keeps its
# licence its own business.
set(VST3_SDK_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../external/vst3sdk"
    CACHE PATH "Path to the Steinberg VST3 SDK")

if(NOT EXISTS "${VST3_SDK_ROOT}/CMakeLists.txt")
    message(FATAL_ERROR
        "VST3 SDK not found at ${VST3_SDK_ROOT}.\n"
        "See plugin/README.md for the two commands that fetch it.")
endif()

project(AscoltaBridge VERSION 1.0.0)

# No UI: the plugin has no editor, so none of VSTGUI is needed and skipping it avoids
# a large submodule and a pile of build time.
set(SMTG_ADD_VSTGUI OFF CACHE BOOL "" FORCE)
set(SMTG_ENABLE_VSTGUI_SUPPORT OFF CACHE BOOL "" FORCE)
set(SMTG_CREATE_PLUGIN_LINK OFF CACHE BOOL "" FORCE)
set(SMTG_ENABLE_VST3_PLUGIN_EXAMPLES OFF CACHE BOOL "" FORCE)
set(SMTG_ENABLE_VST3_HOSTING_EXAMPLES OFF CACHE BOOL "" FORCE)
set(SMTG_RUN_VST_VALIDATOR ON CACHE BOOL "" FORCE)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_subdirectory("${VST3_SDK_ROOT}" "${CMAKE_CURRENT_BINARY_DIR}/vst3sdk")

smtg_add_vst3plugin(AscoltaBridge
    source/version.h
    source/bridge_shm.h
    source/plugin.cpp
)

target_link_libraries(AscoltaBridge PRIVATE sdk)
target_include_directories(AscoltaBridge PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/source")

if(MSVC)
    target_compile_options(AscoltaBridge PRIVATE /W4)
endif()
