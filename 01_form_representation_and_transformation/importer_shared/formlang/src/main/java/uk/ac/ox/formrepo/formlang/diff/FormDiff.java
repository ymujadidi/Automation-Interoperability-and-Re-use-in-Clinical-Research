package uk.ac.ox.formrepo.formlang.diff;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import uk.ac.ox.formrepo.formlang.constraint.Constraint;
import uk.ac.ox.formrepo.formlang.constraint.ConstraintPrinter;
import uk.ac.ox.formrepo.formlang.diff.Change.ChangeType;
import uk.ac.ox.formrepo.formlang.diff.Change.ElementKind;
import uk.ac.ox.formrepo.formlang.model.EnumItem;
import uk.ac.ox.formrepo.formlang.model.Enumeration;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.model.Name;
import uk.ac.ox.formrepo.formlang.model.Question;
import uk.ac.ox.formrepo.formlang.model.Section;
import uk.ac.ox.formrepo.formlang.model.Text;

/**
 * Compares two versions of a form design and lists the additions, removals and modifications
 * (used to report what changed when a form is imported again; rule U15).
 *
 * <p>Matching is by name, never by wording: questions are matched by name (by section path and
 * name when a name is repeated), sections by their path of names, enumerations by identifier and
 * items by code. Two elements with similar text but different names are reported as one removal
 * and one addition, never as the same element (no lexical matching).
 *
 * <p>The result is deterministic: changes are listed form first, then sections, questions and
 * enumerations, each in the order of the old design followed by additions in the order of the new.
 */
public final class FormDiff {

    private final List<Change> changes = new ArrayList<>();

    private FormDiff() {
    }

    public static List<Change> compare(Form before, Form after) {
        FormDiff d = new FormDiff();
        d.form(before, after);
        d.sections(index(before), index(after));
        d.questions(questions(before), questions(after));
        d.enumerations(before, after);
        return List.copyOf(d.changes);
    }

    // ---- Form ------------------------------------------------------------------------------

    private void form(Form a, Form b) {
        String location = name(b.name());
        attribute(ElementKind.FORM, location, "name", name(a.name()), name(b.name()));
        attribute(ElementKind.FORM, location, "text", text(a.text()), text(b.text()));
        attribute(ElementKind.FORM, location, "constraint", constraint(a.constraint()), constraint(b.constraint()));
    }

    // ---- Sections --------------------------------------------------------------------------

    private record SectionAt(Section section, String parentPath, int position) {
    }

    private static Map<String, SectionAt> index(Form f) {
        Map<String, SectionAt> out = new LinkedHashMap<>();
        for (int i = 0; i < f.sections().size(); i++) {
            indexSection(f.sections().get(i), "", i, out);
        }
        return out;
    }

    private static void indexSection(Section s, String parentPath, int position, Map<String, SectionAt> out) {
        String path = join(parentPath, name(s.name()));
        out.putIfAbsent(path, new SectionAt(s, parentPath, position));
        for (int i = 0; i < s.subsections().size(); i++) {
            indexSection(s.subsections().get(i), path, i, out);
        }
    }

    private void sections(Map<String, SectionAt> before, Map<String, SectionAt> after) {
        before.forEach((path, a) -> {
            SectionAt b = after.get(path);
            if (b == null) {
                changes.add(new Change(ChangeType.REMOVED, ElementKind.SECTION, path, null, null, null));
                return;
            }
            attribute(ElementKind.SECTION, path, "text", text(a.section().text()), text(b.section().text()));
            attribute(ElementKind.SECTION, path, "constraint",
                    constraint(a.section().constraint()), constraint(b.section().constraint()));
            attribute(ElementKind.SECTION, path, "position",
                    String.valueOf(a.position()), String.valueOf(b.position()));
        });
        after.forEach((path, b) -> {
            if (!before.containsKey(path)) {
                changes.add(new Change(ChangeType.ADDED, ElementKind.SECTION, path, null, null, null));
            }
        });
    }

    // ---- Questions -------------------------------------------------------------------------

    private record QuestionAt(Question question, String sectionPath, int position) {
    }

    /** Questions keyed by name, or by section path and name where the name is repeated. */
    private static Map<String, QuestionAt> questions(Form f) {
        List<QuestionAt> all = new ArrayList<>();
        for (Section s : f.sections()) {
            collect(s, "", all);
        }
        Map<String, Integer> counts = new LinkedHashMap<>();
        for (QuestionAt q : all) {
            counts.merge(name(q.question().name()), 1, Integer::sum);
        }
        Map<String, QuestionAt> out = new LinkedHashMap<>();
        for (QuestionAt q : all) {
            String n = name(q.question().name());
            out.putIfAbsent(counts.get(n) == 1 ? n : join(q.sectionPath(), n), q);
        }
        return out;
    }

    private static void collect(Section s, String parentPath, List<QuestionAt> out) {
        String path = join(parentPath, name(s.name()));
        for (Section sub : s.subsections()) {
            collect(sub, path, out);
        }
        for (int i = 0; i < s.questions().size(); i++) {
            out.add(new QuestionAt(s.questions().get(i), path, i));
        }
    }

