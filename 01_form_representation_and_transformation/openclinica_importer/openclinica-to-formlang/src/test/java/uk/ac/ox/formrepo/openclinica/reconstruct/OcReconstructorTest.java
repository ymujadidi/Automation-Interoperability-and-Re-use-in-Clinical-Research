package uk.ac.ox.formrepo.openclinica.reconstruct;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;
import org.junit.jupiter.api.Test;
import uk.ac.ox.formrepo.formlang.constraint.ConstraintPrinter;
import uk.ac.ox.formrepo.formlang.diff.Change;
import uk.ac.ox.formrepo.formlang.diff.Change.ChangeType;
import uk.ac.ox.formrepo.formlang.diff.Change.ElementKind;
import uk.ac.ox.formrepo.formlang.diff.FormDiff;
import uk.ac.ox.formrepo.formlang.model.DataType;
import uk.ac.ox.formrepo.formlang.model.Enumeration;
import uk.ac.ox.formrepo.formlang.model.Multiplicity;
import uk.ac.ox.formrepo.formlang.model.Question;
import uk.ac.ox.formrepo.formlang.model.Section;
import uk.ac.ox.formrepo.openclinica.source.Column;
import uk.ac.ox.formrepo.openclinica.source.CrfSource;
import uk.ac.ox.formrepo.openclinica.source.CrfWorkbookReader;
import uk.ac.ox.formrepo.openclinica.source.TestCrf;
import uk.ac.ox.formrepo.reconstruct.Disposition;
import uk.ac.ox.formrepo.reconstruct.Issue;
import uk.ac.ox.formrepo.reconstruct.MappingClass;
import uk.ac.ox.formrepo.reconstruct.Severity;

/** Synthetic CRF templates exercising every rule in {@link OcRules} and {@link OcReconstructor}. */
class OcReconstructorTest {

    private static final CrfSource SRC = new CrfSource("synthetic.xls", Instant.parse("2026-12-11T10:00:00Z"));

    static WorkbookReconstruction rebuild(TestCrf t) {
        WorkbookReconstruction r = OcReconstructor.reconstruct(CrfWorkbookReader.read(t.toXls(), SRC));
        if (r.crf() != null) {
            // Every row of every sheet is accounted for in the trace: nothing is dropped silently.
            assertEquals(r.source().allRows().size(), r.crf().rows().size(), "every template row has a trace entry");
        }
        return r;
    }

    static Map<String, Question> questions(CrfReconstruction c) {
        return c.form().allQuestions().stream().collect(Collectors.toMap(q -> q.name().value(), q -> q));
    }

    static String constraint(CrfReconstruction c, String q) {
        Question x = questions(c).get(q);
        return x.constraint() == null ? null : ConstraintPrinter.print(x.constraint());
    }

    static List<String> codes(CrfReconstruction c, String item) {
        return c.issues().stream().filter(i -> item == null ? i.fieldName() == null : item.equals(i.fieldName()))
                .map(Issue::code).toList();
    }

