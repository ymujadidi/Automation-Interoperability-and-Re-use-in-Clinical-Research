package uk.ac.ox.formrepo.formlang.validation;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.List;
import org.junit.jupiter.api.Test;
import uk.ac.ox.formrepo.formlang.Figure11;
import uk.ac.ox.formrepo.formlang.constraint.Constraint;
import uk.ac.ox.formrepo.formlang.constraint.ConstraintParser;
import uk.ac.ox.formrepo.formlang.model.DataType;
import uk.ac.ox.formrepo.formlang.model.EnumItem;
import uk.ac.ox.formrepo.formlang.model.Enumeration;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.model.Multiplicity;
import uk.ac.ox.formrepo.formlang.model.Name;
import uk.ac.ox.formrepo.formlang.model.Question;
import uk.ac.ox.formrepo.formlang.model.Section;
import uk.ac.ox.formrepo.formlang.model.ValueSpace;

/** One passing and at least one failing case for each validation rule. Synthetic data only. */
class FormValidatorTest {

    private static final DataType TEXT = DataType.of("text");

    private static Question q(String name, ValueSpace vs) {
        return new Question(Name.of(name), null, null, Multiplicity.ZERO_OR_ONE, null, vs);
    }

    private static Question q(String name, String constraint) {
        Constraint c = constraint == null ? null : ConstraintParser.parse(constraint);
        return new Question(Name.of(name), null, c, Multiplicity.ZERO_OR_ONE, null, TEXT);
    }

    private static Section s(String name, Question... questions) {
        return new Section(Name.of(name), null, null, List.of(), List.of(questions));
    }

    private static Form form(List<Enumeration> enums, Section... sections) {
        return new Form(Name.of("f"), null, null, List.of(sections), enums);
    }

    private static ValidationReport validate(Form f) {
        return FormValidator.validate(f);
    }

    @Test
    void minimalFormIsValid() {
        ValidationReport r = validate(form(List.of(), s("s", q("a", TEXT))));
        assertTrue(r.isValid());
        assertEquals(List.of(), r.findings());
    }

    @Test
    void formWithNoSectionsIsValid() {
        // Chapter 3 places no lower bound on the number of sections.
        assertTrue(validate(form(List.of())).isValid());
    }

    @Test
    void v1EveryModelNeedsAName() {
        Form f = new Form(Name.of(" "), null, null,
                List.of(new Section(null, null, null, List.of(), List.of(
                        new Question(Name.of(""), null, null, Multiplicity.ZERO_OR_ONE, null, TEXT)))),
                List.of());
        ValidationReport r = validate(f);
        assertFalse(r.isValid());
        assertEquals(3, r.findings().stream().filter(x -> x.rule() == Rule.V1_NAME_REQUIRED).count());
        assertEquals("(unnamed) / (unnamed) / (unnamed)",
                r.findings().stream().filter(x -> x.rule() == Rule.V1_NAME_REQUIRED).toList().get(2).location());
    }

    @Test
    void v2TheSameQuestionCannotAppearTwice() {
        Question shared = q("a", TEXT);
        ValidationReport r = validate(form(List.of(), s("s1", shared), s("s2", shared)));
        assertTrue(r.has(Rule.V2_SINGLE_OWNER));
        assertEquals("f / s2 / a", r.errors().get(0).location());
    }

    @Test
    void v2TheSameSectionCannotAppearTwice() {
        Section shared = s("x", q("a", TEXT));
        Form f = new Form(Name.of("f"), null, null, List.of(
                new Section(Name.of("p1"), null, null, List.of(shared), List.of()),
                new Section(Name.of("p2"), null, null, List.of(shared), List.of())), List.of());
        assertTrue(validate(f).has(Rule.V2_SINGLE_OWNER));
    }

    @Test
    void equalButSeparateQuestionsAreNotTheSameObject() {
        // Two distinct objects with equal content are two questions (reported only as a name clash).
        ValidationReport r = validate(form(List.of(), s("s1", q("a", TEXT)), s("s2", q("a", TEXT))));
        assertFalse(r.has(Rule.V2_SINGLE_OWNER));
        assertTrue(r.has(Rule.V13_DUPLICATE_QUESTION_NAME));
        assertTrue(r.isValid());
    }

    @Test
    void v5EveryQuestionNeedsAValueSpace() {
        ValidationReport r = validate(form(List.of(), s("s", q("a", (ValueSpace) null))));
        assertTrue(r.has(Rule.V5_VALUE_SPACE_REQUIRED));
        assertFalse(r.isValid());
    }

    @Test
    void v6EnumerationMustBelongToTheForm() {
        Enumeration yesNo = Enumeration.of("E.YESNO", EnumItem.of("1", "Yes"), EnumItem.of("0", "No"));
        assertTrue(validate(form(List.of(yesNo), s("s", q("a", yesNo)))).isValid());
        ValidationReport r = validate(form(List.of(), s("s", q("a", yesNo))));
        assertTrue(r.has(Rule.V6_ENUMERATION_IN_FORM));
    }

