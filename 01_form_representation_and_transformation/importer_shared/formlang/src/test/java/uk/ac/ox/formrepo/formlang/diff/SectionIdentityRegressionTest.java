package uk.ac.ox.formrepo.formlang.diff;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;

import java.util.List;
import org.junit.jupiter.api.Test;
import uk.ac.ox.formrepo.formlang.canonical.CanonicalForm;
import uk.ac.ox.formrepo.formlang.diff.Change.ChangeType;
import uk.ac.ox.formrepo.formlang.diff.Change.ElementKind;
import uk.ac.ox.formrepo.formlang.model.DataType;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.model.Multiplicity;
import uk.ac.ox.formrepo.formlang.model.Name;
import uk.ac.ox.formrepo.formlang.model.Question;
import uk.ac.ox.formrepo.formlang.model.Section;
import uk.ac.ox.formrepo.formlang.model.Text;

/**
 * Regression test for rule U3 (redcap_importer/README.md).
 *
 * <p>A section derived from a REDCap section header is named by the REDCap field name of the field
 * carrying the header; the header wording is the section's text. Rewording the header must be
 * reported as a modification of the existing section, never as a removal plus an addition.
 *
 * <p>Synthetic data. The section names below stand for REDCap field names; how those names are
 * produced from a data dictionary is tested end to end in redcap-to-formlang.
 */
class SectionIdentityRegressionTest {

    private static Question q(String name) {
        return new Question(Name.of(name), Text.of("Label of " + name), null,
                Multiplicity.ZERO_OR_ONE, null, DataType.of("text"));
    }

    /** A form whose headed section starts at field {@code dem_sex}, with the given header text. */
    private static Form form(String headerField, String headerText, String subHeaderText) {
        Section sub = new Section(Name.of("dem_smoker"), Text.of(subHeaderText), null, List.of(),
                List.of(q("dem_smoker"), q("dem_cigs")));
        Section headed = new Section(Name.of(headerField), Text.of(headerText), null, List.of(sub),
                List.of(q("dem_sex"), q("dem_age")));
        Section introduced = new Section(Name.of("demo_section0"), null, null, List.of(), List.of(q("record_id")));
        return new Form(Name.of("demo"), null, null, List.of(introduced, headed), List.of());
    }

    @Test
    void sectionNameIsTheFieldNameAndHeaderTextIsSeparatelyAccessible() {
        Section headed = form("dem_sex", "Demographics", "Smoking").sections().get(1);
        assertEquals("dem_sex", headed.name().value());
        assertEquals("Demographics", headed.text().value());
    }

    @Test
    void rewordedHeaderIsAModificationOfTheSameSection() {
        Form before = form("dem_sex", "Demographics", "Smoking");
        Form after = form("dem_sex", "Participant demographics", "Smoking");

        List<Change> changes = FormDiff.compare(before, after);

        assertEquals(List.of(new Change(ChangeType.MODIFIED, ElementKind.SECTION, "dem_sex", "text",
                "Demographics", "Participant demographics")), changes);
    }

    @Test
    void rewordedSubsectionHeaderIsAModificationOfTheSameSubsection() {
        List<Change> changes = FormDiff.compare(
                form("dem_sex", "Demographics", "Smoking"),
                form("dem_sex", "Demographics", "Tobacco use"));

        assertEquals(List.of(new Change(ChangeType.MODIFIED, ElementKind.SECTION, "dem_sex / dem_smoker",
                "text", "Smoking", "Tobacco use")), changes);
    }

    @Test
    void rewordingIsStillADesignChangeForFingerprinting() {
        // Identity is stable, but the design did change: the fingerprint must differ so that a
        // repeat import notices it.
        assertNotEquals(CanonicalForm.fingerprint(form("dem_sex", "Demographics", "Smoking")),
                CanonicalForm.fingerprint(form("dem_sex", "Participant demographics", "Smoking")));
    }

    @Test
    void headerOnADifferentFieldIsADifferentSection() {
        // Documented consequence of U3: moving the header to another field (or renaming the
        // header-carrying field) yields a different section; REDCap gives no other evidence of
        // sameness, so no match is guessed.
        List<Change> changes = FormDiff.compare(
                form("dem_sex", "Demographics", "Smoking"),
                form("dem_sex_v2", "Demographics", "Smoking"));

        List<Change> sectionChanges = changes.stream().filter(c -> c.element() == ElementKind.SECTION).toList();
        assertEquals(List.of(ChangeType.REMOVED, ChangeType.REMOVED, ChangeType.ADDED, ChangeType.ADDED),
                sectionChanges.stream().map(Change::type).toList());
        assertEquals(List.of("dem_sex", "dem_sex / dem_smoker", "dem_sex_v2", "dem_sex_v2 / dem_smoker"),
                sectionChanges.stream().map(Change::location).toList());
    }
}
