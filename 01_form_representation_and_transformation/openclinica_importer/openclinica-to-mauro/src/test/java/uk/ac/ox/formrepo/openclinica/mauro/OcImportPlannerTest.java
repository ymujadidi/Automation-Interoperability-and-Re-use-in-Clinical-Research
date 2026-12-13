package uk.ac.ox.formrepo.openclinica.mauro;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Instant;
import java.util.List;
import java.util.Optional;
import java.util.Set;
import java.util.stream.Collectors;
import org.junit.jupiter.api.Test;
import uk.ac.ox.formrepo.mauro.Namespaces;
import uk.ac.ox.formrepo.mauro.spec.DataClassSpec;
import uk.ac.ox.formrepo.mauro.spec.DataElementSpec;
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec;
import uk.ac.ox.formrepo.mauro.spec.MetadataSpec;
import uk.ac.ox.formrepo.openclinica.reconstruct.OcReconstructor;
import uk.ac.ox.formrepo.openclinica.reconstruct.WorkbookReconstruction;
import uk.ac.ox.formrepo.openclinica.source.Column;
import uk.ac.ox.formrepo.openclinica.source.CrfSource;
import uk.ac.ox.formrepo.openclinica.source.CrfWorkbookReader;
import uk.ac.ox.formrepo.openclinica.source.TestCrf;
import uk.ac.ox.formrepo.repository.FormPlan;
import uk.ac.ox.formrepo.repository.ImportPlan;
import uk.ac.ox.formrepo.repository.DesignHistory;
import uk.ac.ox.formrepo.repository.RegisteredContent;
import uk.ac.ox.formrepo.repository.RegisteredDesign;
import uk.ac.ox.formrepo.repository.VersionContext;

class OcImportPlannerTest {

    static final Instant T = Instant.parse("2026-12-11T12:00:00Z");

    static TestCrf crf(String version) {
        return TestCrf.named("Enrolment", version)
                .section("Demographics", "Demographics")
                .section("Medication", "Medication")
                .group("Meds", "GRID")
                .item("sex", "Demographics", "radio", "INT", Column.RESPONSE_LABEL, "sex", Column.RESPONSE_OPTIONS_TEXT, "Male,Female",
                        Column.RESPONSE_VALUES_OR_CALCULATIONS, "1,2", Column.REQUIRED, "1", Column.PHI, "0")
                .item("age", "Demographics", "text", "INT", Column.VALIDATION, "regexp: /[0-9]+/", Column.UNITS, "years")
                .item("bmi", "Demographics", "calculation", "REAL", Column.RESPONSE_LABEL, "bmi",
                        Column.RESPONSE_VALUES_OR_CALCULATIONS, "func: w/(h*h)")
                .item("med_name", "Medication", "text", "ST", Column.ITEM_GROUP_LABEL, "Meds");
    }

    static WorkbookReconstruction rebuild(TestCrf t) {
        return OcReconstructor.reconstruct(CrfWorkbookReader.read(t.toXls(), new CrfSource("enrolment.xls", T)));
    }

    static OcImportRequest request(WorkbookReconstruction w) {
        return new OcImportRequest(w, "OpenClinica.Example.ac.uk", "University of Oxford", "Study X",
                "OpenClinica 3 form-design importer", "0.1.0", T);
    }

    static ImportPlan plan(WorkbookReconstruction w, Optional<RegisteredDesign> prior) {
        return OcImportPlanner.plan(request(w), id -> prior);
    }

    private final ImportPlan plan = plan(rebuild(crf("1.0")), Optional.empty());

    private DataModelSpec model(String label) {
        return plan.modelsToCreate().stream().filter(m -> m.label().equals(label)).findFirst().orElseThrow();
    }

    private static String meta(List<MetadataSpec> md, String ns, String key) {
        return md.stream().filter(m -> m.namespace().equals(ns) && m.key().equals(key)).map(MetadataSpec::value).findFirst().orElse(null);
    }

    @Test
    void aNewCrfGivesTheIndependentAndPlatformModels() {
        assertTrue(plan.canProceed(), plan.summary());
        assertEquals(List.of("Enrolment", "Enrolment [OpenClinica 3]"), plan.modelsToCreate().stream().map(DataModelSpec::label).toList());
        DataModelSpec form = model("Enrolment");
        assertEquals("Form", form.facets().get(Namespaces.FORMLANG, "kind").orElseThrow());
        assertEquals(List.of("Demographics", "Medication"), form.dataClasses().stream().map(DataClassSpec::label).toList());
        assertEquals(List.of("sex", "age"), form.dataClasses().get(0).dataElements().stream().map(DataElementSpec::label).toList());
    }