    /** A small CRF in the style of the thesis enrolment example. */
    static TestCrf enrolment() {
        return TestCrf.named("Enrolment", "1.0")
                .section("Demographics", "Demographics")
                .section("Medication", "Medication <b>history</b>")
                .group("Demo", "NON-REPEATING")
                .group("Meds", "GRID", Column.GROUP_HEADER, "Medication log", Column.GROUP_REPEAT_MAX, "10")
                .item("sex", "Demographics", "radio", "INT", Column.ITEM_GROUP_LABEL, "Demo", Column.RESPONSE_LABEL, "sex",
                        Column.RESPONSE_OPTIONS_TEXT, "Male,Female", Column.RESPONSE_VALUES_OR_CALCULATIONS, "1,2",
                        Column.REQUIRED, "1", Column.PHI, "1")
                .item("age", "Demographics", "text", "INT", Column.ITEM_GROUP_LABEL, "Demo", Column.UNITS, "years",
                        Column.VALIDATION, "func: range(18, 55)", Column.VALIDATION_ERROR_MESSAGE, "18 to 55", Column.REQUIRED, "1")
                .item("pregnant", "Demographics", "radio", "INT", Column.RESPONSE_LABEL, "yesno",
                        Column.RESPONSE_OPTIONS_TEXT, "Yes,No", Column.RESPONSE_VALUES_OR_CALCULATIONS, "1,0", Column.REQUIRED, "1",
                        Column.ITEM_DISPLAY_STATUS, "HIDE", Column.SIMPLE_CONDITIONAL_DISPLAY, "sex,2,Only for female participants")
                .item("taking_med", "Medication", "radio", "INT", Column.RESPONSE_LABEL, "yesno", Column.REQUIRED, "1")
                .item("med_name", "Medication", "text", "ST", Column.ITEM_GROUP_LABEL, "Meds", Column.REQUIRED, "1",
                        Column.ITEM_DISPLAY_STATUS, "HIDE", Column.SIMPLE_CONDITIONAL_DISPLAY, "taking_med,1,Error")
                .item("med_dose", "Medication", "text", "REAL", Column.ITEM_GROUP_LABEL, "Meds", Column.UNITS, "mg",
                        Column.ITEM_DISPLAY_STATUS, "HIDE", Column.SIMPLE_CONDITIONAL_DISPLAY, "taking_med,1,Error")
                .item("bmi", "Demographics", "calculation", "REAL", Column.RESPONSE_LABEL, "bmi",
                        Column.RESPONSE_VALUES_OR_CALCULATIONS, "func: weight/(height*height)");
    }

    // ---- Structure (Chapter 3 OpenClinicaToForms; O1) ----------------------------------------------

    @Test
    void crfBecomesAFormWithSectionsInSheetOrderNamedByLabel() {
        CrfReconstruction c = rebuild(enrolment()).crf();
        assertTrue(c.isValid(), c.validation().findings() + " " + c.issues());
        assertEquals("Enrolment", c.form().name().value());
        assertEquals("1.0", c.crfVersion());
        assertEquals(List.of("Demographics", "Medication"), c.form().sections().stream().map(s -> s.name().value()).toList());
        Section med = c.form().sections().get(1);
        assertEquals("Medication history", med.text().value(), "O1: the title is the section's text, as plain text");
        assertEquals(List.of("sex", "age", "pregnant"),
                c.form().sections().get(0).questions().stream().map(q -> q.name().value()).toList(), "Items-sheet order within the section");
    }

    @Test
    void parentSectionMakesASubsection() {
        CrfReconstruction c = rebuild(TestCrf.named("P", "1")
                .section("Elig", "Eligibility")
                .section("Inc", "Inclusion", Column.PARENT_SECTION, "Eligibility")
                .item("inc1", "Inc", "text", "ST")).crf();
        assertEquals(1, c.form().sections().size());
        assertEquals("Inc", c.form().sections().get(0).subsections().get(0).name().value());
        assertEquals("inc1", c.form().sections().get(0).subsections().get(0).questions().get(0).name().value());
    }

    @Test
    void unresolvableParentSectionsStayAtTheTopLevelAndAreReported() {
        CrfReconstruction c = rebuild(TestCrf.named("P", "1")
                .section("A", "Same title")
                .section("B", "Same title")
                .section("C", "Child", Column.PARENT_SECTION, "Same title")
                .section("D", "Orphan", Column.PARENT_SECTION, "No such title")
                .section("E", "Loop1", Column.PARENT_SECTION, "Loop2")
                .section("F", "Loop2", Column.PARENT_SECTION, "Loop1")
                .item("x", "A", "text", "ST")).crf();
        assertEquals(List.of("A", "B", "C", "D", "E", "F"), c.form().sections().stream().map(s -> s.name().value()).toList());
        assertTrue(codes(c, "C").contains("OC-PARENT-SECTION-AMBIGUOUS"));
        assertTrue(codes(c, "D").contains("OC-PARENT-SECTION-UNKNOWN"));
        assertTrue(codes(c, "E").contains("OC-PARENT-SECTION-CYCLE"));
    }

