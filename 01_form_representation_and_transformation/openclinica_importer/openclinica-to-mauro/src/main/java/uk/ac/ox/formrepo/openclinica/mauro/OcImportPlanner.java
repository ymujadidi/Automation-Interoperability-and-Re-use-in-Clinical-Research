package uk.ac.ox.formrepo.openclinica.mauro;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.function.Function;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.model.Question;
import uk.ac.ox.formrepo.formlang.model.Section;
import uk.ac.ox.formrepo.mauro.IndependentModelBuilder;
import uk.ac.ox.formrepo.mauro.Namespaces;
import uk.ac.ox.formrepo.mauro.spec.AnnotationSpec;
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec;
import uk.ac.ox.formrepo.mauro.spec.Facets;
import uk.ac.ox.formrepo.openclinica.reconstruct.CrfReconstruction;
import uk.ac.ox.formrepo.openclinica.reconstruct.RowMapping;
import uk.ac.ox.formrepo.openclinica.reconstruct.WorkbookReconstruction;
import uk.ac.ox.formrepo.openclinica.source.Sheet;
import uk.ac.ox.formrepo.reconstruct.Issue;
import uk.ac.ox.formrepo.reconstruct.Severity;
import uk.ac.ox.formrepo.repository.DesignPlanner;
import uk.ac.ox.formrepo.repository.FormPlan;
import uk.ac.ox.formrepo.repository.ImportPlan;
import uk.ac.ox.formrepo.repository.RegisteredDesign;
import uk.ac.ox.formrepo.repository.VersionContext;

/**
 * Plans an OpenClinica CRF import, by the same rules as REDCap ({@link DesignPlanner}): the CRF must
 * be a valid design; it is identified (O9) and compared with the design already registered in the
 * collection; a new design gets its two models (independent and platform profile), an unchanged one
 * is skipped, a changed one (including a new CRF VERSION) refuses the import. Nothing is written here.
 */
public final class OcImportPlanner {

    /** Issues that mean part of a question's constraint was not represented. */
    private static final Set<String> CONSTRAINT_LOSS = Set.of(
            "OC-SCD-UNSUPPORTED", "OC-HIDDEN-BY-RULE", "OC-VALIDATION-REGEXP", "OC-VALIDATION-UNSUPPORTED");

    private OcImportPlanner() {
    }

    public static ImportPlan plan(OcImportRequest req, Function<String, Optional<RegisteredDesign>> registered) {
        return plan(req, registered, VersionContext.NONE);
    }

    /** @param versions approval and registered content, needed to register a changed design as a new version */
    public static ImportPlan plan(OcImportRequest req, Function<String, Optional<RegisteredDesign>> registered,
            VersionContext versions) {
        WorkbookReconstruction w = req.workbook();
        List<String> refusals = new ArrayList<>();
        for (Issue i : w.issues()) {
            if (i.severity() == Severity.ERROR) {
                refusals.add(i.message());
            }
        }
        CrfReconstruction c = w.crf();
        if (c == null) {
            if (refusals.isEmpty()) {
                refusals.add("The file could not be read as an OpenClinica 3 CRF design template.");
            }
            return new ImportPlan("CRF", List.of(), refusals);
        }
        String designId = OcDesignIdentity.designId(req.authority(), req.server(), c.crfName());
        FormPlan plan = DesignPlanner.decide(c, designId, registered.apply(designId),
                new DesignPlanner.Wording("CRF", "OpenClinica", req.collection()), () -> {
                    Map<String, String> provenance = OcProvenance.of(req, c);
                    DataModelSpec independent = IndependentModelBuilder.build(c.form(), req.importer(), req.authority(),
                            new OcAnnotator(c, designId, req.authority(), provenance));
                    DataModelSpec profile = OcPlatformProfileBuilder.build(w.source(), c, designId, provenance, req.importer(),
                            req.authority());
                    return List.of(independent, profile);
                }, versions);
        return new ImportPlan("CRF", List.of(plan), refusals);
    }

