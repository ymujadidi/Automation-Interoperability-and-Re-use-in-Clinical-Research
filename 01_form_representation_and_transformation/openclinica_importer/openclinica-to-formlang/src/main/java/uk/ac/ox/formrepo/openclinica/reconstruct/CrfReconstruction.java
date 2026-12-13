package uk.ac.ox.formrepo.openclinica.reconstruct;

import java.util.List;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.validation.ValidationReport;
import uk.ac.ox.formrepo.reconstruct.DesignReconstruction;
import uk.ac.ox.formrepo.reconstruct.Issue;

/**
 * The reconstruction of one OpenClinica 3 CRF version.
 *
 * @param crfName           CRF_NAME
 * @param crfVersion        VERSION (the CRF version this template defines)
 * @param form              the independent form-language representation
 * @param validation        the form-language validation report for {@code form}
 * @param rows              the source-to-target trace, one entry per template row, sheet by sheet
 * @param issues            warnings and unsupported constructs, in source order
 * @param formFingerprint   canonical fingerprint of {@code form}
 * @param sourceFingerprint fingerprint of every design row of the template (every column, in order)
 */
public record CrfReconstruction(String crfName, String crfVersion, Form form, ValidationReport validation,
        List<RowMapping> rows, List<Issue> issues, String formFingerprint, String sourceFingerprint)
        implements DesignReconstruction {

    public CrfReconstruction {
        rows = List.copyOf(rows);
        issues = List.copyOf(issues);
    }

    @Override
    public String sourceName() {
        return crfName;
    }
}