    @Test
    void sectionIdentityIsTheLabelSoRetitlingIsAModification() {
        CrfReconstruction before = rebuild(enrolment()).crf();
        CrfReconstruction after = rebuild(enrolment().section("Demographics", "About the participant")).crf();
        // the second Demographics row is a duplicate label: use a dedicated template instead
        assertTrue(codes(after, "Demographics").contains("OC-SECTION-DUPLICATE"));

        TestCrf retitled = TestCrf.named("Enrolment", "1.0")
                .section("Demographics", "About the participant")
                .section("Medication", "Medication <b>history</b>")
                .group("Demo", "NON-REPEATING")
                .group("Meds", "GRID", Column.GROUP_HEADER, "Medication log", Column.GROUP_REPEAT_MAX, "10");
        TestCrf original = enrolment();
        // copy the items of the enrolment CRF
        CrfReconstruction b = rebuild(original).crf();
        CrfReconstruction a = rebuild(withEnrolmentItems(retitled)).crf();
        List<Change> changes = FormDiff.compare(b.form(), a.form());
        assertEquals(List.of(new Change(ChangeType.MODIFIED, ElementKind.SECTION, "Demographics", "text",
                "Demographics", "About the participant")), changes,
                "a new SECTION_TITLE is a modification of the same section, never a removal and an addition");
        assertNotEquals(b.formFingerprint(), a.formFingerprint());
        assertEquals(before.formFingerprint(), b.formFingerprint());
    }

    private static TestCrf withEnrolmentItems(TestCrf t) {
        return t.item("sex", "Demographics", "radio", "INT", Column.ITEM_GROUP_LABEL, "Demo", Column.RESPONSE_LABEL, "sex",
                        Column.RESPONSE_OPTIONS_TEXT, "Male,Female", Column.RESPONSE_VALUES_OR_CALCULATIONS, "1,2",
                        Column.REQUIRED, "1", Column.PHI, "1")
                .item("age", "Demographics", "text", "INT", Column.ITEM_GROUP_LABEL, "Demo", Column.UNITS, "years",
                        Column.VALIDATION, "func: range(18, 55)", Column.VALIDATION_ERROR_MESSAGE, "18 to 55", Column.REQUIRED, "1")
                .item("pregnant", "Demographics", "radio", "INT", Column.RESPONSE_LABEL, "yesno",
                        Column.RESPONSE_OPTIONS_TEXT, "Yes,No", Column.RESPONSE_VALUES_OR_CALCULATIONS, "1,0", Column.REQUIRED, "1",
                        Column.ITEM_DISPLAY_STATUS, "HIDE", Column.SIMPLE_CONDITIONAL_DISPLAY, "sex,2,Only for female participants")
                .item("taking_med", "Medication", "radio", "INT", Column.RESPONSE_LABEL, "yesno", Column.REQUIRED, "1")
                .item("med_name", "Medication", "text", "ST", Column.ITEM_GROUP_LABEL, "Meds", Column.REQUIRED, "1",
                        Column.ITEM_DISPLAY_STATUS, "HIDE", Column.SIMPLE_CONDITIONAL_DISPLAY, "taking_med,1,Error")
                .item("med_dose", "Medication", "text", "REAL", Column.ITEM_GROUP_LABEL, "Meds", Column.UNITS, "mg",
                        Column.ITEM_DISPLAY_STATUS, "HIDE", Column.SIMPLE_CONDITIONAL_DISPLAY, "taking_med,1,Error")
                .item("bmi", "Demographics", "calculation", "REAL", Column.RESPONSE_LABEL, "bmi",
                        Column.RESPONSE_VALUES_OR_CALCULATIONS, "func: weight/(height*height)");
    }

    // ---- Questions and value spaces (O2, O4, O5, O8) -----------------------------------------------

    @Test
    void itemsBecomeQuestionsWithTextUnitsAndDataTypes() {
        CrfReconstruction c = rebuild(enrolment()).crf();
        Question age = questions(c).get("age");
        assertEquals("Text of age", age.text().value());
        assertEquals("years", age.units().value());
        assertEquals(DataType.of("integer"), age.valueSpace());
        assertEquals(Multiplicity.ZERO_OR_ONE, age.multiplicity());
        assertEquals(DataType.of("decimal"), questions(c).get("med_dose").valueSpace());
    }

