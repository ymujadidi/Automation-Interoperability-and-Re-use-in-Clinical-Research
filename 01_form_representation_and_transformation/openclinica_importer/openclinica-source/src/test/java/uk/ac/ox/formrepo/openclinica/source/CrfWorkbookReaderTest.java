package uk.ac.ox.formrepo.openclinica.source;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import org.apache.poi.hssf.usermodel.HSSFWorkbook;
import org.apache.poi.ss.usermodel.Row;
import org.apache.poi.ss.usermodel.Workbook;
import org.junit.jupiter.api.Test;

class CrfWorkbookReaderTest {

    private static final CrfSource SRC = new CrfSource("test.xls", Instant.parse("2026-12-11T10:00:00Z"));

    private static TestCrf basic() {
        return TestCrf.named("Synthetic_CRF", "v1")
                .section("S1", "First section", Column.INSTRUCTIONS, "Answer every question")
                .group("G1", "NON-REPEATING")
                .item("age", "S1", "text", "INT", Column.UNITS, "years", Column.ITEM_GROUP_LABEL, "G1",
                        Column.VALIDATION, "func: range(18, 55)")
                .item("sex", "S1", "radio", "INT", Column.RESPONSE_LABEL, "sex",
                        Column.RESPONSE_OPTIONS_TEXT, "Male,Female", Column.RESPONSE_VALUES_OR_CALCULATIONS, "1,2");
    }

    @Test
    void readsEverySheetVerbatimByHeader() {
        CrfWorkbook w = CrfWorkbookReader.read(basic().toXls(), SRC);
        assertTrue(w.isUsable(), w.issues().toString());
        assertEquals(1, w.crf().size());
        assertEquals("Synthetic_CRF", w.crf().get(0).get(Column.CRF_NAME));
        assertEquals("Answer every question", w.sections().get(0).get(Column.INSTRUCTIONS));
        assertEquals("NON-REPEATING", w.groups().get(0).get(Column.GROUP_LAYOUT));
        assertEquals(2, w.items().size());
        SheetRow age = w.items().get(0);
        assertEquals(2, age.row(), "rows are 1-based; the header is row 1");
        assertEquals("func: range(18, 55)", age.get(Column.VALIDATION), "values are not trimmed or changed");
        assertEquals("S1", age.get(Column.ITEM_SECTION_LABEL), "SECTION_LABEL on the Items sheet is the item's column");
        assertEquals("Male,Female", w.items().get(1).get(Column.RESPONSE_OPTIONS_TEXT));
        assertEquals("OpenClinica CRF Design Template v3.10", w.templateVersion());
        assertEquals("test.xls", w.source().fileName());
        assertEquals("xls", w.source().method());
    }

    @Test
    void fingerprintIsOfTheExactBytesAndDeterministic() {
        byte[] b = basic().toXls();
        assertEquals(CrfWorkbookReader.read(b, SRC).sha256(), CrfWorkbookReader.read(b.clone(), SRC).sha256());
        assertEquals(64, CrfWorkbookReader.read(b, SRC).sha256().length());
        assertNotEquals(CrfWorkbookReader.read(b, SRC).sha256(),
                CrfWorkbookReader.read(basic().crf(Column.VERSION, "v2").toXls(), SRC).sha256());
    }

    @Test
    void numericCellsReadAsDisplayed() throws IOException {
        byte[] b = workbook(wb -> {
            Row r = wb.getSheet("CRF").createRow(1);
            r.createCell(0).setCellValue("N");
            r.createCell(1).setCellValue(1.0);
            r.createCell(2).setCellValue("d");
            r.createCell(3).setCellValue("n");
        });
        CrfWorkbook w = CrfWorkbookReader.read(b, SRC);
        assertEquals("1", w.crf().get(0).get(Column.VERSION), "General format displays 1.0 as 1");
    }

    @Test
    void formulaCellsGiveTheirSavedResultAndAreReported() throws IOException {
        byte[] b = workbook(wb -> {
            Row r = wb.getSheet("CRF").createRow(1);
            r.createCell(0).setCellValue("N");
            r.createCell(1).setCellFormula("1+1");
            r.createCell(2).setCellValue("d");
            r.createCell(3).setCellValue("n");
            wb.getCreationHelper().createFormulaEvaluator().evaluateAll();
        });
        CrfWorkbook w = CrfWorkbookReader.read(b, SRC);
        assertEquals("2", w.crf().get(0).get(Column.VERSION));
        assertTrue(w.issues().stream().anyMatch(i -> !i.fatal() && i.message().contains("formula")));
    }

