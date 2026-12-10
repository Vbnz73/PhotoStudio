#include <gegl.h>
#include <stdio.h>

int main(int argc, char **argv)
{
    if (argc != 4) {
        fprintf(stderr, "Usage: %s photo.png trimap.png output.png\n", argv[0]);
        return 1;
    }

    gegl_init(&argc, &argv);

    GeglNode *graph = gegl_node_new();

    GeglNode *photo = gegl_node_new_child(
        graph, "operation", "gegl:png-load", "path", argv[1], NULL);

    GeglNode *trimap = gegl_node_new_child(
        graph, "operation", "gegl:png-load", "path", argv[2], NULL);

    GeglNode *matting = gegl_node_new_child(
        graph,
        "operation", "gegl:matting-levin",
        "epsilon", -6,
        "radius", 1,
        "threshold", 0.02,
        "lambda", 100.0,
        "levels", 4,
        "active-levels", 2,
        NULL);

    GeglNode *save = gegl_node_new_child(
        graph, "operation", "gegl:png-save", "path", argv[3], NULL);

    GeglRectangle pb = gegl_node_get_bounding_box(photo);
    GeglRectangle tb = gegl_node_get_bounding_box(trimap);

    printf("Photo:  %d x %d\n", pb.width, pb.height);
    printf("Tri-map: %d x %d\n", tb.width, tb.height);

    if (pb.width != tb.width || pb.height != tb.height) {
        fprintf(stderr, "ERROR: Photo and tri-map dimensions differ.\n");
        gegl_exit();
        return 2;
    }

    if (!gegl_node_connect_to(photo, "output", matting, "input") ||
        !gegl_node_connect_to(trimap, "output", matting, "aux") ||
        !gegl_node_connect_to(matting, "output", save, "input")) {
        fprintf(stderr, "ERROR: Cannot connect GEGL graph.\n");
        gegl_exit();
        return 3;
    }

    printf("Processing with gegl:matting-levin...\n");
    gegl_node_process(save);

    gegl_node_get_bounding_box(matting);
    printf("Output: %s\n", argv[3]);

    g_object_unref(graph);
    gegl_exit();
    return 0;
}
