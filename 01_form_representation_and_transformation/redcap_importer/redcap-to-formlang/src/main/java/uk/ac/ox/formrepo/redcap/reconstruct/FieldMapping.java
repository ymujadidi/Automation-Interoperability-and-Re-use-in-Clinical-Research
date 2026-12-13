package uk.ac.ox.formrepo.redcap.reconstruct;

import uk.ac.ox.formrepo.reconstruct.Disposition;
import uk.ac.ox.formrepo.reconstruct.PropertyMapping;
import java.util.List;

/**
 * The source-to-target trace for one REDCap field (row).
 *
 * @param row            1-based source row
 * @param line           1-based source line
 * @param fieldName      REDCap field name
 * @param fieldType      REDCap field type, as written
 * @param disposition    question, or not represented
 * @param sectionStarted the name of the Section this field starts (it carries a section header),
 *                       or {@code null}
 * @param section        the name of the Section the field falls in
 * @param question       the Question name, or {@code null} if not represented
 * @param properties     every non-empty source property and how it was carried
 */
public record FieldMapping(int row, int line, String fieldName, String fieldType, Disposition disposition,
        String sectionStarted, String section, String question, List<PropertyMapping> properties) {

    public FieldMapping {
        properties = List.copyOf(properties);
    }
}
