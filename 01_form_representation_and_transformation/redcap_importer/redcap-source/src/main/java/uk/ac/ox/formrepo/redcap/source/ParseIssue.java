package uk.ac.ox.formrepo.redcap.source;

/**
 * A problem found while reading a data dictionary.
 *
 * @param fatal   true if the dictionary cannot be used at all
 * @param line    1-based source line, or 0 if not tied to a line
 * @param message plain-language description
 */
public record ParseIssue(boolean fatal, int line, String message) {

    @Override
    public String toString() {
        return (fatal ? "ERROR" : "WARNING") + (line > 0 ? " line " + line : "") + ": " + message;
    }
}
