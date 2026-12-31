cmake_minimum_required(VERSION 3.24)
project(assetmaker_placebo VERSION 1.0 LANGUAGES C)
set(CMAKE_C_STANDARD 17)
set(CMAKE_C_STANDARD_REQUIRED ON)

# Point these at an independently built/pinned libplacebo 7.387.0 SDK.
# No FetchContent, download, upstream generator or DLL execution during build.
find_path(VAPOURSYNTH_INCLUDE_DIR VapourSynth4.h REQUIRED)
find_path(LIBPLACEBO_INCLUDE_DIR libplacebo/config.h REQUIRED)
find_path(VULKAN_INCLUDE_DIR vulkan/vulkan.h REQUIRED)
find_library(LIBPLACEBO_LIBRARY NAMES placebo libplacebo REQUIRED)
add_library(assetmaker_placebo SHARED assetmaker_placebo.c shared_gpu.c)
target_include_directories(assetmaker_placebo PRIVATE
    "${VAPOURSYNTH_INCLUDE_DIR}" "${LIBPLACEBO_INCLUDE_DIR}" "${VULKAN_INCLUDE_DIR}")
target_link_libraries(assetmaker_placebo PRIVATE "${LIBPLACEBO_LIBRARY}")
if(MSVC)
    target_compile_options(assetmaker_placebo PRIVATE /utf-8)
endif()
if(NOT WIN32)
    target_link_libraries(assetmaker_placebo PRIVATE m)
endif()
set_target_properties(assetmaker_placebo PROPERTIES PREFIX "")
install(TARGETS assetmaker_placebo RUNTIME DESTINATION . LIBRARY DESTINATION .)
install(FILES assetmaker_placebo.c shared_gpu.c shared_gpu.h native_contract.h CMakeLists.txt SOURCES.md
    DESTINATION source)
# Both the repository checkout and the installed source/ tree are rebuildable.
# Installed source carries the licenses beside this CMakeLists, not ../../resources.
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/LICENSE")
    set(ASSETMAKER_LICENSE_DIR "${CMAKE_CURRENT_SOURCE_DIR}")
else()
    get_filename_component(ASSETMAKER_LICENSE_DIR
        "${CMAKE_CURRENT_SOURCE_DIR}/../../resources/vapoursynth/shaders/ravu" ABSOLUTE)
endif()
if(NOT EXISTS "${ASSETMAKER_LICENSE_DIR}/LICENSE" OR
   NOT EXISTS "${ASSETMAKER_LICENSE_DIR}/COPYING.GPL3")
    message(FATAL_ERROR "The complete LGPL/GPL license texts must accompany the source")
endif()
install(FILES "${ASSETMAKER_LICENSE_DIR}/LICENSE"
    "${ASSETMAKER_LICENSE_DIR}/COPYING.GPL3" DESTINATION source)
