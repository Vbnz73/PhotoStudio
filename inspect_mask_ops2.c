#include <gegl.h>
#include <stdio.h>

int main(int argc, char **argv)
{
    const char *ops[] = {
        "gegl:levels",
        "gegl:brightness-contrast",
        "gegl:median-blur",
        "gegl:erode",
        "gegl:dilate"
    };

    gegl_init(&argc, &argv);

    for (int i = 0; i < 5; i++) {
        guint count = 0;
        GParamSpec **props = gegl_operation_list_properties(ops[i], &count);

        printf("\n===== %s (%u properties) =====\n", ops[i], count);

        for (guint j = 0; j < count; j++) {
            printf("%-24s %s\n",
                props[j]->name,
                g_type_name(G_PARAM_SPEC_VALUE_TYPE(props[j])));
        }

        g_free(props);
    }

    gegl_exit();
    return 0;
}
