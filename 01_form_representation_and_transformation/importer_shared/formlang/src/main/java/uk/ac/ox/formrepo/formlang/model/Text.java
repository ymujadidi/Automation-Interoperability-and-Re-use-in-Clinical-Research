package uk.ac.ox.formrepo.formlang.model;

import java.util.Objects;

/**
 * The Chapter 3 basic type {@code Text}: optional textual content of a model, enumeration or
 * enumeration item (for example question wording, or the printed text of a response option).
 */
public record Text(String value) {
    public Text {
        Objects.requireNonNull(value, "value");
    }

    public static Text of(String value) {
        return value == null ? null : new Text(value);
    }

    @Override
    public String toString() {
        return value;
    }
}
