package uk.ac.ox.formrepo.redcap.source;

import java.util.Optional;

/** The REDCap field types listed in thesis Chapter 3 ({@code FieldType ::= text | notes | ...}). */
public enum FieldType {
    TEXT("text"), NOTES("notes"), RADIO("radio"), CHECKBOX("checkbox"), DROPDOWN("dropdown"),
    CALC("calc"), FILE("file"), SLIDER("slider"), YESNO("yesno"), TRUEFALSE("truefalse"),
    DESCRIPTIVE("descriptive"), SQL("sql");

    private final String code;

    FieldType(String code) {
        this.code = code;
    }

    public String code() {
        return code;
    }

    /** The type for a source value, or empty if REDCap's value is not one of the known types. */
    public static Optional<FieldType> fromCode(String code) {
        for (FieldType t : values()) {
            if (t.code.equals(code)) {
                return Optional.of(t);
            }
        }
        return Optional.empty();
    }
}
