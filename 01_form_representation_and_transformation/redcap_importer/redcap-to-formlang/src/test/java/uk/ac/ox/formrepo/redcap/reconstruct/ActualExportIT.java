package uk.ac.ox.formrepo.redcap.reconstruct;

import uk.ac.ox.formrepo.reconstruct.Disposition;
import uk.ac.ox.formrepo.reconstruct.HtmlText;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assumptions.assumeTrue;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import uk.ac.ox.formrepo.formlang.model.EnumItem;
import uk.ac.ox.formrepo.formlang.model.Enumeration;
import uk.ac.ox.formrepo.formlang.model.Question;
import uk.ac.ox.formrepo.formlang.model.Section;
import uk.ac.ox.formrepo.redcap.source.ChoiceParser;
import uk.ac.ox.formrepo.redcap.source.DataDictionary;
import uk.ac.ox.formrepo.redcap.source.DataDictionaryParser;
import uk.ac.ox.formrepo.redcap.source.Field;
import uk.ac.ox.formrepo.redcap.source.FieldType;
import uk.ac.ox.formrepo.redcap.source.ProjectContext;
import uk.ac.ox.formrepo.redcap.source.SourceDescriptor;

/**
 * Integration test against an actual REDCap data dictionary export, supplied outside version control
 * with {@code -Predcap.dictionary=<path>} or the {@code REDCAP_DICTIONARY} environment variable.
 * Skipped when none is supplied. Checks hold for any well-formed export; nothing is assumed about
 * its contents. Writes per-instrument reports to {@code build/reports/reconstruction}.
 */
class ActualExportIT {

    private static DataDictionary dd;
    private static DictionaryReconstruction r;

    @BeforeAll
    static void load() throws IOException {
        String p = System.getProperty("redcap.dictionary");
        assumeTrue(p != null && !p.isBlank(), "no REDCap dictionary supplied");
        Path csv = Path.of(p);
        dd = DataDictionaryParser.parse(csv, SourceDescriptor.csv(csv.getFileName().toString(), null, Instant.EPOCH));
        r = Reconstructor.reconstruct(dd, ProjectContext.NONE);
        String out = System.getProperty("reconstruction.reportDir");
        if (out != null) {
            ReconstructionReport.write(r, Path.of(out));
            Files.writeString(Path.of(out, "issues.txt"), issueDump(), java.nio.charset.StandardCharsets.UTF_8);
        }
    }

    private static String issueDump() {
        StringBuilder sb = new StringBuilder();
        r.issues().forEach(i -> sb.append("DICT ").append(i).append('\n'));
        r.forms().forEach(f -> f.issues().forEach(i -> sb.append(f.instrument()).append(' ').append(i).append('\n')));
        r.forms().forEach(f -> f.validation().findings().forEach(x -> sb.append(f.instrument()).append(" VALIDATION ").append(x).append('\n')));
        return sb.toString();
    }

    @Test
    void parsesWithoutFatalProblems() {
        assertTrue(dd.isUsable(), dd.issues().toString());
        assertTrue(dd.fields().size() > 0);
    }

    @Test
    void noSourceFieldDisappears() {
        assertTrue(r.unaccountedRows().isEmpty(), r.unaccountedRows().toString());
        assertEquals(dd.fields().size(), r.forms().stream().mapToInt(f -> f.fields().size()).sum());
        // each row appears exactly once
        Set<Integer> rows = new HashSet<>();
        r.forms().forEach(f -> f.fields().forEach(m -> assertTrue(rows.add(m.row()), "row " + m.row() + " twice")));
        // every question-type field is a question; every other field is not represented
        for (FormReconstruction f : r.forms()) {
            for (FieldMapping m : f.fields()) {
                Field src = dd.fields().get(m.row() - 1);
                boolean q = src.fieldType().map(t -> Rules.fieldType(t).question()).orElse(false);
                assertEquals(q ? Disposition.QUESTION : Disposition.NOT_REPRESENTED, m.disposition(), m.fieldName());
            }
        }
    }

