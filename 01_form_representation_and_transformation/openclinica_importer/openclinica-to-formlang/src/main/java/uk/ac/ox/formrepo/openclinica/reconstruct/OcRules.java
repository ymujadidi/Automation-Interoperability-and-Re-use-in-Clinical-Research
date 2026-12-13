package uk.ac.ox.formrepo.openclinica.reconstruct;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import uk.ac.ox.formrepo.formlang.model.Multiplicity;
import uk.ac.ox.formrepo.reconstruct.MappingClass;

/**
 * The explicit mapping rules from an OpenClinica 3 CRF template to the independent form language.
 * Every translation decision that depends on an OpenClinica value is made here, by table lookup, so
 * that it can be read, tested and versioned in one place. Rules are cited
 * by number (openclinica_importer/README.md: O1–O10).
 */
public final class OcRules {

    /** Version of this rule set. Part of every reconstruction's provenance; change it with any rule. */
    public static final String TRANSFORMATION_VERSION = "openclinica3-formlang/1";

    private OcRules() {
    }

    // ---- Response types (O4, O3) -----------------------------------------------------------------

    /** Where a question's value space comes from. */
    public enum ValueSpaceSource {
        /** RESPONSE_OPTIONS_TEXT / RESPONSE_VALUES_OR_CALCULATIONS, shared by RESPONSE_LABEL. */
        OPTIONS,
        /** The DATA_TYPE column. */
        DATA_TYPE,
        /** A fixed data type. */
        FIXED_DATATYPE
    }

    /**
     * @param question     whether an item of this response type is a Chapter 3 Question (O4)
     * @param source       where its value space comes from (questions only)
     * @param fixed        the fixed data type, when applicable
     * @param longText     whether a string answer is long text (textarea)
     * @param multiplicity question multiplicity outside a repeating group
     * @param note         explanation used in reports
     */
    public record ResponseTypeRule(boolean question, ValueSpaceSource source, String fixed, boolean longText,
            Multiplicity multiplicity, String note) {
    }

    private static final Map<String, ResponseTypeRule> RESPONSE_TYPES = Map.ofEntries(
            Map.entry("text", new ResponseTypeRule(true, ValueSpaceSource.DATA_TYPE, null, false, Multiplicity.ZERO_OR_ONE,
                    "single-line entry; data type from DATA_TYPE")),
            Map.entry("textarea", new ResponseTypeRule(true, ValueSpaceSource.DATA_TYPE, null, true, Multiplicity.ZERO_OR_ONE,
                    "multi-line entry; data type from DATA_TYPE")),
            Map.entry("single-select", new ResponseTypeRule(true, ValueSpaceSource.OPTIONS, null, false, Multiplicity.ZERO_OR_ONE,
                    "single choice (drop-down list)")),
            Map.entry("radio", new ResponseTypeRule(true, ValueSpaceSource.OPTIONS, null, false, Multiplicity.ZERO_OR_ONE,
                    "single choice")),
            Map.entry("multi-select", new ResponseTypeRule(true, ValueSpaceSource.OPTIONS, null, false, Multiplicity.ZERO_OR_MORE,
                    "multiple choice: any number of options may be selected")),
            Map.entry("checkbox", new ResponseTypeRule(true, ValueSpaceSource.OPTIONS, null, false, Multiplicity.ZERO_OR_MORE,
                    "multiple choice: any number of options may be selected")),
            Map.entry("file", new ResponseTypeRule(true, ValueSpaceSource.FIXED_DATATYPE, "file", false, Multiplicity.ZERO_OR_ONE,
                    "file upload")),
            Map.entry("calculation", new ResponseTypeRule(false, null, null, false, null,
                    "calculated item: a value derived by OpenClinica from other items, not a question (O4, as REDCap U1)")),
            Map.entry("group-calculation", new ResponseTypeRule(false, null, null, false, null,
                    "group calculation: a value derived from a column of a repeating group, not a question (O4)")),
            Map.entry("instant-calculation", new ResponseTypeRule(false, null, null, false, null,
                    "instant calculation: a value filled in automatically when another item changes, not a question (O4)")));

