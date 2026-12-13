package uk.ac.ox.formrepo.mauro;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.List;
import org.junit.jupiter.api.Test;
import uk.ac.ox.formrepo.formlang.canonical.CanonicalForm;
import uk.ac.ox.formrepo.formlang.constraint.Constraint;
import uk.ac.ox.formrepo.formlang.constraint.Expression;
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
import uk.ac.ox.formrepo.mauro.spec.DataClassSpec;
import uk.ac.ox.formrepo.mauro.spec.DataElementSpec;
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec;
import uk.ac.ox.formrepo.mauro.spec.DataTypeSpec;
import uk.ac.ox.formrepo.mauro.spec.EnumerationValueSpec;

class IndependentModelBuilderTest {

    private static final Enumeration SEX = Enumeration.of("E.SEX", EnumItem.of("1", "Male"), EnumItem.of("2", "Female"));

    private static Form form() {
        Expression.Path preg = Expression.Path.of("pregnant");
        Question sex = new Question(Name.of("sex"), Text.of("Sex"), Constraint.required(Expression.Path.of("sex")),
                Multiplicity.ZERO_OR_ONE, null, SEX);
        Question pregnant = new Question(Name.of("pregnant"), Text.of("Pregnant?"),
                Constraint.showIf(preg, Constraint.eq(Expression.Path.of("sex"), Expression.NumberLiteral.of("2"))),
                Multiplicity.ZERO_OR_ONE, null, SEX);
        Question temp = new Question(Name.of("temp"), Text.of("Temperature"), null, Multiplicity.ZERO_OR_ONE,
                Units.of("°C"), DataType.of("decimal(1)"));
        Question symptoms = new Question(Name.of("symptoms"), null, null, Multiplicity.ZERO_OR_MORE, null, SEX);
        Section inner = new Section(Name.of("vitals"), Text.of("Vital signs"), null, List.of(), List.of(temp));
        Section s0 = new Section(Name.of("section0"), null, null, List.of(), List.of(sex, pregnant));
        Section s1 = new Section(Name.of("history"), Text.of("History"), null, List.of(inner), List.of(symptoms));
        return new Form(Name.of("enrol"), Text.of("Enrolment"), null, List.of(s0, s1), List.of(SEX));
    }

    private final Form form = form();
    private final DataModelSpec dm = IndependentModelBuilder.build(form, "importer", "Oxford", new IndependentModelBuilder.Annotator() { });

    @Test
    void formBecomesDataModel() {
        assertEquals("enrol", dm.label());
        assertEquals("Enrolment", dm.description());
        assertEquals("Data Asset", dm.dataModelType());
        assertEquals("Form", dm.facets().get(Namespaces.FORMLANG, "kind").orElseThrow());
        assertEquals(CanonicalForm.fingerprint(form), dm.facets().get(Namespaces.FORMLANG, "formFingerprint").orElseThrow());
    }

    @Test
    void hierarchyIsKeptWithExplicitPositions() {
        assertEquals(List.of("section0", "history"), dm.dataClasses().stream().map(DataClassSpec::label).toList());
        DataClassSpec history = dm.dataClass("history").orElseThrow();
        assertEquals("vitals", history.dataClasses().get(0).label());
        assertEquals("0", history.dataClasses().get(0).facets().get(Namespaces.FORMLANG, "position").orElseThrow());
        assertEquals("1", history.facets().get(Namespaces.FORMLANG, "position").orElseThrow());
        DataClassSpec s0 = dm.dataClass("section0").orElseThrow();
        assertNull(s0.description());
        assertEquals(List.of("sex", "pregnant"), s0.dataElements().stream().map(DataElementSpec::label).toList());
        assertEquals("1", s0.dataElements().get(1).facets().get(Namespaces.FORMLANG, "position").orElseThrow());
        assertEquals("Section", s0.facets().get(Namespaces.FORMLANG, "kind").orElseThrow());
    }

    @Test
    void questionsBecomeDataElements() {
        DataElementSpec symptoms = dm.dataElement("symptoms").orElseThrow();
        assertEquals(0, symptoms.minMultiplicity());
        assertEquals(-1, symptoms.maxMultiplicity());
        assertEquals("0..*", symptoms.facets().get(Namespaces.FORMLANG, "multiplicity").orElseThrow());
        assertEquals("Question", symptoms.facets().get(Namespaces.FORMLANG, "kind").orElseThrow());
        DataElementSpec temp = dm.dataElement("temp").orElseThrow();
        assertEquals("decimal(1)", temp.dataType());
        assertEquals("°C", temp.facets().get(Namespaces.FORMLANG, "units").orElseThrow());
        assertEquals(1, temp.maxMultiplicity());
    }

    @Test
    void constraintsBecomeRules() {
        DataElementSpec pregnant = dm.dataElement("pregnant").orElseThrow();
        assertEquals(1, pregnant.facets().rules().size());
        assertEquals(IndependentModelBuilder.CONSTRAINT_LANGUAGE, pregnant.facets().rules().get(0).language());
        assertEquals("not (sex = 2) implies pregnant = null", pregnant.facets().rules().get(0).representation());
        assertTrue(dm.dataElement("temp").orElseThrow().facets().rules().isEmpty());
    }

    @Test
    void valueSpacesBecomeModelOwnedTypesSharedByQuestions() {
        assertEquals(List.of("E.SEX", "decimal(1)"), dm.dataTypes().stream().map(DataTypeSpec::label).toList());
        DataTypeSpec sex = dm.dataType("E.SEX").orElseThrow();
        assertEquals(DataTypeSpec.Kind.ENUMERATION_TYPE, sex.kind());
        assertEquals(List.of(new EnumerationValueSpec("1", "Male"), new EnumerationValueSpec("2", "Female")), sex.values());
        assertEquals("1 | 2", sex.facets().get(Namespaces.FORMLANG, "itemOrder").orElseThrow());
        assertEquals("E.SEX", dm.dataElement("sex").orElseThrow().dataType());
        assertEquals("E.SEX", dm.dataElement("pregnant").orElseThrow().dataType());
        assertEquals("decimal(1)", dm.dataType("decimal(1)").orElseThrow().facets().get(Namespaces.FORMLANG, "datatypeId").orElseThrow());
    }

    @Test
    void annotatorAddsSourceSpecificFacets() {
        DataModelSpec annotated = IndependentModelBuilder.build(form, "a", "o", new IndependentModelBuilder.Annotator() {
            @Override
            public void question(Question q, uk.ac.ox.formrepo.mauro.spec.Facets f) {
                f.put("x", "source", q.name().value());
            }
        });
        assertEquals("temp", annotated.dataElement("temp").orElseThrow().facets().get("x", "source").orElseThrow());
    }

    @Test
    void refusesAnInvalidForm() {
        Question noValueSpace = new Question(Name.of("q"), null, null, Multiplicity.ZERO_OR_ONE, null, null);
        Form bad = new Form(Name.of("f"), null, null,
                List.of(new Section(Name.of("s"), null, null, List.of(), List.of(noValueSpace))), List.of());
        assertThrows(IllegalArgumentException.class,
                () -> IndependentModelBuilder.build(bad, "a", "o", new IndependentModelBuilder.Annotator() { }));
    }

    @Test
    void deterministic() {
        assertEquals(dm, IndependentModelBuilder.build(form(), "importer", "Oxford", new IndependentModelBuilder.Annotator() { }));
    }
}
