package uk.ac.ox.formrepo.formlang.model;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.ArrayList;
import java.util.List;
import org.junit.jupiter.api.Test;
import uk.ac.ox.formrepo.formlang.Figure11;

class ModelTest {

    @Test
    void multiplicityNotationAndWellFormedness() {
        assertEquals("0..1", Multiplicity.ZERO_OR_ONE.toString());
        assertEquals("1..1", Multiplicity.EXACTLY_ONE.toString());
        assertEquals("0..*", Multiplicity.ZERO_OR_MORE.toString());
        assertTrue(Multiplicity.ZERO_OR_MORE.isUnbounded());
        assertTrue(new Multiplicity(2, 5).isWellFormed());
        assertFalse(new Multiplicity(3, 2).isWellFormed());
        assertFalse(new Multiplicity(-1, 1).isWellFormed());
        assertFalse(new Multiplicity(0, 0).isWellFormed());
    }

    @Test
    void compositionsAreImmutableCopies() {
        List<Question> questions = new ArrayList<>();
        Section s = new Section(Name.of("s"), null, null, null, questions);
        questions.add(new Question(Name.of("q"), null, null, Multiplicity.ZERO_OR_ONE, null, DataType.of("text")));
        assertEquals(0, s.questions().size());
        assertThrows(UnsupportedOperationException.class, () -> s.questions().add(null));
        assertEquals(List.of(), s.subsections());
    }

    @Test
    void allQuestionsVisitsSubsectionsThenDirectQuestions() {
        assertEquals(List.of("record_id", "sex", "age", "ethnic_origin", "inc1", "inc2", "exc1", "exc2",
                        "oral_temperature", "pulse", "pregnancy"),
                Figure11.form().allQuestions().stream().map(q -> q.name().value()).toList());
    }

    @Test
    void modelKindIsTheChapter3ClassName() {
        Form f = Figure11.form();
        assertEquals("Form", f.modelKind());
        assertEquals("Section", f.sections().get(0).modelKind());
        assertEquals("Question", f.allQuestions().get(0).modelKind());
    }

    @Test
    void textOfNullIsAbsent() {
        assertEquals(null, Text.of(null));
        assertEquals(null, Units.of(null));
    }
}
