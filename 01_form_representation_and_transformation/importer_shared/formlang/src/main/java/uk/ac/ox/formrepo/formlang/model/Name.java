package uk.ac.ox.formrepo.formlang.model;

import java.util.Objects;

/**
 * The Chapter 3 basic type {@code Name}: the mandatory name of a form, section or question.
 *
 * <p>A name is an identifier within the form design, not a display label. Whether a name is
 * acceptable (non-blank) is checked by the validator, so that it can be reported.
 */
public record Name(String value) implements Comparable<Name> {
    public Name {
        Objects.requireNonNull(value, "value");
    }

    public static Name of(String value) {
        return new Name(value);
    }

    public boolean isBlank() {
        return value.isBlank();
    }

    @Override
    public int compareTo(Name other) {
        return value.compareTo(other.value);
    }

    @Override
    public String toString() {
        return value;
    }
}
