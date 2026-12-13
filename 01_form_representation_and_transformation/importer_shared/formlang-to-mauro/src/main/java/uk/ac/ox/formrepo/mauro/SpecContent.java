package uk.ac.ox.formrepo.mauro;

import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import uk.ac.ox.formrepo.mauro.spec.DataClassSpec;
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec;
import uk.ac.ox.formrepo.mauro.spec.Facets;

/**
 * Compares the complete content of two Mauro models, ignoring only the order in which Mauro
 * returns things. Used to decide whether a copied draft has been edited since it was copied.
 */
public final class SpecContent {

    private SpecContent() {
    }

    public static boolean same(DataModelSpec a, DataModelSpec b) {
        return describe(a).equals(describe(b));
    }

    private static List<String> describe(DataModelSpec m) {
        List<String> out = new ArrayList<>();
        out.add(line("model", m.label(), m.description(), m.dataModelType(), m.author(), m.organisation()));
        facets("model", m.facets(), out);
        m.dataTypes().forEach(t -> {
            String at = line("type", t.label());
            out.add(line(at, t.description(), t.kind().name()));
            t.values().forEach(v -> out.add(line(at, "value", v.key(), Objects.toString(v.value(), ""))));
            facets(at, t.facets(), out);
        });
        m.dataClasses().forEach(c -> dataClass("", c, out));
        out.sort(null);
        return out;
    }

    private static void dataClass(String parent, DataClassSpec c, List<String> out) {
        String at = line(parent, "class", c.label());
        out.add(line(at, c.description()));
        facets(at, c.facets(), out);
        c.dataClasses().forEach(s -> dataClass(at, s, out));
        c.dataElements().forEach(e -> {
            String ea = line(at, "element", e.label());
            out.add(line(ea, e.description(), e.dataType(), String.valueOf(e.minMultiplicity()), String.valueOf(e.maxMultiplicity())));
            facets(ea, e.facets(), out);
        });
    }

    private static void facets(String at, Facets f, List<String> out) {
        f.metadata().forEach(m -> out.add(line(at, "metadata", m.namespace(), m.key(), m.value())));
        f.rules().forEach(r -> out.add(line(at, "rule", r.name(), r.description(), r.language(), r.representation())));
        f.annotations().forEach(a -> out.add(line(at, "annotation", a.label(), a.description())));
    }

    /** Length-prefixed, so that different parts can never run together into the same line. */
    private static String line(String... parts) {
        StringBuilder sb = new StringBuilder();
        for (String p : parts) {
            sb.append(p == null ? "-" : p.length() + ":" + p).append(';');
        }
        return sb.toString();
    }
}
