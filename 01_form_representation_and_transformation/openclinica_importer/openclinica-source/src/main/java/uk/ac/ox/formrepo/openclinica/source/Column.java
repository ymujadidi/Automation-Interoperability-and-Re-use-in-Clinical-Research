package uk.ac.ox.formrepo.openclinica.source;

import java.util.List;
import java.util.Locale;
import java.util.Optional;

/**
 * Every column of the OpenClinica 3 CRF design template (v3.10), by sheet. Columns are read by their
 * header, never by position. Headers marked with an asterisk in the template are those whose value
 * OpenClinica requires; the asterisk is ignored when matching.
 *
 * <p>{@link #valueRequired()} follows the template's asterisks, except {@code GROUP_LAYOUT}: the
 * template's instructions say a blank layout means NON-REPEATING.
 */
public enum Column {
    // CRF sheet: exactly one row
    CRF_NAME(Sheet.CRF, "CRF_NAME", true),
    VERSION(Sheet.CRF, "VERSION", true),
    VERSION_DESCRIPTION(Sheet.CRF, "VERSION_DESCRIPTION", true),
    REVISION_NOTES(Sheet.CRF, "REVISION_NOTES", true),

    // Sections sheet
    SECTION_LABEL(Sheet.SECTIONS, "SECTION_LABEL", true),
    SECTION_TITLE(Sheet.SECTIONS, "SECTION_TITLE", true),
    SUBTITLE(Sheet.SECTIONS, "SUBTITLE", false),
    INSTRUCTIONS(Sheet.SECTIONS, "INSTRUCTIONS", false),
    SECTION_PAGE_NUMBER(Sheet.SECTIONS, "PAGE_NUMBER", false),
    PARENT_SECTION(Sheet.SECTIONS, "PARENT_SECTION", false),
    BORDERS(Sheet.SECTIONS, "BORDERS", false),

    // Groups sheet
    GROUP_LABEL(Sheet.GROUPS, "GROUP_LABEL", false),
    GROUP_LAYOUT(Sheet.GROUPS, "GROUP_LAYOUT", false),
    GROUP_HEADER(Sheet.GROUPS, "GROUP_HEADER", false),
    GROUP_REPEAT_NUMBER(Sheet.GROUPS, "GROUP_REPEAT_NUMBER", false, "GROUP_REPEAT_NUM"),
    GROUP_REPEAT_MAX(Sheet.GROUPS, "GROUP_REPEAT_MAX", false),
    GROUP_DISPLAY_STATUS(Sheet.GROUPS, "GROUP_DISPLAY_STATUS", false),

    // Items sheet
    ITEM_NAME(Sheet.ITEMS, "ITEM_NAME", true),
    DESCRIPTION_LABEL(Sheet.ITEMS, "DESCRIPTION_LABEL", true),
    LEFT_ITEM_TEXT(Sheet.ITEMS, "LEFT_ITEM_TEXT", false),
    UNITS(Sheet.ITEMS, "UNITS", false),
    RIGHT_ITEM_TEXT(Sheet.ITEMS, "RIGHT_ITEM_TEXT", false),
    ITEM_SECTION_LABEL(Sheet.ITEMS, "SECTION_LABEL", true),
    ITEM_GROUP_LABEL(Sheet.ITEMS, "GROUP_LABEL", false),
    HEADER(Sheet.ITEMS, "HEADER", false),
    SUBHEADER(Sheet.ITEMS, "SUBHEADER", false),
    PARENT_ITEM(Sheet.ITEMS, "PARENT_ITEM", false),
    COLUMN_NUMBER(Sheet.ITEMS, "COLUMN_NUMBER", false),
    ITEM_PAGE_NUMBER(Sheet.ITEMS, "PAGE_NUMBER", false),
    QUESTION_NUMBER(Sheet.ITEMS, "QUESTION_NUMBER", false),
    RESPONSE_TYPE(Sheet.ITEMS, "RESPONSE_TYPE", true),
    RESPONSE_LABEL(Sheet.ITEMS, "RESPONSE_LABEL", false),
    RESPONSE_OPTIONS_TEXT(Sheet.ITEMS, "RESPONSE_OPTIONS_TEXT", false),
    RESPONSE_VALUES_OR_CALCULATIONS(Sheet.ITEMS, "RESPONSE_VALUES_OR_CALCULATIONS", false),
    RESPONSE_LAYOUT(Sheet.ITEMS, "RESPONSE_LAYOUT", false),
    DEFAULT_VALUE(Sheet.ITEMS, "DEFAULT_VALUE", false),
    DATA_TYPE(Sheet.ITEMS, "DATA_TYPE", true),
    WIDTH_DECIMAL(Sheet.ITEMS, "WIDTH_DECIMAL", false),
    VALIDATION(Sheet.ITEMS, "VALIDATION", false),
    VALIDATION_ERROR_MESSAGE(Sheet.ITEMS, "VALIDATION_ERROR_MESSAGE", false),
    PHI(Sheet.ITEMS, "PHI", false),
    REQUIRED(Sheet.ITEMS, "REQUIRED", false),
    ITEM_DISPLAY_STATUS(Sheet.ITEMS, "ITEM_DISPLAY_STATUS", false),
    SIMPLE_CONDITIONAL_DISPLAY(Sheet.ITEMS, "SIMPLE_CONDITIONAL_DISPLAY", false);

    private final Sheet sheet;
    private final String header;
    private final boolean valueRequired;
    private final List<String> aliases;

    Column(Sheet sheet, String header, boolean valueRequired, String... aliases) {
        this.sheet = sheet;
        this.header = header;
        this.valueRequired = valueRequired;
        this.aliases = List.of(aliases);
    }

    public Sheet sheet() {
        return sheet;
    }

    /** The template header, without the asterisk. */
    public String header() {
        return header;
    }

    /** Whether OpenClinica requires a value (the template marks the header with an asterisk). */
    public boolean valueRequired() {
        return valueRequired;
    }

    /** The column of {@code sheet} with this header (asterisk, case and surrounding space ignored). */
    public static Optional<Column> forHeader(Sheet sheet, String rawHeader) {
        String h = normalise(rawHeader);
        for (Column c : values()) {
            if (c.sheet == sheet && (c.header.equals(h) || c.aliases.contains(h))) {
                return Optional.of(c);
            }
        }
        return Optional.empty();
    }

    /** The columns of one sheet, in template order. */
    public static List<Column> of(Sheet sheet) {
        return java.util.Arrays.stream(values()).filter(c -> c.sheet == sheet).toList();
    }

    static String normalise(String rawHeader) {
        String h = rawHeader == null ? "" : rawHeader.strip();
        while (h.endsWith("*")) {
            h = h.substring(0, h.length() - 1).strip();
        }
        return h.toUpperCase(Locale.ROOT);
    }
}
