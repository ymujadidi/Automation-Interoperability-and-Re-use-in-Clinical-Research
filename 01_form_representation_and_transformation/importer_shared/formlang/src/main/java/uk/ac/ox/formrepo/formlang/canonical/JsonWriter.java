package uk.ac.ox.formrepo.formlang.canonical;

/**
 * A minimal compact JSON writer with fully specified output (no whitespace; strings escaped per
 * RFC 8259, with control characters as {@code \}{@code uXXXX} and all other characters as
 * themselves). Kept inside the module so that the form language has no third-party dependencies.
 */
final class JsonWriter {

    private final StringBuilder sb = new StringBuilder();
    /** Whether a comma is needed before the next element at the current nesting level. */
    private boolean needComma;

    JsonWriter beginObject() {
        separate();
        sb.append('{');
        needComma = false;
        return this;
    }

    JsonWriter endObject() {
        sb.append('}');
        needComma = true;
        return this;
    }

    JsonWriter beginArray() {
        separate();
        sb.append('[');
        needComma = false;
        return this;
    }

    JsonWriter endArray() {
        sb.append(']');
        needComma = true;
        return this;
    }

    JsonWriter key(String key) {
        separate();
        string(key);
        sb.append(':');
        needComma = false;
        return this;
    }

    JsonWriter value(String value) {
        separate();
        if (value == null) {
            sb.append("null");
        } else {
            string(value);
        }
        needComma = true;
        return this;
    }

    JsonWriter nullValue() {
        return value(null);
    }

    private void separate() {
        if (needComma) {
            sb.append(',');
        }
    }

    private void string(String s) {
        sb.append('"');
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '"' -> sb.append("\\\"");
                case '\\' -> sb.append("\\\\");
                case '\n' -> sb.append("\\n");
                case '\r' -> sb.append("\\r");
                case '\t' -> sb.append("\\t");
                case '\b' -> sb.append("\\b");
                case '\f' -> sb.append("\\f");
                default -> {
                    if (c < 0x20) {
                        sb.append(String.format("\\u%04x", (int) c));
                    } else {
                        sb.append(c);
                    }
                }
            }
        }
        sb.append('"');
    }

    @Override
    public String toString() {
        return sb.toString();
    }
}
