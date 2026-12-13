package uk.ac.ox.formrepo.repository;

import java.util.List;
import java.util.Optional;
import java.util.function.Supplier;
import uk.ac.ox.formrepo.mauro.Namespaces;
import uk.ac.ox.formrepo.mauro.spec.AnnotationSpec;
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec;
import uk.ac.ox.formrepo.reconstruct.DesignReconstruction;
import uk.ac.ox.formrepo.reconstruct.Severity;

/**
 * Decides what happens to one reconstructed design in the target collection (U15), the same way for
 * every source platform:
 * <ul>
 *   <li><b>INVALID</b>: not a valid Chapter 3 form design, or its source is inconsistent: refused;</li>
 *   <li><b>UNCHANGED</b>: registered before with the same source and the same reconstruction: skipped;</li>
 *   <li><b>CHANGED</b>: registered before, but the source or its reconstruction differs: refused,
 *       because existing content is never overwritten or duplicated. The refusal lists what changed;</li>
 *   <li><b>NEW_VERSION</b>: as CHANGED, but the collection is a draft created from a finalised version,
 *       its copy of the design is still identical to the finalised one, and the person importing has
 *       approved it: the copy is replaced, and the old design stays in the finalised version;</li>
 *   <li><b>NEW</b>: not registered in the collection: its models are built, to be saved as drafts.</li>
 * </ul>
 */
public final class DesignPlanner {

    /**
     * Words used in the explanations.
     *
     * @param unit       what one design is called in the source platform: {@code instrument}, {@code CRF}
     * @param platform   the platform's name: {@code REDCap}, {@code OpenClinica}
     * @param collection the label of the target collection
     */
    public record Wording(String unit, String platform, String collection) {
    }

    private DesignPlanner() {
    }

    /**
     * @param prior  the design with the same identity already registered in the collection, if any
     * @param models builds the Mauro models; called only for a design that is new or has changed
     */
    public static FormPlan decide(DesignReconstruction r, String designId, Optional<RegisteredDesign> prior,
            Wording w, Supplier<List<DataModelSpec>> models) {
        return decide(r, designId, prior, w, models, VersionContext.NONE);
    }

    /** As above, with the approval and the registered content needed to register a new version. */
    public static FormPlan decide(DesignReconstruction r, String designId, Optional<RegisteredDesign> prior,
            Wording w, Supplier<List<DataModelSpec>> models, VersionContext versions) {
        if (!r.isValid()) {
            StringBuilder why = new StringBuilder("its reconstruction is not a valid form design.");
            r.validation().errors().forEach(e -> why.append(' ').append(e.message()));
            r.issues().stream().filter(i -> i.severity() == Severity.ERROR).forEach(i -> why.append(' ').append(i.message()));
            return new FormPlan(r.sourceName(), designId, FormPlan.Outcome.INVALID, why.toString(), r, List.of());
        }
        if (prior.isPresent()) {
            RegisteredDesign p = prior.get();
            if (p.sourceFingerprint().equals(r.sourceFingerprint()) && p.formFingerprint().equals(r.formFingerprint())) {
                return new FormPlan(r.sourceName(), designId, FormPlan.Outcome.UNCHANGED,
                        "already registered as '" + p.modelLabel() + "' and unchanged.", r, List.of());
            }
            String what = !p.sourceFingerprint().equals(r.sourceFingerprint())
                    ? "the " + w.unit() + " has changed in " + w.platform() + " since it was imported"
                    : "the " + w.unit() + " is unchanged in " + w.platform()
                            + ", but the importer's transformation rules now reconstruct it differently";
            return changed(r, designId, p, w, what, models, versions);
        }
        return new FormPlan(r.sourceName(), designId, FormPlan.Outcome.NEW, "new form design.", r, models.get());
    }

    private static FormPlan changed(DesignReconstruction r, String designId, RegisteredDesign p, Wording w, String what,
            Supplier<List<DataModelSpec>> models, VersionContext versions) {
        String registered = "it is already registered in collection '" + w.collection() + "' as '" + p.modelLabel()
                + "', and " + what + ". ";
        Optional<DesignHistory> found = versions.history().apply(designId);
        if (found.isEmpty()) {
            return refused(r, designId, registered + NEVER_OVERWRITTEN + NEW_COLLECTION_VERSION, null);
        }
        DesignHistory h = found.get();
        List<DataModelSpec> built = models.get();
        ChangeReport changes = ChangeReport.compare(h.current(), built.get(0), built.get(1));
        String brief = changes.brief(CHANGES_IN_MESSAGE);
        if (h.previous() == null) {
            return refused(r, designId, registered + brief + " " + NEVER_OVERWRITTEN + NEW_COLLECTION_VERSION, changes);
        }
        if (!h.current().isKeptBy(h.previous())) {
            return refused(r, designId, registered + brief + " This draft of it differs from version " + h.previousVersion()
                    + " of the collection: it was edited in Mauro, or already replaced by an import, since the new version was"
                    + " created. " + NEVER_OVERWRITTEN + "To import it, either finalise this collection and create another"
                    + " version, or first delete the two draft models of this " + w.unit() + ".", changes);
        }
        if (!versions.registerChanged()) {
            return refused(r, designId, registered + brief + " To register it as a new version in this collection, import again"
                    + " with 'Register changed forms as new versions' switched on. The present design stays in version "
                    + h.previousVersion() + ".", changes);
        }
        for (DataModelSpec m : built) {
            m.facets().put(Namespaces.REPOSITORY, "supersedes", designId + "@" + h.previousVersion())
                    .put(Namespaces.REPOSITORY, "supersedesModelId", h.previousModelId());
        }
        built.get(0).facets().annotations().add(new AnnotationSpec(ChangeReport.ANNOTATION,
                "Compared with version " + h.previousVersion() + " of the collection.\n" + changes.full()));
        return new FormPlan(r.sourceName(), designId, FormPlan.Outcome.NEW_VERSION,
                "new version of the design in version " + h.previousVersion() + " of the collection. " + brief, r, built, changes);
    }

    private static FormPlan refused(DesignReconstruction r, String designId, String reason, ChangeReport changes) {
        return new FormPlan(r.sourceName(), designId, FormPlan.Outcome.CHANGED, reason, r, List.of(), changes);
    }

    private static final int CHANGES_IN_MESSAGE = 10;
    private static final String NEVER_OVERWRITTEN = "Existing content is never overwritten. ";
    private static final String NEW_COLLECTION_VERSION = "To register the new version, finalise this collection in Mauro,"
            + " create a new version of it, and import into that.";
}
