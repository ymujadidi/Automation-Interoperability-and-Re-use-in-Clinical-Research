package uk.ac.ox.formrepo.redcap.mauro;

import uk.ac.ox.formrepo.repository.ImportPlan;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assumptions.assumeTrue;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Optional;
import org.junit.jupiter.api.Test;
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec;
import uk.ac.ox.formrepo.redcap.reconstruct.DictionaryReconstruction;

/** The import plan for an actual export supplied with -Predcap.dictionary (skipped otherwise). */
class ActualExportPlanIT {

    @Test
    void everyInstrumentPlansToTwoCompleteModels() throws Exception {
        String p = System.getProperty("redcap.dictionary");
        assumeTrue(p != null && !p.isBlank(), "no REDCap dictionary supplied");
        DictionaryReconstruction d = ImportPlannerTest.reconstruct(Files.readAllBytes(Path.of(p)));
        ImportPlan plan = ImportPlanner.plan(ImportPlannerTest.request(d, List.of()), id -> Optional.empty());
        assertTrue(plan.canProceed(), plan.summary());
        assertEquals(2 * d.forms().size(), plan.modelsToCreate().size());
        long profileElements = plan.modelsToCreate().stream().filter(m -> m.label().endsWith(" [REDCap]"))
                .mapToLong(m -> m.allElements().count()).sum();
        assertEquals(d.source().fields().size(), profileElements);
        long questions = plan.modelsToCreate().stream().filter(m -> !m.label().endsWith(" [REDCap]"))
                .mapToLong(m -> m.allElements().count()).sum();
        assertEquals(d.forms().stream().mapToLong(f -> f.form().allQuestions().size()).sum(), questions);
        for (DataModelSpec m : plan.modelsToCreate()) {
            m.allElements().forEach(e -> assertTrue(m.dataType(e.dataType()).isPresent(), m.label() + "/" + e.label()));
        }
    }
}