    @Test
    void identityIsPlatformAuthorityServerAndCrfName() {
        String id = plan.forms().get(0).designId();
        assertEquals(OcDesignIdentity.designId("University of Oxford", "openclinica.example.ac.uk", "Enrolment"), id);
        assertEquals(java.util.UUID.nameUUIDFromBytes("formrepo-design|OpenClinica 3|University of Oxford|openclinica.example.ac.uk|Enrolment"
                .getBytes(java.nio.charset.StandardCharsets.UTF_8)).toString(), id, "server host lower-cased; CRF VERSION not part of it");
        assertEquals(id, model("Enrolment").facets().get(Namespaces.REPOSITORY, "designId").orElseThrow());
        assertEquals(id, model("Enrolment [OpenClinica 3]").facets().get(Namespaces.REPOSITORY, "designId").orElseThrow());
    }

    @Test
    void provenanceRecordsTheSourceAndNoCredentials() {
        List<MetadataSpec> md = model("Enrolment").facets().metadata();
        assertEquals("OpenClinica 3", meta(md, Namespaces.PROVENANCE, "sourcePlatform"));
        assertEquals("xls", meta(md, Namespaces.PROVENANCE, "sourceMethod"));
        assertEquals("Enrolment", meta(md, Namespaces.PROVENANCE, "sourceInstrument"));
        assertEquals("1.0", meta(md, Namespaces.PROVENANCE, "sourceVersion"), "VERSION as written in the workbook (a text cell here)");
        assertEquals("enrolment.xls", meta(md, Namespaces.PROVENANCE, "sourceFile"));
        assertEquals("openclinica3-formlang/1", meta(md, Namespaces.PROVENANCE, "transformationVersion"));
        assertEquals(64, meta(md, Namespaces.PROVENANCE, "dictionaryFingerprint").length());
        Set<String> keys = md.stream().map(MetadataSpec::key).map(String::toLowerCase).collect(Collectors.toSet());
        assertTrue(keys.stream().noneMatch(k -> k.contains("token") || k.contains("password")), keys.toString());
    }

    @Test
    void theIndependentModelTracesEachQuestionAndFlagsLostConstraints() {
        DataElementSpec age = model("Enrolment").dataElement("age").orElseThrow();
        assertEquals("age", age.facets().get(Namespaces.OPENCLINICA, "ITEM_NAME").orElseThrow());
        assertEquals("3", age.facets().get(Namespaces.OPENCLINICA, "row").orElseThrow());
        assertEquals("untranslated", age.facets().get(Namespaces.FORMLANG, "constraintStatus").orElseThrow());
        assertTrue(age.facets().annotations().stream().anyMatch(a -> a.label().contains("OC-VALIDATION-REGEXP")));
        DataElementSpec sex = model("Enrolment").dataElement("sex").orElseThrow();
        assertEquals("complete", sex.facets().get(Namespaces.FORMLANG, "constraintStatus").orElseThrow());
        assertTrue(model("Enrolment").facets().annotations().stream().anyMatch(a -> a.label().contains("OC-GRID-ROWS")));
    }

    @Test
    void thePlatformProfileKeepsEveryRowAndColumnVerbatim() {
        DataModelSpec p = model("Enrolment [OpenClinica 3]");
        WorkbookReconstruction w = rebuild(crf("1.0"));
        assertEquals("Enrolment", p.facets().get(Namespaces.OPENCLINICA, "CRF_NAME").orElseThrow());
        assertEquals(List.of("Demographics", "Medication", OcPlatformProfileBuilder.GROUPS),
                p.dataClasses().stream().map(DataClassSpec::label).toList());
        assertEquals(List.of("sex", "age", "bmi"), p.dataClasses().get(0).dataElements().stream().map(DataElementSpec::label).toList(),
                "items that are not questions are kept, in sheet order");
        assertEquals(w.source().items().size(), p.dataClasses().stream().filter(c -> !c.label().equals(OcPlatformProfileBuilder.GROUPS))
                .mapToLong(c -> c.dataElements().size()).sum());
        assertEquals(w.source().groups().size(), p.dataClass(OcPlatformProfileBuilder.GROUPS).orElseThrow().dataElements().size());
        DataElementSpec bmi = p.dataElement("bmi").orElseThrow();
        assertEquals("func: w/(h*h)", bmi.facets().get(Namespaces.OPENCLINICA, "RESPONSE_VALUES_OR_CALCULATIONS").orElseThrow());
        assertEquals("NOT_REPRESENTED", bmi.facets().get(Namespaces.TRACE, "disposition").orElseThrow());
        assertEquals("OpenClinica calculation", bmi.dataType());
        assertEquals("0", p.dataElement("sex").orElseThrow().facets().get(Namespaces.OPENCLINICA, "PHI").orElseThrow());
        DataElementSpec meds = p.dataElement("Meds").orElseThrow();
        assertEquals("GRID", meds.facets().get(Namespaces.OPENCLINICA, "GROUP_LAYOUT").orElseThrow());
    }

