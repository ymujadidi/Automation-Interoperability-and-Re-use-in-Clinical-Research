package uk.ac.ox.formrepo.reconstruct;

import java.util.List;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.validation.ValidationReport;

/**
 * The reconstruction of one source form design (a REDCap instrument, an OpenClinica CRF version) in
 * the independent form language, with what repository registration needs from it. Platform-neutral:
 * each source platform supplies its own implementation.
 */
public interface DesignReconstruction {

    /** The form's name in its source platform (REDCap instrument name, OpenClinica CRF name). */
    String sourceName();

    /** The independent form-language representation. */
    Form form();

    /** The form-language validation report for {@link #form()}. */
    ValidationReport validation();

    /** Warnings and unsupported constructs, in source order. */
    List<Issue> issues();

    /** Canonical fingerprint of {@link #form()} (formlang {@code CanonicalForm}). */
    String formFingerprint();

    /** Fingerprint of the source rows the form was built from (every column, in order). */
    String sourceFingerprint();

    /** True if the result is a valid Chapter 3 form design and no source inconsistency was found. */
    default boolean isValid() {
        return validation().isValid() && issues().stream().noneMatch(i -> i.severity() == Severity.ERROR);
    }

    default long count(Severity severity) {
        return issues().stream().filter(i -> i.severity() == severity).count();
    }
}
