package uk.ac.ox.formrepo.redcap.reconstruct;

import uk.ac.ox.formrepo.reconstruct.MappingClass;
import java.util.EnumMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import uk.ac.ox.formrepo.formlang.model.EnumItem;
import uk.ac.ox.formrepo.formlang.model.Multiplicity;
import uk.ac.ox.formrepo.redcap.source.FieldType;

/**
 * The explicit mapping rules from REDCap to the independent form language. All translation
 * decisions that depend on a REDCap value are made here, by table lookup, so that they can be read,
 * tested and versioned in one place. Rules are cited by number
 * (redcap_importer/README.md).
 */
public final class Rules {

    /** Version of this rule set. Part of every reconstruction's provenance; change it with any rule. */
    public static final String TRANSFORMATION_VERSION = "redcap-formlang/2";

    // Version history:
    //   1  first rule set.
    //   2  a response option with an empty label has no text (Chapter 3 EnumItem.text[0..1]),
    //      instead of an empty text, which Mauro cannot distinguish from no text.

    private Rules() {
    }

    // ---- Field types (Chapter 3 questionFieldTypes; U1, U4) --------------------------------------

    /** How the value space of a question is obtained. */
    public enum ValueSpaceSource {
        /** From the choices column. */
        CHOICES,
        /** A fixed enumeration that REDCap applies implicitly (yesno, truefalse). */
        IMPLICIT_ENUMERATION,
        /** A data type from the validation table (text). */
        VALIDATION,
        /** A fixed data type. */
        FIXED_DATATYPE
    }

    /**
     * @param question     whether the field type is in Chapter 3's {@code questionFieldTypes}
     * @param source       where the value space comes from (questions only)
     * @param fixed        the fixed data type or implicit items, when applicable
     * @param multiplicity question multiplicity (U4)
     * @param note         explanation used in reports
     */
    public record FieldTypeRule(boolean question, ValueSpaceSource source, String fixedDataType,
            List<EnumItem> implicitItems, Multiplicity multiplicity, String note) {
    }

    private static final Map<FieldType, FieldTypeRule> FIELD_TYPES = new EnumMap<>(FieldType.class);

    static {
        FIELD_TYPES.put(FieldType.TEXT, new FieldTypeRule(true, ValueSpaceSource.VALIDATION, null, null,
                Multiplicity.ZERO_OR_ONE, "free-text entry; data type from the validation type"));
        FIELD_TYPES.put(FieldType.NOTES, new FieldTypeRule(true, ValueSpaceSource.FIXED_DATATYPE, "text", null,
                Multiplicity.ZERO_OR_ONE, "long free text"));
        FIELD_TYPES.put(FieldType.RADIO, new FieldTypeRule(true, ValueSpaceSource.CHOICES, null, null,
                Multiplicity.ZERO_OR_ONE, "single choice"));
        FIELD_TYPES.put(FieldType.DROPDOWN, new FieldTypeRule(true, ValueSpaceSource.CHOICES, null, null,
                Multiplicity.ZERO_OR_ONE, "single choice"));
        FIELD_TYPES.put(FieldType.CHECKBOX, new FieldTypeRule(true, ValueSpaceSource.CHOICES, null, null,
                Multiplicity.ZERO_OR_MORE, "multiple choice: any number of options may be selected (U4)"));
        FIELD_TYPES.put(FieldType.YESNO, new FieldTypeRule(true, ValueSpaceSource.IMPLICIT_ENUMERATION, null,
                List.of(EnumItem.of("1", "Yes"), EnumItem.of("0", "No")),
                Multiplicity.ZERO_OR_ONE, "REDCap yes/no: codes 1 = Yes, 0 = No (fixed by REDCap)"));
        FIELD_TYPES.put(FieldType.TRUEFALSE, new FieldTypeRule(true, ValueSpaceSource.IMPLICIT_ENUMERATION, null,
                List.of(EnumItem.of("1", "True"), EnumItem.of("0", "False")),
                Multiplicity.ZERO_OR_ONE, "REDCap true/false: codes 1 = True, 0 = False (fixed by REDCap)"));
        FIELD_TYPES.put(FieldType.FILE, new FieldTypeRule(true, ValueSpaceSource.FIXED_DATATYPE, "file", null,
                Multiplicity.ZERO_OR_ONE, "file upload"));
        FIELD_TYPES.put(FieldType.CALC, new FieldTypeRule(false, null, null, null, null,
                "calculated field: a value derived by REDCap, not a question (Chapter 3 questionFieldTypes; U1)"));
        FIELD_TYPES.put(FieldType.SLIDER, new FieldTypeRule(false, null, null, null, null,
                "slider: not in Chapter 3 questionFieldTypes (U1), although it collects a value"));
        FIELD_TYPES.put(FieldType.DESCRIPTIVE, new FieldTypeRule(false, null, null, null, null,
                "descriptive text displayed on the form: not a question (U1)"));
        FIELD_TYPES.put(FieldType.SQL, new FieldTypeRule(false, null, null, null, null,
                "dynamic SQL field: options come from a database query; not in Chapter 3 questionFieldTypes (U1)"));
    }