    @Test
    void responseLabelsAreSharedEnumerations() {
        CrfReconstruction c = rebuild(enrolment()).crf();
        assertEquals(List.of("E.sex", "E.yesno"), c.form().enumerations().stream().map(e -> e.name().value()).toList());
        Enumeration yesno = c.form().enumerations().get(1);
        assertEquals(List.of("1", "0"), yesno.items().stream().map(i -> i.code()).toList());
        assertEquals("Yes", yesno.items().get(0).text().value());
        assertTrue(questions(c).get("taking_med").valueSpace() == yesno, "a reused label with no options shares the enumeration");
    }

    @Test
    void conflictingReuseOfAResponseLabelIsAnError() {
        CrfReconstruction c = rebuild(TestCrf.named("X", "1").section("S", "S")
                .item("a", "S", "radio", "INT", Column.RESPONSE_LABEL, "yn", Column.RESPONSE_OPTIONS_TEXT, "Yes,No",
                        Column.RESPONSE_VALUES_OR_CALCULATIONS, "1,0")
                .item("b", "S", "radio", "INT", Column.RESPONSE_LABEL, "yn", Column.RESPONSE_OPTIONS_TEXT, "No,Yes",
                        Column.RESPONSE_VALUES_OR_CALCULATIONS, "0,1")).crf();
        assertTrue(codes(c, "b").contains("OC-RESPONSE-LABEL-CONFLICT"));
        assertFalse(c.isValid());
    }

    @Test
    void optionsAndValuesMustPairUpAndEscapedCommasAreKept() {
        CrfReconstruction c = rebuild(TestCrf.named("X", "1").section("S", "S")
                .item("income", "S", "single-select", "INT", Column.RESPONSE_LABEL, "inc",
                        Column.RESPONSE_OPTIONS_TEXT, "under 1\\,000,1\\,000 or more,", Column.RESPONSE_VALUES_OR_CALCULATIONS, "1,2,3")
                .item("bad", "S", "radio", "INT", Column.RESPONSE_LABEL, "bad",
                        Column.RESPONSE_OPTIONS_TEXT, "A,B,C", Column.RESPONSE_VALUES_OR_CALCULATIONS, "1,2")).crf();
        Enumeration inc = (Enumeration) questions(c).get("income").valueSpace();
        assertEquals("under 1,000", inc.items().get(0).text().value());
        assertEquals("1,000 or more", inc.items().get(1).text().value());
        assertNull(inc.items().get(2).text(), "an option with no text has no text (Chapter 3 EnumItem.text[0..1])");
        assertTrue(codes(c, "bad").contains("OC-OPTIONS-COUNT"));
        assertFalse(c.isValid());
    }

    @Test
    void multipleChoiceAdmitsSeveralAnswersAndTextareaIsLongText() {
        CrfReconstruction c = rebuild(TestCrf.named("X", "1").section("S", "S")
                .item("symptoms", "S", "checkbox", "INT", Column.RESPONSE_LABEL, "sym", Column.RESPONSE_OPTIONS_TEXT, "Fever,Cough",
                        Column.RESPONSE_VALUES_OR_CALCULATIONS, "1,2")
                .item("other", "S", "multi-select", "ST", Column.RESPONSE_LABEL, "oth", Column.RESPONSE_OPTIONS_TEXT, "a,b",
                        Column.RESPONSE_VALUES_OR_CALCULATIONS, "a,b")
                .item("notes", "S", "textarea", "ST")
                .item("scan", "S", "file", "FILE")
                .item("onset", "S", "text", "PDATE")
                .item("odd", "S", "text", "XYZ")).crf();
        Map<String, Question> q = questions(c);
        assertEquals(Multiplicity.ZERO_OR_MORE, q.get("symptoms").multiplicity());
        assertEquals(Multiplicity.ZERO_OR_MORE, q.get("other").multiplicity());
        assertEquals(DataType.of("text"), q.get("notes").valueSpace());
        assertEquals(DataType.of("file"), q.get("scan").valueSpace());
        assertEquals(DataType.of("date"), q.get("onset").valueSpace());
        assertTrue(codes(c, "onset").contains("OC-DATA-TYPE-APPROXIMATE"));
        assertEquals(DataType.of("string"), q.get("odd").valueSpace());
        assertTrue(codes(c, "odd").contains("OC-DATA-TYPE-UNKNOWN"));
    }

