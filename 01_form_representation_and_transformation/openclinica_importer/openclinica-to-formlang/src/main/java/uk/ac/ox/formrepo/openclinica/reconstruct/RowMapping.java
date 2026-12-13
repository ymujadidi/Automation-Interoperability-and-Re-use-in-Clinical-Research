package uk.ac.ox.formrepo.openclinica.reconstruct;

import java.util.List;
import uk.ac.ox.formrepo.openclinica.source.Sheet;
import uk.ac.ox.formrepo.reconstruct.Disposition;
import uk.ac.ox.formrepo.reconstruct.PropertyMapping;

/**
 * The source-to-target trace for one row of the CRF template.
 *
 * @param sheet       the sheet
 * @param row         1-based worksheet row
 * @param key         the row's identifying value: CRF_NAME, SECTION_LABEL, GROUP_LABEL or ITEM_NAME
 * @param disposition for an item: question, or not represented; for other rows: not represented
 *                    (they become a Form or Section, or are preserved)
 * @param target      what the row became, e.g. {@code Form}, {@code Section S1}, {@code Question age},
 *                    or {@code null} if preserved only
 * @param section     for an item, the section it falls in (its SECTION_LABEL)
 * @param properties  every non-empty source property and how it was carried
 */
public record RowMapping(Sheet sheet, int row, String key, Disposition disposition, String target, String section,
        List<PropertyMapping> properties) {

    public RowMapping {
        properties = List.copyOf(properties);
    }
}
