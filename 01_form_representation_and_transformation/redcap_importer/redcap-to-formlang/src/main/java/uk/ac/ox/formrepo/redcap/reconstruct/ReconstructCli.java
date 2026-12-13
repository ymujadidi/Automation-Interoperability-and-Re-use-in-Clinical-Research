package uk.ac.ox.formrepo.redcap.reconstruct;

import java.nio.file.Path;
import java.time.Instant;
import uk.ac.ox.formrepo.redcap.source.DataDictionary;
import uk.ac.ox.formrepo.redcap.source.DataDictionaryParser;
import uk.ac.ox.formrepo.redcap.source.ProjectContext;
import uk.ac.ox.formrepo.redcap.source.SourceDescriptor;

/**
 * Command-line entry point for inspecting a reconstruction without Mauro:
 * {@code ReconstructCli <data-dictionary.csv> <output-dir> [project-id]}. Writes the reports described
 * in {@link ReconstructionReport}. Reads metadata only; a data dictionary contains no participant data.
 */
public final class ReconstructCli {

    private ReconstructCli() {
    }

    public static void main(String[] args) throws Exception {
        if (args.length < 2) {
            System.err.println("usage: ReconstructCli <data-dictionary.csv> <output-dir> [project-id]");
            System.exit(2);
        }
        Path csv = Path.of(args[0]);
        Path out = Path.of(args[1]);
        String projectId = args.length > 2 ? args[2] : null;
        DataDictionary dd = DataDictionaryParser.parse(csv,
                SourceDescriptor.csv(csv.getFileName().toString(), projectId, Instant.now()));
        DictionaryReconstruction r = Reconstructor.reconstruct(dd, ProjectContext.NONE);
        ReconstructionReport.write(r, out);
        System.out.println("Instruments: " + r.forms().size() + "; rows: " + dd.fields().size()
                + "; unaccounted rows: " + r.unaccountedRows().size() + "; reports in " + out.toAbsolutePath());
    }
}
