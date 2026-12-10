#include <gegl.h>
#include <stdio.h>
#include <stdlib.h>
#include <math.h>

#define W 512
#define H 512

static void save_png(GeglNode *graph, GeglNode *source, const char *path)
{
    GeglNode *save = gegl_node_new_child(
        graph, "operation", "gegl:png-save", "path", path, NULL);

    if (!save || !gegl_node_connect_to(source, "output", save, "input")) {
        fprintf(stderr, "Cannot connect PNG saver: %s\n", path);
        exit(2);
    }

    gegl_node_process(save);
    printf("Saved: %s\n", path);
}

int main(int argc, char **argv)
{
    gegl_init(&argc, &argv);

    GeglRectangle rect = {0, 0, W, H};
    const Babl *rgba = babl_format("R'G'B'A u8");
    const Babl *gray = babl_format("Y' u8");

    unsigned char *photo = calloc(W * H, 4);
    unsigned char *trimap = calloc(W * H, 1);

    if (!photo || !trimap) return 3;

    for (int y = 0; y < H; y++) {
        for (int x = 0; x < W; x++) {
            double dx = (x - 256.0) / 112.0;
            double dy = (y - 250.0) / 155.0;

            double rough = 0.025 * sin(x * 0.19) * cos(y * 0.11);
            double distance = sqrt(dx * dx + dy * dy) - 1.0 + rough;

            int i = y * W + x;
            unsigned char *p = &photo[i * 4];

            /* ??? ? ????????? ?????????? */
            p[0] = 155 + y / 12;
            p[1] = 190 + x / 20;
            p[2] = 215;
            p[3] = 255;

            /* ??????: ??????, ???? ? ?????? */
            if (distance < 0.0) {
                int fx = x - 256;
                int fy = y - 245;

                double face =
                    (fx * fx) / (75.0 * 75.0) +
                    (fy * fy) / (100.0 * 100.0);

                if (y < 245 || face > 1.0) {
                    p[0] = 48;
                    p[1] = 35;
                    p[2] = 31;
                } else {
                    p[0] = 218;
                    p[1] = 163;
                    p[2] = 132;
                }

                if (y > 350) {
                    p[0] = 45;
                    p[1] = 83;
                    p[2] = 125;
                }
            }

            /* ??????: ????? ? ??????, ?????? ? ???, ????? ? ??????? */
            if (distance < -0.06)
                trimap[i] = 255;
            else if (distance > 0.06)
                trimap[i] = 0;
            else
                trimap[i] = 128;
        }
    }

    GeglBuffer *photo_buffer = gegl_buffer_new(&rect, rgba);
    GeglBuffer *trimap_buffer = gegl_buffer_new(&rect, gray);

    gegl_buffer_set(photo_buffer, &rect, 0, rgba, photo, W * 4);
    gegl_buffer_set(trimap_buffer, &rect, 0, gray, trimap, W);

    free(photo);
    free(trimap);

    GeglNode *graph = gegl_node_new();

    GeglNode *photo_src = gegl_node_new_child(
        graph, "operation", "gegl:buffer-source",
        "buffer", photo_buffer, NULL);

    GeglNode *trimap_src = gegl_node_new_child(
        graph, "operation", "gegl:buffer-source",
        "buffer", trimap_buffer, NULL);

    GeglNode *matting = gegl_node_new_child(
        graph, "operation", "gegl:matting-levin", NULL);

    gegl_node_connect_to(photo_src, "output", matting, "input");
    gegl_node_connect_to(trimap_src, "output", matting, "aux");

    printf("Running Matting Levin on %dx%d...\n", W, H);

    save_png(graph, photo_src, "01_original.png");
    save_png(graph, trimap_src, "02_trimap.png");
    save_png(graph, matting, "03_matting_result.png");

    printf("TEST FINISHED\n");

    g_object_unref(graph);
    g_object_unref(photo_buffer);
    g_object_unref(trimap_buffer);

    gegl_exit();
    return 0;
}
