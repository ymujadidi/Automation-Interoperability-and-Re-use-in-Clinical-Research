package uk.ac.ox.formrepo.redcap.mauro;

import uk.ac.ox.formrepo.repository.FormPlan;
import uk.ac.ox.formrepo.repository.ImportPlan;
import uk.ac.ox.formrepo.repository.RegisteredDesign;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.io.InputStream;
import java.time.Instant;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.stream.Collectors;
import org.junit.jupiter.api.Test;
import uk.ac.ox.formrepo.mauro.IndependentModelBuilder;
import uk.ac.ox.formrepo.mauro.Namespaces;
import uk.ac.ox.formrepo.mauro.spec.DataClassSpec;
import uk.ac.ox.formrepo.mauro.spec.DataElementSpec;
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec;
import uk.ac.ox.formrepo.mauro.spec.MetadataSpec;
import uk.ac.ox.formrepo.redcap.reconstruct.DictionaryReconstruction;
import uk.ac.ox.formrepo.redcap.reconstruct.Reconstructor;
import uk.ac.ox.formrepo.redcap.source.Column;
import uk.ac.ox.formrepo.redcap.source.DataDictionaryParser;
import uk.ac.ox.formrepo.redcap.source.Field;
import uk.ac.ox.formrepo.redcap.source.ProjectContext;
import uk.ac.ox.formrepo.redcap.source.SourceDescriptor;

class ImportPlannerTest {

    static final Instant T = Instant.parse("2026-12-10T12:00:00Z");

    static DictionaryReconstruction reconstruct(byte[] csv) {
        return Reconstructor.reconstruct(DataDictionaryParser.parse(csv, SourceDescriptor.csv("edge_cases.csv", "123", T)),
                ProjectContext.NONE);
    }

    static byte[] fixture() {
        try (InputStream in = ImportPlannerTest.class.getResourceAsStream("/synthetic/edge_cases.csv")) {
            return in.readAllBytes();
        } catch (IOException e) {
            throw new IllegalStateException(e);
        }
    }

    static ImportRequest request(DictionaryReconstruction d, List<String> instruments) {
        return new ImportRequest(d, "redcap.example.ac.uk", "123", instruments, "University of Oxford", "Study X",
                "REDCap form-design importer", "0.1.0", T);
    }

    private final DictionaryReconstruction d = reconstruct(fixture());
    private final ImportPlan plan = ImportPlanner.plan(request(d, List.of()), id -> Optional.empty());

    private DataModelSpec model(String label) {
        return plan.modelsToCreate().stream().filter(m -> m.label().equals(label)).findFirst().orElseThrow();
    }

    @Test
    void everyInstrumentGivesTwoDraftModels() {
        assertTrue(plan.canProceed(), plan.summary());
        assertEquals(List.of("enrolment", "enrolment [REDCap]", "adverse_events", "adverse_events [REDCap]"),
                plan.modelsToCreate().stream().map(DataModelSpec::label).toList());
    }

    @Test
    void identityIsStableAndIndependentOfName() {
        String id = DesignIdentity.designId("University of Oxford", "redcap.example.ac.uk", "123", "enrolment");
        assertEquals(id, DesignIdentity.designId("University of Oxford", "REDCAP.example.ac.uk", " 123 ", "enrolment"));
        assertNotEquals(id, DesignIdentity.designId("University of Oxford", "redcap.example.ac.uk", "124", "enrolment"));
        assertEquals(id, model("enrolment").facets().get(Namespaces.REPOSITORY, "designId").orElseThrow());
        assertEquals(id, model("enrolment [REDCap]").facets().get(Namespaces.REPOSITORY, "designId").orElseThrow());
    }

