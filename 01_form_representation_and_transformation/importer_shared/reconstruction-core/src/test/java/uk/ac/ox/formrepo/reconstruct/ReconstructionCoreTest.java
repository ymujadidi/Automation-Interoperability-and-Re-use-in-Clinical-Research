package uk.ac.ox.formrepo.reconstruct;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.List;
import org.junit.jupiter.api.Test;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.model.Name;
import uk.ac.ox.formrepo.formlang.validation.FormValidator;
import uk.ac.ox.formrepo.formlang.validation.ValidationReport;

class ReconstructionCoreTest {

    record Stub(String sourceName, Form form, ValidationReport validation, List<Issue> issues, String formFingerprint,
            String sourceFingerprint) implements DesignReconstruction {
    }

    @Test
    void richTextBecomesPlainText() {
        assertTrue(HtmlText.hasMarkup("Medication <b>history</b>"));
        assertFalse(HtmlText.hasMarkup("a < b"));
        assertEquals("Medication history", HtmlText.toPlainText("Medication <b>history</b>"));
        assertEquals("Temperature (°C) & pulse", HtmlText.toPlainText("Temperature (&deg;C) &amp; pulse"));
        assertEquals("Line one Line two", HtmlText.toPlainText("<p>Line one</p><p>Line two</p>"));
    }

    @Test
    void onlyErrorsMakeAReconstructionInvalid() {
        Form f = new Form(Name.of("f"), null, null, List.of(), List.of());
        ValidationReport v = FormValidator.validate(f);
        Stub ok = new Stub("f", f, v, List.of(new Issue(Severity.UNSUPPORTED, "X", "q", 1, "m"),
                new Issue(Severity.WARNING, "Y", "q", 1, "m")), "a", "b");
        assertEquals(v.isValid(), ok.isValid());
        assertEquals(1, ok.count(Severity.UNSUPPORTED));
        Stub bad = new Stub("f", f, v, List.of(new Issue(Severity.ERROR, "Z", null, 0, "m")), "a", "b");
        assertFalse(bad.isValid());
    }
}
