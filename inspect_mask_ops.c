#include <gegl.h>
#include <gegl-operations-util.h>
#include <stdio.h>

int main(int argc, char **argv)
{
    const char *ops[] = {
        "gegl:threshold",
        "gegl:gaussian-blur",
        "gegl:distance-transform",
        "gegl:alpha-clip"
    };

    gegl_init(&argc, &argv);

    for (int i = 0; i < 4; i++) {
        guint count = 0;
        GParamSpec **props = gegl_operation_list_properties(ops[i], &count);

        printf("\n===== %s (%u properties) =====\n", ops[i], count);

        for (guint j = 0; j < count; j++) {
            GValue value = G_VALUE_INIT;
            g_value_init(&value, G_PARAM_SPEC_VALUE_TYPE(props[j]));
            g_param_value_set_default(props[j], &value);

            gchar *def = g_strdup_value_contents(&value);

            printf("%-24s %-16s default=%s\n",
                props[j]->name,
                g_type_name(G_PARAM_SPEC_VALUE_TYPE(props[j])),
                def);

            g_free(def);
            g_value_unset(&value);
        }

        g_free(props);
    }

    gegl_exit();
    return 0;
}
