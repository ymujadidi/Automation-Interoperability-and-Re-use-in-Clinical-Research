package uk.ac.ox.formrepo.formlang.canonical;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.List;
import org.junit.jupiter.api.Test;
import uk.ac.ox.formrepo.formlang.Figure11;
import uk.ac.ox.formrepo.formlang.constraint.ConstraintParser;
import uk.ac.ox.formrepo.formlang.model.DataType;
import uk.ac.ox.formrepo.formlang.model.EnumItem;
import uk.ac.ox.formrepo.formlang.model.Enumeration;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.model.Multiplicity;
import uk.ac.ox.formrepo.formlang.model.Name;
import uk.ac.ox.formrepo.formlang.model.Question;
import uk.ac.ox.formrepo.formlang.model.Section;
import uk.ac.ox.formrepo.formlang.model.Text;
import uk.ac.ox.formrepo.formlang.model.Units;

class CanonicalFormTest {

    private static Form tiny(List<Enumeration> enums, String text) {
        Enumeration yn = enums.isEmpty() ? null : enums.get(0);
        Question q = new Question(Name.of("smoker"), Text.of(text), ConstraintParser.parse("not (smoker = null)"),
                Multiplicity.ZERO_OR_ONE, null, yn == null ? DataType.of("text") : yn);
        Question w = new Question(Name.of("weight"), null, null, Multiplicity.ZERO_OR_ONE, Units.of("kg"),
                DataType.of("decimal"));
        return new Form(Name.of("demo"), null, null,
                List.of(new Section(Name.of("s0"), null, null, List.of(), List.of(q, w))), enums);
    }

    private static final Enumeration YN = Enumeration.of("E.YN", EnumItem.of("1", "Yes"), EnumItem.of("0", "No"));
    private static final Enumeration OTHER = Enumeration.of("E.A", EnumItem.of("x", "X"));

    @Test
    void goldenOutputForASmallForm() {
        String expected = "{\"canonicalFormat\":\"1\",\"form\":{\"name\":\"demo\",\"text\":null,\"constraint\":null,"
                + "\"sections\":[{\"name\":\"s0\",\"text\":null,\"constraint\":null,\"subsections\":[],\"questions\":["
                + "{\"name\":\"smoker\",\"text\":\"Do you \\\"smoke\\\"?\\n\",\"constraint\":\"not (smoker = null)\","
                + "\"multiplicity\":\"0..1\",\"units\":null,\"valueSpace\":{\"kind\":\"Enumeration\",\"name\":\"E.YN\"}},"
                + "{\"name\":\"weight\",\"text\":null,\"constraint\":null,\"multiplicity\":\"0..1\",\"units\":\"kg\","
                + "\"valueSpace\":{\"kind\":\"DataType\",\"name\":\"decimal\"}}]}],"
                + "\"enumerations\":[{\"name\":\"E.YN\",\"text\":null,\"items\":["
                + "{\"code\":\"1\",\"text\":\"Yes\"},{\"code\":\"0\",\"text\":\"No\"}]}]}}";
        assertEquals(expected, CanonicalForm.toJson(tiny(List.of(YN), "Do you \"smoke\"?\n")));
    }

    @Test
    void sameContentBuiltSeparatelyGivesTheSameFingerprint() {
        assertEquals(CanonicalForm.toJson(Figure11.form()), CanonicalForm.toJson(Figure11.form()));
        assertEquals(CanonicalForm.fingerprint(Figure11.form()), CanonicalForm.fingerprint(Figure11.form()));
        assertTrue(CanonicalForm.fingerprint(Figure11.form()).matches("[0-9a-f]{64}"));
    }

    @Test
    void enumerationOrderInTheFormDoesNotMatter() {
        assertEquals(CanonicalForm.fingerprint(tiny(List.of(YN, OTHER), "t")),
                CanonicalForm.fingerprint(new Form(Name.of("demo"), null, null,
                        tiny(List.of(YN, OTHER), "t").sections(), List.of(OTHER, YN))));
    }

    @Test
    void itemOrderTextAndQuestionOrderDoMatter() {
        String base = CanonicalForm.fingerprint(tiny(List.of(YN), "t"));
        Enumeration swapped = Enumeration.of("E.YN", EnumItem.of("0", "No"), EnumItem.of("1", "Yes"));
        assertNotEquals(base, CanonicalForm.fingerprint(tiny(List.of(swapped), "t")));
        assertNotEquals(base, CanonicalForm.fingerprint(tiny(List.of(YN), "t ")));

        Form f = tiny(List.of(YN), "t");
        Section s = f.sections().get(0);
        Section reversed = new Section(s.name(), null, null, List.of(),
                List.of(s.questions().get(1), s.questions().get(0)));
        assertNotEquals(base, CanonicalForm.fingerprint(new Form(f.name(), null, null, List.of(reversed), f.enumerations())));
    }

    @Test
    void controlCharactersAreEscaped() {
        assertTrue(CanonicalForm.toJson(tiny(List.of(YN), "a\u0001b\tc")).contains("a\\u0001b\\tc"));
    }
}
