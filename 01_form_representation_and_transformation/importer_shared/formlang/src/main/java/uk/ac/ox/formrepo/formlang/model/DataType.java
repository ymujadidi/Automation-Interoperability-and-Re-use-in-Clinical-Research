package uk.ac.ox.formrepo.formlang.model;

import java.util.Objects;

/**
 * A Chapter 3 {@code DataType} value space. Data types are "defined elsewhere in the
 * infrastructure"; within a form design they are referenced by name, e.g. {@code integer}.
 */
public record DataType(Name name) implements ValueSpace {
    public DataType {
        Objects.requireNonNull(name, "name");
    }

    public static DataType of(String name) {
        return new DataType(Name.of(name));
    }

    @Override
    public String kind() {
        return "DataType";
    }
}
