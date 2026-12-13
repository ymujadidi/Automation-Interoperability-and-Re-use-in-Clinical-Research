package uk.ac.ox.formrepo.openclinica.source;

import java.time.Instant;

/**
 * Where a CRF design came from (provenance). Never holds credentials.
 *
 * @param fileName    base name of the uploaded workbook
 * @param retrievedAt when it was read
 */
public record CrfSource(String fileName, Instant retrievedAt) {

    /** How the design was obtained: an uploaded CRF template workbook. */
    public String method() {
        return "xls";
    }
}