    public static FieldTypeRule fieldType(FieldType type) {
        return FIELD_TYPES.get(type);
    }

    // ---- Validation types → data types (U8) ----------------------------------------------------

    /**
     * @param dataType the canonical data type name
     * @param mapping  exact or approximate (approximate when a format check is not representable)
     * @param numeric  whether numeric minimum/maximum bounds can be expressed as a range constraint
     * @param note     explanation, or {@code null}
     */
    public record DataTypeRule(String dataType, MappingClass mapping, boolean numeric, String note) {
    }

    private static final Pattern NUMBER_DP = Pattern.compile("number_(\\d)dp(_comma_decimal)?");

    /**
     * The data type for a text field's validation type. An unknown validation type (for example a
     * site-specific one) gives {@code string} with {@link MappingClass#UNSUPPORTED}: the check it
     * performs is not known, so it is preserved and reported, never guessed.
     */
    public static DataTypeRule validation(String validationType) {
        String v = validationType == null ? "" : validationType.strip();
        Matcher dp = NUMBER_DP.matcher(v);
        if (dp.matches()) {
            boolean comma = dp.group(2) != null;
            return new DataTypeRule("decimal(" + dp.group(1) + ")", comma ? MappingClass.APPROXIMATE : MappingClass.EXACT,
                    true, comma ? "entered with a comma as decimal separator" : null);
        }
        switch (v) {
            case "":
                return new DataTypeRule("string", MappingClass.EXACT, false, null);
            case "integer":
                return new DataTypeRule("integer", MappingClass.EXACT, true, null);
            case "number":
                return new DataTypeRule("decimal", MappingClass.EXACT, true, null);
            case "number_comma_decimal":
                return new DataTypeRule("decimal", MappingClass.APPROXIMATE, true, "entered with a comma as decimal separator");
            case "date_dmy":
            case "date_mdy":
            case "date_ymd":
                return new DataTypeRule("date", MappingClass.EXACT, false, "display order " + v.substring(5).toUpperCase()
                        + " is presentation only");
            case "datetime_dmy":
            case "datetime_mdy":
            case "datetime_ymd":
                return new DataTypeRule("datetime", MappingClass.EXACT, false, "display order is presentation only");
            case "datetime_seconds_dmy":
            case "datetime_seconds_mdy":
            case "datetime_seconds_ymd":
                return new DataTypeRule("datetime", MappingClass.APPROXIMATE, false, "recorded to the second; precision not represented");
            case "time":
                return new DataTypeRule("time", MappingClass.EXACT, false, "hours and minutes");
            case "time_hh_mm_ss":
                return new DataTypeRule("time", MappingClass.APPROXIMATE, false, "recorded to the second; precision not represented");
            case "time_mm_ss":
                return new DataTypeRule("string", MappingClass.APPROXIMATE, false, "minutes and seconds (MM:SS); no matching data type");
            case "email":
                return new DataTypeRule("email", MappingClass.EXACT, false, null);
            case "alpha_only":
            case "phone":
            case "phone_australia":
            case "zipcode":
            case "postalcode_australia":
            case "postalcode_canada":
            case "postalcode_french":
            case "postalcode_germany":
            case "ssn":
            case "vmrn":
            case "mrn_10d":
            case "mrn_generic":
                return new DataTypeRule("string", MappingClass.APPROXIMATE, false,
                        "REDCap format check '" + v + "' is not represented; preserved");
            default:
                return new DataTypeRule("string", MappingClass.UNSUPPORTED, false,
                        "validation type '" + v + "' is not a standard REDCap type; the check it performs is unknown");
        }
    }

    /** Whether a REDCap validation type is understood by {@link #validation}. */
    public static boolean isKnownValidation(String validationType) {
        return validation(validationType).mapping() != MappingClass.UNSUPPORTED;
    }

    // ---- Naming (U3, U13) -----------------------------------------------------------------------

    /** U3: the introduced section holding the fields before the first section header. */
    public static String introducedSectionName(String formName) {
        return formName + "_section0";
    }

