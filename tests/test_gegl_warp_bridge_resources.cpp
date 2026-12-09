/* Native GEGL bridge resource/lifecycle smoke test.
 * Run via CTest in the same UCRT64 environment used to build the bridge.
 */
#include "gegl_warp_bridge_v2.h"
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <vector>

int main() {
    constexpr int width = 32;
    constexpr int height = 24;
    std::vector<uint8_t> source(width * height * 4);
    std::vector<uint8_t> output(source.size());
    std::vector<float> field(width * height * 2);
    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < width; ++x) {
            const size_t i = static_cast<size_t>(y * width + x) * 4;
            source[i + 0] = static_cast<uint8_t>(x * 7);
            source[i + 1] = static_cast<uint8_t>(y * 9);
            source[i + 2] = 113;
            source[i + 3] = 191;
        }
    }
    const PSGPointV2 points[] = {{4.0f, 12.0f}, {27.0f, 12.0f}};
    const PSGStrokeV2 stroke{points, 2, 6.0f, 25.0f};
    const PSGProtectionV2 protection[] = {{15.0f, 12.0f, 2.0f}};

    if (ps_gegl_warp_abi_version_v2() != 2) {
        std::fprintf(stderr, "ABI handshake failed\n");
        return 1;
    }

    // Repeated success exercises both the Warp graph and map-relative graph
    // lifecycle. Leak-check this executable with ASan/Dr. Memory when available.
    for (int iteration = 0; iteration < 128; ++iteration) {
        char error[256] = {};
        const int32_t status = ps_gegl_warp_process_v2(
            source.data(), width, height, width * 4,
            &stroke, 1, protection, 1,
            output.data(), width * 4,
            field.data(), width * 2 * static_cast<int32_t>(sizeof(float)),
            error, sizeof(error));
        if (status != PSG_WARP_OK) {
            std::fprintf(stderr, "Warp call failed at iteration %d: %s\n", iteration, error);
            return 2;
        }
        for (float v : field) {
            if (!std::isfinite(v)) {
                std::fprintf(stderr, "Non-finite field at iteration %d\n", iteration);
                return 3;
            }
        }
        const size_t protected_pixel = static_cast<size_t>(12 * width + 15) * 2;
        if (field[protected_pixel] != 0.0f || field[protected_pixel + 1] != 0.0f) {
            std::fprintf(stderr, "Protection zone did not restore the float2 field\n");
            return 4;
        }
    }

    // Zero strokes must copy RGBA exactly and return an exact zero field.
    char error[256] = {};
    const int32_t identity_status = ps_gegl_warp_process_v2(
        source.data(), width, height, width * 4,
        nullptr, 0, nullptr, 0,
        output.data(), width * 4,
        field.data(), width * 2 * static_cast<int32_t>(sizeof(float)),
        error, sizeof(error));
    if (identity_status != PSG_WARP_OK || output != source) {
        std::fprintf(stderr, "Zero-stroke identity path failed: %s\n", error);
        return 5;
    }
    for (float v : field) {
        if (v != 0.0f) {
            std::fprintf(stderr, "Zero-stroke field was not exactly zero\n");
            return 6;
        }
    }

    // Invalid input is rejected before allocating any graph objects.
    const int32_t invalid_status = ps_gegl_warp_process_v2(
        source.data(), width, height, width * 4,
        nullptr, 1, nullptr, 0,
        output.data(), width * 4,
        field.data(), width * 2 * static_cast<int32_t>(sizeof(float)),
        error, sizeof(error));
    if (invalid_status != PSG_WARP_INVALID_ARGUMENT || error[0] == '\0') {
        std::fprintf(stderr, "Invalid argument was not reported clearly\n");
        return 7;
    }
    return 0;
}
