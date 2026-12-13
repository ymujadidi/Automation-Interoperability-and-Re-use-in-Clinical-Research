package uk.ac.ox.formrepo.formlang.validation;

/**
 * The validation rules, each with a stable code. {@link #source()} says where the rule comes from:
 * a Chapter 3 invariant, or an implementation rule needed downstream (these are warnings only and
 * never make a Chapter 3 design invalid).
 */
public enum Rule {
    V1_NAME_REQUIRED("FL-V1", Severity.ERROR,
            "Chapter 3 Model.name [1..1]"),
    V2_SINGLE_OWNER("FL-V2", Severity.ERROR,
            "Chapter 3: a section is part of exactly one form or one section; a question of exactly one section; compositions are {unique}"),
    V5_VALUE_SPACE_REQUIRED("FL-V5", Severity.ERROR,
            "Chapter 3: each question has exactly one value space"),
    V6_ENUMERATION_IN_FORM("FL-V6", Severity.ERROR,
            "Chapter 3 Z schema Forms: enumerations used by a question belong to the question's form"),
    V6B_ENUMERATION_ID_UNIQUE("FL-V6b", Severity.ERROR,
            "Chapter 3: an enumeration is identified within its form, so two different enumerations cannot share an identifier"),
    V7_ENUM_ITEM_CODE("FL-V7", Severity.ERROR,
            "Chapter 3/4: an enumeration item is a value of exactly one enumeration and must be identifiable within it"),
    V8_MULTIPLICITY("FL-V8", Severity.ERROR,
            "Chapter 3 Question.multiplicity [1..1]"),
    V10_CONSTRAINT_PATH("FL-V10", Severity.ERROR,
            "Chapter 3 constraint grammar: a path names a response (question) within the form"),
    V11_SIBLING_NAMES("FL-V11", Severity.WARNING,
            "Implementation: sibling sections or questions with the same name cannot be told apart by name (Mauro also requires unique sibling labels)"),
    V12_EMPTY_ENUMERATION("FL-V12", Severity.WARNING,
            "Implementation: an enumeration with no items admits no responses"),
    V13_DUPLICATE_QUESTION_NAME("FL-V13", Severity.WARNING,
            "Implementation: question names are used in constraint paths; a repeated name makes an unqualified path ambiguous");

    private final String code;
    private final Severity severity;
    private final String source;

    Rule(String code, Severity severity, String source) {
        this.code = code;
        this.severity = severity;
        this.source = source;
    }

    public String code() {
        return code;
    }

    public Severity severity() {
        return severity;
    }

    public String source() {
        return source;
    }
}
