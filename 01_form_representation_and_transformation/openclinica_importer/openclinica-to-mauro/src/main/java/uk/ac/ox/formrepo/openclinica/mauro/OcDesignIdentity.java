package uk.ac.ox.formrepo.openclinica.mauro;

import java.util.List;
import uk.ac.ox.formrepo.repository.DesignIdentity;

/**
 * Identity of an OpenClinica CRF design (rule O9): the platform, the collection's authority, the
 * server and the CRF name. The CRF VERSION is not part of the identity: a new version of a CRF is a
 * new version of the same design, so it is detected as a change, never registered as a second design.
 */
public final class OcDesignIdentity {

    public static final String PLATFORM = "OpenClinica 3";

    private OcDesignIdentity() {
    }

    public static String designId(String authority, String server, String crfName) {
        return DesignIdentity.designId(PLATFORM, authority, List.of(server.strip().toLowerCase(java.util.Locale.ROOT), crfName));
    }
}