    /** The rule for a RESPONSE_TYPE value (case and the separator between words ignored). */
    public static Optional<ResponseTypeRule> responseType(String raw) {
        return Optional.ofNullable(RESPONSE_TYPES.get(normaliseResponseType(raw)));
    }

    static String normaliseResponseType(String raw) {
        return raw == null ? "" : raw.strip().toLowerCase(Locale.ROOT).replaceAll("[\\s_]+", "-");
    }

    // ---- Data types (O5) -------------------------------------------------------------------------

    /**
     * @param dataType the canonical data type name (the same names as the REDCap rules use)
     * @param mapping  exact, or approximate when something the type admits is not represented
     * @param numeric  whether VALIDATION bounds can be expressed as a range constraint
     * @param note     explanation, or {@code null}
     */
    public record DataTypeRule(String dataType, MappingClass mapping, boolean numeric, String note) {
    }

    /** The data type for a DATA_TYPE value; {@code longText} for a textarea. Unknown: string, unsupported. */
    public static DataTypeRule dataType(String raw, boolean longText) {
        String v = raw == null ? "" : raw.strip().toUpperCase(Locale.ROOT);
        return switch (v) {
            case "ST" -> new DataTypeRule(longText ? "text" : "string", MappingClass.EXACT, false, null);
            case "INT" -> new DataTypeRule("integer", MappingClass.EXACT, true, null);
            case "REAL" -> new DataTypeRule("decimal", MappingClass.EXACT, true, null);
            case "DATE" -> new DataTypeRule("date", MappingClass.EXACT, false, "entered as DD-MMM-YYYY; the display format is presentation only");
            case "PDATE" -> new DataTypeRule("date", MappingClass.APPROXIMATE, false,
                    "partial dates (month and year, or year only) are also accepted; partiality is not represented");
            case "FILE" -> new DataTypeRule("file", MappingClass.EXACT, false, null);
            default -> new DataTypeRule("string", MappingClass.UNSUPPORTED, false,
                    "'" + raw + "' is not an OpenClinica 3 data type (ST, INT, REAL, DATE, PDATE, FILE)");
        };
    }

    /** Whether a response code conforms to the item's DATA_TYPE (INT: integer; REAL: number). */
    public static boolean codeConforms(String code, String dataType) {
        String t = dataType == null ? "" : dataType.strip().toUpperCase(Locale.ROOT);
        return switch (t) {
            case "INT" -> INTEGER.matcher(code).matches();
            case "REAL" -> NUMBER.matcher(code).matches();
            default -> true;
        };
    }

    // ---- Naming (O1, O8) -------------------------------------------------------------------------

    /**
     * O8, Chapter 3 {@code enumerations = ran(ocItemResponseLabel ; stringToEnumeration)}: the
     * enumeration is identified by its RESPONSE_LABEL and shared by every item that uses the label.
     */
    public static String enumerationName(String responseLabel) {
        return "E." + responseLabel.strip();
    }

    // ---- Response options ------------------------------------------------------------------------

    /**
     * Splits a comma-delimited RESPONSE_OPTIONS_TEXT or RESPONSE_VALUES_OR_CALCULATIONS. A comma
     * preceded by a backslash is part of the value (OpenClinica's escape); values are trimmed.
     */
    public static List<String> splitList(String raw) {
        List<String> out = new ArrayList<>();
        if (raw == null || raw.isBlank()) {
            return out;
        }
        StringBuilder cur = new StringBuilder();
        for (int i = 0; i < raw.length(); i++) {
            char c = raw.charAt(i);
            if (c == '\\' && i + 1 < raw.length() && raw.charAt(i + 1) == ',') {
                cur.append(',');
                i++;
            } else if (c == ',') {
                out.add(cur.toString().strip());
                cur.setLength(0);
            } else {
                cur.append(c);
            }
        }
        out.add(cur.toString().strip());
        return out;
    }