    @Test
    void v6bTwoDifferentEnumerationsCannotShareAnIdentifier() {
        Enumeration a = Enumeration.of("E.X", EnumItem.of("1", "A"));
        Enumeration b = Enumeration.of("E.X", EnumItem.of("1", "B"));
        assertTrue(validate(form(List.of(a, b), s("s", q("q", a)))).has(Rule.V6B_ENUMERATION_ID_UNIQUE));
    }

    @Test
    void v7ItemCodesMustBePresentAndDistinct() {
        Enumeration dup = Enumeration.of("E.D", EnumItem.of("1", "A"), EnumItem.of("1", "B"));
        Enumeration blank = Enumeration.of("E.B", EnumItem.of(" ", "A"));
        ValidationReport r = validate(form(List.of(dup, blank), s("s", q("a", dup), q("b", blank))));
        assertEquals(2, r.findings().stream().filter(x -> x.rule() == Rule.V7_ENUM_ITEM_CODE).count());
    }

    @Test
    void v8MultiplicityMustBePresentAndMeaningful() {
        Question none = new Question(Name.of("a"), null, null, null, null, TEXT);
        Question bad = new Question(Name.of("b"), null, null, new Multiplicity(2, 1), null, TEXT);
        Question many = new Question(Name.of("c"), null, null, Multiplicity.ZERO_OR_MORE, null, TEXT);
        ValidationReport r = validate(form(List.of(), s("s", none, bad, many)));
        assertEquals(2, r.findings().stream().filter(x -> x.rule() == Rule.V8_MULTIPLICITY).count());
    }

    @Test
    void v10ConstraintPathsMustNameAQuestionOfTheForm() {
        assertTrue(validate(form(List.of(), s("s", q("a", "b = 1 implies a = null"), q("b", (String) null))))
                .isValid());
        ValidationReport r = validate(form(List.of(), s("s", q("a", "missing = 1 implies a = null"))));
        assertTrue(r.has(Rule.V10_CONSTRAINT_PATH));
        assertEquals("The rule refers to 'missing', which is not a question in this form.",
                r.errors().get(0).message());
    }

    @Test
    void v10AmbiguousPathsMustBeQualifiedBySection() {
        Form ambiguous = form(List.of(),
                s("visit1", q("temp", (String) null)), s("visit2", q("temp", (String) null), q("x", "temp = 1")));
        assertTrue(validate(ambiguous).has(Rule.V10_CONSTRAINT_PATH));

        Form qualified = form(List.of(),
                s("visit1", q("temp", (String) null)), s("visit2", q("temp", (String) null), q("x", "visit1.temp = 1")));
        ValidationReport r = validate(qualified);
        assertFalse(r.has(Rule.V10_CONSTRAINT_PATH));
        assertTrue(r.isValid());
    }

    @Test
    void v10QualifiedPathsMustMatchEnclosingSections() {
        assertTrue(validate(form(List.of(), s("s", q("a", "wrong.a = 1")))).has(Rule.V10_CONSTRAINT_PATH));
        assertFalse(validate(form(List.of(), s("s", q("a", "s.a = 1")))).has(Rule.V10_CONSTRAINT_PATH));
    }

    @Test
    void v10AlsoAppliesToSectionAndFormConstraints() {
        Section sec = new Section(Name.of("s"), null, ConstraintParser.parse("nope = 1"), List.of(), List.of(q("a", TEXT)));
        Form f = new Form(Name.of("f"), null, ConstraintParser.parse("zzz = 1"), List.of(sec), List.of());
        assertEquals(2, validate(f).findings().stream().filter(x -> x.rule() == Rule.V10_CONSTRAINT_PATH).count());
    }

    @Test
    void v11SiblingNameClashIsAWarning() {
        ValidationReport r = validate(form(List.of(), s("s", q("a", TEXT)), s("s", q("b", TEXT))));
        assertTrue(r.has(Rule.V11_SIBLING_NAMES));
        assertTrue(r.isValid());
        assertEquals(Severity.WARNING, r.warnings().get(0).severity());
    }

    @Test
    void v12EmptyEnumerationIsAWarning() {
        Enumeration empty = new Enumeration(Name.of("E.EMPTY"), null, List.of());
        ValidationReport r = validate(form(List.of(empty), s("s", q("a", empty))));
        assertTrue(r.has(Rule.V12_EMPTY_ENUMERATION));
        assertTrue(r.isValid());
    }

    @Test
    void findingsAreDeterministic() {
        Form f = form(List.of(), s("s", q("a", "x = 1"), q("a", "y = 2")), s("s", q("c", (ValueSpace) null)));
        assertEquals(validate(f), validate(f));
        assertEquals(validate(f).findings().toString(), validate(f).findings().toString());
    }

    @Test
    void figure11HasNoFindings() {
        assertEquals(List.of(), validate(Figure11.form()).findings());
    }
}
