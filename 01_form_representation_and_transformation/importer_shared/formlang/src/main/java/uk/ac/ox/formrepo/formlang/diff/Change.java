package uk.ac.ox.formrepo.formlang.diff;

/**
 * One difference between two versions of a form design.
 *
 * @param type      added, removed or modified
 * @param element   the kind of element that changed
 * @param location  where, e.g. {@code Demographics / age}
 * @param attribute for {@link ChangeType#MODIFIED}: which attribute changed, else {@code null}
 * @param before    the previous value (as text), or {@code null}
 * @param after     the new value (as text), or {@code null}
 */
public record Change(ChangeType type, ElementKind element, String location, String attribute,
        String before, String after) {

    public enum ChangeType { ADDED, REMOVED, MODIFIED }

    public enum ElementKind { FORM, SECTION, QUESTION, ENUMERATION, ENUM_ITEM }

    @Override
    public String toString() {
        String s = type + " " + element + " " + location;
        if (attribute != null) {
            s += " [" + attribute + "] " + before + " -> " + after;
        }
        return s;
    }
}
