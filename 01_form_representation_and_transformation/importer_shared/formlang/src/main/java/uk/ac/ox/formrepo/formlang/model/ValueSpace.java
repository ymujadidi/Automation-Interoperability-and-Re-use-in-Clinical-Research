package uk.ac.ox.formrepo.formlang.model;

/**
 * The abstract Chapter 3 class {@code ValueSpace}: the possible values that may be collected
 * against a question. It is an {@link Enumeration} (defined within a form), a {@link DataType}
 * or a {@link Terminology} (both defined elsewhere in the infrastructure).
 *
 * <p>The same value space may be used by several questions (Chapter 3: the relationship between
 * value spaces and questions is the only one that is not functional).
 */
public sealed interface ValueSpace permits Enumeration, DataType, Terminology {

    /** The identifier by which the value space is referenced, e.g. {@code E.YESNO} or {@code integer}. */
    Name name();

    /** A short name of the kind, used in reports and the canonical form. */
    String kind();
}