    @Test
    void platformProfileElementsRecordTheirPositionAndDuplicateNamesAreKeptApart() {
        DataModelSpec p = model("Enrolment [OpenClinica 3]");
        assertEquals(List.of("0", "1", "2"), p.dataClasses().get(0).dataElements().stream()
                .map(e -> e.facets().get(Namespaces.FORMLANG, "position").orElseThrow()).toList());
        WorkbookReconstruction dup = rebuild(crf("1.0").item("sex", "Demographics", "text", "ST"));
        DataModelSpec d = OcPlatformProfileBuilder.build(dup.source(), dup.crf(), "id", java.util.Map.of(), "a", "o");
        assertEquals(List.of("sex", "age", "bmi", "Items row 6"), d.dataClasses().get(0).dataElements().stream()
                .map(DataElementSpec::label).toList(), "a repeated item name is kept, labelled by its row");
    }

    @Test
    void anUnchangedCrfIsSkippedAndAChangedOneRefused() {
        FormPlan p = plan.forms().get(0);
        RegisteredDesign same = new RegisteredDesign(p.designId(), "Enrolment", p.reconstruction().sourceFingerprint(),
                p.reconstruction().formFingerprint());
        ImportPlan again = plan(rebuild(crf("1.0")), Optional.of(same));
        assertFalse(again.canProceed());
        assertEquals(FormPlan.Outcome.UNCHANGED, again.forms().get(0).outcome());
        assertTrue(again.summary().contains("Every selected CRF is already registered"), again.summary());

        ImportPlan newVersion = plan(rebuild(crf("2.0")), Optional.of(same));
        assertEquals(FormPlan.Outcome.CHANGED, newVersion.forms().get(0).outcome(), "a new CRF VERSION is a change of the same design");
        assertTrue(newVersion.summary().contains("the CRF has changed in OpenClinica"), newVersion.summary());
        assertTrue(newVersion.modelsToCreate().isEmpty());
        assertEquals(p.designId(), newVersion.forms().get(0).designId(), "the version is not part of the identity");
        assertNotEquals(p.reconstruction().sourceFingerprint(), newVersion.forms().get(0).reconstruction().sourceFingerprint());
    }

    @Test
    void anApprovedNewCrfVersionReplacesAnUntouchedCopy() {
        FormPlan p = plan.forms().get(0);
        RegisteredDesign same = new RegisteredDesign(p.designId(), "Enrolment", p.reconstruction().sourceFingerprint(),
                p.reconstruction().formFingerprint());
        RegisteredContent old = new RegisteredContent(p.models().get(0), p.models().get(1), List.of());
        ImportPlan next = OcImportPlanner.plan(request(rebuild(crf("2.0"))), id -> Optional.of(same),
                new VersionContext(true, id -> Optional.of(new DesignHistory(old, old, "1.0.0", "m")), List.of()));
        assertTrue(next.canProceed(), next.summary());
        FormPlan n = next.forms().get(0);
        assertEquals(FormPlan.Outcome.NEW_VERSION, n.outcome());
        assertEquals(List.of(), n.changes().form(), "a new VERSION label alone does not change the form design");
        assertEquals(List.of("Source form: VERSION changed from '1.0' to '2.0'"), n.changes().source());
    }

    @Test
    void anInvalidOrUnreadableCrfIsRefused() {
        ImportPlan invalid = plan(rebuild(crf("1.0").item("x", "Nowhere", "text", "ST")), Optional.empty());
        assertFalse(invalid.canProceed());
        assertEquals(FormPlan.Outcome.INVALID, invalid.forms().get(0).outcome());
        assertTrue(invalid.summary().contains("CRF 'Enrolment'"), invalid.summary());

        ImportPlan unreadable = OcImportPlanner.plan(request(OcReconstructor.reconstruct(
                CrfWorkbookReader.read("not a workbook".getBytes(), new CrfSource("x.xls", T)))), id -> Optional.empty());
        assertFalse(unreadable.canProceed());
        assertTrue(unreadable.forms().isEmpty());
        assertFalse(unreadable.refusals().isEmpty());
    }

    @Test
    void planningIsDeterministic() {
        assertEquals(plan.modelsToCreate(), plan(rebuild(crf("1.0")), Optional.empty()).modelsToCreate());
    }
}
