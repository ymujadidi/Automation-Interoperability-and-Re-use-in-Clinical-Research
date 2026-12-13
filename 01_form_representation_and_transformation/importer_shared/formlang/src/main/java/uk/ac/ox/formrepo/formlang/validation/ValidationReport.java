package uk.ac.ox.formrepo.formlang.validation;

import java.util.List;

/** The result of validating one form design. */
public record ValidationReport(List<Finding> findings) {

    public ValidationReport {
        findings = List.copyOf(findings);
    }

    /** True if the design is a valid Chapter 3 form design (warnings are allowed). */
    public boolean isValid() {
        return errors().isEmpty();
    }

    public List<Finding> errors() {
        return findings.stream().filter(f -> f.severity() == Severity.ERROR).toList();
    }

    public List<Finding> warnings() {
        return findings.stream().filter(f -> f.severity() == Severity.WARNING).toList();
    }

    public boolean has(Rule rule) {
        return findings.stream().anyMatch(f -> f.rule() == rule);
    }
}