    private void questions(Map<String, QuestionAt> before, Map<String, QuestionAt> after) {
        before.forEach((key, a) -> {
            QuestionAt b = after.get(key);
            String location = join(a.sectionPath(), name(a.question().name()));
            if (b == null) {
                changes.add(new Change(ChangeType.REMOVED, ElementKind.QUESTION, location, null, null, null));
                return;
            }
            Question qa = a.question();
            Question qb = b.question();
            attribute(ElementKind.QUESTION, location, "section", a.sectionPath(), b.sectionPath());
            if (a.sectionPath().equals(b.sectionPath())) {
                attribute(ElementKind.QUESTION, location, "position",
                        String.valueOf(a.position()), String.valueOf(b.position()));
            }
            attribute(ElementKind.QUESTION, location, "text", text(qa.text()), text(qb.text()));
            attribute(ElementKind.QUESTION, location, "constraint", constraint(qa.constraint()), constraint(qb.constraint()));
            attribute(ElementKind.QUESTION, location, "multiplicity",
                    Objects.toString(qa.multiplicity(), null), Objects.toString(qb.multiplicity(), null));
            attribute(ElementKind.QUESTION, location, "units",
                    Objects.toString(qa.units(), null), Objects.toString(qb.units(), null));
            attribute(ElementKind.QUESTION, location, "valueSpace",
                    qa.valueSpace() == null ? null : qa.valueSpace().kind() + " " + qa.valueSpace().name(),
                    qb.valueSpace() == null ? null : qb.valueSpace().kind() + " " + qb.valueSpace().name());
        });
        after.forEach((key, b) -> {
            if (!before.containsKey(key)) {
                String location = join(b.sectionPath(), name(b.question().name()));
                changes.add(new Change(ChangeType.ADDED, ElementKind.QUESTION, location, null, null, null));
            }
        });
    }

    // ---- Enumerations ----------------------------------------------------------------------

    private void enumerations(Form before, Form after) {
        Map<Name, Enumeration> a = byName(before.enumerations());
        Map<Name, Enumeration> b = byName(after.enumerations());
        a.forEach((n, ea) -> {
            Enumeration eb = b.get(n);
            String location = n.value();
            if (eb == null) {
                changes.add(new Change(ChangeType.REMOVED, ElementKind.ENUMERATION, location, null, null, null));
                return;
            }
            attribute(ElementKind.ENUMERATION, location, "text", text(ea.text()), text(eb.text()));
            items(location, ea.items(), eb.items());
        });
        b.forEach((n, eb) -> {
            if (!a.containsKey(n)) {
                changes.add(new Change(ChangeType.ADDED, ElementKind.ENUMERATION, n.value(), null, null, null));
            }
        });
    }

    private void items(String enumeration, List<EnumItem> before, List<EnumItem> after) {
        Map<String, EnumItem> a = new LinkedHashMap<>();
        before.forEach(i -> a.putIfAbsent(i.code(), i));
        Map<String, EnumItem> b = new LinkedHashMap<>();
        after.forEach(i -> b.putIfAbsent(i.code(), i));
        a.forEach((code, ia) -> {
            EnumItem ib = b.get(code);
            String location = enumeration + " / " + code;
            if (ib == null) {
                changes.add(new Change(ChangeType.REMOVED, ElementKind.ENUM_ITEM, location, null, text(ia.text()), null));
            } else {
                attribute(ElementKind.ENUM_ITEM, location, "text", text(ia.text()), text(ib.text()));
            }
        });
        b.forEach((code, ib) -> {
            if (!a.containsKey(code)) {
                changes.add(new Change(ChangeType.ADDED, ElementKind.ENUM_ITEM, enumeration + " / " + code,
                        null, null, text(ib.text())));
            }
        });
        List<String> orderA = new ArrayList<>(a.keySet());
        orderA.retainAll(b.keySet());
        List<String> orderB = new ArrayList<>(b.keySet());
        orderB.retainAll(a.keySet());
        if (!orderA.equals(orderB)) {
            changes.add(new Change(ChangeType.MODIFIED, ElementKind.ENUMERATION, enumeration, "item order",
                    String.join(",", orderA), String.join(",", orderB)));
        }
    }

    private static Map<Name, Enumeration> byName(List<Enumeration> list) {
        Map<Name, Enumeration> out = new LinkedHashMap<>();
        list.stream().sorted((x, y) -> x.name().compareTo(y.name())).forEach(e -> out.putIfAbsent(e.name(), e));
        return out;
    }

    // ---- Helpers ---------------------------------------------------------------------------

    private void attribute(ElementKind element, String location, String attribute, String before, String after) {
        if (!Objects.equals(before, after)) {
            changes.add(new Change(ChangeType.MODIFIED, element, location, attribute, before, after));
        }
    }

    private static String name(Name n) {
        return n == null ? "(unnamed)" : n.value();
    }

    private static String text(Text t) {
        return t == null ? null : t.value();
    }

    private static String constraint(Constraint c) {
        return c == null ? null : ConstraintPrinter.print(c);
    }

    private static String join(String parent, String child) {
        return parent.isEmpty() ? child : parent + " / " + child;
    }
}
