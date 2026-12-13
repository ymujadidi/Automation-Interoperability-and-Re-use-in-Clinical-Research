package uk.ac.ox.formrepo.formlang.model;

import java.util.Objects;

/** The Chapter 3 basic type {@code Units}: the optional units of a question, e.g. {@code °C}. */
public record Units(String value) {
    public Units {
        Objects.requireNonNull(value, "value");
    }

    public static Units of(String value) {
        return value == null ? null : new Units(value);
    }

    @Override
    public String toString() {
        return value;
    }
}
