package uk.ac.ox.formrepo.redcap.reconstruct;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;

import java.util.List;
import org.junit.jupiter.api.Test;
import uk.ac.ox.formrepo.formlang.diff.Change;
import uk.ac.ox.formrepo.formlang.diff.FormDiff;

/**
 * U3 acceptance criteria A1 and A4, end to end: two REDCap dictionaries that differ only in the
 * wording of one section header.
 */
class SectionIdentityEndToEndTest {

    private static final String HEAD = "field_name,form_name,section_header,field_type,field_label,select_choices_or_calculations\n"
            + "record_id,enrol,,text,ID,\n";

    private static String dictionary(String header) {
        return HEAD + "dem_sex,enrol,\"" + header + "\",radio,Sex,\"1, Male | 2, Female\"\n" + "dem_age,enrol,,text,Age,\n";
    }

    @Test
    void rewordedHeaderIsOneModificationOfTheSameSection() {
        FormReconstruction before = Fixtures.reconstruct(dictionary("Demographics")).form("enrol");
        FormReconstruction after = Fixtures.reconstruct(dictionary("<b>Participant</b> demographics")).form("enrol");

        List<Change> changes = FormDiff.compare(before.form(), after.form());
        assertEquals(List.of(new Change(Change.ChangeType.MODIFIED, Change.ElementKind.SECTION, "dem_sex", "text",
                "Demographics", "Participant demographics")), changes);
        assertNotEquals(before.formFingerprint(), after.formFingerprint());
        assertNotEquals(before.sourceFingerprint(), after.sourceFingerprint());
    }

    @Test
    void sourceFieldNameIsRetainedAsProvenance() {
        FormReconstruction f = Fixtures.reconstruct(dictionary("Demographics")).form("enrol");
        FieldMapping carrier = f.fields().stream().filter(m -> m.sectionStarted() != null).findFirst().orElseThrow();
        assertEquals("dem_sex", carrier.fieldName());
        assertEquals("dem_sex", carrier.sectionStarted());
        assertEquals(3, carrier.line());
        assertEquals(2, carrier.row());
        assertEquals("dem_sex", f.fields().get(2).section()); // dem_age falls in the section
    }
}
