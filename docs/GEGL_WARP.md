# Optional GEGL Warp backend (ABI v2 contract)

PhotoStudio keeps `warp_engine.py` as the default CPU implementation. New UI
strokes are serialized as one ordered `points` polyline with shared `radius`
and signed user `strength`; old saved strokes using `x0/y0/x1/y1` are not
rewritten and are always rendered with the compatible legacy engine.

## Runtime selection

The ctypes loader is in `gegl_warp_backend.py` and never edits `PATH`.
For a Windows private runtime, set:

```powershell
$env:PHOTOSTUDIO_WARP_BACKEND = 'gegl'
$env:PHOTOSTUDIO_GEGL_ROOT = 'C:\PhotoStudio\gegl-runtime'
# Optional override if the bridge DLL is elsewhere:
$env:PHOTOSTUDIO_GEGL_BRIDGE = 'C:\PhotoStudio\gegl-runtime\bin\photostudio_gegl_warp.dll'
python main.py
```

To return to the built-in CPU engine, unset `PHOTOSTUDIO_WARP_BACKEND` or set
it to `legacy`. Missing DLLs, ABI mismatch, or a failed GEGL request are caught
and fall back to the CPU engine. `gegl_warp_backend.availability()` reports
whether the native ABI v2 bridge actually initializes; merely finding a DLL is
not reported as proof of GEGL functionality.

The loader adds only private DLL search directories using
`os.add_dll_directory`. It does not copy arbitrary MSYS2 files or mutate
`PATH`. GEGL/Babl plugin discovery is configured for the private runtime at
initialization. A deployable runtime must be assembled from one pinned,
redistributable build and contain its dependency/license manifest.

## Geometry contract and validation

`build_tools/gegl_warp_bridge_v2.h` defines the binary ABI. A complete stroke
is one path and one GEGL Warp operation; completed strokes are replayed in
recipe order. Radius stays in image pixels. UI strength is converted separately
to signed GEGL percent (`[-100, 100]`), so the historical pixel displacement
is never passed through as a GEGL percentage; Alt retains the reverse sign.

The returned float2 is the actual output of GEGL's `gegl:warp` operation on
its native two-float displacement map. It is fed unchanged to
`gegl:map-relative` with `scaling=1.0` and the linear sampler, matching the
bilinear field interpolation used for fractional eraser/mask coordinates. In the map-relative pixel-center
coordinate system, source sample position is `output_position + field`; the
field therefore means **source sample coordinate minus output pixel
coordinate**, in image pixels. For a rightward drag, GEGL's Warp map records
previous-minus-current (a negative X component), and map-relative adds that
negative delta to source coordinates. No duplicate CPU displacement formula
or coordinate-ramp approximation is used to render or map coordinates.
Protection zones restore the incoming float2 map value at protected output
pixels after each completed stroke. Tests encode source x/y in an image and
check its `gegl:map-relative` result against the returned field. This makes
image rendering, erasing, mask projection, and layer alpha hit testing share
one displacement field. The Python caller checks dimensions, strides, finite
points/parameters and finite output fields; the bridge validates pointers/counts
and reports status plus UTF-8 detail.

`tests/test_warp_polyline.py` contains invariant tests for collinear event
subdivision, signed direction, identity, alpha, protection and legacy recipes.
The native field-vs-render test runs only when an ABI v2 bridge is installed;
it encodes source x/y in a ramp and checks the field against the rendered
pixels. It is deliberately not marked as passed in environments without that
bridge.

## Packaging and licenses

No GEGL/Babl/GLib DLLs or GEGL plugins are vendored by this repository. The
GEGL source tree's `COPYING.LESSER` and `operations/common-cxx/warp.cc` identify
GEGL/the built-in `gegl:warp` operation as LGPL-3.0-or-later. Babl's `COPYING`
is LGPL-3.0-or-later; GLib's `COPYING` points to LGPL-2.1-or-later. This is a
source-level license review, not approval of an assembled runtime. The exact
binary versions, GEGL plugin files and their individual licenses, compiler
runtime dependencies, notices and source/offer obligations depend on the
selected distributor/build. Record those in a runtime manifest before shipping;
do not bundle unrelated plugins. No MSYS2 directory-wide DLL copy is approved.

## Building and current validation limits

The ABI v2 C++ implementation is `build_tools/gegl_warp_bridge_v2.cpp` with
its public contract in `build_tools/gegl_warp_bridge_v2.h`. Build it against a
selected GEGL 0.4 SDK (CMake + pkg-config required by the supplied
`build_tools/CMakeLists.txt`):

```powershell
cmake -S build_tools -B build-gegl -G Ninja
cmake --build build-gegl --config Release
```

The resulting DLL and a pinned private GEGL runtime are not included in this
checkout. Run the native lifecycle smoke test after building with
`ctest --test-dir build-gegl --output-on-failure`.

Resource ownership follows GEGL 0.4.72's API contract: `gegl_buffer_new`,
`gegl_node_new`, and `gegl_path_new` return reference-counted GObjects owned by
the caller and are held by pointer-typed `unique_ptr` deleters. The opaque
`GeglBuffer*`, `GeglNode*`, and `GeglPath*` are not cast to `GObject*`.
`gegl_node_new_child` returns transfer-none nodes owned by their parent graph,
so the bridge keeps them borrowed and lets the root graph release them on
success, early return, or exception. The C++ source has compile-time checks for
the typed deleter invocations; the CTest smoke test exercises repeated success,
zero-stroke identity, and invalid-argument cleanup.

This Linux sandbox has no GEGL development SDK, CMake, or pkg-config, so the
C++ bridge cannot be compiled or exercised here; the native GEGL tests will
remain unverified until built and run against the matching Windows runtime.
Consequently the bridge's exact GEGL sign/interpolation behavior and Windows
plugin deployment still require the documented ramp tests on Windows before
this backend can be called verified or ship-ready. The default legacy backend is runnable without
GEGL, and requesting GEGL safely falls back when the native probe fails.

The bridge ABI returns the image rendered by `gegl:map-relative` and the exact
float2 map consumed by that operation in the same call. GEGL Warp is run once
per completed user stroke on the cumulative displacement map; the final map is
then applied to RGBA input. `availability()` performs a real small `gegl:warp`
plus `gegl:map-relative` probe and checks for finite, nonzero displacement,
rather than only checking whether the DLL loads.
