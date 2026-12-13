package uk.ac.ox.formrepo.redcap.reconstruct;

import uk.ac.ox.formrepo.reconstruct.Issue;
import uk.ac.ox.formrepo.reconstruct.DesignReconstruction;
import uk.ac.ox.formrepo.reconstruct.Severity;
import java.util.List;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.validation.ValidationReport;

/**
 * The reconstruction of one REDCap instrument.
 *
 * @param instrument        the REDCap instrument (form) name
 * @param form              the independent form-language representation
 * @param validation        the form-language validation report for {@code form}
 * @param fields            the source-to-target trace, one entry per source row, in source order
 * @param issues            warnings and unsupported constructs, in source order
 * @param formFingerprint   canonical fingerprint of {@code form} (formlang {@code CanonicalForm})
 * @param sourceFingerprint fingerprint of this instrument's source rows (every column, in order)
 * @param events            unique names of the events using the instrument, if known
 * @param repeating         whether the instrument repeats; {@code null} if unknown
 */
public record FormReconstruction(String instrument, Form form, ValidationReport validation,
        List<FieldMapping> fields, List<Issue> issues, String formFingerprint, String sourceFingerprint,
        List<String> events, Boolean repeating) implements DesignReconstruction {

    public FormReconstruction {
        fields = List.copyOf(fields);
        issues = List.copyOf(issues);
        events = List.copyOf(events);
    }

    /** The REDCap instrument name. */
    @Override
    public String sourceName() {
        return instrument;
    }

    /** True if the result is a valid Chapter 3 form design and no source inconsistency was found. */
    @Override
    public boolean isValid() {
        return validation.isValid() && issues.stream().noneMatch(i -> i.severity() == Severity.ERROR);
    }

    @Override
    public long count(Severity severity) {
        return issues.stream().filter(i -> i.severity() == severity).count();
    }
}
