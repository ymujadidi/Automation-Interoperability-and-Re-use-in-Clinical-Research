package uk.ac.ox.formrepo.openclinica.source;

import java.util.Collections;
import java.util.EnumMap;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * One non-blank row of a template sheet, verbatim: every cell as the text Excel displays.
 *
 * @param sheet  the sheet
 * @param row    1-based worksheet row number (the header is row 1)
 * @param values the recognised columns' values (absent: empty)
 * @param extra  cells under headers that are not template columns, by header, in sheet order
 */
public record SheetRow(Sheet sheet, int row, Map<Column, String> values, Map<String, String> extra) {

    public SheetRow {
        values = Collections.unmodifiableMap(new EnumMap<>(values.isEmpty() ? new EnumMap<>(Column.class) : values));
        extra = Collections.unmodifiableMap(new LinkedHashMap<>(extra));
    }

    /** The cell value, or {@code ""}. */
    public String get(Column c) {
        return values.getOrDefault(c, "");
    }

    /** The cell value with surrounding white space removed. */
    public String value(Column c) {
        return get(c).strip();
    }

    public boolean isBlank(Column c) {
        return get(c).isBlank();
    }
}
