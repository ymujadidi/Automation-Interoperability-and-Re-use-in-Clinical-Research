package uk.ac.ox.formrepo.redcap.mauro;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Optional;
import org.junit.jupiter.api.Test;
import uk.ac.ox.formrepo.formlang.canonical.CanonicalForm;
import uk.ac.ox.formrepo.mauro.IndependentModelReader;
import uk.ac.ox.formrepo.mauro.Namespaces;
import uk.ac.ox.formrepo.mauro.spec.AnnotationSpec;
import uk.ac.ox.formrepo.mauro.spec.DataClassSpec;
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec;
import uk.ac.ox.formrepo.repository.ChangeReport;
import uk.ac.ox.formrepo.repository.DesignHistory;
import uk.ac.ox.formrepo.repository.FormPlan;
import uk.ac.ox.formrepo.repository.ImportPlan;
import uk.ac.ox.formrepo.repository.RegisteredContent;
import uk.ac.ox.formrepo.repository.RegisteredDesign;
import uk.ac.ox.formrepo.repository.VersionContext;

/** Registering a changed instrument as a new version, and the report of what changed (U15). */
class NewVersionTest {

    private static final String CSV = new String(ImportPlannerTest.fixture(), StandardCharsets.UTF_8).replace("\r\n", "\n");

    private static ImportPlan plan(String csv, List<String> instruments, VersionContext v) {
        return ImportPlanner.plan(ImportPlannerTest.request(ImportPlannerTest.reconstruct(csv.getBytes(StandardCharsets.UTF_8)), instruments),
                id -> original().forms().stream().filter(f -> f.designId().equals(id)).findFirst()
                        .map(f -> new RegisteredDesign(id, f.sourceName(), f.reconstruction().sourceFingerprint(),
                                f.reconstruction().formFingerprint())), v);
    }

    /** A fresh import of the fixture, as it was registered. */
    private static ImportPlan original() {
        return ImportPlanner.plan(ImportPlannerTest.request(ImportPlannerTest.reconstruct(CSV.getBytes(StandardCharsets.UTF_8)), List.of()),
                id -> Optional.empty());
    }

    private static RegisteredContent content(String designId, List<String> other) {
        List<DataModelSpec> m = original().forms().stream().filter(f -> f.designId().equals(designId)).findFirst().orElseThrow().models();
        return new RegisteredContent(m.get(0), m.get(1), other);
    }

    private static VersionContext versions(boolean approved) {
        return new VersionContext(approved, id -> Optional.of(new DesignHistory(content(id, List.of()), content(id, List.of()),
                "1.0.0", "old-model-id")), List.of("enrolment", "adverse_events"));
    }

    private static String changed(String from, String to) {
        assertTrue(CSV.contains(from), "fixture has changed");
        return CSV.replace(from, to);
    }

    private static final String AGE = changed("\"Age (years)\",,,integer,18,65", "\"Age in years\",,,integer,18,60");

    private static FormPlan enrolment(ImportPlan p) {
        return p.forms().stream().filter(f -> f.sourceName().equals("enrolment")).findFirst().orElseThrow();
    }

    @Test
    void theRegisteredFormIsReadBackExactlyWhateverOrderMauroReturns() {
        for (FormPlan f : original().forms()) {
            DataModelSpec m = f.models().get(0);
            Collections.reverse(m.dataTypes());
            reverse(m.dataClasses());
            assertEquals(f.reconstruction().formFingerprint(), CanonicalForm.fingerprint(IndependentModelReader.read(m)), f.sourceName());
        }
    }

    private static void reverse(List<DataClassSpec> classes) {
        Collections.reverse(classes);
        classes.forEach(c -> {
            Collections.reverse(c.dataElements());
            reverse(c.dataClasses());
        });
    }

    @Test
    void anApprovedChangeReplacesAnUntouchedCopyAndRecordsWhatItSupersedes() {
        ImportPlan p = plan(AGE, List.of(), versions(true));
        assertTrue(p.canProceed(), p.summary());
        FormPlan e = enrolment(p);
        assertEquals(FormPlan.Outcome.NEW_VERSION, e.outcome());
        assertEquals(List.of(e.designId()), p.designsToReplace(), "the unchanged instrument is left alone");
        assertEquals(1, p.count(FormPlan.Outcome.UNCHANGED));
        assertEquals(List.of("enrolment", "enrolment [REDCap]"), p.modelsToCreate().stream().map(DataModelSpec::label).toList());
        for (DataModelSpec m : p.modelsToCreate()) {
            assertEquals(e.designId() + "@1.0.0", m.facets().get(Namespaces.REPOSITORY, "supersedes").orElseThrow());
            assertEquals("old-model-id", m.facets().get(Namespaces.REPOSITORY, "supersedesModelId").orElseThrow());
        }
        String report = p.modelsToCreate().get(0).facets().annotations().stream()
                .filter(a -> a.label().equals(ChangeReport.ANNOTATION)).findFirst().orElseThrow().description();
        assertTrue(report.contains("age': text changed from 'Age (years)' to 'Age in years'"), report);
        assertTrue(report.contains("rule changed from"), report);
        assertTrue(report.contains("Source field 'age': text_validation_max changed from '65' to '60'"), report);
        assertEquals(2, e.changes().form().size(), e.changes().form().toString());
        assertEquals(List.of(), e.changes().notes());
    }

    @Test
    void withoutApprovalTheChangesAreListedAndNothingIsWritten() {
        ImportPlan p = plan(AGE, List.of(), versions(false));
        assertFalse(p.canProceed());
        assertEquals(List.of(), p.modelsToCreate());
        assertEquals(List.of(), p.designsToReplace());
        assertTrue(p.summary().contains("2 change(s) to the form design"), p.summary());
        assertTrue(p.summary().contains("Register changed forms as new versions"), p.summary());
    }