    /** U13: an enumeration is named after the first question (in source order) that uses it. */
    public static String enumerationName(String firstFieldName) {
        return "E." + firstFieldName;
    }

    // ---- Bounds --------------------------------------------------------------------------------

    private static final Pattern NUMBER = Pattern.compile("-?\\d+(\\.\\d+)?");

    /** A minimum/maximum written as a plain number, or empty (e.g. {@code today}, piping, a date). */
    public static Optional<String> numericBound(String raw) {
        String s = raw == null ? "" : raw.strip();
        return NUMBER.matcher(s).matches() ? Optional.of(s) : Optional.empty();
    }

    // ---- Action tags (U22) ---------------------------------------------------------------------

    /** What an action tag can affect. All annotations are preserved verbatim whatever the category. */
    public enum TagEffect {
        /** Display, entry or export behaviour only; the data collected has the same meaning. */
        PRESENTATION,
        /** Restricts or alters the admissible answers (not represented in the value space or constraint). */
        ANSWERS,
        /** Sets or derives a value automatically. */
        DERIVED_VALUE,
        /** Makes other tags conditional ({@code @IF}); its effect is that of the tags it contains. */
        CONDITIONAL,
        /** Not in this table: effect unknown. */
        UNKNOWN
    }

    private static final Map<String, TagEffect> TAGS = Map.ofEntries(
            Map.entry("@HIDDEN", TagEffect.PRESENTATION), Map.entry("@HIDDEN-FORM", TagEffect.PRESENTATION),
            Map.entry("@HIDDEN-SURVEY", TagEffect.PRESENTATION), Map.entry("@HIDDEN-APP", TagEffect.PRESENTATION),
            Map.entry("@HIDDEN-PDF", TagEffect.PRESENTATION), Map.entry("@READONLY", TagEffect.PRESENTATION),
            Map.entry("@READONLY-FORM", TagEffect.PRESENTATION), Map.entry("@READONLY-SURVEY", TagEffect.PRESENTATION),
            Map.entry("@HIDEBUTTON", TagEffect.PRESENTATION), Map.entry("@NOMISSING", TagEffect.PRESENTATION),
            Map.entry("@PLACEHOLDER", TagEffect.PRESENTATION), Map.entry("@INLINE", TagEffect.PRESENTATION),
            Map.entry("@RANDOMORDER", TagEffect.PRESENTATION), Map.entry("@WORDLIMIT", TagEffect.ANSWERS),
            Map.entry("@CHARLIMIT", TagEffect.ANSWERS), Map.entry("@HIDECHOICE", TagEffect.ANSWERS),
            Map.entry("@SHOWCHOICE", TagEffect.ANSWERS), Map.entry("@NONEOFTHEABOVE", TagEffect.ANSWERS),
            Map.entry("@MAXCHOICE", TagEffect.ANSWERS), Map.entry("@MAXCHECKED", TagEffect.ANSWERS),
            Map.entry("@NOTFUTURE", TagEffect.ANSWERS), Map.entry("@FORCE-MINMAX", TagEffect.ANSWERS),
            Map.entry("@SETVALUE", TagEffect.DERIVED_VALUE), Map.entry("@DEFAULT", TagEffect.DERIVED_VALUE),
            Map.entry("@CALCTEXT", TagEffect.DERIVED_VALUE), Map.entry("@CALCDATE", TagEffect.DERIVED_VALUE),
            Map.entry("@NOW", TagEffect.DERIVED_VALUE), Map.entry("@NOW-SERVER", TagEffect.DERIVED_VALUE),
            Map.entry("@NOW-UTC", TagEffect.DERIVED_VALUE), Map.entry("@TODAY", TagEffect.DERIVED_VALUE),
            Map.entry("@TODAY-SERVER", TagEffect.DERIVED_VALUE), Map.entry("@TODAY-UTC", TagEffect.DERIVED_VALUE),
            Map.entry("@USERNAME", TagEffect.DERIVED_VALUE), Map.entry("@PREFILL", TagEffect.DERIVED_VALUE),
            Map.entry("@IF", TagEffect.CONDITIONAL));

    /**
     * The effect of an action tag. Tags from external modules (e.g. {@code @QA-CHECK},
     * {@code @INSTANCETABLE}, {@code @MEDDRA}) are not in the table and are {@link TagEffect#UNKNOWN}.
     */
    public static TagEffect tagEffect(String tag) {
        return TAGS.getOrDefault(tag, TagEffect.UNKNOWN);
    }
}
