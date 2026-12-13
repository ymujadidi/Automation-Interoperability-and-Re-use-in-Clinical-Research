package uk.ac.ox.formrepo.openclinica.source;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.util.ArrayList;
import java.util.EnumMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.apache.poi.hssf.usermodel.HSSFWorkbook;
import org.apache.poi.ss.usermodel.Row;
import org.apache.poi.ss.usermodel.Workbook;

/**
 * Writes synthetic OpenClinica 3 CRF template workbooks (.xls) for tests, with the template's headers
 * (asterisks on required columns, as in the real template). Synthetic content only.
 */
public final class TestCrf {

    private final Map<Column, String> crf = new EnumMap<>(Column.class);
    private final List<Map<Column, String>> sections = new ArrayList<>();
    private final List<Map<Column, String>> groups = new ArrayList<>();
    private final List<Map<Column, String>> items = new ArrayList<>();
    private final Map<String, List<String>> extraHeaders = new LinkedHashMap<>();
    private final List<Column> omitted = new ArrayList<>();

    private TestCrf() {
    }

    public static TestCrf named(String crfName, String version) {
        TestCrf t = new TestCrf();
        t.crf.put(Column.CRF_NAME, crfName);
        t.crf.put(Column.VERSION, version);
        t.crf.put(Column.VERSION_DESCRIPTION, "synthetic test CRF");
        t.crf.put(Column.REVISION_NOTES, "none");
        return t;
    }

    public TestCrf crf(Column c, String v) {
        crf.put(c, v);
        return this;
    }

    public TestCrf section(String label, String title, Object... columnValuePairs) {
        Map<Column, String> m = pairs(columnValuePairs);
        m.put(Column.SECTION_LABEL, label);
        m.put(Column.SECTION_TITLE, title);
        sections.add(m);
        return this;
    }

    public TestCrf group(String label, String layout, Object... columnValuePairs) {
        Map<Column, String> m = pairs(columnValuePairs);
        m.put(Column.GROUP_LABEL, label);
        if (layout != null) {
            m.put(Column.GROUP_LAYOUT, layout);
        }
        groups.add(m);
        return this;
    }

    /** An item with the required columns; add others as (Column, value) pairs. */
    public TestCrf item(String name, String section, String responseType, String dataType, Object... columnValuePairs) {
        Map<Column, String> m = pairs(columnValuePairs);
        m.put(Column.ITEM_NAME, name);
        m.putIfAbsent(Column.DESCRIPTION_LABEL, "Description of " + name);
        m.putIfAbsent(Column.LEFT_ITEM_TEXT, "Text of " + name);
        m.put(Column.ITEM_SECTION_LABEL, section);
        m.put(Column.RESPONSE_TYPE, responseType);
        m.put(Column.DATA_TYPE, dataType);
        items.add(m);
        return this;
    }

    /** Leaves a column (header and values) out of its sheet. */
    public TestCrf without(Column c) {
        omitted.add(c);
        return this;
    }

    public byte[] toXls() {
        try (Workbook wb = new HSSFWorkbook(); ByteArrayOutputStream out = new ByteArrayOutputStream()) {
            write(wb, Sheet.CRF, List.of(crf));
            write(wb, Sheet.SECTIONS, sections);
            write(wb, Sheet.GROUPS, groups);
            write(wb, Sheet.ITEMS, items);
            Row r = wb.createSheet("Instructions").createRow(0);
            r.createCell(0).setCellValue("OpenClinica CRF Design Template v3.10");
            wb.write(out);
            return out.toByteArray();
        } catch (IOException e) {
            throw new IllegalStateException(e);
        }
    }

    private void write(Workbook wb, Sheet s, List<Map<Column, String>> rows) {
        org.apache.poi.ss.usermodel.Sheet ws = wb.createSheet(s.sheetName());
        List<Column> cols = Column.of(s).stream().filter(c -> !omitted.contains(c)).toList();
        Row h = ws.createRow(0);
        for (int i = 0; i < cols.size(); i++) {
            h.createCell(i).setCellValue(cols.get(i).header() + (cols.get(i).valueRequired() ? "*" : ""));
        }
        for (int r = 0; r < rows.size(); r++) {
            Row row = ws.createRow(r + 1);
            for (int i = 0; i < cols.size(); i++) {
                String v = rows.get(r).get(cols.get(i));
                if (v != null) {
                    row.createCell(i).setCellValue(v);
                }
            }
        }
    }

    private static Map<Column, String> pairs(Object... kv) {
        Map<Column, String> m = new EnumMap<>(Column.class);
        for (int i = 0; i + 1 < kv.length; i += 2) {
            m.put((Column) kv[i], (String) kv[i + 1]);
        }
        return m;
    }
}
