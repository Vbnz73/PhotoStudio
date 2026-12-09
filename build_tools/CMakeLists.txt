cmake_minimum_required(VERSION 3.16)
project(photostudio_gegl_warp_bridge LANGUAGES CXX)
include(CTest)
find_package(PkgConfig REQUIRED)
pkg_check_modules(GEGL REQUIRED IMPORTED_TARGET gegl-0.4)
add_library(photostudio_gegl_warp SHARED gegl_warp_bridge_v2.cpp)
target_compile_features(photostudio_gegl_warp PRIVATE cxx_std_17)
target_include_directories(photostudio_gegl_warp PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
target_link_libraries(photostudio_gegl_warp PRIVATE PkgConfig::GEGL)
set_target_properties(photostudio_gegl_warp PROPERTIES
  OUTPUT_NAME photostudio_gegl_warp
  CXX_VISIBILITY_PRESET hidden
  VISIBILITY_INLINES_HIDDEN YES)

if(BUILD_TESTING)
  add_executable(test_gegl_warp_bridge_resources
    ${CMAKE_CURRENT_SOURCE_DIR}/../tests/test_gegl_warp_bridge_resources.cpp)
  target_compile_features(test_gegl_warp_bridge_resources PRIVATE cxx_std_17)
  target_include_directories(test_gegl_warp_bridge_resources PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
  target_link_libraries(test_gegl_warp_bridge_resources PRIVATE photostudio_gegl_warp)
  add_test(NAME gegl_warp_bridge_resource_lifecycle
           COMMAND test_gegl_warp_bridge_resources)
endif()
