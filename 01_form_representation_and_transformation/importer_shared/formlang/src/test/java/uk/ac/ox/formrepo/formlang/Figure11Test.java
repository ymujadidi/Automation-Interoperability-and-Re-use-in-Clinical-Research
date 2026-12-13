package uk.ac.ox.formrepo.formlang;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;
import org.junit.jupiter.api.Test;
import uk.ac.ox.formrepo.formlang.constraint.ConstraintParser;
import uk.ac.ox.formrepo.formlang.constraint.ConstraintPrinter;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.model.Question;
import uk.ac.ox.formrepo.formlang.model.Section;
import uk.ac.ox.formrepo.formlang.validation.FormValidator;
import uk.ac.ox.formrepo.formlang.validation.ValidationReport;

/** Reference test: the form language represents Chapter 3 Figure 11 as described in the thesis. */
class Figure11Test {

    private final Form form = Figure11.form();

    private Question q(String name) {
        return form.allQuestions().stream().filter(x -> x.name().value().equals(name)).findFirst().orElseThrow();
    }

    @Test
    void isAValidFormDesignWithNoFindings() {
        ValidationReport report = FormValidator.validate(form);
        assertTrue(report.isValid(), report.findings().toString());
        assertEquals(List.of(), report.findings());
    }

    @Test
    void hasTheIntroducedSectionTwoHeadedSectionsAndTwoSubsections() {
        assertEquals(List.of("section0", "Demographics", "Eligibility Criteria"),
                form.sections().stream().map(s -> s.name().value()).toList());
        Section eligibility = form.sections().get(2);
        assertEquals(List.of("Inclusion Criteria", "Exclusion Criteria"),
                eligibility.subsections().stream().map(s -> s.name().value()).toList());
        // Eligibility Criteria holds subsections and questions directly (Figure 11).
        assertEquals(List.of("oral_temperature", "pulse", "pregnancy"),
                eligibility.questions().stream().map(x -> x.name().value()).toList());
    }

    @Test
    void hasElevenQuestionsOfWhichEightAreRequired() {
        assertEquals(11, form.allQuestions().size());
        long required = form.allQuestions().stream()
                .filter(x -> x.constraint() != null && ConstraintPrinter.print(x.constraint()).contains("not (" + x.name() + " = null)"))
                .count();
        assertEquals(8, required);
    }

    @Test
    void theYesNoEnumerationIsOneObjectSharedByFiveQuestions() {
        Map<String, List<String>> users = form.allQuestions().stream()
                .collect(Collectors.groupingBy(x -> x.valueSpace().name().value(),
                        Collectors.mapping(x -> x.name().value(), Collectors.toList())));
        assertEquals(List.of("inc1", "inc2", "exc1", "exc2", "pregnancy"), users.get("E.YESNO"));
        assertEquals(3, form.enumerations().size());
        for (String n : users.get("E.YESNO")) {
            assertSame(Figure11.E_YESNO, q(n).valueSpace());
        }
    }

    @Test
    void constraintsPrintExactlyAsInTheFigure() {
        assertEquals(Figure11.AGE_CONSTRAINT, ConstraintPrinter.print(q("age").constraint()));
        assertEquals(Figure11.TEMPERATURE_CONSTRAINT, ConstraintPrinter.print(q("oral_temperature").constraint()));
        assertEquals(Figure11.PULSE_CONSTRAINT, ConstraintPrinter.print(q("pulse").constraint()));
        assertEquals(Figure11.PREGNANCY_CONSTRAINT, ConstraintPrinter.print(q("pregnancy").constraint()));
        assertEquals("not (sex = null)", ConstraintPrinter.print(q("sex").constraint()));
    }

    @Test
    void figureConstraintTextsParseBackToTheSameConstraints() {
        for (Question x : form.allQuestions()) {
            if (x.constraint() != null) {
                String printed = ConstraintPrinter.print(x.constraint());
                assertEquals(x.constraint(), ConstraintParser.parse(printed), printed);
            }
        }
    }

    @Test
    void temperatureHasUnitsAndAFloatValueSpace() {
        Question t = q("oral_temperature");
        assertEquals("°C", t.units().value());
        assertEquals("float", t.valueSpace().name().value());
        assertEquals("DataType", t.valueSpace().kind());
    }
}
