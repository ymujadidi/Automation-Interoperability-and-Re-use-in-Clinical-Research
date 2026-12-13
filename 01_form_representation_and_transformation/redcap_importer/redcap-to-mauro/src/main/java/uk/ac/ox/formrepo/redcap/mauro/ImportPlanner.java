package uk.ac.ox.formrepo.redcap.mauro;

import uk.ac.ox.formrepo.reconstruct.Issue;
import uk.ac.ox.formrepo.reconstruct.Severity;
import uk.ac.ox.formrepo.repository.DesignPlanner;
import uk.ac.ox.formrepo.repository.FormPlan;
import uk.ac.ox.formrepo.repository.ImportPlan;
import uk.ac.ox.formrepo.repository.RegisteredDesign;
import uk.ac.ox.formrepo.repository.VersionContext;
import java.util.ArrayList;
import java.util.LinkedHashSet;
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
import uk.ac.ox.formrepo.redcap.reconstruct.DictionaryReconstruction;
import uk.ac.ox.formrepo.redcap.reconstruct.FieldMapping;
import uk.ac.ox.formrepo.redcap.reconstruct.FormReconstruction;
import uk.ac.ox.formrepo.redcap.reconstruct.Rules;
import uk.ac.ox.formrepo.redcap.source.Field;

/**
 * Plans an import: selects instruments, checks each reconstruction is a valid design, identifies it
 * (U14), decides new / unchanged / changed against the designs already registered in the target
 * collection (U15), and builds the Mauro models for the new ones. Nothing is written here.
 *
 * <p>A changed design is never duplicated, and replaced only under the conditions of
 * {@link DesignPlanner}; otherwise the whole import is refused, with a list of what changed, so that
 * the person importing can decide whether to create a new version.
 */
public final class ImportPlanner {

    private static final Set<String> CONSTRAINT_LOSS = Set.of(
            "RC-LOGIC-UNSUPPORTED", "RC-REQUIRED-CONDITIONAL", "RC-BOUND-NOT-REPRESENTED");

    private ImportPlanner() {
    }

    /**
     * @param registered looks up a design already registered in the target collection by design id
     */
    public static ImportPlan plan(ImportRequest req, Function<String, Optional<RegisteredDesign>> registered) {
        return plan(req, registered, VersionContext.NONE);
    }

    /** @param versions approval and registered content, needed to register a changed design as a new version */
    public static ImportPlan plan(ImportRequest req, Function<String, Optional<RegisteredDesign>> registered,
            VersionContext versions) {
        DictionaryReconstruction d = req.dictionary();
        List<String> refusals = new ArrayList<>();
        for (Issue i : d.issues()) {
            if (i.severity() == Severity.ERROR) {
                refusals.add(i.message());
            }
        }
        if (!d.source().isUsable()) {
            return new ImportPlan("instrument", List.of(), refusals);
        }

        Set<String> available = new LinkedHashSet<>();
        d.forms().forEach(f -> available.add(f.instrument()));
        List<String> unknown = req.instruments().stream().filter(n -> !available.contains(n)).toList();
        if (!unknown.isEmpty()) {
            refusals.add("The data dictionary has no instrument named " + String.join(", ", unknown)
                    + ". Available instruments: " + String.join(", ", available) + ".");
            return new ImportPlan("instrument", List.of(), refusals);
        }

        List<FormPlan> plans = new ArrayList<>();
        for (FormReconstruction f : d.forms()) {
            if (!req.instruments().isEmpty() && !req.instruments().contains(f.instrument())) {
                continue;
            }
            String designId = DesignIdentity.designId(req.authority(), req.server(), req.projectId(), f.instrument());
            plans.add(planForm(req, f, designId, registered.apply(designId), versions));
        }
        // An instrument missing from the source can be recognised only when the whole dictionary is imported.
        List<String> notes = new ArrayList<>();
        List<String> gone = versions.registeredSources().stream().filter(n -> !available.contains(n)).sorted().toList();
        if (req.instruments().isEmpty() && !gone.isEmpty()) {
            notes.add("Registered in this collection but no longer in the data dictionary (kept, not deleted): "
                    + String.join(", ", gone) + ".");
        }
        return new ImportPlan("instrument", plans, refusals, notes);
    }

