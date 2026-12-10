#include <stdio.h>
#include <gegl.h>

int main(int argc, char **argv)
{
    gegl_init(&argc, &argv);

    GeglRectangle rect = {0, 0, 64, 64};
    const Babl *rgb = babl_format("R'G'B' u8");
    const Babl *gray = babl_format("Y' u8");

    GeglBuffer *photo = gegl_buffer_new(&rect, rgb);
    GeglBuffer *trimap = gegl_buffer_new(&rect, gray);

    GeglNode *graph = gegl_node_new();
    GeglNode *photo_src = gegl_node_new_child(
        graph, "operation", "gegl:buffer-source",
        "buffer", photo, NULL);
    GeglNode *trimap_src = gegl_node_new_child(
        graph, "operation", "gegl:buffer-source",
        "buffer", trimap, NULL);
    GeglNode *matting = gegl_node_new_child(
        graph, "operation", "gegl:matting-levin", NULL);

    printf("photo source: %s\n",
           gegl_node_get_operation(photo_src));
    printf("trimap source: %s\n",
           gegl_node_get_operation(trimap_src));
    printf("matting: %s\n", gegl_node_get_operation(matting));

    printf("input connection: %d\n",
           gegl_node_connect_to(photo_src, "output", matting, "input"));
    printf("aux connection: %d\n",
           gegl_node_connect_to(trimap_src, "output", matting, "aux"));

    GeglRectangle bbox = gegl_node_get_bounding_box(matting);
    printf("output bounds: %d x %d\n", bbox.width, bbox.height);

    g_object_unref(graph);
    g_object_unref(photo);
    g_object_unref(trimap);

    gegl_exit();
    return 0;
}

