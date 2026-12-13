package uk.ac.ox.formrepo.openclinica.reconstruct;

import java.util.List;
import java.util.Optional;
import uk.ac.ox.formrepo.openclinica.source.CrfWorkbook;
import uk.ac.ox.formrepo.reconstruct.Issue;

/**
 * The result of reconstructing a CRF template workbook: the CRF, if the workbook could be read as one,
 * and any problem with the workbook as a whole.
 *
 * @param source                the workbook as read
 * @param transformationVersion {@link OcRules#TRANSFORMATION_VERSION}
 * @param crf                   the reconstructed CRF, or {@code null} if the workbook is not usable
 * @param issues                workbook-level problems (reading errors, a missing CRF row)
 */
public record WorkbookReconstruction(CrfWorkbook source, String transformationVersion, CrfReconstruction crf,
        List<Issue> issues) {

    public WorkbookReconstruction {
        issues = List.copyOf(issues);
    }

    public Optional<CrfReconstruction> crfReconstruction() {
        return Optional.ofNullable(crf);
    }
}
