#include <gegl.h>
#include <stdio.h>

int main(int argc, char **argv)
{
    const char *ops[] = {
        "gegl:levels",
        "gegl:brightness-contrast",
        "gegl:median-blur"
    };

    gegl_init(&argc, &argv);

    for (int i = 0; i < 3; i++) {
        guint count = 0;
        GParamSpec **props = gegl_operation_list_properties(ops[i], &count);

        printf("\n===== %s =====\n", ops[i]);

        for (guint j = 0; j < count; j++) {
            GParamSpec *p = props[j];
            GValue v = G_VALUE_INIT;
            g_value_init(&v, G_PARAM_SPEC_VALUE_TYPE(p));
            g_param_value_set_default(p, &v);

            gchar *def = g_strdup_value_contents(&v);

            printf("%-20s %-32s default=%s",
                p->name, g_type_name(G_PARAM_SPEC_VALUE_TYPE(p)), def);

            if (G_IS_PARAM_SPEC_DOUBLE(p)) {
                GParamSpecDouble *d = G_PARAM_SPEC_DOUBLE(p);
                printf(" range=[%g .. %g]", d->minimum, d->maximum);
            }
            else if (G_IS_PARAM_SPEC_INT(p)) {
                GParamSpecInt *n = G_PARAM_SPEC_INT(p);
                printf(" range=[%d .. %d]", n->minimum, n->maximum);
            }
            else if (G_IS_PARAM_SPEC_ENUM(p)) {
                GEnumClass *ec = G_ENUM_CLASS(g_type_class_ref(
                    G_PARAM_SPEC_VALUE_TYPE(p)));
                printf("\n  choices:");
                for (guint k = 0; k < ec->n_values; k++)
                    printf(" %s", ec->values[k].value_nick);
                g_type_class_unref(ec);
            }

            printf("\n");
            g_free(def);
            g_value_unset(&v);
        }

        g_free(props);
    }

    gegl_exit();
    return 0;
}
