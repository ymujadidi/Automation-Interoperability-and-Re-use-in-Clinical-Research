package uk.ac.ox.formrepo.openclinica.source;

import java.util.ArrayList;
import java.util.List;

/**
 * An OpenClinica 3 CRF design template, read verbatim. One workbook holds one version of one CRF.
 *
 * @param source          where it came from
 * @param sha256          SHA-256 (lower-case hex) of the exact file bytes
 * @param templateVersion the template's own version line (Instructions sheet), or {@code null}
 * @param crf             the CRF sheet's rows (one expected)
 * @param sections        the Sections sheet's rows, in order
 * @param groups          the Groups sheet's rows, in order
 * @param items           the Items sheet's rows, in order
 * @param issues          problems found while reading
 */
public record CrfWorkbook(CrfSource source, String sha256, String templateVersion, List<SheetRow> crf,
        List<SheetRow> sections, List<SheetRow> groups, List<SheetRow> items, List<SourceIssue> issues) {

    public CrfWorkbook {
        crf = List.copyOf(crf);
        sections = List.copyOf(sections);
        groups = List.copyOf(groups);
        items = List.copyOf(items);
        issues = List.copyOf(issues);
    }

    /** False if the workbook could not be read as a CRF template at all. */
    public boolean isUsable() {
        return issues.stream().noneMatch(SourceIssue::fatal);
    }

    public List<SheetRow> rows(Sheet sheet) {
        return switch (sheet) {
            case CRF -> crf;
            case SECTIONS -> sections;
            case GROUPS -> groups;
            case ITEMS -> items;
        };
    }

    /** Every design row, sheet by sheet in template order. */
    public List<SheetRow> allRows() {
        List<SheetRow> out = new ArrayList<>();
        for (Sheet s : Sheet.values()) {
            out.addAll(rows(s));
        }
        return out;
    }
}