    @Test
    void calculatedItemsAreNotQuestionsButAreKept() {
        CrfReconstruction c = rebuild(enrolment()).crf();
        assertFalse(questions(c).containsKey("bmi"));
        RowMapping bmi = c.rows().stream().filter(m -> "bmi".equals(m.key())).findFirst().orElseThrow();
        assertEquals(Disposition.NOT_REPRESENTED, bmi.disposition());
        assertTrue(bmi.properties().stream().allMatch(p -> p.mapping() == MappingClass.PRESERVED), bmi.properties().toString());
        assertTrue(codes(c, null).contains("OC-NOT-QUESTIONS"));
    }

    @Test
    void questionTextFallsBackToTheRightText() {
        CrfReconstruction c = rebuild(TestCrf.named("X", "1").section("S", "S")
                .item("a", "S", "text", "ST", Column.LEFT_ITEM_TEXT, "", Column.RIGHT_ITEM_TEXT, "If other, specify")
                .item("b", "S", "text", "ST", Column.LEFT_ITEM_TEXT, "Height", Column.RIGHT_ITEM_TEXT, "in cm")
                .item("c", "S", "text", "ST", Column.LEFT_ITEM_TEXT, "")).crf();
        assertEquals("If other, specify", questions(c).get("a").text().value());
        assertEquals("Height", questions(c).get("b").text().value());
        assertNull(questions(c).get("c").text());
        assertTrue(codes(c, "c").contains("OC-NO-QUESTION-TEXT"));
    }

    // ---- Repeating groups (O3) ---------------------------------------------------------------------

    @Test
    void gridItemsAdmitSeveralAnswersAndTheRowStructureIsReported() {
        CrfReconstruction c = rebuild(enrolment()).crf();
        assertEquals(Multiplicity.ZERO_OR_MORE, questions(c).get("med_name").multiplicity());
        assertEquals(Multiplicity.ZERO_OR_MORE, questions(c).get("med_dose").multiplicity());
        assertEquals(Multiplicity.ZERO_OR_ONE, questions(c).get("taking_med").multiplicity(), "an ungrouped item is unchanged");
        Issue grid = c.issues().stream().filter(i -> i.code().equals("OC-GRID-ROWS")).findFirst().orElseThrow();
        assertEquals(Severity.UNSUPPORTED, grid.severity());
        assertTrue(grid.message().contains("med_name, med_dose"));
    }

    @Test
    void nonRepeatingGroupsAreNotRepresented() {
        CrfReconstruction c = rebuild(enrolment()).crf();
        assertEquals(Multiplicity.ZERO_OR_ONE, questions(c).get("sex").multiplicity());
        assertTrue(c.form().sections().stream().noneMatch(s -> s.name().value().equals("Demo")), "a group is never a section");
    }

    // ---- Constraints (O6, O7; Chapter 3 show/hide) -------------------------------------------------

    @Test
    void requirednessAndRangesBecomeConstraints() {
        CrfReconstruction c = rebuild(enrolment()).crf();
        assertEquals("not (sex = null)", constraint(c, "sex"));
        assertEquals("not (age = null) and 18 <= age and age <= 55", constraint(c, "age"));
    }

    @Test
    void simpleConditionalDisplayIsTheChapter3ShowIfPattern() {
        CrfReconstruction c = rebuild(enrolment()).crf();
        assertEquals("(not (sex = 2) implies pregnant = null) and (sex = 2 implies not (pregnant = null))", constraint(c, "pregnant"),
                "required and shown only when sex = 2: Chapter 3 Figure 11");
        assertEquals("not (taking_med = 1) implies med_dose = null", constraint(c, "med_dose"), "not required: show-if only");
    }

