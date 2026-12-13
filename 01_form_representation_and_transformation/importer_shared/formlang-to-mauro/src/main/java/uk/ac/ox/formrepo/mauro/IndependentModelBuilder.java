package uk.ac.ox.formrepo.mauro;

import java.util.List;
import uk.ac.ox.formrepo.formlang.canonical.CanonicalForm;
import uk.ac.ox.formrepo.formlang.constraint.ConstraintPrinter;
import uk.ac.ox.formrepo.formlang.model.DataType;
import uk.ac.ox.formrepo.formlang.model.EnumItem;
import uk.ac.ox.formrepo.formlang.model.Enumeration;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.model.Multiplicity;
import uk.ac.ox.formrepo.formlang.model.Question;
import uk.ac.ox.formrepo.formlang.model.Section;
import uk.ac.ox.formrepo.formlang.model.Terminology;
import uk.ac.ox.formrepo.formlang.model.ValueSpace;
import uk.ac.ox.formrepo.formlang.validation.FormValidator;
import uk.ac.ox.formrepo.mauro.spec.DataClassSpec;
import uk.ac.ox.formrepo.mauro.spec.DataElementSpec;
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec;
import uk.ac.ox.formrepo.mauro.spec.DataTypeSpec;
import uk.ac.ox.formrepo.mauro.spec.EnumerationValueSpec;
import uk.ac.ox.formrepo.mauro.spec.Facets;
import uk.ac.ox.formrepo.mauro.spec.RuleSpec;

/**
 * Builds the Mauro representation of one independent form-language Form:
 * <ul>
 *   <li>Form → DataModel (label = name, description = text);</li>
 *   <li>Section → DataClass, nested for subsections;</li>
 *   <li>Question → DataElement in its section's class; multiplicity → min/max multiplicity;</li>
 *   <li>Enumeration → ENUMERATION_TYPE owned by the model, shared by its questions;</li>
 *   <li>DataType → PRIMITIVE_TYPE (one per data type used);</li>
 *   <li>constraint → Rule with representation language {@value #CONSTRAINT_LANGUAGE};</li>
 *   <li>the kind of every item and the position of every section, question and item are recorded
 *       as metadata, because Mauro does not return its stored order.</li>
 * </ul>
 * The Form must be valid (Chapter 3 validator); an invalid form is refused. The builder knows
 * nothing of REDCap: source-specific metadata is added through an {@link Annotator}.
 */
public final class IndependentModelBuilder {

    /** The Rule representation language of a Chapter 3 constraint. */
    public static final String CONSTRAINT_LANGUAGE = "formlang-constraint";
    /** Mauro DataModel type used for form designs. */
    public static final String DATA_MODEL_TYPE = "Data Asset";

    /** Adds source-specific facets to built items. Every method may do nothing. */
    public interface Annotator {
        default void form(Form form, Facets facets) {
        }

        default void section(Section section, Facets facets) {
        }

        default void question(Question question, Facets facets) {
        }
    }

    private IndependentModelBuilder() {
    }

    public static DataModelSpec build(Form form, String author, String organisation, Annotator annotator) {
        var report = FormValidator.validate(form);
        if (!report.isValid()) {
            throw new IllegalArgumentException("form " + form.name() + " is not a valid form design: " + report.errors());
        }
        DataModelSpec dm = DataModelSpec.of(form.name().value(), text(form.text()), DATA_MODEL_TYPE, author, organisation);
        dm.facets().put(Namespaces.FORMLANG, "kind", "Form")
                .put(Namespaces.FORMLANG, "canonicalFormat", CanonicalForm.FORMAT_VERSION)
                .put(Namespaces.FORMLANG, "formFingerprint", CanonicalForm.fingerprint(form));
        if (form.constraint() != null) {
            dm.facets().rules().add(rule(form.constraint()));
        }

        // Value spaces: enumerations of the form first (in form order), then data types in first-use order.
        for (Enumeration e : form.enumerations()) {
            dm.dataTypes().add(enumeration(e));
        }
        for (Question q : form.allQuestions()) {
            ValueSpace vs = q.valueSpace();
            if (!(vs instanceof Enumeration) && dm.dataType(vs.name().value()).isEmpty()) {
                dm.dataTypes().add(primitive(vs));
            }
        }

        for (int i = 0; i < form.sections().size(); i++) {
            dm.dataClasses().add(section(form.sections().get(i), i, annotator));
        }
        annotator.form(form, dm.facets());
        return dm;
    }

