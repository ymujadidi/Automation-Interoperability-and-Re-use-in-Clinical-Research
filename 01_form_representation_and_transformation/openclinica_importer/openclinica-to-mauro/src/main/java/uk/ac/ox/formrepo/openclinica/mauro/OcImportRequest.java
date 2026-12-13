package uk.ac.ox.formrepo.openclinica.mauro;

import java.time.Instant;
import uk.ac.ox.formrepo.openclinica.reconstruct.WorkbookReconstruction;

/**
 * Everything an OpenClinica import needs, independent of how it was entered. Holds no credentials.
 *
 * @param workbook        the read and reconstructed CRF template (one version of one CRF)
 * @param server          host name of the OpenClinica server the CRF belongs to (no path, query or credentials)
 * @param authority       the collection's authority (Chapter 4), read from the target collection
 * @param collection      label of the target collection, for messages
 * @param importer        importer name
 * @param importerVersion importer version
 * @param importedAt      time of the import
 */
public record OcImportRequest(WorkbookReconstruction workbook, String server, String authority, String collection,
        String importer, String importerVersion, Instant importedAt) {
}
