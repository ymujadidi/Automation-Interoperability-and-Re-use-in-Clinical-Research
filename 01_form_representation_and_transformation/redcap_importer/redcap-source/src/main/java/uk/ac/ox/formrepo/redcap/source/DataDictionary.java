package uk.ac.ox.formrepo.redcap.source;

import java.util.List;

/**
 * A parsed REDCap data dictionary.
 *
 * @param source        provenance of the dictionary
 * @param headers       the header row exactly as read
 * @param fields        the data rows, in source order
 * @param sha256        SHA-256 (lower-case hex) of the exact source bytes, so that an import can be
 *                      tied to the precise file it came from
 * @param issues        problems found while reading
 */
public record DataDictionary(SourceDescriptor source, List<String> headers, List<Field> fields,
        String sha256, List<ParseIssue> issues) {

    public DataDictionary {
        headers = List.copyOf(headers);
        fields = List.copyOf(fields);
        issues = List.copyOf(issues);
    }

    public boolean isUsable() {
        return issues.stream().noneMatch(ParseIssue::fatal);
    }
}
