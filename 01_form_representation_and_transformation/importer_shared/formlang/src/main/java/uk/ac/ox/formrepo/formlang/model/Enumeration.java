package uk.ac.ox.formrepo.formlang.model;

import java.util.List;
import java.util.Objects;

/**
 * A Chapter 3 {@code Enumeration} value space. An enumeration is composed by a form and may be
 * shared by any of that form's questions, but by no question of another form.
 *
 * @param name  the identifier of the enumeration within its form, e.g. {@code E.YESNO}
 * @param text  optional textual content
 * @param items the items, in their source order
 */
public record Enumeration(Name name, Text text, List<EnumItem> items) implements ValueSpace {
    public Enumeration {
        Objects.requireNonNull(name, "name");
        items = items == null ? List.of() : List.copyOf(items);
    }

    public static Enumeration of(String name, EnumItem... items) {
        return new Enumeration(Name.of(name), null, List.of(items));
    }

    @Override
    public String kind() {
        return "Enumeration";
    }
}