    @Test
    void provenanceIsRecordedWithoutCredentials() {
        DataModelSpec dm = model("enrolment");
        Map<String, String> p = dm.facets().metadata().stream().filter(m -> m.namespace().equals(Namespaces.PROVENANCE))
                .collect(Collectors.toMap(MetadataSpec::key, MetadataSpec::value));
        assertEquals("REDCap", p.get("sourcePlatform"));
        assertEquals("csv", p.get("sourceMethod"));
        assertEquals("redcap.example.ac.uk", p.get("sourceServer"));
        assertEquals("123", p.get("sourceProjectId"));
        assertEquals("enrolment", p.get("sourceInstrument"));
        assertEquals(d.source().sha256(), p.get("dictionaryFingerprint"));
        assertEquals(d.form("enrolment").sourceFingerprint(), p.get("sourceFingerprint"));
        assertEquals(d.form("enrolment").formFingerprint(), p.get("formFingerprint"));
        assertEquals(uk.ac.ox.formrepo.redcap.reconstruct.Rules.TRANSFORMATION_VERSION, p.get("transformationVersion"));
        assertEquals(T.toString(), p.get("importedAt"));
        assertTrue(dm.facets().metadata().stream().noneMatch(m -> m.key().toLowerCase().contains("token")));
        assertEquals("University of Oxford", dm.facets().get(Namespaces.REPOSITORY, "authority").orElseThrow());
        assertEquals("enrolment [REDCap]", dm.facets().get(Namespaces.FORMLANG, "platformProfileModel").orElseThrow());
    }

    @Test
    void independentModelMatchesTheReconstructedForm() {
        DataModelSpec dm = model("enrolment");
        assertEquals(d.form("enrolment").form().allQuestions().stream().map(q -> q.name().value()).toList(),
                dm.allElements().map(DataElementSpec::label).toList());
        assertEquals(List.of("enrolment_section0", "sex", "symptoms"), dm.dataClasses().stream().map(DataClassSpec::label).toList());
        // U3 criterion A1 in Mauro: the header-carrying field is recorded on the section
        assertEquals("sex", dm.dataClass("sex").orElseThrow().facets().get(Namespaces.REDCAP, "sourceField").orElseThrow());
        assertEquals("true", dm.dataClass("enrolment_section0").orElseThrow().facets().get(Namespaces.FORMLANG, "introduced").orElseThrow());
        assertTrue(dm.dataClass("enrolment_section0").orElseThrow().facets().get(Namespaces.REDCAP, "sourceField").isEmpty());
    }

    @Test
    void constraintStatusAndIssuesAreVisibleOnQuestions() {
        DataModelSpec dm = model("enrolment");
        assertEquals("untranslated", dm.dataElement("symptom_other").orElseThrow().facets().get(Namespaces.FORMLANG, "constraintStatus").orElseThrow());
        assertEquals("partial", dm.dataElement("consent_date").orElseThrow().facets().get(Namespaces.FORMLANG, "constraintStatus").orElseThrow());
        assertEquals("complete", dm.dataElement("age").orElseThrow().facets().get(Namespaces.FORMLANG, "constraintStatus").orElseThrow());
        assertEquals("none", dm.dataElement("record_id").orElseThrow().facets().get(Namespaces.FORMLANG, "constraintStatus").orElseThrow());
        assertTrue(dm.dataElement("symptom_other").orElseThrow().facets().annotations().stream()
                .anyMatch(a -> a.label().equals("UNSUPPORTED: RC-LOGIC-UNSUPPORTED")));
        assertEquals("not (age = null) and 18 <= age and age <= 65",
                dm.dataElement("age").orElseThrow().facets().rules().get(0).representation());
        assertEquals(IndependentModelBuilder.CONSTRAINT_LANGUAGE, dm.dataElement("age").orElseThrow().facets().rules().get(0).language());
        assertTrue(dm.facets().annotations().stream().anyMatch(a -> a.label().equals("Import report")));
    }

