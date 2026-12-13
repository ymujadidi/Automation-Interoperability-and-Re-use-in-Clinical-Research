package uk.ac.ox.formrepo.repository;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeSet;
import uk.ac.ox.formrepo.formlang.canonical.CanonicalForm;
import uk.ac.ox.formrepo.formlang.diff.Change;
import uk.ac.ox.formrepo.formlang.diff.Change.ChangeType;
import uk.ac.ox.formrepo.formlang.diff.Change.ElementKind;
import uk.ac.ox.formrepo.formlang.diff.FormDiff;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.model.Section;
import uk.ac.ox.formrepo.mauro.IndependentModelReader;
import uk.ac.ox.formrepo.mauro.Namespaces;
import uk.ac.ox.formrepo.mauro.spec.DataClassSpec;
import uk.ac.ox.formrepo.mauro.spec.DataElementSpec;
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec;
import uk.ac.ox.formrepo.mauro.spec.Facets;
import uk.ac.ox.formrepo.mauro.spec.MetadataSpec;

/**
 * What differs between a registered design and a new import of it, in words for a data manager.
 *
 * @param form    changes to the form design itself ({@link FormDiff}: matched by name, never by wording)
 * @param source  changes to the source platform's own properties, including those the form language
 *                does not represent
 * @param notKept content added in Mauro to the registered design, which a new version does not carry over
 * @param notes   anything that limits the comparison
 */
public record ChangeReport(List<String> form, List<String> source, List<String> notKept, List<String> notes) {

    /** Label of the annotation holding the full report on a new version. */
    public static final String ANNOTATION = "Change report";

    private static final String PREFIX = "uk.ac.ox.formrepo.";
    private static final Set<String> SOURCE_NAMESPACES = Set.of(Namespaces.REDCAP, Namespaces.OPENCLINICA);
    /** Where a row is in the source file, not what it says: order is reported separately. */
    private static final Set<String> NOT_CONTENT = Set.of("row", "sheet");
    private static final int VALUE_LIMIT = 160;

    public ChangeReport {
        form = List.copyOf(form);
        source = List.copyOf(source);
        notKept = List.copyOf(notKept);
        notes = List.copyOf(notes);
    }

    public static ChangeReport compare(RegisteredContent before, DataModelSpec formAfter, DataModelSpec profileAfter) {
        List<String> notes = new ArrayList<>();
        List<String> form = new ArrayList<>();
        try {
            Form a = IndependentModelReader.read(before.form());
            Form b = IndependentModelReader.read(formAfter);
            String recorded = before.form().facets().get(Namespaces.FORMLANG, "formFingerprint").orElse("");
            if (!recorded.equals(CanonicalForm.fingerprint(a))) {
                notes.add("The registered form was edited in Mauro after it was imported, so some differences may come from"
                        + " those edits and not from the source.");
            }
            formChanges(a, b, form);
        } catch (IllegalArgumentException e) {
            notes.add("The registered form could not be read back as a form design (" + e.getMessage()
                    + "), so only its source properties were compared.");
        }
        List<String> source = new ArrayList<>();
        sourceChanges(before.profile(), profileAfter, source);
        return new ChangeReport(form, source, notKept(before), notes);
    }

    // ---- The form design -------------------------------------------------------------------

    private static void formChanges(Form a, Form b, List<String> out) {
        for (Change c : FormDiff.compare(a, b)) {
            // Adding or removing one question moves all that follow it: only a real reordering is a change.
            if ("position".equals(c.attribute())) {
                continue;
            }
            String what = label(c.element()) + " '" + c.location() + "'";
            if (c.type() == ChangeType.MODIFIED) {
                out.add(what + ": " + attribute(c.attribute()) + " changed from " + value(c.before()) + " to " + value(c.after()));
            } else {
                String text = c.type() == ChangeType.ADDED ? c.after() : c.before();
                out.add(what + (c.type() == ChangeType.ADDED ? " added" : " removed") + (text == null ? "" : ": " + value(text)));
            }
        }
        order("The order of the sections", sectionNames(a.sections()), sectionNames(b.sections()), out);
        Map<String, Section> before = new LinkedHashMap<>();
        a.sections().forEach(s -> index("", s, before));
        Map<String, Section> after = new LinkedHashMap<>();
        b.sections().forEach(s -> index("", s, after));
        before.forEach((path, s) -> {
            Section t = after.get(path);
            if (t != null) {
                order("The order of the subsections of '" + path + "'", sectionNames(s.subsections()), sectionNames(t.subsections()), out);
                order("The order of the questions in section '" + path + "'", questionNames(s), questionNames(t), out);
            }
        });
    }