    @Test
    void untranslatableConditionsAreKeptAndReported() {
        CrfReconstruction c = rebuild(TestCrf.named("X", "1").section("S", "S").section("T", "T")
                .item("sym", "S", "checkbox", "INT", Column.RESPONSE_LABEL, "sym", Column.RESPONSE_OPTIONS_TEXT, "Fever,Cough",
                        Column.RESPONSE_VALUES_OR_CALCULATIONS, "1,2")
                .item("yn", "S", "radio", "INT", Column.RESPONSE_LABEL, "yn", Column.RESPONSE_OPTIONS_TEXT, "Yes,No",
                        Column.RESPONSE_VALUES_OR_CALCULATIONS, "1,0")
                .item("a", "S", "text", "ST", Column.ITEM_DISPLAY_STATUS, "HIDE", Column.SIMPLE_CONDITIONAL_DISPLAY, "sym,1,x",
                        Column.REQUIRED, "1")
                .item("b", "T", "text", "ST", Column.ITEM_DISPLAY_STATUS, "HIDE", Column.SIMPLE_CONDITIONAL_DISPLAY, "yn,1,x")
                .item("c", "S", "text", "ST", Column.ITEM_DISPLAY_STATUS, "HIDE", Column.SIMPLE_CONDITIONAL_DISPLAY, "yn,7,x")
                .item("d", "S", "text", "ST", Column.ITEM_DISPLAY_STATUS, "HIDE", Column.SIMPLE_CONDITIONAL_DISPLAY, "nothere,1,x")
                .item("e", "S", "text", "ST", Column.ITEM_DISPLAY_STATUS, "HIDE", Column.REQUIRED, "1")
                .item("f", "S", "text", "ST", Column.SIMPLE_CONDITIONAL_DISPLAY, "yn,1,x", Column.REQUIRED, "1")).crf();
        for (String item : List.of("a", "b", "c", "d")) {
            assertTrue(codes(c, item).contains("OC-SCD-UNSUPPORTED"), item + ": " + codes(c, item));
            assertNull(questions(c).get(item).constraint(), item);
        }
        assertTrue(c.issues().stream().anyMatch(i -> "a".equals(i.fieldName()) && i.message().contains("several options")));
        assertTrue(c.issues().stream().anyMatch(i -> "b".equals(i.fieldName()) && i.message().contains("another section")));
        assertTrue(codes(c, "e").contains("OC-HIDDEN-BY-RULE"), "hidden with no condition: shown by a Rule outside the template");
        assertNull(questions(c).get("e").constraint(), "required only when shown: not represented");
        assertTrue(codes(c, "f").contains("OC-SCD-INEFFECTIVE"));
        assertEquals("not (f = null)", constraint(c, "f"), "a condition on a shown item has no effect in OpenClinica");
        assertTrue(c.isValid(), "unsupported constructs are reported, not errors");
    }

    @Test
    void hiddenGroupsAreShownByRulesOutsideTheTemplate() {
        CrfReconstruction c = rebuild(TestCrf.named("X", "1").section("S", "S")
                .group("G", "NON-REPEATING", Column.GROUP_DISPLAY_STATUS, "HIDE")
                .item("a", "S", "text", "ST", Column.ITEM_GROUP_LABEL, "G", Column.REQUIRED, "1")).crf();
        assertTrue(codes(c, "a").contains("OC-HIDDEN-BY-RULE"));
        assertNull(questions(c).get("a").constraint());
    }

    @Test
    void validationFunctionsBecomeConstraintsOtherChecksAreKept() {
        CrfReconstruction c = rebuild(TestCrf.named("X", "1").section("S", "S")
                .item("gt", "S", "text", "INT", Column.VALIDATION, "func: gt(0)")
                .item("lte", "S", "text", "REAL", Column.VALIDATION, "func:lte(40.5)")
                .item("ne", "S", "text", "INT", Column.VALIDATION, "func: ne(99)")
                .item("re", "S", "text", "ST", Column.VALIDATION, "regexp: /[A-Z]{3}/", Column.VALIDATION_ERROR_MESSAGE, "3 letters")
                .item("txt", "S", "text", "ST", Column.VALIDATION, "func: range(1, 5)")
                .item("odd", "S", "text", "INT", Column.VALIDATION, "func: between(1, 5)")).crf();
        assertEquals("0 < gt", constraint(c, "gt"));
        assertEquals("lte <= 40.5", constraint(c, "lte"));
        assertEquals("ne <> 99", constraint(c, "ne"));
        assertTrue(codes(c, "re").contains("OC-VALIDATION-REGEXP"));
        assertTrue(codes(c, "txt").contains("OC-VALIDATION-UNSUPPORTED"));
        assertTrue(codes(c, "odd").contains("OC-VALIDATION-UNSUPPORTED"));
        assertNull(questions(c).get("re").constraint());
    }

