package uk.ac.ox.formrepo.repository;

import java.util.List;
import uk.ac.ox.formrepo.mauro.SpecContent;
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec;

/**
 * The full content of one registered design in one collection version, read back from Mauro.
 *
 * @param form         the independent form-language model
 * @param profile      the platform-profile model
 * @param otherContent anything attached in Mauro that the importers never create (links,
 *                     classifiers, files, ...), described one per entry
 */
public record RegisteredContent(DataModelSpec form, DataModelSpec profile, List<String> otherContent) {

    public RegisteredContent {
        otherContent = otherContent.stream().sorted().toList();
    }

    /**
     * True if the models are identical and nothing else is attached here that {@code o} does not have,
     * so that removing this copy loses nothing that {@code o} does not keep.
     */
    public boolean isKeptBy(RegisteredContent o) {
        return o.otherContent.containsAll(otherContent) && SpecContent.same(form, o.form) && SpecContent.same(profile, o.profile);
    }
}
