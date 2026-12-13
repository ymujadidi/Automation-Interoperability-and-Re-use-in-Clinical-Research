package uk.ac.ox.formrepo.redcap.source;

import java.util.ArrayList;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Finds REDCap action tags ({@code @HIDDEN}, {@code @IF(...)}, {@code @DEFAULT='x'}, ...) in a field
 * annotation. Only the tag names are extracted, in order of appearance; the annotation itself is
 * always kept verbatim elsewhere, because arguments may span lines and nest.
 */
public final class ActionTags {

    // A tag is '@' followed by upper-case letters, digits, '-' or '_', not preceded by a word
    // character (so e-mail addresses in free-text annotations are not mistaken for tags).
    private static final Pattern TAG = Pattern.compile("(?<![\\w.])@([A-Z][A-Z0-9_-]*)");

    private ActionTags() {
    }

    public static List<String> names(String annotation) {
        List<String> out = new ArrayList<>();
        if (annotation == null) {
            return out;
        }
        Matcher m = TAG.matcher(annotation);
        while (m.find()) {
            out.add("@" + m.group(1));
        }
        return out;
    }
}
