package uk.ac.ox.formrepo.repository;

import java.util.List;
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec;

/**
 * The plan for an import: what will be created, skipped or refused, and why. The import may proceed
 * only if {@link #canProceed()}; then exactly {@link #modelsToCreate()} are saved, as drafts.
 *
 * @param unit     what one source form design is called in its platform, for messages:
 *                 {@code instrument} (REDCap) or {@code CRF} (OpenClinica)
 * @param refusals reasons that stop the whole import (nothing is written)
 * @param notes    information that does not stop the import
 */
public record ImportPlan(String unit, List<FormPlan> forms, List<String> refusals, List<String> notes) {

    public ImportPlan(String unit, List<FormPlan> forms, List<String> refusals) {
        this(unit, forms, refusals, List.of());
    }

    public ImportPlan {
        notes = List.copyOf(notes);
        forms = List.copyOf(forms);
        refusals = List.copyOf(refusals);
    }

    public boolean canProceed() {
        return refusals.isEmpty()
                && forms.stream().noneMatch(f -> f.outcome() == FormPlan.Outcome.CHANGED || f.outcome() == FormPlan.Outcome.INVALID)
                && forms.stream().anyMatch(ImportPlan::creates);
    }

    public List<DataModelSpec> modelsToCreate() {
        return forms.stream().filter(ImportPlan::creates).flatMap(f -> f.models().stream()).toList();
    }

    /** Design ids whose untouched draft copies are replaced; the old designs stay in the finalised version. */
    public List<String> designsToReplace() {
        return forms.stream().filter(f -> f.outcome() == FormPlan.Outcome.NEW_VERSION).map(FormPlan::designId).toList();
    }

    private static boolean creates(FormPlan f) {
        return f.outcome() == FormPlan.Outcome.NEW || f.outcome() == FormPlan.Outcome.NEW_VERSION;
    }

    public long count(FormPlan.Outcome o) {
        return forms.stream().filter(f -> f.outcome() == o).count();
    }

    /** A plain-language summary for the person importing. */
    public String summary() {
        StringBuilder sb = new StringBuilder();
        if (canProceed()) {
            sb.append("Importing ").append(count(FormPlan.Outcome.NEW)).append(" new form design(s) as drafts");
            if (count(FormPlan.Outcome.NEW_VERSION) > 0) {
                sb.append("; ").append(count(FormPlan.Outcome.NEW_VERSION)).append(" changed, as new versions (drafts)");
            }
            if (count(FormPlan.Outcome.UNCHANGED) > 0) {
                sb.append("; ").append(count(FormPlan.Outcome.UNCHANGED)).append(" already registered and unchanged, so skipped");
            }
            sb.append('.');
        } else {
            sb.append("Nothing was imported.");
            refusals.forEach(r -> sb.append(' ').append(r));
            forms.stream().filter(f -> f.outcome() == FormPlan.Outcome.CHANGED || f.outcome() == FormPlan.Outcome.INVALID)
                    .forEach(f -> sb.append(' ').append(capitalised(unit)).append(" '").append(f.sourceName()).append("': ").append(f.reason()));
            if (refusals.isEmpty() && forms.stream().allMatch(f -> f.outcome() == FormPlan.Outcome.UNCHANGED)) {
                sb.append(" Every selected ").append(unit).append(" is already registered in this collection and has not changed.");
            }
        }
        notes.forEach(n -> sb.append(' ').append(n));
        return sb.toString();
    }

    private static String capitalised(String s) {
        return s.isEmpty() || Character.isUpperCase(s.charAt(0)) ? s : Character.toUpperCase(s.charAt(0)) + s.substring(1);
    }
}
