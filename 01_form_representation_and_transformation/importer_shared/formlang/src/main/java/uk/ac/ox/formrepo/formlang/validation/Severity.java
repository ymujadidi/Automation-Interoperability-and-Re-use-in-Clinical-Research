package uk.ac.ox.formrepo.formlang.validation;

/** How serious a validation finding is. */
public enum Severity {
    /** The design is not a valid Chapter 3 form design; it must not be registered. */
    ERROR,
    /** The design is valid but something needs a person's attention. */
    WARNING
}
