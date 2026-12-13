package uk.ac.ox.formrepo.formlang.model;

import java.util.Objects;

/**
 * A Chapter 3 {@code EnumItem}: one value of an {@link Enumeration}.
 *
 * <p>Chapter 3 gives the item an optional {@code text}. The {@code code} is the value recorded
 * when the item is selected (Chapter 3 Figure 11: {@code 1 = Yes; 0 = No}); it identifies the item
 * within its enumeration. Items in different enumerations are different values even if their codes
 * and texts are equal (Chapter 4).
 */
public record EnumItem(String code, Text text) {
    public EnumItem {
        Objects.requireNonNull(code, "code");
    }

    public static EnumItem of(String code, String text) {
        return new EnumItem(code, Text.of(text));
    }
}