    @Test
    void approvalDoesNotAllowReplacementWithoutAFinalisedVersionHoldingTheDesign() {
        ImportPlan p = plan(AGE, List.of(), new VersionContext(true,
                id -> Optional.of(new DesignHistory(content(id, List.of()), null, null, null)), List.of()));
        assertEquals(FormPlan.Outcome.CHANGED, enrolment(p).outcome());
        assertEquals(List.of(), p.modelsToCreate());
        assertTrue(p.summary().contains("finalise this collection"), p.summary());
        assertTrue(p.summary().contains("Age in years"), p.summary());
    }

    @Test
    void anEditedCopyIsNeverReplaced() {
        VersionContext edited = new VersionContext(true, id -> {
            RegisteredContent c = content(id, List.of());
            c.form().allElements().findFirst().orElseThrow().facets().annotations().add(new AnnotationSpec("Reviewer", "Check this"));
            return Optional.of(new DesignHistory(c, content(id, List.of()), "1.0.0", "x"));
        }, List.of());
        ImportPlan p = plan(AGE, List.of(), edited);
        assertEquals(FormPlan.Outcome.CHANGED, enrolment(p).outcome());
        assertTrue(p.summary().contains("differs from version 1.0.0"), p.summary());
        assertTrue(p.summary().contains("note 'Reviewer'"), p.summary());

        ImportPlan linked = plan(AGE, List.of(), new VersionContext(true, id -> Optional.of(
                new DesignHistory(content(id, List.of("a link")), content(id, List.of()), "1.0.0", "x")), List.of()));
        assertFalse(linked.canProceed(), "anything attached only to the draft copy would be lost");
    }

    @Test
    void contentKeptOnlyInTheFinalisedVersionIsReported() {
        VersionContext curated = new VersionContext(true, id -> {
            RegisteredContent a = content(id, List.of());
            RegisteredContent b = content(id, List.of());
            a.form().facets().put(Namespaces.CLASSIFICATION, "role", "Safety");
            b.form().facets().put(Namespaces.CLASSIFICATION, "role", "Safety");
            return Optional.of(new DesignHistory(a, b, "1.0.0", "x"));
        }, List.of());
        ImportPlan p = plan(AGE, List.of(), curated);
        assertTrue(p.canProceed(), p.summary());
        assertEquals(List.of("Model 'enrolment': role = 'Safety'"), enrolment(p).changes().notKept());
        assertTrue(p.modelsToCreate().get(0).facets().get(Namespaces.CLASSIFICATION, "role").isEmpty(),
                "an interpretation of the old form is never applied to the new one");
    }

    @Test
    void oneAddedQuestionIsOneChangeAndAReorderingIsReported() {
        String line = "site_code,enrolment";
        ChangeReport added = enrolment(plan(changed(line, "weight,enrolment,,text,\"Weight\",,,number,,,,,,,,,,\n" + line),
                List.of(), versions(true))).changes();
        assertEquals(1, added.form().size(), added.form().toString());
        assertTrue(added.form().get(0).endsWith("weight' added"), added.form().toString());
        assertEquals(List.of("Source field 'weight' added"), added.source());

        String a = CSV.lines().filter(l -> l.startsWith("mx_swelling,")).findFirst().orElseThrow() + "\n";
        String b = CSV.lines().filter(l -> l.startsWith("ae_severity,")).findFirst().orElseThrow() + "\n";
        String c = CSV.lines().filter(l -> l.startsWith("ae_serious,")).findFirst().orElseThrow() + "\n";
        assertTrue(CSV.contains(a) && CSV.contains(b + c));
        ImportPlan swapped = plan(CSV.replace(b + c, c + b), List.of(), versions(true));
        ChangeReport moved = swapped.forms().stream().filter(f -> f.sourceName().equals("adverse_events")).findFirst().orElseThrow().changes();
        assertTrue(moved.form().stream().anyMatch(x -> x.startsWith("The order of the questions in section")), moved.form().toString());
        assertTrue(moved.source().stream().anyMatch(x -> x.startsWith("The order of the source rows")), moved.source().toString());
    }

    @Test
    void aChangeTheFormLanguageDoesNotRepresentIsStillReported() {
        ChangeReport r = enrolment(plan(changed("@CHARLIMIT=50", "@CHARLIMIT=80"), List.of(), versions(true))).changes();
        assertEquals(List.of(), r.form());
        assertEquals(1, r.source().size(), r.source().toString());
        assertTrue(r.brief(10).startsWith("No change to the form design; 1 change(s) to the source properties"), r.brief(10));
    }

    @Test
    void aLongReportIsCutInTheMessageButNotInTheRecord() {
        List<String> many = new ArrayList<>();
        for (int i = 0; i < 15; i++) {
            many.add("change " + i);
        }
        ChangeReport r = new ChangeReport(many, List.of(), List.of(), List.of());
        assertTrue(r.brief(10).contains("and 5 more"));
        assertTrue(r.full().contains("change 14"));
    }

    @Test
    void anInstrumentMissingFromTheDictionaryIsReportedOnlyForAWholeImport() {
        String onlyEnrolment = AGE.substring(0, AGE.indexOf("ae_any,adverse_events"));
        ImportPlan whole = plan(onlyEnrolment, List.of(), versions(true));
        assertTrue(whole.canProceed(), whole.summary());
        assertTrue(whole.summary().contains("no longer in the data dictionary (kept, not deleted): adverse_events"), whole.summary());
        assertEquals(1, whole.designsToReplace().size());
        assertFalse(plan(onlyEnrolment, List.of("enrolment"), versions(true)).summary().contains("no longer"));
    }
}
