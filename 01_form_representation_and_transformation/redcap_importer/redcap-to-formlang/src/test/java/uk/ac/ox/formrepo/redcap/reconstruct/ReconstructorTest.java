package uk.ac.ox.formrepo.redcap.reconstruct;

import uk.ac.ox.formrepo.reconstruct.Disposition;
import uk.ac.ox.formrepo.reconstruct.HtmlText;
import uk.ac.ox.formrepo.reconstruct.MappingClass;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.List;
import java.util.Map;
import java.util.function.Function;
import java.util.stream.Collectors;
import org.junit.jupiter.api.Test;
import uk.ac.ox.formrepo.formlang.constraint.ConstraintPrinter;
import uk.ac.ox.formrepo.formlang.model.Enumeration;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.model.Multiplicity;
import uk.ac.ox.formrepo.formlang.model.Question;
import uk.ac.ox.formrepo.formlang.model.Section;

/** Synthetic edge cases (fixture synthetic/edge_cases.csv). */
class ReconstructorTest {

    private final DictionaryReconstruction r = Fixtures.edgeCases();
    private final FormReconstruction enrolment = r.form("enrolment");
    private final FormReconstruction ae = r.form("adverse_events");

    private static Map<String, Question> questions(Form f) {
        return f.allQuestions().stream().collect(Collectors.toMap(q -> q.name().value(), Function.identity()));
    }

    private static String constraint(Form f, String q) {
        Question question = questions(f).get(q);
        return question.constraint() == null ? null : ConstraintPrinter.print(question.constraint());
    }

    private static boolean hasIssue(FormReconstruction f, String code, String field) {
        return f.issues().stream().anyMatch(i -> i.code().equals(code) && java.util.Objects.equals(i.fieldName(), field));
    }

    @Test
    void instrumentsInSourceOrder() {
        assertEquals(List.of("enrolment", "adverse_events"), r.forms().stream().map(FormReconstruction::instrument).toList());
    }

    @Test
    void sectionsFollowU3() {
        List<Section> s = enrolment.form().sections();
        assertEquals(List.of("enrolment_section0", "sex", "symptoms"), s.stream().map(x -> x.name().value()).toList());
        assertNull(s.get(0).text());
        assertEquals("Demographics", s.get(1).text().value());          // markup removed
        assertEquals("Clinical history", s.get(2).text().value());
        assertEquals(List.of("record_id", "consent_date"), s.get(0).questions().stream().map(q -> q.name().value()).toList());
        // the header-carrying field is also the first question of its section
        assertEquals("sex", s.get(1).questions().get(0).name().value());
        // adverse_events starts with a header, so there is no introduced section
        assertEquals("ae_any", ae.form().sections().get(0).name().value());
    }

    @Test
    void questionOrderPreservedAndNonQuestionsOmitted() {
        assertEquals(List.of("record_id", "consent_date", "sex", "age", "pregnant", "symptoms", "symptom_other", "site_code"),
                enrolment.form().allQuestions().stream().map(q -> q.name().value()).toList());
        FieldMapping bmi = enrolment.fields().stream().filter(m -> m.fieldName().equals("bmi")).findFirst().orElseThrow();
        assertEquals(Disposition.NOT_REPRESENTED, bmi.disposition());
        assertEquals("symptoms", bmi.section());
    }

    @Test
    void valueSpacesAndMultiplicity() {
        Map<String, Question> q = questions(enrolment.form());
        assertEquals("E.sex", q.get("sex").valueSpace().name().value());
        assertEquals("E.pregnant", q.get("pregnant").valueSpace().name().value());
        Enumeration yesno = (Enumeration) q.get("pregnant").valueSpace();
        assertEquals("1", yesno.items().get(0).code());
        assertEquals("Yes", yesno.items().get(0).text().value());
        assertEquals(Multiplicity.ZERO_OR_MORE, q.get("symptoms").multiplicity());
        assertEquals(Multiplicity.ZERO_OR_ONE, q.get("sex").multiplicity());
        Enumeration symptoms = (Enumeration) q.get("symptoms").valueSpace();
        assertEquals("Headache, severe", symptoms.items().get(1).text().value());
        assertEquals("integer", q.get("age").valueSpace().name().value());
        assertEquals("date", q.get("consent_date").valueSpace().name().value());
        assertEquals("string", q.get("site_code").valueSpace().name().value());
    }

    @Test
    void identicalChoiceListsShareOneEnumeration() {
        Map<String, Question> q = questions(ae.form());
        assertEquals(q.get("ae_severity").valueSpace(), q.get("ae_serious").valueSpace());
        assertEquals("E.ae_severity", q.get("ae_serious").valueSpace().name().value());
        assertTrue(ae.form().enumerations().stream().map(e -> e.name().value()).toList()
                .containsAll(List.of("E.ae_any", "E.ae_severity", "E.mx_pain")));
    }

    @Test
    void constraintsUseChapter3Patterns() {
        assertEquals("not (consent_date = null)", constraint(enrolment.form(), "consent_date"));
        assertEquals("not (age = null) and 18 <= age and age <= 65", constraint(enrolment.form(), "age"));
        assertEquals("(not (sex = 2) implies pregnant = null) and (sex = 2 implies not (pregnant = null))",
                constraint(enrolment.form(), "pregnant"));
        assertNull(constraint(enrolment.form(), "record_id"));
    }

