package uk.ac.ox.formrepo.openclinica.source;

/**
 * A problem found while reading the workbook.
 *
 * @param fatal   whether the workbook cannot be used at all
 * @param sheet   the sheet concerned, or {@code null}
 * @param row     the 1-based row, or 0
 * @param message plain-language explanation
 */
public record SourceIssue(boolean fatal, Sheet sheet, int row, String message) {
}
