package uk.ac.ox.formrepo.openclinica.source;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.EnumMap;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import org.apache.poi.hssf.usermodel.HSSFWorkbook;
import org.apache.poi.ss.usermodel.Cell;
import org.apache.poi.ss.usermodel.CellType;
import org.apache.poi.ss.usermodel.DataFormatter;
import org.apache.poi.ss.usermodel.Row;
import org.apache.poi.ss.usermodel.Workbook;

/**
 * Reads an OpenClinica 3 CRF design template (Excel 97-2003 {@code .xls}) into a {@link CrfWorkbook}.
 *
 * <ul>
 *   <li>Each cell is read as the text Excel displays (so a version typed as {@code 1.0} in a cell
 *       formatted General reads {@code 1}); a formula cell is read as its cached result and reported.</li>
 *   <li>Columns are matched by header (row 1 of each sheet), never by position; unknown headers are
 *       kept as extra columns; a missing header that OpenClinica requires is fatal.</li>
 *   <li>Blank rows are skipped. Nothing is trimmed or otherwise changed.</li>
 * </ul>
 * The reader never evaluates formulas, follows links or runs macros.
 */
public final class CrfWorkbookReader {

    /** Larger files are refused: a CRF template is a few hundred kilobytes. */
    public static final int MAX_BYTES = 20 * 1024 * 1024;

    private static final String TEMPLATE_TITLE = "OpenClinica CRF Design Template";

    private CrfWorkbookReader() {
    }

    public static CrfWorkbook read(byte[] bytes, CrfSource source) {
        List<SourceIssue> issues = new ArrayList<>();
        String sha = sha256(bytes == null ? new byte[0] : bytes);
        Map<Sheet, List<SheetRow>> rows = new EnumMap<>(Sheet.class);
        for (Sheet s : Sheet.values()) {
            rows.put(s, new ArrayList<>());
        }
        String templateVersion = null;

        Optional<String> notXls = checkFormat(bytes);
        if (notXls.isPresent()) {
            issues.add(new SourceIssue(true, null, 0, notXls.get()));
            return result(source, sha, null, rows, issues);
        }
        try (Workbook wb = new HSSFWorkbook(new ByteArrayInputStream(bytes))) {
            DataFormatter fmt = new DataFormatter(Locale.ROOT);
            for (Sheet s : Sheet.values()) {
                org.apache.poi.ss.usermodel.Sheet ws = findSheet(wb, s.sheetName());
                if (ws == null) {
                    issues.add(new SourceIssue(true, s, 0, "The workbook has no '" + s.sheetName()
                            + "' sheet, so it is not an OpenClinica 3 CRF template."));
                    continue;
                }
                readSheet(s, ws, fmt, rows.get(s), issues);
            }
            org.apache.poi.ss.usermodel.Sheet instructions = findSheet(wb, "Instructions");
            if (instructions != null && instructions.getRow(0) != null && instructions.getRow(0).getCell(0) != null) {
                String first = text(instructions.getRow(0).getCell(0), fmt, null, null).strip();
                if (first.startsWith(TEMPLATE_TITLE)) {
                    templateVersion = first;
                }
            }
        } catch (IOException | RuntimeException e) {
            // Never echo file contents: the message names only the kind of problem.
            issues.add(new SourceIssue(true, null, 0, "The file could not be read as an Excel 97-2003 workbook ("
                    + e.getClass().getSimpleName() + "). If it is password-protected, remove the protection and try again."));
        }
        return result(source, sha, templateVersion, rows, issues);
    }

    private static CrfWorkbook result(CrfSource source, String sha, String templateVersion,
            Map<Sheet, List<SheetRow>> rows, List<SourceIssue> issues) {
        return new CrfWorkbook(source, sha, templateVersion, rows.get(Sheet.CRF), rows.get(Sheet.SECTIONS),
                rows.get(Sheet.GROUPS), rows.get(Sheet.ITEMS), issues);
    }

    private static Optional<String> checkFormat(byte[] b) {
        if (b == null || b.length == 0) {
            return Optional.of("The file is empty.");
        }
        if (b.length > MAX_BYTES) {
            return Optional.of("The file is larger than " + (MAX_BYTES / (1024 * 1024)) + " MB, which is far larger than a CRF template.");
        }
        if (b.length >= 8 && (b[0] & 0xFF) == 0xD0 && (b[1] & 0xFF) == 0xCF && (b[2] & 0xFF) == 0x11 && (b[3] & 0xFF) == 0xE0) {
            return Optional.empty();
        }
        if (b.length >= 2 && b[0] == 'P' && b[1] == 'K') {
            return Optional.of("This is an Excel .xlsx workbook. OpenClinica 3 CRF templates are Excel 97-2003 workbooks (.xls):"
                    + " save the template as .xls, as OpenClinica requires, and try again.");
        }
        return Optional.of("The file is not an Excel 97-2003 workbook (.xls), the format of OpenClinica 3 CRF templates.");
    }

