package uk.ac.ox.formrepo.formlang.canonical;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.Comparator;
import java.util.HexFormat;
import java.util.List;
import uk.ac.ox.formrepo.formlang.constraint.Constraint;
import uk.ac.ox.formrepo.formlang.constraint.ConstraintPrinter;
import uk.ac.ox.formrepo.formlang.model.EnumItem;
import uk.ac.ox.formrepo.formlang.model.Enumeration;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.model.Name;
import uk.ac.ox.formrepo.formlang.model.Question;
import uk.ac.ox.formrepo.formlang.model.Section;
import uk.ac.ox.formrepo.formlang.model.Text;

/**
 * A deterministic JSON serialisation of a form design and its SHA-256 fingerprint.
 *
 * <p>The same form always gives byte-identical output. The rules:
 * <ul>
 *   <li>object keys are written in a fixed order, and absent optional attributes as {@code null};</li>
 *   <li>compositions that Chapter 3 marks {@code {ordered}} (sections, subsections, questions) keep
 *       their order;</li>
 *   <li>a form's enumerations are not ordered in Chapter 3, so they are sorted by identifier;</li>
 *   <li>enumeration items keep their source order (a change of option order is a change of design);</li>
 *   <li>constraints are written in the canonical syntax of {@link ConstraintPrinter};</li>
 *   <li>text is written exactly as held (no normalisation), as compact UTF-8 JSON.</li>
 * </ul>
 * {@link #FORMAT_VERSION} must change whenever these rules change, because fingerprints made under
 * different rules are not comparable.
 */
public final class CanonicalForm {

    /** Version of the canonical format; part of the output. */
    public static final String FORMAT_VERSION = "1";

    private CanonicalForm() {
    }

    public static String toJson(Form form) {
        JsonWriter w = new JsonWriter();
        w.beginObject();
        w.key("canonicalFormat").value(FORMAT_VERSION);
        w.key("form");
        form(form, w);
        w.endObject();
        return w.toString();
    }

    /** SHA-256 of the canonical JSON, as lower-case hex. */
    public static String fingerprint(Form form) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            return HexFormat.of().formatHex(md.digest(toJson(form).getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException("SHA-256 not available", e);
        }
    }

    private static void form(Form f, JsonWriter w) {
        w.beginObject();
        modelAttributes(f.name(), f.text(), f.constraint(), w);
        w.key("sections").beginArray();
        for (Section s : f.sections()) {
            section(s, w);
        }
        w.endArray();
        w.key("enumerations").beginArray();
        List<Enumeration> sorted = f.enumerations().stream()
                .sorted(Comparator.comparing(Enumeration::name)).toList();
        for (Enumeration e : sorted) {
            enumeration(e, w);
        }
        w.endArray();
        w.endObject();
    }

    private static void section(Section s, JsonWriter w) {
        w.beginObject();
        modelAttributes(s.name(), s.text(), s.constraint(), w);
        w.key("subsections").beginArray();
        for (Section sub : s.subsections()) {
            section(sub, w);
        }
        w.endArray();
        w.key("questions").beginArray();
        for (Question q : s.questions()) {
            question(q, w);
        }
        w.endArray();
        w.endObject();
    }

    private static void question(Question q, JsonWriter w) {
        w.beginObject();
        modelAttributes(q.name(), q.text(), q.constraint(), w);
        w.key("multiplicity").value(q.multiplicity() == null ? null : q.multiplicity().toString());
        w.key("units").value(q.units() == null ? null : q.units().value());
        w.key("valueSpace");
        if (q.valueSpace() == null) {
            w.nullValue();
        } else {
            w.beginObject();
            w.key("kind").value(q.valueSpace().kind());
            w.key("name").value(q.valueSpace().name().value());
            w.endObject();
        }
        w.endObject();
    }

    private static void enumeration(Enumeration e, JsonWriter w) {
        w.beginObject();
        w.key("name").value(e.name().value());
        w.key("text").value(text(e.text()));
        w.key("items").beginArray();
        for (EnumItem item : e.items()) {
            w.beginObject();
            w.key("code").value(item.code());
            w.key("text").value(text(item.text()));
            w.endObject();
        }
        w.endArray();
        w.endObject();
    }

    private static void modelAttributes(Name name, Text text, Constraint constraint, JsonWriter w) {
        w.key("name").value(name == null ? null : name.value());
        w.key("text").value(text(text));
        w.key("constraint").value(constraint == null ? null : ConstraintPrinter.print(constraint));
    }

    private static String text(Text t) {
        return t == null ? null : t.value();
    }
}
