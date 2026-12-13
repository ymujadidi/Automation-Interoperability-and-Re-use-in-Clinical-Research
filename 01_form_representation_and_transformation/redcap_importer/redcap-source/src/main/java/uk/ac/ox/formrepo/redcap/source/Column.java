package uk.ac.ox.formrepo.redcap.source;

import java.util.Locale;
import java.util.Optional;

/**
 * The 18 columns of a REDCap data dictionary (thesis Chapter 3 Figure 6), with the header used in
 * a data-dictionary CSV downloaded from the REDCap user interface and the key used by the REDCap
 * API "Export Metadata" method (which is also the header of an API CSV export).
 */
public enum Column {
    FIELD_NAME("Variable / Field Name", "field_name"),
    FORM_NAME("Form Name", "form_name"),
    SECTION_HEADER("Section Header", "section_header"),
    FIELD_TYPE("Field Type", "field_type"),
    FIELD_LABEL("Field Label", "field_label"),
    CHOICES("Choices, Calculations, OR Slider Labels", "select_choices_or_calculations"),
    FIELD_NOTE("Field Note", "field_note"),
    VALIDATION("Text Validation Type OR Show Slider Number", "text_validation_type_or_show_slider_number"),
    VALIDATION_MIN("Text Validation Min", "text_validation_min"),
    VALIDATION_MAX("Text Validation Max", "text_validation_max"),
    IDENTIFIER("Identifier?", "identifier"),
    BRANCHING_LOGIC("Branching Logic (Show field only if...)", "branching_logic"),
    REQUIRED("Required Field?", "required_field"),
    CUSTOM_ALIGNMENT("Custom Alignment", "custom_alignment"),
    QUESTION_NUMBER("Question Number (surveys only)", "question_number"),
    MATRIX_GROUP("Matrix Group Name", "matrix_group_name"),
    MATRIX_RANKING("Matrix Ranking?", "matrix_ranking"),
    FIELD_ANNOTATION("Field Annotation", "field_annotation");

    private final String csvHeader;
    private final String apiKey;

    Column(String csvHeader, String apiKey) {
        this.csvHeader = csvHeader;
        this.apiKey = apiKey;
    }

    public String csvHeader() {
        return csvHeader;
    }

    public String apiKey() {
        return apiKey;
    }

    /** The columns that must be present for a file to be read as a data dictionary. */
    public boolean isMandatory() {
        return this == FIELD_NAME || this == FORM_NAME || this == FIELD_TYPE || this == FIELD_LABEL;
    }

    /** Matches a header written in either convention (case and surrounding spaces ignored). */
    public static Optional<Column> fromHeader(String header) {
        String h = header.strip().toLowerCase(Locale.ROOT);
        for (Column c : values()) {
            if (c.csvHeader.toLowerCase(Locale.ROOT).equals(h) || c.apiKey.equals(h)) {
                return Optional.of(c);
            }
        }
        return Optional.empty();
    }
}