    @Test
    void instrumentsAndQuestionOrderMatchTheSource() {
        List<String> formsInSource = new ArrayList<>();
        dd.fields().forEach(f -> {
            if (!formsInSource.contains(f.formName())) {
                formsInSource.add(f.formName());
            }
        });
        assertEquals(formsInSource, r.forms().stream().map(FormReconstruction::instrument).toList());
        for (FormReconstruction f : r.forms()) {
            List<String> expected = dd.fields().stream()
                    .filter(x -> x.formName().equals(f.instrument()))
                    .filter(x -> x.fieldType().map(t -> Rules.fieldType(t).question()).orElse(false))
                    .map(Field::fieldName).toList();
            assertEquals(expected, f.form().allQuestions().stream().map(q -> q.name().value()).toList(), f.instrument());
        }
    }

    @Test
    void sectionsFollowU3() {
        for (FormReconstruction f : r.forms()) {
            List<String> expected = new ArrayList<>();
            List<Field> rows = dd.fields().stream().filter(x -> x.formName().equals(f.instrument())).toList();
            if (!rows.get(0).hasSectionHeader()) {
                expected.add(Rules.introducedSectionName(f.instrument()));
            }
            rows.stream().filter(Field::hasSectionHeader).forEach(x -> expected.add(x.fieldName()));
            assertEquals(expected, f.form().sections().stream().map(s -> s.name().value()).toList(), f.instrument());
            for (Section s : f.form().sections()) {
                rows.stream().filter(x -> x.fieldName().equals(s.name().value())).findFirst().ifPresent(x ->
                        assertEquals(HtmlText.toPlainText(x.sectionHeader()), s.text().value()));
            }
        }
    }

    @Test
    void responseOptionsAndCodesPreserved() {
        int checked = 0;
        for (FormReconstruction f : r.forms()) {
            for (Question q : f.form().allQuestions()) {
                Field src = dd.fields().stream().filter(x -> x.fieldName().equals(q.name().value())).findFirst().orElseThrow();
                FieldType t = src.fieldType().orElseThrow();
                if (t == FieldType.RADIO || t == FieldType.DROPDOWN || t == FieldType.CHECKBOX) {
                    Enumeration e = (Enumeration) q.valueSpace();
                    var choices = ChoiceParser.parse(src.choices()).choices();
                    assertEquals(choices.size(), e.items().size(), q.name().value());
                    for (int i = 0; i < choices.size(); i++) {
                        EnumItem it = e.items().get(i);
                        assertEquals(choices.get(i).code(), it.code(), q.name().value());
                        String label = HtmlText.toPlainText(choices.get(i).label());
                        assertEquals(label.isEmpty() ? null : label, it.text() == null ? null : it.text().value(), q.name().value());
                    }
                    checked++;
                }
            }
        }
        assertTrue(checked > 0 || r.forms().stream().allMatch(f -> f.form().enumerations().isEmpty()));
    }

    @Test
    void everyFormIsAValidChapter3Design() {
        for (FormReconstruction f : r.forms()) {
            assertTrue(f.validation().isValid(), f.instrument() + ": " + f.validation().errors());
        }
    }

    @Test
    void reconstructionIsDeterministic() throws IOException {
        DictionaryReconstruction again = Reconstructor.reconstruct(
                DataDictionaryParser.parse(Path.of(System.getProperty("redcap.dictionary")),
                        SourceDescriptor.csv("again", null, Instant.now())), ProjectContext.NONE);
        assertEquals(r.forms().size(), again.forms().size());
        for (int i = 0; i < r.forms().size(); i++) {
            assertEquals(r.forms().get(i).formFingerprint(), again.forms().get(i).formFingerprint());
            assertEquals(r.forms().get(i).sourceFingerprint(), again.forms().get(i).sourceFingerprint());
            assertEquals(r.forms().get(i).form(), again.forms().get(i).form());
        }
    }
}