    /** Adds identity, provenance, source traceability and reviewer annotations to the independent model. */
    private static final class OcAnnotator implements IndependentModelBuilder.Annotator {
        private final CrfReconstruction c;
        private final String designId;
        private final String authority;
        private final Map<String, String> provenance;

        OcAnnotator(CrfReconstruction c, String designId, String authority, Map<String, String> provenance) {
            this.c = c;
            this.designId = designId;
            this.authority = authority;
            this.provenance = provenance;
        }

        @Override
        public void form(Form form, Facets facets) {
            facets.put(Namespaces.REPOSITORY, "designId", designId)
                    .put(Namespaces.REPOSITORY, "authority", authority)
                    .put(Namespaces.FORMLANG, "platformProfileModel", OcPlatformProfileBuilder.label(c.crfName()));
            provenance.forEach((k, v) -> facets.put(Namespaces.PROVENANCE, k, v));
            facets.annotations().add(new AnnotationSpec("Import report", report()));
            for (Issue i : c.issues()) {
                if (i.fieldName() == null && i.severity() != Severity.INFO) {
                    facets.annotations().add(new AnnotationSpec(i.severity() + ": " + i.code(), i.message()));
                }
            }
        }

        @Override
        public void section(Section section, Facets facets) {
            String label = section.name().value();
            c.rows().stream().filter(m -> m.sheet() == Sheet.SECTIONS && label.equals(m.key()) && m.target() != null).findFirst()
                    .ifPresent(m -> facets.put(Namespaces.OPENCLINICA, "SECTION_LABEL", label)
                            .put(Namespaces.OPENCLINICA, "row", String.valueOf(m.row())));
            for (Issue i : c.issues()) {
                if (label.equals(i.fieldName()) && i.code().startsWith("OC-PARENT") && i.severity() != Severity.INFO) {
                    facets.annotations().add(new AnnotationSpec(i.severity() + ": " + i.code(), i.message()));
                }
            }
        }

        @Override
        public void question(Question q, Facets facets) {
            String name = q.name().value();
            RowMapping m = c.rows().stream().filter(r -> r.sheet() == Sheet.ITEMS && name.equals(r.key()) && r.target() != null)
                    .findFirst().orElseThrow();
            facets.put(Namespaces.OPENCLINICA, "ITEM_NAME", name).put(Namespaces.OPENCLINICA, "row", String.valueOf(m.row()));
            boolean lost = c.issues().stream().anyMatch(i -> name.equals(i.fieldName()) && CONSTRAINT_LOSS.contains(i.code()));
            facets.put(Namespaces.FORMLANG, "constraintStatus",
                    lost ? (q.constraint() == null ? "untranslated" : "partial") : (q.constraint() == null ? "none" : "complete"));
            for (Issue i : c.issues()) {
                if (name.equals(i.fieldName()) && i.row() == m.row() && i.severity() != Severity.INFO) {
                    facets.annotations().add(new AnnotationSpec(i.severity() + ": " + i.code(), i.message()));
                }
            }
        }

        private String report() {
            long questions = c.form().allQuestions().size();
            long items = c.rows().stream().filter(r -> r.sheet() == Sheet.ITEMS).count();
            return "Reconstructed from OpenClinica 3 CRF '" + c.crfName() + "' version '" + c.crfVersion() + "' with transformation "
                    + provenance.get("transformationVersion") + ". " + items + " items: " + questions
                    + " questions; " + (items - questions) + " items that are not questions in the form language (kept in the model '"
                    + OcPlatformProfileBuilder.label(c.crfName()) + "', with the CRF, Sections and Groups sheets). "
                    + c.count(Severity.UNSUPPORTED) + " constructs could not be represented and "
                    + c.count(Severity.WARNING) + " need attention; each is attached to its question or to this model as an annotation."
                    + " The design is a draft and has not been finalised.";
        }
    }
}
