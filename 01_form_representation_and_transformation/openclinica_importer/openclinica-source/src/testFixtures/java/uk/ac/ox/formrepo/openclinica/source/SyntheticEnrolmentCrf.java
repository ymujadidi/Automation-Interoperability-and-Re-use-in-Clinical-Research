package uk.ac.ox.formrepo.openclinica.source;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;

/**
 * The synthetic example of the OpenClinica importer: a small invented enrolment CRF, written as an
 * OpenClinica 3 template (.xls). It is not derived from any study. It shows single-choice, numeric,
 * required, conditional, calculated and repeating items.
 */
public final class SyntheticEnrolmentCrf {

    private SyntheticEnrolmentCrf() {
    }

    static TestCrf crf() {
        return TestCrf.named("Synthetic_Enrolment", "1.0")
                .section("Demographics", "Demographics")
                .section("Medication", "Medication history")
                .group("Demo", "NON-REPEATING")
                .group("Meds", "GRID", Column.GROUP_HEADER, "Medication log", Column.GROUP_REPEAT_MAX, "10")
                .item("sex", "Demographics", "radio", "INT", Column.ITEM_GROUP_LABEL, "Demo",
                        Column.LEFT_ITEM_TEXT, "Sex", Column.RESPONSE_LABEL, "sex",
                        Column.RESPONSE_OPTIONS_TEXT, "Male,Female", Column.RESPONSE_VALUES_OR_CALCULATIONS, "1,2",
                        Column.REQUIRED, "1")
                .item("age", "Demographics", "text", "INT", Column.ITEM_GROUP_LABEL, "Demo",
                        Column.LEFT_ITEM_TEXT, "Age", Column.UNITS, "years", Column.VALIDATION, "func: range(18, 55)",
                        Column.VALIDATION_ERROR_MESSAGE, "Age must be 18 to 55", Column.REQUIRED, "1")
                .item("pregnant", "Demographics", "radio", "INT", Column.LEFT_ITEM_TEXT, "Currently pregnant?",
                        Column.RESPONSE_LABEL, "yesno", Column.RESPONSE_OPTIONS_TEXT, "Yes,No",
                        Column.RESPONSE_VALUES_OR_CALCULATIONS, "1,0", Column.REQUIRED, "1",
                        Column.ITEM_DISPLAY_STATUS, "HIDE", Column.SIMPLE_CONDITIONAL_DISPLAY, "sex,2,Female participants only")
                .item("bmi", "Demographics", "calculation", "REAL", Column.LEFT_ITEM_TEXT, "Body mass index",
                        Column.RESPONSE_LABEL, "bmi", Column.RESPONSE_VALUES_OR_CALCULATIONS, "func: weight/(height*height)")
                .item("taking_med", "Medication", "radio", "INT", Column.LEFT_ITEM_TEXT, "Taking any medication?",
                        Column.RESPONSE_LABEL, "yesno", Column.REQUIRED, "1")
                .item("med_name", "Medication", "text", "ST", Column.ITEM_GROUP_LABEL, "Meds",
                        Column.LEFT_ITEM_TEXT, "Medication name", Column.VALIDATION, "regexp: /[A-Za-z ]+/",
                        Column.VALIDATION_ERROR_MESSAGE, "Letters only");
    }

    /** Writes the template to the path given as the only argument. */
    public static void main(String[] args) throws IOException {
        if (args.length != 1) {
            System.err.println("usage: SyntheticEnrolmentCrf <output.xls>");
            System.exit(2);
        }
        Path out = Path.of(args[0]).toAbsolutePath();
        Files.createDirectories(out.getParent());
        Files.write(out, crf().toXls());
        System.out.println("Synthetic CRF template written to " + out);
    }
}
