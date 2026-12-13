package uk.ac.ox.formrepo.redcap.mauro;

import uk.ac.ox.formrepo.reconstruct.HtmlText;
import uk.ac.ox.formrepo.reconstruct.Issue;
import uk.ac.ox.formrepo.reconstruct.PropertyMapping;
import uk.ac.ox.formrepo.reconstruct.Severity;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import uk.ac.ox.formrepo.mauro.Namespaces;
import uk.ac.ox.formrepo.mauro.spec.AnnotationSpec;
import uk.ac.ox.formrepo.mauro.spec.DataClassSpec;
import uk.ac.ox.formrepo.mauro.spec.DataElementSpec;
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec;
import uk.ac.ox.formrepo.mauro.spec.DataTypeSpec;
import uk.ac.ox.formrepo.mauro.spec.Facets;
import uk.ac.ox.formrepo.redcap.reconstruct.FieldMapping;
import uk.ac.ox.formrepo.redcap.reconstruct.FormReconstruction;
import uk.ac.ox.formrepo.redcap.source.Column;
import uk.ac.ox.formrepo.redcap.source.Field;

/**
 * Builds the REDCap platform-profile model of one instrument (mapping rows P1–P3): the source design
 * exactly as REDCap holds it, so nothing is lost and the independent model can be regenerated.
 * <ul>
 *   <li>one DataElement per source row, including fields that are not questions, in source order;</li>
 *   <li>grouped in DataClasses by the same sections as the independent model (the source's own
 *       grouping by section header);</li>
 *   <li>every non-empty column kept verbatim as {@code redcap} metadata (key = API column name),
 *       plus unrecognised columns and the row position;</li>
 *   <li>the source-to-target trace of every property as {@code trace} metadata;</li>
 *   <li>one primitive type per REDCap field type used.</li>
 * </ul>
 */
public final class PlatformProfileBuilder {

    /** The label of an instrument's platform-profile model. */
    public static String label(String instrument) {
        return instrument + " [REDCap]";
    }

    private PlatformProfileBuilder() {
    }

    public static DataModelSpec build(FormReconstruction f, List<Field> rows, String designId,
            Map<String, String> provenance, String author, String organisation) {
        DataModelSpec dm = DataModelSpec.of(label(f.instrument()),
                "REDCap platform profile of instrument '" + f.instrument() + "': every source field and property as exported.",
                "Data Asset", author, organisation);
        dm.facets().put(Namespaces.FORMLANG, "kind", "PlatformProfile")
                .put(Namespaces.FORMLANG, "independentModel", f.instrument())
                .put(Namespaces.REPOSITORY, "designId", designId);
        provenance.forEach((k, v) -> dm.facets().put(Namespaces.PROVENANCE, k, v));

        Map<Integer, Field> byRow = new LinkedHashMap<>();
        rows.forEach(r -> byRow.put(r.row(), r));
        // Header text of each header-started section, so every class is created complete.
        Map<String, Field> headerFields = new LinkedHashMap<>();
        for (FieldMapping m : f.fields()) {
            if (m.sectionStarted() != null) {
                headerFields.put(m.sectionStarted(), byRow.get(m.row()));
            }
        }
        Map<String, DataClassSpec> sections = new LinkedHashMap<>();
        int position = 0;
        for (FieldMapping m : f.fields()) {
            Field src = byRow.get(m.row());
            DataClassSpec section = sections.computeIfAbsent(m.section(), name -> {
                Field header = headerFields.get(name);
                DataClassSpec c = DataClassSpec.of(name, header == null ? null : HtmlText.toPlainText(header.sectionHeader()));
                c.facets().put(Namespaces.FORMLANG, "kind", "PlatformSection")
                        .put(Namespaces.FORMLANG, "position", String.valueOf(sections.size()))
                        .put(Namespaces.REDCAP, "sourceField", header == null ? null : header.fieldName());
                dm.dataClasses().add(c);
                return c;
            });

            String type = "REDCap " + (m.fieldType().isBlank() ? "(no type)" : m.fieldType().strip());
            if (dm.dataType(type).isEmpty()) {
                dm.dataTypes().add(new DataTypeSpec(type, "REDCap field type", DataTypeSpec.Kind.PRIMITIVE_TYPE, List.of(),
                        new Facets().put(Namespaces.REDCAP, "field_type", m.fieldType())));
            }
            Facets facets = new Facets();
            for (Column c : Column.values()) {
                facets.put(Namespaces.REDCAP, c.apiKey(), src.get(c));
            }
            src.extraColumns().forEach((k, v) -> facets.put(Namespaces.REDCAP, "extra:" + k, v));
            facets.put(Namespaces.REDCAP, "row", String.valueOf(m.row()));
            facets.put(Namespaces.FORMLANG, "position", String.valueOf(position++));
            facets.put(Namespaces.TRACE, "disposition", m.disposition().name());
            facets.put(Namespaces.TRACE, "question", m.question());
            for (PropertyMapping p : m.properties()) {
                facets.put(Namespaces.TRACE, p.property(), p.mapping()
                        + (p.target() == null ? "" : " → " + p.target())
                        + (p.note() == null ? "" : " (" + p.note() + ")"));
            }
            for (Issue i : f.issues()) {
                if (m.fieldName().equals(i.fieldName()) && m.question() == null && i.severity().compareTo(Severity.INFO) > 0) {
                    facets.annotations().add(new AnnotationSpec(i.severity() + ": " + i.code(), i.message()));
                }
            }
            section.dataElements().add(new DataElementSpec(m.fieldName(), src.label(), type, 0, 1, facets));
        }
        return dm;
    }
}
