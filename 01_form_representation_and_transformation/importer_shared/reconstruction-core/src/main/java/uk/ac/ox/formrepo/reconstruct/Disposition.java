package uk.ac.ox.formrepo.reconstruct;

/** What a source element (a REDCap field, an OpenClinica item) became in the form language. */
public enum Disposition {
    /** A Chapter 3 Question. */
    QUESTION,
    /** Not a Chapter 3 Question; preserved as source metadata only (e.g. a calculated or descriptive field). */
    NOT_REPRESENTED
}
