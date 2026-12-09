/* PhotoStudio GEGL Warp bridge ABI v2 contract.
 * The compiled DLL is intentionally not vendored; see docs/GEGL_WARP.md.
 */
#ifndef PHOTOSTUDIO_GEGL_WARP_BRIDGE_V2_H
#define PHOTOSTUDIO_GEGL_WARP_BRIDGE_V2_H
#include <stdint.h>
#ifdef _WIN32
# define PSG_EXPORT __declspec(dllexport)
#else
# define PSG_EXPORT __attribute__((visibility("default")))
#endif
#ifdef __cplusplus
extern "C" {
#endif

typedef struct { float x, y; } PSGPointV2;
typedef struct {
    const PSGPointV2 *points;
    uint32_t point_count;
    float radius_px;
    float strength_percent; /* signed GEGL percentage, not the UI intensity */
} PSGStrokeV2;
typedef struct { float x, y, radius_px; } PSGProtectionV2;

enum PSGWarpStatusV2 {
    PSG_WARP_OK = 0,
    PSG_WARP_INVALID_ARGUMENT = 1,
    PSG_WARP_UNAVAILABLE = 2,
    PSG_WARP_GEGL_FAILURE = 3,
    PSG_WARP_BUFFER_TOO_SMALL = 4
};

PSG_EXPORT uint32_t ps_gegl_warp_abi_version_v2(void);
/* RGBA buffers use 4 bytes/pixel. displacement is interleaved float2 and its
 * stride is bytes. Every stride must be >= width * pixel size. On success,
 * displacement[x,y] is (source_sample_x - output_x,
 * source_sample_y - output_y) in image pixel coordinates, i.e. adding the
 * field to an output coordinate gives the source coordinate used to render
 * that output pixel. Output RGBA and displacement are both written.
 * The implementation must replay each complete point list as ONE GEGL Warp
 * operation, then proceed to the next finished user stroke. Protection zones
 * restore both source image and coordinate-map values after each stroke.
 */
PSG_EXPORT int32_t ps_gegl_warp_process_v2(
    const uint8_t *rgba_in, int32_t width, int32_t height, int32_t rgba_in_stride,
    const PSGStrokeV2 *strokes, uint32_t stroke_count,
    const PSGProtectionV2 *protection, uint32_t protection_count,
    uint8_t *rgba_out, int32_t rgba_out_stride,
    float *displacement_out, int32_t displacement_stride,
    char *error_utf8, uint32_t error_capacity);
PSG_EXPORT int32_t ps_gegl_warp_last_error_v2(char *error_utf8, uint32_t capacity);
#ifdef __cplusplus
}
#endif
#endif
