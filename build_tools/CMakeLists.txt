cmake_minimum_required(VERSION 3.16)
project(photostudio_gegl_warp_bridge LANGUAGES CXX)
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