    private static List<String> sectionNames(List<Section> l) {
        return l.stream().map(s -> s.name().value()).toList();
    }

    private static List<String> questionNames(Section s) {
        return s.questions().stream().map(q -> q.name().value()).toList();
    }

    private static void index(String parent, Section s, Map<String, Section> out) {
        String path = parent.isEmpty() ? s.name().value() : parent + " / " + s.name().value();
        out.putIfAbsent(path, s);
        s.subsections().forEach(x -> index(path, x, out));
    }

    private static void order(String what, List<String> before, List<String> after, List<String> out) {
        List<String> a = new ArrayList<>(before);
        a.retainAll(after);
        List<String> b = new ArrayList<>(after);
        b.retainAll(before);
        if (!a.equals(b)) {
            out.add(what + " changed from " + value(String.join(", ", a)) + " to " + value(String.join(", ", b)));
        }
    }

    private static String label(ElementKind k) {
        return switch (k) {
            case FORM -> "Form";
            case SECTION -> "Section";
            case QUESTION -> "Question";
            case ENUMERATION -> "Response list";
            case ENUM_ITEM -> "Response option";
        };
    }

    private static String attribute(String a) {
        return switch (a) {
            case "constraint" -> "rule";
            case "multiplicity" -> "number of answers allowed";
            case "valueSpace" -> "type of answer";
            default -> a;
        };
    }

    // ---- The source platform's properties --------------------------------------------------

    private static void sourceChanges(DataModelSpec a, DataModelSpec b, List<String> out) {
        Map<String, Map<String, String>> before = rows(a);
        Map<String, Map<String, String>> after = rows(b);
        before.forEach((where, pa) -> {
            Map<String, String> pb = after.get(where);
            if (pb == null) {
                out.add(where + " removed");
                return;
            }
            Set<String> keys = new TreeSet<>(pa.keySet());
            keys.addAll(pb.keySet());
            keys.stream().filter(k -> !Objects.equals(pa.get(k), pb.get(k)))
                    .forEach(k -> out.add(where + ": " + k + " changed from " + value(pa.get(k)) + " to " + value(pb.get(k))));
        });
        after.keySet().stream().filter(w -> !before.containsKey(w)).forEach(w -> out.add(w + " added"));
        order("The order of the source rows", fieldOrder(a), fieldOrder(b), out);
    }

    /** Every source row, by what it is and its name, with its source properties. */
    private static Map<String, Map<String, String>> rows(DataModelSpec m) {
        Map<String, Map<String, String>> out = new LinkedHashMap<>();
        out.put("Source form", source(m.facets()));
        m.allClasses().sorted(Comparator.comparingInt((DataClassSpec c) -> position(c.facets()))).forEach(c -> {
            boolean groups = isGroups(c);
            if (!groups) {
                out.putIfAbsent("Source section '" + c.label() + "'", source(c.facets()));
            }
            c.dataElements().stream().sorted(Comparator.comparingInt((DataElementSpec e) -> position(e.facets())))
                    .forEach(e -> out.putIfAbsent((groups ? "Source group '" : "Source field '") + e.label() + "'", source(e.facets())));
        });
        return out;
    }

    private static List<String> fieldOrder(DataModelSpec m) {
        return m.allClasses().filter(c -> !isGroups(c)).flatMap(c -> c.dataElements().stream())
                .sorted(Comparator.comparingInt((DataElementSpec e) -> row(e.facets()))).map(DataElementSpec::label).toList();
    }

    private static boolean isGroups(DataClassSpec c) {
        return "PlatformGroups".equals(c.facets().get(Namespaces.FORMLANG, "kind").orElse(""));
    }

    private static Map<String, String> source(Facets f) {
        Map<String, String> out = new LinkedHashMap<>();
        for (MetadataSpec m : f.metadata()) {
            if (SOURCE_NAMESPACES.contains(m.namespace()) && !NOT_CONTENT.contains(m.key())) {
                out.put(m.key(), m.value());
            }
        }
        return out;
    }

