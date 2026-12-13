package uk.ac.ox.formrepo.formlang.validation;

/**
 * One validation finding.
 *
 * @param rule     the rule that was broken
 * @param location where in the form, e.g. {@code enrolment / Demographics / age}
 * @param message  a plain-language explanation for a clinical research data manager
 */
public record Finding(Rule rule, String location, String message) {

    public Severity severity() {
        return rule.severity();
    }

    @Override
    public String toString() {
        return rule.severity() + " " + rule.code() + " at " + location + ": " + message;
    }
}
