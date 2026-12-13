package uk.ac.ox.formrepo.repository;

import java.util.List;
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec;
import uk.ac.ox.formrepo.reconstruct.DesignReconstruction;

/**
 * What will happen to one source form design (a REDCap instrument, an OpenClinica CRF).
 *
 * @param models the independent model and the platform-profile model ({@link Outcome#NEW} and {@link Outcome#NEW_VERSION} only)
 * @param reason plain-language explanation of the outcome
 * @param changes what differs from the registered design, or {@code null} if it was not compared
 */
public record FormPlan(String sourceName, String designId, Outcome outcome, String reason,
        DesignReconstruction reconstruction, List<DataModelSpec> models, ChangeReport changes) {

    public FormPlan(String sourceName, String designId, Outcome outcome, String reason,
            DesignReconstruction reconstruction, List<DataModelSpec> models) {
        this(sourceName, designId, outcome, reason, reconstruction, models, null);
    }

    public enum Outcome {
        /** Not registered in the collection before: both models will be created as drafts. */
        NEW,
        /** Registered with identical source and form: skipped, nothing written. */
        UNCHANGED,
        /**
         * Registered and changed; the collection is a new draft version, its copy is untouched since the
         * finalised version, and registering the change was approved: the copy is replaced.
         */
        NEW_VERSION,
        /** Registered, but the source or its reconstruction differs: refused (never overwritten, U15). */
        CHANGED,
        /** Not a valid form design, or the source is inconsistent: refused. */
        INVALID
    }

    public FormPlan {
        models = List.copyOf(models);
    }
}
