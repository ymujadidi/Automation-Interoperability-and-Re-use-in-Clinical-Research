package uk.ac.ox.formrepo.redcap.reconstruct;

import uk.ac.ox.formrepo.reconstruct.Issue;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import uk.ac.ox.formrepo.redcap.source.DataDictionary;
import uk.ac.ox.formrepo.redcap.source.Field;

/**
 * The reconstruction of a whole data dictionary.
 *
 * @param source                the parsed source dictionary (the full snapshot of the design)
 * @param transformationVersion {@link Rules#TRANSFORMATION_VERSION}
 * @param forms                 one reconstruction per instrument, in source order
 * @param issues                dictionary-level issues
 */
public record DictionaryReconstruction(DataDictionary source, String transformationVersion,
        List<FormReconstruction> forms, List<Issue> issues) {

    public DictionaryReconstruction {
        forms = List.copyOf(forms);
        issues = List.copyOf(issues);
    }

    /**
     * Source rows that appear in no instrument's trace. Always empty unless there is a defect: every
     * source field must be accounted for (no field disappears silently).
     */
    public List<Field> unaccountedRows() {
        Set<Integer> traced = new HashSet<>();
        for (FormReconstruction f : forms) {
            f.fields().forEach(m -> traced.add(m.row()));
        }
        return source.fields().stream().filter(r -> !traced.contains(r.row())).toList();
    }

    public FormReconstruction form(String instrument) {
        return forms.stream().filter(f -> f.instrument().equals(instrument)).findFirst()
                .orElseThrow(() -> new IllegalArgumentException("no instrument " + instrument));
    }
}
