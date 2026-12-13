package uk.ac.ox.formrepo.reconstruct;

/**
 * A reconstruction issue, written for a clinical research data manager.
 *
 * @param severity  how serious it is
 * @param code      a stable code, e.g. {@code RC-LOGIC-UNSUPPORTED}
 * @param fieldName the source element concerned (a REDCap field, an OpenClinica item), or {@code null}
 *                  for an issue about the whole form
 * @param row       the source row, or 0
 * @param message   plain-language explanation
 */
public record Issue(Severity severity, String code, String fieldName, int row, String message) {

    @Override
    public String toString() {
        return severity + " " + code + (fieldName == null ? "" : " [" + fieldName + ", row " + row + "]") + ": " + message;
    }
}
