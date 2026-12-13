package uk.ac.ox.formrepo.formlang.diff;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.ArrayList;
import java.util.List;
import org.junit.jupiter.api.Test;
import uk.ac.ox.formrepo.formlang.Figure11;
import uk.ac.ox.formrepo.formlang.constraint.ConstraintParser;
import uk.ac.ox.formrepo.formlang.diff.Change.ChangeType;
import uk.ac.ox.formrepo.formlang.diff.Change.ElementKind;
import uk.ac.ox.formrepo.formlang.model.DataType;
import uk.ac.ox.formrepo.formlang.model.EnumItem;
import uk.ac.ox.formrepo.formlang.model.Enumeration;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.model.Multiplicity;
import uk.ac.ox.formrepo.formlang.model.Name;
import uk.ac.ox.formrepo.formlang.model.Question;
import uk.ac.ox.formrepo.formlang.model.Section;
import uk.ac.ox.formrepo.formlang.model.Text;

class FormDiffTest {

    private static Question q(String name, String text) {
        return new Question(Name.of(name), Text.of(text), null, Multiplicity.ZERO_OR_ONE, null, DataType.of("text"));
    }

    private static Form form(List<Enumeration> enums, Section... sections) {
        return new Form(Name.of("f"), null, null, List.of(sections), enums);
    }

    private static Section s(String name, Question... qs) {
        return new Section(Name.of(name), null, null, List.of(), List.of(qs));
    }

    private static List<String> describe(List<Change> changes) {
        List<String> out = new ArrayList<>();
        changes.forEach(c -> out.add(c.toString()));
        return out;
    }

    @Test
    void identicalDesignsHaveNoChanges() {
        assertEquals(List.of(), FormDiff.compare(Figure11.form(), Figure11.form()));
    }

    @Test
    void additionRemovalAndModificationAreReported() {
        Form before = form(List.of(), s("s", q("a", "Age"), q("b", "Weight")));
        Form after = form(List.of(), s("s", q("a", "Age in years"), q("c", "Height")));
        assertEquals(List.of(
                "MODIFIED QUESTION s / a [text] Age -> Age in years",
                "REMOVED QUESTION s / b",
                "ADDED QUESTION s / c"), describe(FormDiff.compare(before, after)));
    }

    @Test
    void renamedQuestionWithSimilarWordingIsNotMatched() {
        // No lexical matching: same wording under a new name is a removal plus an addition.
        Form before = form(List.of(), s("s", q("dob", "Date of birth")));
        Form after = form(List.of(), s("s", q("birth_date", "Date of birth")));
        List<Change> changes = FormDiff.compare(before, after);
        assertEquals(List.of(ChangeType.REMOVED, ChangeType.ADDED), changes.stream().map(Change::type).toList());
    }

    @Test
    void movedQuestionAndReorderedQuestionsAreReported() {
        Form before = form(List.of(), s("s1", q("a", null), q("b", null)), s("s2"));
        Form moved = form(List.of(), s("s1", q("b", null)), s("s2", q("a", null)));
        assertTrue(describe(FormDiff.compare(before, moved)).contains("MODIFIED QUESTION s1 / a [section] s1 -> s2"));

        Form reordered = form(List.of(), s("s1", q("b", null), q("a", null)), s("s2"));
        assertEquals(List.of(
                "MODIFIED QUESTION s1 / a [position] 0 -> 1",
                "MODIFIED QUESTION s1 / b [position] 1 -> 0"), describe(FormDiff.compare(before, reordered)));
    }

    @Test
    void constraintMultiplicityAndSectionChangesAreReported() {
        Question a1 = new Question(Name.of("a"), null, ConstraintParser.parse("not (a = null)"),
                Multiplicity.ZERO_OR_ONE, null, DataType.of("text"));
        Question a2 = new Question(Name.of("a"), null, null, Multiplicity.ZERO_OR_MORE, null, DataType.of("integer"));
        List<String> d = describe(FormDiff.compare(form(List.of(), s("s", a1)), form(List.of(), s("t", a2))));
        assertTrue(d.contains("REMOVED SECTION s"));
        assertTrue(d.contains("ADDED SECTION t"));
        assertTrue(d.contains("MODIFIED QUESTION s / a [section] s -> t"));
        assertTrue(d.contains("MODIFIED QUESTION s / a [constraint] not (a = null) -> null"));
        assertTrue(d.contains("MODIFIED QUESTION s / a [multiplicity] 0..1 -> 0..*"));
        assertTrue(d.contains("MODIFIED QUESTION s / a [valueSpace] DataType text -> DataType integer"));
    }

    @Test
    void enumerationItemChangesAreReported() {
        Enumeration before = Enumeration.of("E.X", EnumItem.of("1", "Yes"), EnumItem.of("0", "No"));
        Enumeration after = Enumeration.of("E.X", EnumItem.of("0", "No"), EnumItem.of("1", "Yes, definitely"),
                EnumItem.of("9", "Unknown"));
        List<String> d = describe(FormDiff.compare(form(List.of(before)), form(List.of(after))));
        assertEquals(List.of(
                "MODIFIED ENUM_ITEM E.X / 1 [text] Yes -> Yes, definitely",
                "ADDED ENUM_ITEM E.X / 9",
                "MODIFIED ENUMERATION E.X [item order] 1,0 -> 0,1"), d);
    }

    @Test
    void figure11ChangeOfBoundIsDetected() {
        Form before = Figure11.form();
        List<Section> sections = new ArrayList<>(before.sections());
        Section demo = sections.get(1);
        List<Question> qs = new ArrayList<>(demo.questions());
        Question age = qs.get(1);
        qs.set(1, new Question(age.name(), age.text(),
                ConstraintParser.parse("not (age = null) and 16 <= age and age <= 55"),
                age.multiplicity(), age.units(), age.valueSpace()));
        sections.set(1, new Section(demo.name(), demo.text(), demo.constraint(), demo.subsections(), qs));
        Form after = new Form(before.name(), before.text(), before.constraint(), sections, before.enumerations());

        List<Change> changes = FormDiff.compare(before, after);
        assertEquals(1, changes.size());
        Change c = changes.get(0);
        assertEquals(ElementKind.QUESTION, c.element());
        assertEquals("Demographics / age", c.location());
        assertEquals("constraint", c.attribute());
        assertEquals(Figure11.AGE_CONSTRAINT, c.before());
    }
}
