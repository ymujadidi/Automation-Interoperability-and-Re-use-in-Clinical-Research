package uk.ac.ox.formrepo.redcap.reconstruct;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import uk.ac.ox.formrepo.redcap.source.DataDictionaryParser;
import uk.ac.ox.formrepo.redcap.source.ProjectContext;
import uk.ac.ox.formrepo.redcap.source.SourceDescriptor;

/** U20: events and repetition are recorded beside the form design, never inside it. */
class ProjectContextTest {

    private static final String CSV = "field_name,form_name,field_type,field_label\nrecord_id,enrol,text,ID\nv1,visit,text,V\n";

    private static DictionaryReconstruction run(ProjectContext ctx) {
        return Reconstructor.reconstruct(DataDictionaryParser.parse(CSV.getBytes(StandardCharsets.UTF_8),
                SourceDescriptor.csv("t.csv", null, Instant.EPOCH)), ctx);
    }

    @Test
    void eventsRepetitionAndLabelsAreRecordedButDoNotChangeTheDesign() {
        ProjectContext ctx = new ProjectContext("14.0.0", Map.of("visit", "Study <i>visit</i>"),
                Map.of("visit", List.of("day0_arm_1", "day28_arm_1")), Set.of("visit"), true);
        FormReconstruction withCtx = run(ctx).form("visit");
        FormReconstruction without = run(ProjectContext.NONE).form("visit");

        assertEquals(List.of("day0_arm_1", "day28_arm_1"), withCtx.events());
        assertEquals(Boolean.TRUE, withCtx.repeating());
        assertEquals("Study visit", withCtx.form().text().value());
        assertTrue(withCtx.issues().stream().anyMatch(i -> i.code().equals("RC-REPEATING")));
        assertTrue(withCtx.issues().stream().anyMatch(i -> i.code().equals("RC-MULTIPLE-EVENTS")));

        assertNull(without.repeating());
        assertTrue(without.events().isEmpty());
        // the questions and sections are the same; only the form's display text differs
        assertEquals(without.form().sections(), withCtx.form().sections());
        assertEquals(Boolean.FALSE, run(ctx).form("enrol").repeating());
    }
}
