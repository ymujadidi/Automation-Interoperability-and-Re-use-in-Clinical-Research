package uk.ac.ox.formrepo.redcap.mauro;

import java.util.List;
import java.util.Locale;

/**
 * The persistent identity of a REDCap form design (U14): the shared
 * {@link uk.ac.ox.formrepo.repository.DesignIdentity} of platform {@code REDCap} with the key
 * (server host, lower-cased; project id; instrument name). Renaming the instrument in REDCap gives a
 * new design, which is reported as such.
 */
public final class DesignIdentity {

    private DesignIdentity() {
    }

    public static String designId(String authority, String server, String projectId, String instrument) {
        String host = server == null ? null : server.strip().toLowerCase(Locale.ROOT);
        return uk.ac.ox.formrepo.repository.DesignIdentity.designId("REDCap", authority, List.of(
                host == null ? "" : host, projectId == null ? "" : projectId, instrument == null ? "" : instrument));
    }
}
