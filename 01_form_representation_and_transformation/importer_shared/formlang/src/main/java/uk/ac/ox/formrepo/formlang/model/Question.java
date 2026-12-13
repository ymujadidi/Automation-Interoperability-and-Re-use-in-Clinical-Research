package uk.ac.ox.formrepo.formlang.model;

import uk.ac.ox.formrepo.formlang.constraint.Constraint;

/**
 * A Chapter 3 {@code Question}: a model with a mandatory multiplicity, optional units and exactly
 * one value space. Every question belongs to exactly one section.
 */
public record Question(
        Name name,
        Text text,
        Constraint constraint,
        Multiplicity multiplicity,
        Units units,
        ValueSpace valueSpace) implements Model {
}
