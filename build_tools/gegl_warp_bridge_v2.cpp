/* PhotoStudio GEGL Warp bridge ABI v2.
 * The caller owns all buffers. GEGL owns only graph/buffer/path objects created
 * here; every per-stroke object is released on both success and failure.
 */
#include "gegl_warp_bridge_v2.h"
#include <gegl.h>
#include <babl/babl.h>
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <mutex>
#include <memory>
#include <string>
#include <type_traits>
#include <vector>

namespace {
thread_local std::string last_error;
std::once_flag gegl_once;
constexpr int kMaxDimension = 32768;
constexpr uint32_t kMaxStrokes = 100000;
constexpr uint32_t kMaxPointsPerStroke = 1000000;
constexpr uint32_t kMaxProtection = 100000;

void set_error(const char *message) { last_error = message ? message : "Unknown GEGL Warp error"; }
void set_error(const std::string &message) { last_error = message; }

bool finite(float f) { return std::isfinite(static_cast<double>(f)); }

// The GEGL constructors below return GObject-derived objects, but their
// opaque C structs are not convertible to GObject* in C++. Keep deleters
// parameterized on the actual API pointer type; g_object_unref accepts a
// gpointer, so the conversion is the standard object-pointer-to-void-pointer
// conversion (no reinterpret/static cast is involved).
template<class T>
struct GObjectUnref {
    void operator()(T *object) const noexcept {
        if (object) g_object_unref(object);
    }
};
using BufferRef = std::unique_ptr<GeglBuffer, GObjectUnref<GeglBuffer>>;
using NodeRef = std::unique_ptr<GeglNode, GObjectUnref<GeglNode>>;
using PathRef = std::unique_ptr<GeglPath, GObjectUnref<GeglPath>>;
static_assert(std::is_invocable_v<GObjectUnref<GeglBuffer>, GeglBuffer *>);
static_assert(std::is_invocable_v<GObjectUnref<GeglNode>, GeglNode *>);
static_assert(std::is_invocable_v<GObjectUnref<GeglPath>, GeglPath *>);
static_assert(!std::is_invocable_v<GObjectUnref<GeglBuffer>, GObject *> &&
              !std::is_invocable_v<GObjectUnref<GeglNode>, GObject *> &&
              !std::is_invocable_v<GObjectUnref<GeglPath>, GObject *>,
              "GEGL handles must not be passed through an untyped GObject* deleter");

bool validate(const uint8_t *src, int32_t w, int32_t h, int32_t src_stride,
              const PSGStrokeV2 *strokes, uint32_t stroke_count,
              const PSGProtectionV2 *zones, uint32_t zone_count,
              uint8_t *dst, int32_t dst_stride, float *field, int32_t field_stride,
              char *error, uint32_t error_capacity) {
    (void)error; (void)error_capacity;
    if (!src || !dst || !field) { set_error("Input/output image and displacement pointers are required"); return false; }
    if (w <= 0 || h <= 0 || w > kMaxDimension || h > kMaxDimension ||
        static_cast<uint64_t>(w) * static_cast<uint64_t>(h) > 50000000ULL) {
        set_error("Image dimensions exceed the supported limit (max side 32768, max 50 million pixels)"); return false;
    }
    if (src_stride < w * 4 || dst_stride < w * 4 || field_stride < w * 2 * static_cast<int32_t>(sizeof(float))) {
        set_error("Image or float2 displacement stride is smaller than one row"); return false;
    }
    if ((stroke_count && !strokes) || (zone_count && !zones) ||
        stroke_count > kMaxStrokes || zone_count > kMaxProtection) {
        set_error("Stroke/protection pointer or count is invalid"); return false;
    }
    for (uint32_t i = 0; i < stroke_count; ++i) {
        const PSGStrokeV2 &s = strokes[i];
        if (!s.points || s.point_count < 2 || s.point_count > kMaxPointsPerStroke ||
            !finite(s.radius_px) || s.radius_px <= 0 || s.radius_px > 5000.0f || !finite(s.strength_percent) ||
            std::abs(s.strength_percent) > 100.0f) {
            set_error("Stroke has invalid points, radius (must be <= 5000 px), or signed strength percentage"); return false;
        }
        for (uint32_t p = 0; p < s.point_count; ++p) {
            if (!finite(s.points[p].x) || !finite(s.points[p].y)) {
                set_error("Stroke contains a non-finite point"); return false;
            }
        }
    }
    for (uint32_t i = 0; i < zone_count; ++i) {
        if (!finite(zones[i].x) || !finite(zones[i].y) ||
            !finite(zones[i].radius_px) || zones[i].radius_px <= 0) {
            set_error("Protection zone contains a non-finite value or non-positive radius"); return false;
        }
    }
    return true;
}

bool build_canonical_path(const PSGStrokeV2 &stroke, GeglPath *path) {
    // gegl:warp stamps at max(0.5, size * spacing) intervals. Re-sample the
    // whole arc-length at that fixed interval so extra collinear mouse events
    // do not restart its stamp phase at every input point.
    const double step = std::max(0.5, 2.0 * static_cast<double>(stroke.radius_px) * 0.01);
    std::vector<PSGPointV2> points;
    points.reserve(stroke.point_count);
    for (uint32_t n = 0; n < stroke.point_count; ++n) {
        const uint32_t i = stroke.strength_percent < 0.0f ? stroke.point_count - n - 1 : n;
        points.push_back(stroke.points[i]);
    }
    std::vector<double> cumulative(points.size(), 0.0);
    for (size_t i = 1; i < points.size(); ++i) {
        const double dx = points[i].x - points[i - 1].x;
        const double dy = points[i].y - points[i - 1].y;
        cumulative[i] = cumulative[i - 1] + std::hypot(dx, dy);
    }
    const double total = cumulative.back();
    if (!std::isfinite(total)) { set_error("Stroke arc length is not finite"); return false; }
    const uint64_t sample_count = static_cast<uint64_t>(std::ceil(total / step)) + 1;
    if (sample_count > kMaxPointsPerStroke) {
        set_error("Resampled stroke would exceed one million deterministic GEGL path points");
        return false;
    }
    size_t segment = 1;
    uint64_t emitted = 0;
    for (double distance = 0.0; distance < total; distance += step) {
        while (segment + 1 < cumulative.size() && cumulative[segment] < distance) ++segment;
        const double begin = cumulative[segment - 1], end = cumulative[segment];
        const double t = end > begin ? (distance - begin) / (end - begin) : 0.0;
        const double x = points[segment - 1].x + (points[segment].x - points[segment - 1].x) * t;
        const double y = points[segment - 1].y + (points[segment].y - points[segment - 1].y) * t;
        gegl_path_append(path, emitted++ == 0 ? 'M' : 'L', x, y, nullptr);
    }
    gegl_path_append(path, emitted == 0 ? 'M' : 'L',
                     static_cast<double>(points.back().x), static_cast<double>(points.back().y), nullptr);
    return true;
}

bool run_warp_field(const float *src, int32_t w, int32_t h, int32_t src_stride,
                    const PSGStrokeV2 &stroke, float *dst, int32_t dst_stride) {
    for (int y = 0; y < h; ++y)
        std::memcpy(reinterpret_cast<uint8_t *>(dst) + y * dst_stride,
                    reinterpret_cast<const uint8_t *>(src) + y * src_stride, w * 2 * sizeof(float));
    const GeglRectangle extent{0, 0, w, h};
    // gegl:warp itself operates on an unassociated float2 displacement map.
    const Babl *format = babl_format_n(babl_type("float"), 2);
    BufferRef input(gegl_buffer_new(&extent, format));
    if (!input) { set_error("GEGL could not allocate the displacement map"); return false; }
    gegl_buffer_set(input.get(), &extent, 0, format, src, src_stride);
    NodeRef graph(gegl_node_new());
    if (!graph) { set_error("GEGL could not allocate a Warp graph"); return false; }
    GeglNode *source = gegl_node_new_child(graph.get(), "operation", "gegl:buffer-source",
                                            "buffer", input.get(), nullptr);
    GeglNode *warp = gegl_node_new_child(graph.get(), "operation", "gegl:warp", nullptr);
    // gegl_node_new_child returns transfer-none children owned by `graph`.
    // Let NodeRef release the parent graph on every return/exception path.
    if (!source || !warp || !gegl_node_get_operation(warp)) {
        set_error("GEGL operation gegl:warp is unavailable (check GEGL plugin runtime)");
        return false;
    }
    gegl_node_link(source, warp);
    PathRef path(gegl_path_new());
    if (!path) { set_error("GEGL could not allocate a stroke path"); return false; }
    if (!build_canonical_path(stroke, path.get())) return false;
    // gegl:warp.size is the brush diameter; strength is a signed-user-intensity
    // conversion prepared by Python. Reversing path order implements Alt.
    gegl_node_set(warp, "stroke", path.get(), "size", 2.0 * stroke.radius_px,
                  "strength", std::abs(stroke.strength_percent), "hardness", 0.5,
                  "behavior", 0, "spacing", 0.01, nullptr);
    gegl_node_blit(warp, 1.0, &extent, format, dst, dst_stride, GEGL_BLIT_DEFAULT);
    // `graph` owns both child nodes and releases them after the final blit.
    return true;
}

bool apply_map_relative(const uint8_t *rgba, int32_t w, int32_t h, int32_t rgba_stride,
                        const float *field, int32_t field_stride,
                        uint8_t *out, int32_t out_stride) {
    const GeglRectangle extent{0, 0, w, h};
    const Babl *rgba_format = babl_format("R'G'B'A u8");
    const Babl *field_format = babl_format_n(babl_type("float"), 2);
    BufferRef image_buffer(gegl_buffer_new(&extent, rgba_format));
    BufferRef field_buffer(gegl_buffer_new(&extent, field_format));
    if (!image_buffer || !field_buffer) { set_error("GEGL could not allocate map-relative input buffers"); return false; }
    gegl_buffer_set(image_buffer.get(), &extent, 0, rgba_format, rgba, rgba_stride);
    gegl_buffer_set(field_buffer.get(), &extent, 0, field_format, field, field_stride);
    NodeRef graph(gegl_node_new());
    if (!graph) { set_error("GEGL could not allocate a map-relative graph"); return false; }
    GeglNode *image_source = gegl_node_new_child(graph.get(), "operation", "gegl:buffer-source",
                                                  "buffer", image_buffer.get(), nullptr);
    GeglNode *field_source = gegl_node_new_child(graph.get(), "operation", "gegl:buffer-source",
                                                  "buffer", field_buffer.get(), nullptr);
    GeglNode *map = gegl_node_new_child(graph.get(), "operation", "gegl:map-relative",
                                         "scaling", 1.0, "sampler_type", 1, nullptr);
    // These transfer-none nodes remain owned by `graph`; NodeRef cleans them
    // up together, including any partially constructed graph on failure.
    if (!image_source || !field_source || !map || !gegl_node_get_operation(map)) {
        set_error("GEGL operation gegl:map-relative is unavailable");
        return false;
    }
    gegl_node_link(image_source, map);
    if (!gegl_node_connect(map, "aux", field_source, "output")) {
        set_error("Could not connect the displacement field to gegl:map-relative");
        return false;
    }
    gegl_node_blit(map, 1.0, &extent, rgba_format, out, out_stride, GEGL_BLIT_DEFAULT);
    return true;
}

void restore_protection(float *field, const float *field_before, int32_t w, int32_t h,
                        int32_t float_stride, const PSGProtectionV2 *zones, uint32_t count) {
    for (uint32_t z = 0; z < count; ++z) {
        const double r2 = static_cast<double>(zones[z].radius_px) * zones[z].radius_px;
        const int x0 = std::max(0, static_cast<int>(std::floor(zones[z].x - zones[z].radius_px)));
        const int x1 = std::min(w - 1, static_cast<int>(std::ceil(zones[z].x + zones[z].radius_px)));
        const int y0 = std::max(0, static_cast<int>(std::floor(zones[z].y - zones[z].radius_px)));
        const int y1 = std::min(h - 1, static_cast<int>(std::ceil(zones[z].y + zones[z].radius_px)));
        for (int y = y0; y <= y1; ++y) for (int x = x0; x <= x1; ++x) {
            const double dx = x - zones[z].x, dy = y - zones[z].y;
            if (dx * dx + dy * dy > r2) continue;
            std::memcpy(reinterpret_cast<uint8_t *>(field) + y * float_stride + x * 2 * sizeof(float),
                        reinterpret_cast<const uint8_t *>(field_before) + y * float_stride + x * 2 * sizeof(float),
                        2 * sizeof(float));
        }
    }
}
}

