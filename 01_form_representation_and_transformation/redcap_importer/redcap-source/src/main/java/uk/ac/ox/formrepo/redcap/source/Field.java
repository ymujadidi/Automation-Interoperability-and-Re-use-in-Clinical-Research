package uk.ac.ox.formrepo.redcap.source;

import java.util.Collections;
import java.util.EnumMap;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;

/**
 * One row of a REDCap data dictionary, with every value exactly as it appeared in the source.
 *
 * @param row          1-based position of the row among the data rows (the source order)
 * @param line         1-based line of the source file on which the row starts (CSV only; 0 otherwise)
 * @param values       the recognised columns; a column absent from the source maps to {@code ""}
 * @param extraColumns columns this code does not recognise, by header, in source order
 */
public record Field(int row, int line, Map<Column, String> values, Map<String, String> extraColumns) {

    public Field {
        EnumMap<Column, String> v = new EnumMap<>(Column.class);
        for (Column c : Column.values()) {
            v.put(c, Objects.requireNonNullElse(values.get(c), ""));
        }
        values = Collections.unmodifiableMap(v);
        extraColumns = Collections.unmodifiableMap(new LinkedHashMap<>(extraColumns));
    }

    public String get(Column c) {
        return values.get(c);
    }

    public String fieldName() {
        return get(Column.FIELD_NAME);
    }

    public String formName() {
        return get(Column.FORM_NAME);
    }

    public String sectionHeader() {
        return get(Column.SECTION_HEADER);
    }

    public boolean hasSectionHeader() {
        return !sectionHeader().isBlank();
    }

    public String fieldTypeCode() {
        return get(Column.FIELD_TYPE);
    }

    public Optional<FieldType> fieldType() {
        return FieldType.fromCode(fieldTypeCode().strip());
    }

    public String label() {
        return get(Column.FIELD_LABEL);
    }

    public String choices() {
        return get(Column.CHOICES);
    }

    public String validation() {
        return get(Column.VALIDATION);
    }

    public String validationMin() {
        return get(Column.VALIDATION_MIN);
    }

    public String validationMax() {
        return get(Column.VALIDATION_MAX);
    }

    public String branchingLogic() {
        return get(Column.BRANCHING_LOGIC);
    }

    /** REDCap writes {@code y} for a required field. */
    public boolean isRequired() {
        return get(Column.REQUIRED).strip().equalsIgnoreCase("y");
    }

    /** REDCap writes {@code y} for a field flagged as an identifier. */
    public boolean isIdentifier() {
        return get(Column.IDENTIFIER).strip().equalsIgnoreCase("y");
    }

    public String annotation() {
        return get(Column.FIELD_ANNOTATION);
    }

    public String matrixGroup() {
        return get(Column.MATRIX_GROUP);
    }
}
