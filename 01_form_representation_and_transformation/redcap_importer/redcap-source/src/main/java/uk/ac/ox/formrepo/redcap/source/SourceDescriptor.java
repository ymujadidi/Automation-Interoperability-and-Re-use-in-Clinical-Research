package uk.ac.ox.formrepo.redcap.source;

import java.time.Instant;

/**
 * Where a data dictionary came from (provenance). Never holds credentials.
 *
 * @param method     {@code csv} or {@code api}
 * @param fileName   base name of the uploaded file (CSV), or {@code null}
 * @param host       host name of the REDCap server (API), or {@code null}; no path, query or token
 * @param projectId  the REDCap project id: from the API, or supplied by the user for a CSV (U17)
 * @param retrievedAt when the metadata was read
 */
public record SourceDescriptor(String method, String fileName, String host, String projectId, Instant retrievedAt) {

    public static SourceDescriptor csv(String fileName, String projectId, Instant retrievedAt) {
        return new SourceDescriptor("csv", fileName, null, projectId, retrievedAt);
    }
}