    private static int position(Facets f) {
        return number(f.get(Namespaces.FORMLANG, "position").orElse(""));
    }

    private static int row(Facets f) {
        return number(f.get(Namespaces.REDCAP, "row").or(() -> f.get(Namespaces.OPENCLINICA, "row")).orElse(""));
    }

    private static int number(String s) {
        return s.matches("[0-9]{1,9}") ? Integer.parseInt(s) : Integer.MAX_VALUE;
    }

    // ---- Content added in Mauro ------------------------------------------------------------

    private static List<String> notKept(RegisteredContent c) {
        List<String> out = new ArrayList<>(c.otherContent());
        for (DataModelSpec m : List.of(c.form(), c.profile())) {
            added("Model '" + m.label() + "'", m.facets(), out);
            m.dataTypes().forEach(t -> added("Data type '" + t.label() + "'", t.facets(), out));
            m.allClasses().forEach(k -> {
                added("Section '" + k.label() + "'", k.facets(), out);
                k.dataElements().forEach(e -> added("Question or field '" + e.label() + "'", e.facets(), out));
            });
        }
        return out.stream().sorted().toList();
    }

    private static void added(String where, Facets f, List<String> out) {
        f.metadata().stream().filter(m -> !m.namespace().startsWith(PREFIX) || m.namespace().equals(Namespaces.CLASSIFICATION))
                .forEach(m -> out.add(where + ": " + m.key() + " = " + value(m.value())));
        f.annotations().stream().filter(a -> !IMPORTER_NOTES.contains(a.label()) && !a.label().matches(FINDING))
                .forEach(a -> out.add(where + ": note '" + a.label() + "'"));
    }

    private static final Set<String> IMPORTER_NOTES = Set.of("Import report", ANNOTATION);
    private static final String FINDING = "(ERROR|WARNING|UNSUPPORTED|INFO): [A-Z-]+";

    // ---- Text ------------------------------------------------------------------------------

    /** The report in full, one change per line. */
    public String full() {
        StringBuilder sb = new StringBuilder();
        notes.forEach(n -> sb.append(n).append('\n'));
        section(sb, "Changes to the form design", form);
        section(sb, "Changes to the source properties", source);
        section(sb, "Added in Mauro to the previous version and not carried over", notKept);
        return sb.toString().strip();
    }

    /** The first changes, for a message; says how many more there are. */
    public String brief(int limit) {
        StringBuilder sb = new StringBuilder();
        notes.forEach(n -> sb.append(n).append(' '));
        // Source properties repeat most design changes, so they are listed only when the design is unchanged.
        if (form.isEmpty()) {
            list(sb, (notes.isEmpty() ? "No change to the form design; " : "") + source.size()
                    + " change(s) to the source properties kept with it", source, limit);
        } else {
            list(sb, form.size() + " change(s) to the form design", form, limit);
            sb.append(source.size()).append(" change(s) to the source properties. ");
        }
        if (!notKept.isEmpty()) {
            list(sb, notKept.size() + " item(s) added in Mauro are not carried over to a new version", notKept, limit);
        }
        return sb.toString().strip();
    }

    private static void section(StringBuilder sb, String title, List<String> items) {
        sb.append(title).append(" (").append(items.size()).append(")").append(items.isEmpty() ? ": none" : ":").append('\n');
        items.forEach(i -> sb.append("- ").append(i).append('\n'));
    }

    private static void list(StringBuilder sb, String title, List<String> items, int limit) {
        sb.append(title);
        for (int i = 0; i < Math.min(limit, items.size()); i++) {
            sb.append(i == 0 ? ": " : "; ").append('(').append(i + 1).append(") ").append(items.get(i));
        }
        if (items.size() > limit) {
            sb.append("; and ").append(items.size() - limit).append(" more");
        }
        sb.append(". ");
    }

    private static String value(String v) {
        if (v == null || v.isBlank()) {
            return "nothing";
        }
        String one = v.replaceAll("\\s+", " ").strip();
        return "'" + (one.length() > VALUE_LIMIT ? one.substring(0, VALUE_LIMIT - 3) + "..." : one) + "'";
    }
}
