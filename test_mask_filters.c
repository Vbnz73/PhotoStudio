#include <gegl.h>
#include <stdio.h>

static void save_variant(
    GeglNode *graph,
    GeglNode *source,
    const char *operation,
    const char *filename,
    const char *outdir,
    double value)
{
    char *path = g_build_filename(outdir, filename, NULL);

    GeglNode *filter = NULL;

    if (g_str_equal(operation, "gegl:threshold")) {
        filter = gegl_node_new_child(
            graph, "operation", operation,
            "value", value, "high", 1.0, NULL);
    }
    else if (g_str_equal(operation, "gegl:gaussian-blur")) {
        filter = gegl_node_new_child(
            graph, "operation", operation,
            "std-dev-x", value, "std-dev-y", value, NULL);
    }
    else {
        filter = gegl_node_new_child(
            graph, "operation", operation, NULL);
    }

    GeglNode *save = gegl_node_new_child(
        graph, "operation", "gegl:png-save",
        "path", path, NULL);

    if (!filter || !save ||
        !gegl_node_connect_to(source, "output", filter, "input") ||
        !gegl_node_connect_to(filter, "output", save, "input")) {
        fprintf(stderr, "ERROR: Cannot build %s\n", filename);
        g_free(path);
        return;
    }

    printf("Processing: %s\n", filename);
    gegl_node_process(save);

    g_free(path);
}

int main(int argc, char **argv)
{
    if (argc != 3) {
        fprintf(stderr, "Usage: %s input.png output_folder\n", argv[0]);
        return 1;
    }

    gegl_init(&argc, &argv);

    GeglNode *graph = gegl_node_new();
    GeglNode *source = gegl_node_new_child(
        graph, "operation", "gegl:png-load",
        "path", argv[1], NULL);

    if (!source) {
        fprintf(stderr, "Cannot load input image\n");
        return 2;
    }

    GeglRectangle bounds = gegl_node_get_bounding_box(source);
    printf("Input: %d x %d\n\n", bounds.width, bounds.height);

    /* ??? ??????: ??????, ??????? ? ??????? */
    save_variant(graph, source, "gegl:threshold",
        "threshold_025.png", argv[2], 0.25);

    save_variant(graph, source, "gegl:threshold",
        "threshold_050.png", argv[2], 0.50);

    save_variant(graph, source, "gegl:threshold",
        "threshold_075.png", argv[2], 0.75);

    /* ??? ??????? ???????? ???? */
    save_variant(graph, source, "gegl:gaussian-blur",
        "blur_050.png", argv[2], 0.50);

    save_variant(graph, source, "gegl:gaussian-blur",
        "blur_100.png", argv[2], 1.00);

    save_variant(graph, source, "gegl:gaussian-blur",
        "blur_150.png", argv[2], 1.50);

    /* ??????????????? ???? distance-transform */
    save_variant(graph, source, "gegl:distance-transform",
        "distance_transform.png", argv[2], 0.0);

    g_object_unref(graph);
    gegl_exit();

    printf("\nAll variants processed.\n");
    return 0;
}
