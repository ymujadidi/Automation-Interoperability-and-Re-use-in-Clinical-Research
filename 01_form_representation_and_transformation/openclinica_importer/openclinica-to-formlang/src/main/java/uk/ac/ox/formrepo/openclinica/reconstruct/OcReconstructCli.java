package uk.ac.ox.formrepo.openclinica.reconstruct;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import uk.ac.ox.formrepo.openclinica.source.CrfSource;
import uk.ac.ox.formrepo.openclinica.source.CrfWorkbook;
import uk.ac.ox.formrepo.openclinica.source.CrfWorkbookReader;

/**
 * Reconstructs a CRF template from the command line and writes the reports:
 * {@code OcReconstructCli <crf.xls> <report-dir>}. Reads the file only; contacts nothing.
 */
public final class OcReconstructCli {

    private OcReconstructCli() {
    }

    public static void main(String[] args) throws Exception {
        if (args.length != 2) {
            System.err.println("usage: OcReconstructCli <crf-template.xls> <report-dir>");
            System.exit(2);
        }
        Path file = Path.of(args[0]);
        CrfWorkbook wb = CrfWorkbookReader.read(Files.readAllBytes(file),
                new CrfSource(file.getFileName().toString(), Instant.now().truncatedTo(ChronoUnit.SECONDS)));
        WorkbookReconstruction r = OcReconstructor.reconstruct(wb);
        OcReconstructionReport.write(r, Path.of(args[1]));
        System.out.println(r.crf() == null ? "not reconstructed: see workbook.md"
                : r.crf().crfName() + ": " + r.crf().form().allQuestions().size() + " questions; valid " + r.crf().isValid());
    }
}
