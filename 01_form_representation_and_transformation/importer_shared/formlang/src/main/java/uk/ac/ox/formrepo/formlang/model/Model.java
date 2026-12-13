package uk.ac.ox.formrepo.formlang.model;

import uk.ac.ox.formrepo.formlang.constraint.Constraint;

/**
 * The abstract Chapter 3 class {@code Model}, the superclass of {@link Form}, {@link Section} and
 * {@link Question}.
 */
public sealed interface Model permits Form, Section, Question {

    /** Mandatory ({@code [1..1]}); may be {@code null} only in an invalid reconstruction. */
    Name name();

    /** Optional ({@code [0..1]}). */
    Text text();

    /** Optional ({@code [0..1]}). */
    Constraint constraint();

    /** The Chapter 3 class name: {@code Form}, {@code Section} or {@code Question}. */
    default String modelKind() {
        return getClass().getSimpleName();
    }
}