    private static DataClassSpec section(Section s, int position, Annotator annotator) {
        DataClassSpec c = DataClassSpec.of(s.name().value(), text(s.text()));
        c.facets().put(Namespaces.FORMLANG, "kind", "Section")
                .put(Namespaces.FORMLANG, "position", String.valueOf(position));
        if (s.constraint() != null) {
            c.facets().rules().add(rule(s.constraint()));
        }
        for (int i = 0; i < s.subsections().size(); i++) {
            c.dataClasses().add(section(s.subsections().get(i), i, annotator));
        }
        for (int i = 0; i < s.questions().size(); i++) {
            c.dataElements().add(question(s.questions().get(i), i, annotator));
        }
        annotator.section(s, c.facets());
        return c;
    }

    private static DataElementSpec question(Question q, int position, Annotator annotator) {
        Multiplicity m = q.multiplicity();
        Facets f = new Facets();
        f.put(Namespaces.FORMLANG, "kind", "Question")
                .put(Namespaces.FORMLANG, "position", String.valueOf(position))
                .put(Namespaces.FORMLANG, "multiplicity", m.toString())
                .put(Namespaces.FORMLANG, "valueSpaceKind", q.valueSpace().kind())
                .put(Namespaces.FORMLANG, "units", q.units() == null ? null : q.units().value());
        if (q.constraint() != null) {
            f.rules().add(rule(q.constraint()));
        }
        annotator.question(q, f);
        return new DataElementSpec(q.name().value(), text(q.text()), q.valueSpace().name().value(),
                m.lower(), m.upper() == null ? -1 : m.upper(), f);
    }

    private static DataTypeSpec enumeration(Enumeration e) {
        List<EnumerationValueSpec> values = e.items().stream()
                .map(it -> new EnumerationValueSpec(it.code(), it.text() == null ? "" : it.text().value()))
                .toList();
        Facets f = new Facets().put(Namespaces.FORMLANG, "kind", "Enumeration");
        // Item order as a list of codes, because Mauro does not return the stored order.
        f.put(Namespaces.FORMLANG, "itemOrder", String.join(" | ", e.items().stream().map(EnumItem::code).toList()));
        return new DataTypeSpec(e.name().value(), text(e.text()), DataTypeSpec.Kind.ENUMERATION_TYPE, values, f);
    }

    private static DataTypeSpec primitive(ValueSpace vs) {
        Facets f = new Facets();
        if (vs instanceof DataType) {
            f.put(Namespaces.FORMLANG, "kind", "DataType").put(Namespaces.FORMLANG, "datatypeId", vs.name().value());
        } else if (vs instanceof Terminology) {
            // No Mauro Terminology is linked by this importer; the reference is recorded by name (F15).
            f.put(Namespaces.FORMLANG, "kind", "Terminology").put(Namespaces.FORMLANG, "terminology", vs.name().value());
        }
        return new DataTypeSpec(vs.name().value(), null, DataTypeSpec.Kind.PRIMITIVE_TYPE, List.of(), f);
    }

    private static RuleSpec rule(uk.ac.ox.formrepo.formlang.constraint.Constraint c) {
        return new RuleSpec("constraint", "Chapter 3 form-language constraint", CONSTRAINT_LANGUAGE, ConstraintPrinter.print(c));
    }

    private static String text(uk.ac.ox.formrepo.formlang.model.Text t) {
        return t == null ? null : t.value();
    }
}