    // ---- Requiredness and display ----------------------------------------------------------------

    /** REQUIRED: {@code 1} is required; blank or {@code 0} is not; anything else is reported. */
    public static Optional<Boolean> required(String raw) {
        String v = raw == null ? "" : raw.strip();
        return switch (v) {
            case "1" -> Optional.of(true);
            case "", "0" -> Optional.of(false);
            default -> Optional.empty();
        };
    }

    /** ITEM_DISPLAY_STATUS / GROUP_DISPLAY_STATUS: SHOW (default) or HIDE; anything else is empty. */
    public static Optional<Boolean> hidden(String raw) {
        String v = raw == null ? "" : raw.strip().toUpperCase(Locale.ROOT);
        return switch (v) {
            case "", "SHOW" -> Optional.of(false);
            case "HIDE" -> Optional.of(true);
            default -> Optional.empty();
        };
    }

    /** GROUP_LAYOUT: GRID (a repeating table) or NON-REPEATING (blank); anything else is empty. */
    public static Optional<Boolean> grid(String raw) {
        String v = raw == null ? "" : raw.strip().toUpperCase(Locale.ROOT).replace('_', '-');
        return switch (v) {
            case "GRID" -> Optional.of(true);
            case "", "NON-REPEATING" -> Optional.of(false);
            default -> Optional.empty();
        };
    }

    /**
     * A SIMPLE_CONDITIONAL_DISPLAY value: {@code ITEM_NAME, RESPONSE_VALUE, Message}. The message may
     * itself contain commas.
     */
    public record SimpleConditionalDisplay(String item, String value, String message) {
    }

    public static Optional<SimpleConditionalDisplay> simpleConditionalDisplay(String raw) {
        if (raw == null || raw.isBlank()) {
            return Optional.empty();
        }
        String[] parts = raw.split(",", 3);
        if (parts.length < 2 || parts[0].isBlank() || parts[1].isBlank()) {
            return Optional.empty();
        }
        return Optional.of(new SimpleConditionalDisplay(parts[0].strip(), parts[1].strip(),
                parts.length > 2 ? parts[2].strip() : ""));
    }

    // ---- Validation (O6) -------------------------------------------------------------------------

    /** A parsed VALIDATION expression: {@code func: name(args)} or {@code regexp: /pattern/}. */
    public record Validation(String kind, String function, List<String> args) {
    }

    private static final Pattern FUNC = Pattern.compile("(?is)\\s*func\\s*:\\s*([a-z]+)\\s*\\((.*)\\)\\s*");
    private static final Pattern REGEXP = Pattern.compile("(?is)\\s*regexp\\s*:.*");
    private static final Pattern NUMBER = Pattern.compile("-?\\d+(\\.\\d+)?");
    private static final Pattern INTEGER = Pattern.compile("-?\\d+");

    public static Validation validation(String raw) {
        Matcher m = FUNC.matcher(raw == null ? "" : raw);
        if (m.matches()) {
            List<String> args = new ArrayList<>();
            for (String a : m.group(2).split(",", -1)) {
                args.add(a.strip());
            }
            return new Validation("func", m.group(1).toLowerCase(Locale.ROOT), args);
        }
        if (REGEXP.matcher(raw == null ? "" : raw).matches()) {
            return new Validation("regexp", null, List.of());
        }
        return new Validation("other", null, List.of());
    }

    /** Whether a validation argument is a plain number (bounds must be). */
    public static boolean isNumber(String s) {
        return s != null && NUMBER.matcher(s.strip()).matches();
    }

    /** The {@code func:} functions OpenClinica 3 supports, with their number of arguments. */
    public static final Map<String, Integer> FUNCTIONS = Map.of(
            "range", 2, "gt", 1, "lt", 1, "gte", 1, "lte", 1, "eq", 1, "ne", 1);
}