    @Test
    void aDefaultThatIsAnOptionIsReported() {
        CrfReconstruction c = rebuild(TestCrf.named("X", "1").section("S", "S")
                .item("a", "S", "single-select", "INT", Column.RESPONSE_LABEL, "yn", Column.RESPONSE_OPTIONS_TEXT, "Yes,No",
                        Column.RESPONSE_VALUES_OR_CALCULATIONS, "1,0", Column.DEFAULT_VALUE, "No")
                .item("b", "S", "single-select", "INT", Column.RESPONSE_LABEL, "yn", Column.DEFAULT_VALUE, "Please select")).crf();
        assertTrue(codes(c, "a").contains("OC-DEFAULT-VALUE"));
        assertFalse(codes(c, "b").contains("OC-DEFAULT-VALUE"), "a prompt that is not an option is harmless");
    }

    // ---- Source problems ---------------------------------------------------------------------------

    @Test
    void inconsistentTemplatesAreErrorsAndEveryRowIsStillAccounted() {
        CrfReconstruction c = rebuild(TestCrf.named("X", "1").section("S", "S")
                .item("a", "S", "text", "ST")
                .item("a", "S", "text", "INT")
                .item("b", "Nowhere", "text", "ST")
                .item("c", "S", "text", "ST", Column.ITEM_GROUP_LABEL, "NoGroup")
                .item("d", "S", "slider", "INT")).crf();
        assertTrue(codes(c, "a").contains("OC-ITEM-DUPLICATE"));
        assertTrue(codes(c, "b").contains("OC-SECTION-UNKNOWN"));
        assertTrue(codes(c, "c").contains("OC-GROUP-UNKNOWN"));
        assertTrue(codes(c, "d").contains("OC-RESPONSE-TYPE-UNKNOWN"));
        assertFalse(c.isValid());
        assertEquals(List.of("a", "c"), c.form().allQuestions().stream().map(q -> q.name().value()).toList());
    }

    @Test
    void unusableWorkbookGivesNoCrf() {
        WorkbookReconstruction r = OcReconstructor.reconstruct(CrfWorkbookReader.read("not a workbook".getBytes(), SRC));
        assertNull(r.crf());
        assertTrue(r.issues().stream().anyMatch(i -> i.severity() == Severity.ERROR));
        WorkbookReconstruction noName = rebuild(TestCrf.named("", "1").section("S", "S"));
        assertNull(noName.crf());
        assertTrue(noName.issues().stream().anyMatch(i -> i.code().equals("OC-CRF-NAME")));
    }

    // ---- Determinism and fingerprints --------------------------------------------------------------

    @Test
    void reconstructionIsDeterministic() {
        CrfReconstruction a = rebuild(enrolment()).crf();
        CrfReconstruction b = rebuild(enrolment()).crf();
        assertEquals(a.form(), b.form());
        assertEquals(a.formFingerprint(), b.formFingerprint());
        assertEquals(a.sourceFingerprint(), b.sourceFingerprint());
        assertEquals(a.rows(), b.rows());
        assertEquals(a.issues(), b.issues());
    }

    @Test
    void aPreservedOnlyChangeAltersTheSourceButNotTheForm() {
        CrfReconstruction a = rebuild(enrolment()).crf();
        CrfReconstruction b = rebuild(enrolment().crf(Column.REVISION_NOTES, "typo fixed")).crf();
        assertEquals(a.formFingerprint(), b.formFingerprint());
        assertNotEquals(a.sourceFingerprint(), b.sourceFingerprint(), "every source change is detected");
        assertNotNull(a.sourceFingerprint());
    }
}
