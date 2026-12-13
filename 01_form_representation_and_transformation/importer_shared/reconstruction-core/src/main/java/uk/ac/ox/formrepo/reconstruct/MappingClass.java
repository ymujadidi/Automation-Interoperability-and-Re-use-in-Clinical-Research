package uk.ac.ox.formrepo.reconstruct;

/** How a source property is carried into the independent form language. */
public enum MappingClass {
    /** Represented in the form language with the same meaning. */
    EXACT,
    /** Represented, but something of the source is not (e.g. formatting); the source is preserved. */
    APPROXIMATE,
    /** Not part of the form language; kept unchanged as source metadata (platform profile). */
    PRESERVED,
    /** Has a bearing on the meaning of the data but could not be represented; kept unchanged and reported. */
    UNSUPPORTED
}
