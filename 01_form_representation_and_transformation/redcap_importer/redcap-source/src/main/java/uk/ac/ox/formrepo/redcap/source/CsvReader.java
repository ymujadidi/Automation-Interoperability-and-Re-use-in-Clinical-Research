package uk.ac.ox.formrepo.redcap.source;

import java.util.ArrayList;
import java.util.List;

/**
 * An RFC 4180 CSV reader: comma separated, double-quoted fields may contain commas, line breaks and
 * doubled quotes. Records end at CRLF, LF or CR outside quotes. Field content is returned exactly,
 * including line breaks inside quoted fields (REDCap labels and logic often contain them).
 */
final class CsvReader {

    /** A record and the 1-based line on which it starts. */
    record Record(int line, List<String> values) {
    }

    /** Thrown for input that is not well-formed CSV. */
    static final class CsvException extends RuntimeException {
        private static final long serialVersionUID = 1L;
        final int line;

        CsvException(String message, int line) {
            super(message);
            this.line = line;
        }
    }

    private CsvReader() {
    }

    static List<Record> read(String text) {
        List<Record> records = new ArrayList<>();
        List<String> current = new ArrayList<>();
        StringBuilder field = new StringBuilder();
        int line = 1;
        int recordLine = 1;
        boolean inQuotes = false;
        boolean fieldWasQuoted = false;
        boolean afterQuote = false; // just closed a quoted field
        int quoteStartLine = 0;
        int i = 0;
        int n = text.length();
        boolean recordHasContent = false;

        while (i < n) {
            char c = text.charAt(i);
            if (inQuotes) {
                if (c == '"') {
                    if (i + 1 < n && text.charAt(i + 1) == '"') {
                        field.append('"');
                        i += 2;
                        continue;
                    }
                    inQuotes = false;
                    afterQuote = true;
                    i++;
                    continue;
                }
                if (c == '\r' || c == '\n') {
                    // keep line breaks inside quoted fields exactly as written
                    if (c == '\r' && i + 1 < n && text.charAt(i + 1) == '\n') {
                        field.append("\r\n");
                        i += 2;
                    } else {
                        field.append(c);
                        i++;
                    }
                    line++;
                    continue;
                }
                field.append(c);
                i++;
                continue;
            }
            if (c == ',') {
                current.add(field.toString());
                field.setLength(0);
                fieldWasQuoted = false;
                afterQuote = false;
                recordHasContent = true;
                i++;
            } else if (c == '\r' || c == '\n') {
                if (recordHasContent || field.length() > 0 || fieldWasQuoted) {
                    current.add(field.toString());
                    records.add(new Record(recordLine, List.copyOf(current)));
                }
                current.clear();
                field.setLength(0);
                fieldWasQuoted = false;
                afterQuote = false;
                recordHasContent = false;
                i += (c == '\r' && i + 1 < n && text.charAt(i + 1) == '\n') ? 2 : 1;
                line++;
                recordLine = line;
            } else if (c == '"') {
                if (field.length() > 0 || afterQuote) {
                    throw new CsvException("a double quote appears inside an unquoted value", line);
                }
                inQuotes = true;
                fieldWasQuoted = true;
                quoteStartLine = line;
                recordHasContent = true;
                i++;
            } else {
                if (afterQuote) {
                    throw new CsvException("unexpected text after a closing double quote", line);
                }
                field.append(c);
                recordHasContent = true;
                i++;
            }
        }
        if (inQuotes) {
            throw new CsvException("a quoted value that starts here is never closed", quoteStartLine);
        }
        if (recordHasContent || field.length() > 0 || fieldWasQuoted) {
            current.add(field.toString());
            records.add(new Record(recordLine, List.copyOf(current)));
        }
        return records;
    }
}