    @Test
    void untranslatableLogicIsNotApproximated() {
        // checkbox option reference: neither the condition nor the conditional requirement is represented
        assertNull(constraint(enrolment.form(), "symptom_other"));
        assertTrue(hasIssue(enrolment, "RC-LOGIC-UNSUPPORTED", "symptom_other"));
        assertTrue(hasIssue(enrolment, "RC-REQUIRED-CONDITIONAL", "symptom_other"));
        // function
        assertNull(constraint(ae.form(), "ae_notes"));
        assertTrue(hasIssue(ae, "RC-LOGIC-UNSUPPORTED", "ae_notes"));
        // translated with empty-string comparison
        assertEquals("not (ae_any = 1 and not (ae_serious = null)) implies ae_severity = null",
                constraint(ae.form(), "ae_severity"));
    }

    @Test
    void unsupportedValidationBoundsAndTagsAreReported() {
        assertTrue(hasIssue(enrolment, "RC-VALIDATION-UNKNOWN", "site_code"));
        assertTrue(hasIssue(enrolment, "RC-BOUND-NOT-REPRESENTED", "consent_date"));
        // @HIDDEN and an @IF containing only @READONLY are presentation: preserved, not warned about
        assertTrue(enrolment.issues().stream().noneMatch(i -> "site_code".equals(i.fieldName()) && i.code().startsWith("RC-ACTION-TAG")));
        assertTrue(hasIssue(enrolment, "RC-ACTION-TAG-ANSWERS", "symptom_other"));
        assertTrue(hasIssue(enrolment, "RC-ACTION-TAG-OTHER", "symptom_other"));
        assertTrue(hasIssue(enrolment, "RC-RECORD-ID", "record_id"));
    }

    @Test
    void matrixRowsAreSeparateQuestionsWithGroupPreserved() {
        FieldMapping m = ae.fields().stream().filter(x -> x.fieldName().equals("mx_swelling")).findFirst().orElseThrow();
        assertEquals(Disposition.QUESTION, m.disposition());
        assertTrue(m.properties().stream().anyMatch(p -> p.property().equals("Matrix Group Name") && p.mapping() == MappingClass.PRESERVED));
    }

    @Test
    void optionWithEmptyLabelHasNoText() {
        Enumeration tick = (Enumeration) questions(ae.form()).get("ae_confirm").valueSpace();
        assertEquals(1, tick.items().size());
        assertEquals("1", tick.items().get(0).code());
        assertNull(tick.items().get(0).text());
    }

    @Test
    void multiLineLabelBecomesOneLineText() {
        assertEquals("Notes (multi-line label)", questions(ae.form()).get("ae_notes").text().value());
    }

    @Test
    void everyRowAccountedForAndFormsValid() {
        assertTrue(r.unaccountedRows().isEmpty());
        assertEquals(r.source().fields().size(), r.forms().stream().mapToInt(f -> f.fields().size()).sum());
        for (FormReconstruction f : r.forms()) {
            assertTrue(f.validation().isValid(), f.instrument() + ": " + f.validation().findings());
            assertTrue(f.isValid(), f.issues().toString());
        }
    }

    @Test
    void everyNonEmptySourcePropertyIsTraced() {
        for (FormReconstruction f : r.forms()) {
            for (FieldMapping m : f.fields()) {
                var field = r.source().fields().get(m.row() - 1);
                long nonEmpty = field.values().values().stream().filter(v -> !v.isBlank()).count();
                assertEquals(nonEmpty, m.properties().size(), m.fieldName());
            }
        }
    }

    @Test
    void reconstructionIsDeterministic() {
        DictionaryReconstruction again = Fixtures.edgeCases();
        for (int i = 0; i < r.forms().size(); i++) {
            assertEquals(r.forms().get(i).formFingerprint(), again.forms().get(i).formFingerprint());
            assertEquals(r.forms().get(i).sourceFingerprint(), again.forms().get(i).sourceFingerprint());
            assertEquals(r.forms().get(i).form(), again.forms().get(i).form());
        }
    }

    @Test
    void nonContiguousInstrumentIsAnError() {
        DictionaryReconstruction split = Fixtures.reconstruct(
                "field_name,form_name,field_type,field_label\na,f1,text,A\nb,f2,text,B\nc,f1,text,C\n");
        assertTrue(split.issues().stream().anyMatch(i -> i.code().equals("RC-FORM-NOT-CONTIGUOUS")));
        assertTrue(split.unaccountedRows().isEmpty());
    }

    @Test
    void htmlTextNormalisation() {
        assertEquals("Please complete all items.", HtmlText.toPlainText("<p>Please complete&nbsp;all items.</p>"));
        assertEquals("Temp (°C) ≥ 38", HtmlText.toPlainText("Temp (&deg;C) &#8805; 38"));
        assertEquals("a b", HtmlText.toPlainText("a<br/>b"));
        assertEquals("[sex] piped", HtmlText.toPlainText("<span style='x'>[sex]</span> piped"));
        assertEquals("&unknownent;", HtmlText.toPlainText("&unknownent;"));
    }
}