    @Test
    void platformProfileKeepsEverySourceFieldAndPropertyVerbatim() {
        DataModelSpec profile = model("enrolment [REDCap]");
        List<Field> rows = d.source().fields().stream().filter(f -> f.formName().equals("enrolment")).toList();
        assertEquals(rows.stream().map(Field::fieldName).toList(), profile.allElements().map(DataElementSpec::label).toList());
        for (Field r : rows) {
            DataElementSpec e = profile.dataElement(r.fieldName()).orElseThrow();
            for (Column c : Column.values()) {
                Optional<String> v = e.facets().get(Namespaces.REDCAP, c.apiKey());
                if (r.get(c).isBlank()) {
                    assertTrue(v.isEmpty(), r.fieldName() + " " + c);
                } else {
                    assertEquals(r.get(c), v.orElseThrow(), r.fieldName() + " " + c);
                }
            }
            assertEquals(String.valueOf(r.row()), e.facets().get(Namespaces.REDCAP, "row").orElseThrow());
            assertEquals(r.label(), e.description());
        }
        assertEquals("NOT_REPRESENTED", profile.dataElement("bmi").orElseThrow().facets().get(Namespaces.TRACE, "disposition").orElseThrow());
        assertTrue(profile.dataElement("sex").orElseThrow().facets().get(Namespaces.TRACE, "Field Label").orElseThrow().startsWith("EXACT"));
        // positions are contiguous in source order
        List<String> positions = profile.allElements().map(e -> e.facets().get(Namespaces.FORMLANG, "position").orElseThrow()).toList();
        for (int i = 0; i < positions.size(); i++) {
            assertEquals(String.valueOf(i), positions.get(i));
        }
        assertEquals("Demographics", profile.dataClass("sex").orElseThrow().description());
    }

    @Test
    void selectedInstrumentsOnly() {
        ImportPlan p = ImportPlanner.plan(request(d, List.of("adverse_events")), id -> Optional.empty());
        assertEquals(List.of("adverse_events", "adverse_events [REDCap]"), p.modelsToCreate().stream().map(DataModelSpec::label).toList());
        ImportPlan unknown = ImportPlanner.plan(request(d, List.of("no_such_form")), id -> Optional.empty());
        assertFalse(unknown.canProceed());
        assertTrue(unknown.summary().contains("no_such_form"));
    }

    @Test
    void unchangedDesignsAreSkippedAndChangedOnesRefused() {
        Map<String, RegisteredDesign> registry = new HashMap<>();
        for (FormPlan f : plan.forms()) {
            registry.put(f.designId(), new RegisteredDesign(f.designId(), f.sourceName(),
                    f.reconstruction().sourceFingerprint(), f.reconstruction().formFingerprint()));
        }
        ImportPlan again = ImportPlanner.plan(request(d, List.of()), id -> Optional.ofNullable(registry.get(id)));
        assertFalse(again.canProceed());
        assertEquals(2, again.count(FormPlan.Outcome.UNCHANGED));
        assertTrue(again.modelsToCreate().isEmpty());
        assertTrue(again.summary().contains("already registered"));

        // only one instrument registered: the other is imported, the registered one skipped
        registry.remove(plan.forms().get(1).designId());
        ImportPlan partial = ImportPlanner.plan(request(d, List.of()), id -> Optional.ofNullable(registry.get(id)));
        assertTrue(partial.canProceed());
        assertEquals(List.of("adverse_events", "adverse_events [REDCap]"), partial.modelsToCreate().stream().map(DataModelSpec::label).toList());

        // a changed source: refused, nothing created, never overwritten
        String changedCsv = new String(fixture(), java.nio.charset.StandardCharsets.UTF_8).replace("\"Age (years)\"", "\"Age in years\"");
        ImportPlan changed = ImportPlanner.plan(request(reconstruct(changedCsv.getBytes(java.nio.charset.StandardCharsets.UTF_8)), List.of()),
                id -> Optional.ofNullable(registry.get(id)));
        assertFalse(changed.canProceed());
        assertEquals(FormPlan.Outcome.CHANGED, changed.forms().get(0).outcome());
        assertTrue(changed.modelsToCreate().stream().noneMatch(m -> m.label().equals("enrolment")));
        assertTrue(changed.summary().contains("never overwritten"));
    }

    @Test
    void inconsistentSourceIsRefused() {
        DictionaryReconstruction split = reconstruct(
                "field_name,form_name,field_type,field_label\na,f1,text,A\nb,f2,text,B\nc,f1,text,C\n".getBytes(java.nio.charset.StandardCharsets.UTF_8));
        ImportPlan p = ImportPlanner.plan(request(split, List.of()), id -> Optional.empty());
        assertFalse(p.canProceed());
        assertTrue(p.summary().contains("not all together"));
    }

    @Test
    void planIsDeterministic() {
        ImportPlan again = ImportPlanner.plan(request(reconstruct(fixture()), List.of()), id -> Optional.empty());
        assertEquals(plan.modelsToCreate(), again.modelsToCreate());
    }
}