extern "C" PSG_EXPORT uint32_t ps_gegl_warp_abi_version_v2(void) {
    std::call_once(gegl_once, [] { gegl_init(nullptr, nullptr); });
    return 2;
}

extern "C" PSG_EXPORT int32_t ps_gegl_warp_process_v2(
    const uint8_t *rgba_in, int32_t width, int32_t height, int32_t rgba_in_stride,
    const PSGStrokeV2 *strokes, uint32_t stroke_count,
    const PSGProtectionV2 *protection, uint32_t protection_count,
    uint8_t *rgba_out, int32_t rgba_out_stride,
    float *displacement_out, int32_t displacement_stride,
    char *error_utf8, uint32_t error_capacity) {
    last_error.clear();
    if (error_utf8 && error_capacity) error_utf8[0] = '\0';
    if (!validate(rgba_in, width, height, rgba_in_stride, strokes, stroke_count,
                  protection, protection_count, rgba_out, rgba_out_stride,
                  displacement_out, displacement_stride, error_utf8, error_capacity))
        goto fail_invalid;
    try {
        std::call_once(gegl_once, [] { gegl_init(nullptr, nullptr); });
        const int float_stride = width * 2 * static_cast<int>(sizeof(float));
        std::vector<float> field_a(static_cast<size_t>(height) * width * 2, 0.0f),
                           field_b(field_a.size());
        for (uint32_t i = 0; i < stroke_count; ++i) {
            if (!run_warp_field(field_a.data(), width, height, float_stride,
                                strokes[i], field_b.data(), float_stride))
                goto fail_gegl;
            // A protection mask applies to the actual GEGL displacement map;
            // restore the incoming float2 field in protected output pixels.
            restore_protection(field_b.data(), field_a.data(), width, height,
                               float_stride, protection, protection_count);
            field_a.swap(field_b);
        }
        if (stroke_count == 0) {
            // Exact no-op path; do not introduce sampler/color round-tripping.
            for (int y = 0; y < height; ++y)
                std::memcpy(rgba_out + y * rgba_out_stride, rgba_in + y * rgba_in_stride, width * 4);
        } else if (!apply_map_relative(rgba_in, width, height, rgba_in_stride,
                                       field_a.data(), float_stride,
                                       rgba_out, rgba_out_stride)) {
            goto fail_gegl;
        }
        for (int y = 0; y < height; ++y) {
            const float *src_row = field_a.data() + static_cast<size_t>(y) * width * 2;
            float *dst_row = reinterpret_cast<float *>(reinterpret_cast<uint8_t *>(displacement_out) + y * displacement_stride);
            std::memcpy(dst_row, src_row, width * 2 * sizeof(float));
            for (int x = 0; x < width * 2; ++x)
                if (!finite(dst_row[x])) { set_error("GEGL returned a non-finite float2 displacement map"); goto fail_gegl; }
        }
        return PSG_WARP_OK;
    } catch (const std::exception &e) {
        set_error(std::string("GEGL C++ exception: ") + e.what());
    } catch (...) {
        set_error("Unknown exception while processing GEGL Warp graph");
    }
fail_gegl:
    if (last_error.empty()) set_error("GEGL graph processing failed");
    if (error_utf8 && error_capacity) std::snprintf(error_utf8, error_capacity, "%s", last_error.c_str());
    return PSG_WARP_GEGL_FAILURE;
fail_invalid:
    if (error_utf8 && error_capacity) std::snprintf(error_utf8, error_capacity, "%s", last_error.c_str());
    return PSG_WARP_INVALID_ARGUMENT;
}

extern "C" PSG_EXPORT int32_t ps_gegl_warp_last_error_v2(char *error_utf8, uint32_t capacity) {
    if (!error_utf8 || capacity == 0) return PSG_WARP_INVALID_ARGUMENT;
    std::snprintf(error_utf8, capacity, "%s", last_error.c_str());
    return last_error.empty() ? PSG_WARP_OK : PSG_WARP_GEGL_FAILURE;
}
