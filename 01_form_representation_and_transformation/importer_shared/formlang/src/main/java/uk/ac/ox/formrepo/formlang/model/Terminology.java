package uk.ac.ox.formrepo.formlang.model;

import java.util.Objects;

/**
 * A Chapter 3 {@code Terminology} value space, "defined elsewhere in the infrastructure" and
 * referenced by name within a form design.
 */
public record Terminology(Name name) implements ValueSpace {
    public Terminology {
        Objects.requireNonNull(name, "name");
    }

    public static Terminology of(String name) {
        return new Terminology(Name.of(name));
    }

    @Override
    public String kind() {
        return "Terminology";
    }
}
