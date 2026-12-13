package uk.ac.ox.formrepo.repository;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;
import uk.ac.ox.formrepo.formlang.model.DataType;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.model.Multiplicity;
import uk.ac.ox.formrepo.formlang.model.Name;
import uk.ac.ox.formrepo.formlang.model.Question;
import uk.ac.ox.formrepo.formlang.model.Section;
import uk.ac.ox.formrepo.formlang.validation.FormValidator;
import uk.ac.ox.formrepo.formlang.validation.ValidationReport;
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec;
import uk.ac.ox.formrepo.reconstruct.DesignReconstruction;
import uk.ac.ox.formrepo.reconstruct.Issue;
import uk.ac.ox.formrepo.reconstruct.Severity;

/** The platform-neutral repeat-import decision (U15) and design identity (U14). */
class DesignPlannerTest {

    record Stub(String sourceName, Form form, ValidationReport validation, List<Issue> issues, String formFingerprint,
            String sourceFingerprint) implements DesignReconstruction {
    }

    static Stub design(String source, String formFp, List<Issue> issues) {
        Form f = new Form(Name.of("f"), null, null, List.of(new Section(Name.of("s"), null, null, List.of(),
                List.of(new Question(Name.of("q"), null, null, Multiplicity.ZERO_OR_ONE, null, DataType.of("string"))))), List.of());
        return new Stub("f", f, FormValidator.validate(f), issues, formFp, source);
    }

    static final DesignPlanner.Wording W = new DesignPlanner.Wording("CRF", "OpenClinica", "Study X");
    final AtomicInteger built = new AtomicInteger();

    FormPlan decide(Stub s, Optional<RegisteredDesign> prior) {
        return DesignPlanner.decide(s, "id", prior, W, () -> {
            built.incrementAndGet();
            return List.of(DataModelSpec.of("f", null, "Data Asset", "a", "o"));
        });
    }

    @Test
    void newDesignsAreBuilt() {
        FormPlan p = decide(design("S1", "F1", List.of()), Optional.empty());
        assertEquals(FormPlan.Outcome.NEW, p.outcome());
        assertEquals(1, p.models().size());
        assertEquals(1, built.get());
    }

    @Test
    void unchangedDesignsAreSkippedWithoutBuildingModels() {
        FormPlan p = decide(design("S1", "F1", List.of()), Optional.of(new RegisteredDesign("id", "f", "S1", "F1")));
        assertEquals(FormPlan.Outcome.UNCHANGED, p.outcome());
        assertEquals(0, built.get());
    }

    @Test
    void aChangedSourceOrReconstructionIsRefusedAndExplained() {
        FormPlan source = decide(design("S2", "F1", List.of()), Optional.of(new RegisteredDesign("id", "f", "S1", "F1")));
        assertEquals(FormPlan.Outcome.CHANGED, source.outcome());
        assertTrue(source.reason().contains("the CRF has changed in OpenClinica"), source.reason());
        FormPlan rules = decide(design("S1", "F2", List.of()), Optional.of(new RegisteredDesign("id", "f", "S1", "F1")));
        assertEquals(FormPlan.Outcome.CHANGED, rules.outcome());
        assertTrue(rules.reason().contains("transformation rules now reconstruct it differently"), rules.reason());
        assertEquals(0, built.get(), "existing content is never overwritten");
    }

    @Test
    void sourceErrorsMakeADesignInvalid() {
        FormPlan p = decide(design("S1", "F1", List.of(new Issue(Severity.ERROR, "X", null, 3, "Broken row."))), Optional.empty());
        assertEquals(FormPlan.Outcome.INVALID, p.outcome());
        assertTrue(p.reason().contains("Broken row."));
        assertEquals(0, built.get());
    }

    @Test
    void aPlanProceedsOnlyIfNothingIsChangedOrInvalid() {
        FormPlan n = decide(design("S1", "F1", List.of()), Optional.empty());
        FormPlan u = decide(design("S1", "F1", List.of()), Optional.of(new RegisteredDesign("id", "f", "S1", "F1")));
        FormPlan c = decide(design("S2", "F1", List.of()), Optional.of(new RegisteredDesign("id", "f", "S1", "F1")));
        assertTrue(new ImportPlan("CRF", List.of(n, u), List.of()).canProceed());
        assertFalse(new ImportPlan("CRF", List.of(n, c), List.of()).canProceed());
        assertFalse(new ImportPlan("CRF", List.of(u), List.of()).canProceed());
        assertFalse(new ImportPlan("CRF", List.of(n), List.of("Refused.")).canProceed());
        assertTrue(new ImportPlan("CRF", List.of(n, c), List.of()).summary().startsWith("Nothing was imported. CRF 'f':"));
    }

    @Test
    void designIdentityIsANameBasedUuidOfAFixedKey() {
        // Golden value: REDCap designs registered before the shared module was extracted keep their ids.
        String expected = UUID.nameUUIDFromBytes("formrepo-design|REDCap|University of Oxford|redcap.example.ac.uk|123|demographics"
                .getBytes(StandardCharsets.UTF_8)).toString();
        assertEquals(expected, DesignIdentity.designId("REDCap", " University of Oxford ",
                List.of("redcap.example.ac.uk", "123", "demographics")));
        assertThrows(IllegalArgumentException.class, () -> DesignIdentity.designId("REDCap", "A", List.of()));
        assertThrows(IllegalArgumentException.class, () -> DesignIdentity.designId("REDCap", "A", List.of(" ")));
    }
}