    @Test
    void unknownColumnsAreKeptAsExtraAndBlankRowsSkipped() throws IOException {
        byte[] b = workbook(wb -> {
            org.apache.poi.ss.usermodel.Sheet s = wb.getSheet("Sections");
            s.getRow(0).createCell(7).setCellValue("SITE_NOTE");
            Row r1 = s.createRow(1);
            r1.createCell(0).setCellValue("S1");
            r1.createCell(1).setCellValue("Title");
            r1.createCell(7).setCellValue("kept");
            s.createRow(2);
            Row r3 = s.createRow(3);
            r3.createCell(0).setCellValue("S2");
            r3.createCell(1).setCellValue("Second");
        });
        CrfWorkbook w = CrfWorkbookReader.read(b, SRC);
        assertEquals(2, w.sections().size());
        assertEquals("kept", w.sections().get(0).extra().get("SITE_NOTE"));
        assertEquals(4, w.sections().get(1).row());
    }

    @Test
    void olderGroupRepeatHeaderIsRecognised() throws IOException {
        byte[] b = workbook(wb -> {
            org.apache.poi.ss.usermodel.Sheet s = wb.getSheet("Groups");
            s.getRow(0).getCell(3).setCellValue("GROUP_REPEAT_NUM");
            Row r = s.createRow(1);
            r.createCell(0).setCellValue("G");
            r.createCell(1).setCellValue("GRID");
            r.createCell(3).setCellValue("3");
        });
        assertEquals("3", CrfWorkbookReader.read(b, SRC).groups().get(0).get(Column.GROUP_REPEAT_NUMBER));
    }

    @Test
    void missingRequiredColumnOrSheetIsFatal() throws IOException {
        CrfWorkbook noType = CrfWorkbookReader.read(basic().without(Column.DATA_TYPE).toXls(), SRC);
        assertFalse(noType.isUsable());
        assertTrue(noType.issues().stream().anyMatch(i -> i.fatal() && i.message().contains("DATA_TYPE")));

        byte[] noItems = workbook(wb -> wb.removeSheetAt(wb.getSheetIndex("Items")));
        CrfWorkbook w = CrfWorkbookReader.read(noItems, SRC);
        assertFalse(w.isUsable());
        assertTrue(w.issues().stream().anyMatch(i -> i.message().contains("'Items' sheet")));
    }

    @Test
    void otherFormatsAreRefusedWithAnExplanation() {
        CrfWorkbook xlsx = CrfWorkbookReader.read("PK\u0003\u0004 rest".getBytes(StandardCharsets.ISO_8859_1), SRC);
        assertFalse(xlsx.isUsable());
        assertTrue(xlsx.issues().get(0).message().contains(".xlsx"));
        CrfWorkbook csv = CrfWorkbookReader.read("field_name,form_name\n".getBytes(StandardCharsets.UTF_8), SRC);
        assertFalse(csv.isUsable());
        assertFalse(CrfWorkbookReader.read(new byte[0], SRC).isUsable());
        byte[] corrupt = new byte[64];
        corrupt[0] = (byte) 0xD0; corrupt[1] = (byte) 0xCF; corrupt[2] = 0x11; corrupt[3] = (byte) 0xE0;
        CrfWorkbook bad = CrfWorkbookReader.read(corrupt, SRC);
        assertFalse(bad.isUsable());
        assertTrue(bad.issues().get(0).message().contains("could not be read"));
    }

    // ---- helpers ----------------------------------------------------------------------------------

    private interface Edit {
        void apply(Workbook wb) throws IOException;
    }

    /** A blank template (headers only) changed by {@code edit}. */
    private static byte[] workbook(Edit edit) throws IOException {
        try (Workbook wb = new HSSFWorkbook(new java.io.ByteArrayInputStream(TestCrf.named("x", "1").toXls()));
                ByteArrayOutputStream out = new ByteArrayOutputStream()) {
            org.apache.poi.ss.usermodel.Sheet crf = wb.getSheet("CRF");
            crf.removeRow(crf.getRow(1));
            edit.apply(wb);
            wb.write(out);
            return out.toByteArray();
        }
    }
}
