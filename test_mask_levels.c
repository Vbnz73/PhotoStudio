#include <gegl.h>
#include <stdio.h>

static void process(
    GeglNode *graph,
    GeglNode *source,
    const char *operation,
    const char *filename,
    const char *folder,
    double a,
    double b)
{
    char *path = g_build_filename(folder, filename, NULL);
    GeglNode *filter;

    if (g_str_equal(operation, "gegl:levels")) {
        filter = gegl_node_new_child(
            graph, "operation", operation,
            "in-low", a, "in-high", b,
            "out-low", 0.0, "out-high", 1.0, NULL);
    } else {
        filter = gegl_node_new_child(
            graph, "operation", operation,
            "contrast", a, "brightness", 0.0, NULL);
    }

    GeglNode *save = gegl_node_new_child(
        graph, "operation", "gegl:png-save",
        "path", path, NULL);

    if (!filter || !save ||
        !gegl_node_connect(source, "output", filter, "input") ||
        !gegl_node_connect(filter, "output", save, "input")) {
        fprintf(stderr, "ERROR: %s\n", filename);
        g_free(path);
        return;
    }

    printf("Processing: %s\n", filename);
    gegl_node_process(save);
    g_free(path);
}

int main(int argc, char **argv)
{
    if (argc != 3) return 1;

    gegl_init(&argc, &argv);

    GeglNode *graph = gegl_node_new();
    GeglNode *source = gegl_node_new_child(
        graph, "operation", "gegl:png-load",
        "path", argv[1], NULL);

    process(graph, source, "gegl:levels",
        "levels_002_098.png", argv[2], 0.02, 0.98);

    process(graph, source, "gegl:levels",
        "levels_005_095.png", argv[2], 0.05, 0.95);

    process(graph, source, "gegl:levels",
        "levels_010_090.png", argv[2], 0.10, 0.90);

    process(graph, source, "gegl:brightness-contrast",
        "contrast_115.png", argv[2], 1.15, 0);

    process(graph, source, "gegl:brightness-contrast",
        "contrast_130.png", argv[2], 1.30, 0);

    process(graph, source, "gegl:brightness-contrast",
        "contrast_085.png", argv[2], 0.85, 0);

    g_object_unref(graph);
    gegl_exit();
    return 0;
}
