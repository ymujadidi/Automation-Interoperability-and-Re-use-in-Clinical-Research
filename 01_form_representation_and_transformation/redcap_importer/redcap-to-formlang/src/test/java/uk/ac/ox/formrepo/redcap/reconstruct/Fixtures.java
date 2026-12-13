package uk.ac.ox.formrepo.redcap.reconstruct;

import java.io.IOException;
import java.io.InputStream;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import uk.ac.ox.formrepo.redcap.source.DataDictionary;
import uk.ac.ox.formrepo.redcap.source.DataDictionaryParser;
import uk.ac.ox.formrepo.redcap.source.ProjectContext;
import uk.ac.ox.formrepo.redcap.source.SourceDescriptor;

final class Fixtures {

    private Fixtures() {
    }

    static byte[] resource(String name) {
        try (InputStream in = Fixtures.class.getResourceAsStream("/synthetic/" + name)) {
            if (in == null) {
                throw new IllegalArgumentException("missing fixture " + name);
            }
            return in.readAllBytes();
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    static DictionaryReconstruction reconstruct(byte[] csv) {
        DataDictionary dd = DataDictionaryParser.parse(csv, SourceDescriptor.csv("fixture.csv", null, Instant.EPOCH));
        return Reconstructor.reconstruct(dd, ProjectContext.NONE);
    }

    static DictionaryReconstruction reconstruct(String csv) {
        return reconstruct(csv.getBytes(StandardCharsets.UTF_8));
    }

    static DictionaryReconstruction edgeCases() {
        return reconstruct(resource("edge_cases.csv"));
    }
}