    private static FormPlan planForm(ImportRequest req, FormReconstruction f, String designId, Optional<RegisteredDesign> prior,
            VersionContext versions) {
        return DesignPlanner.decide(f, designId, prior, new DesignPlanner.Wording("instrument", "REDCap", req.collection()), () -> {
            Map<String, String> provenance = Provenance.of(req, f);
            List<Field> rows = req.dictionary().source().fields().stream()
                    .filter(r -> f.fields().stream().anyMatch(m -> m.row() == r.row())).toList();
            DataModelSpec independent = IndependentModelBuilder.build(f.form(), req.importer(), req.authority(),
                    new RedcapAnnotator(f, designId, req.authority(), provenance));
            DataModelSpec profile = PlatformProfileBuilder.build(f, rows, designId, provenance, req.importer(), req.authority());
            return List.of(independent, profile);
        }, versions);
    }

    /** Adds identity, provenance, source traceability and reviewer annotations to the independent model. */
    private static final class RedcapAnnotator implements IndependentModelBuilder.Annotator {
        private final FormReconstruction f;
        private final String designId;
        private final String authority;
        private final Map<String, String> provenance;

        RedcapAnnotator(FormReconstruction f, String designId, String authority, Map<String, String> provenance) {
            this.f = f;
            this.designId = designId;
            this.authority = authority;
            this.provenance = provenance;
        }

        @Override
        public void form(Form form, Facets facets) {
            facets.put(Namespaces.REPOSITORY, "designId", designId)
                    .put(Namespaces.REPOSITORY, "authority", authority)
                    .put(Namespaces.FORMLANG, "platformProfileModel", PlatformProfileBuilder.label(f.instrument()));
            provenance.forEach((k, v) -> facets.put(Namespaces.PROVENANCE, k, v));
            facets.annotations().add(new AnnotationSpec("Import report", report()));
            for (Issue i : f.issues()) {
                if (i.fieldName() == null && i.severity() != Severity.INFO) {
                    facets.annotations().add(new AnnotationSpec(i.severity() + ": " + i.code(), i.message()));
                }
            }
        }

        @Override
        public void section(Section section, Facets facets) {
            boolean introduced = section.name().value().equals(Rules.introducedSectionName(f.instrument()));
            facets.put(Namespaces.FORMLANG, "introduced", introduced ? "true" : null);
            facets.put(Namespaces.REDCAP, "sourceField", introduced ? null : section.name().value());
        }

        @Override
        public void question(Question q, Facets facets) {
            String name = q.name().value();
            FieldMapping m = f.fields().stream().filter(x -> name.equals(x.question())).findFirst().orElseThrow();
            facets.put(Namespaces.REDCAP, "sourceField", m.fieldName()).put(Namespaces.REDCAP, "row", String.valueOf(m.row()));
            boolean lost = f.issues().stream().anyMatch(i -> name.equals(i.fieldName()) && CONSTRAINT_LOSS.contains(i.code()));
            facets.put(Namespaces.FORMLANG, "constraintStatus",
                    lost ? (q.constraint() == null ? "untranslated" : "partial") : (q.constraint() == null ? "none" : "complete"));
            for (Issue i : f.issues()) {
                if (name.equals(i.fieldName()) && i.severity() != Severity.INFO) {
                    facets.annotations().add(new AnnotationSpec(i.severity() + ": " + i.code(), i.message()));
                }
            }
        }

        private String report() {
            long questions = f.form().allQuestions().size();
            return "Reconstructed from REDCap instrument '" + f.instrument() + "' with transformation "
                    + provenance.get("transformationVersion") + ". " + f.fields().size() + " source fields: " + questions
                    + " questions; " + (f.fields().size() - questions) + " fields that are not questions in the form language"
                    + " (kept in the model '" + PlatformProfileBuilder.label(f.instrument()) + "'). "
                    + f.count(Severity.UNSUPPORTED) + " constructs could not be represented and "
                    + f.count(Severity.WARNING) + " need attention; each is attached to its question as an annotation."
                    + " The design is a draft and has not been finalised.";
        }
    }
}
