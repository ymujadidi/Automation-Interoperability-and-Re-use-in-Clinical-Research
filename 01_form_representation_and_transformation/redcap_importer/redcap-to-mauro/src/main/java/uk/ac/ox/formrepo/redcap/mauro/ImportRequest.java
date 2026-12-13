package uk.ac.ox.formrepo.redcap.mauro;

import java.time.Instant;
import java.util.List;

/**
 * Everything an import needs, independent of how it was entered. Holds no credentials.
 *
 * @param dictionary   the parsed and reconstructed data dictionary
 * @param server       host name of the REDCap server (no path, query or token)
 * @param projectId    REDCap project id
 * @param instruments  instrument names to import; empty means all
 * @param authority    the collection's authority (Chapter 4), read from the target collection
 * @param collection   label of the target collection, for messages
 * @param importer     importer name
 * @param importerVersion importer version
 * @param importedAt   time of the import
 */
public record ImportRequest(uk.ac.ox.formrepo.redcap.reconstruct.DictionaryReconstruction dictionary, String server,
        String projectId, List<String> instruments, String authority, String collection, String importer,
        String importerVersion, Instant importedAt) {

    public ImportRequest {
        instruments = List.copyOf(instruments);
    }
}