    private static org.apache.poi.ss.usermodel.Sheet findSheet(Workbook wb, String name) {
        for (int i = 0; i < wb.getNumberOfSheets(); i++) {
            if (wb.getSheetName(i).strip().equalsIgnoreCase(name)) {
                return wb.getSheetAt(i);
            }
        }
        return null;
    }

    private static void readSheet(Sheet s, org.apache.poi.ss.usermodel.Sheet ws, DataFormatter fmt, List<SheetRow> out,
            List<SourceIssue> issues) {
        Row header = ws.getRow(0);
        if (header == null) {
            issues.add(new SourceIssue(true, s, 1, "The '" + s.sheetName() + "' sheet has no header row."));
            return;
        }
        Map<Integer, Column> byIndex = new LinkedHashMap<>();
        Map<Integer, String> extraByIndex = new LinkedHashMap<>();
        Map<Column, Integer> seen = new EnumMap<>(Column.class);
        for (int c = 0; c < header.getLastCellNum(); c++) {
            String h = text(header.getCell(c), fmt, s, issues);
            if (h.isBlank()) {
                continue;
            }
            Optional<Column> col = Column.forHeader(s, h);
            if (col.isPresent()) {
                if (seen.containsKey(col.get())) {
                    issues.add(new SourceIssue(true, s, 1, "The '" + s.sheetName() + "' sheet has the column "
                            + col.get().header() + " twice."));
                    continue;
                }
                seen.put(col.get(), c);
                byIndex.put(c, col.get());
            } else {
                extraByIndex.put(c, h.strip());
            }
        }
        for (Column c : Column.of(s)) {
            if (c.valueRequired() && !seen.containsKey(c)) {
                issues.add(new SourceIssue(true, s, 1, "The '" + s.sheetName() + "' sheet has no " + c.header()
                        + " column, which OpenClinica requires."));
            }
        }
        for (int r = 1; r <= ws.getLastRowNum(); r++) {
            Row row = ws.getRow(r);
            if (row == null) {
                continue;
            }
            Map<Column, String> values = new EnumMap<>(Column.class);
            Map<String, String> extra = new LinkedHashMap<>();
            boolean any = false;
            for (int c = 0; c < Math.max(row.getLastCellNum(), 0); c++) {
                Cell cell = row.getCell(c);
                if (cell == null) {
                    continue;
                }
                String v = text(cell, fmt, s, issues);
                if (v.isBlank()) {
                    continue;
                }
                any = true;
                if (byIndex.containsKey(c)) {
                    values.put(byIndex.get(c), v);
                } else if (extraByIndex.containsKey(c)) {
                    extra.put(extraByIndex.get(c), v);
                } else {
                    extra.put("column " + (c + 1), v);
                    issues.add(new SourceIssue(false, s, r + 1, "A value in column " + (c + 1)
                            + ", which has no header, is kept as an extra column."));
                }
            }
            if (any) {
                out.add(new SheetRow(s, r + 1, values, extra));
            }
        }
    }

    /** The displayed text of a cell; a formula cell gives its cached result. */
    private static String text(Cell cell, DataFormatter fmt, Sheet s, List<SourceIssue> issues) {
        if (cell == null) {
            return "";
        }
        if (cell.getCellType() != CellType.FORMULA) {
            return fmt.formatCellValue(cell);
        }
        if (issues != null) {
            issues.add(new SourceIssue(false, s, cell.getRowIndex() + 1, "Cell " + cell.getAddress().formatAsString()
                    + " holds a formula; its saved result is used. OpenClinica reads the saved result in the same way."));
        }
        return switch (cell.getCachedFormulaResultType()) {
            case NUMERIC -> fmt.formatRawCellContents(cell.getNumericCellValue(), cell.getCellStyle().getDataFormat(),
                    cell.getCellStyle().getDataFormatString());
            case STRING -> cell.getRichStringCellValue().getString();
            case BOOLEAN -> cell.getBooleanCellValue() ? "TRUE" : "FALSE";
            default -> "";
        };
    }

    private static String sha256(byte[] bytes) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
