package uk.ac.ox.formrepo.repository;

import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.UUID;

/**
 * The persistent identity of a form design (Chapter 4: identity independent of name and version;
 * rule U14). A name-based UUID (RFC 4122 version 3) of the source platform, the authority
 * and the platform's own key for the design. It stays the same across imports and Mauro versions,
 * so a later import of the same design is recognised.
 *
 * <p>The key is {@code formrepo-design|<platform>|<authority>|<part>|...}; each part is trimmed and
 * must not be blank. Callers normalise case where their platform is case-insensitive (host names).
 */
public final class DesignIdentity {

    private DesignIdentity() {
    }

    /**
     * @param platform  the source platform, e.g. {@code REDCap}
     * @param authority the authority of the collection (Chapter 4)
     * @param key       the platform's identifying parts, most general first
     */
    public static String designId(String platform, String authority, List<String> key) {
        StringBuilder sb = new StringBuilder("formrepo-design|").append(norm(platform)).append('|').append(norm(authority));
        if (key.isEmpty()) {
            throw new IllegalArgumentException("a design identity needs at least one source key part");
        }
        for (String part : key) {
            sb.append('|').append(norm(part));
        }
        return UUID.nameUUIDFromBytes(sb.toString().getBytes(StandardCharsets.UTF_8)).toString();
    }

    private static String norm(String s) {
        if (s == null || s.isBlank()) {
            throw new IllegalArgumentException("every part of a design identity is required");
        }
        return s.strip();
    }
}
