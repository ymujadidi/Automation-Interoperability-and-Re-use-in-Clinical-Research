package uk.ac.ox.formrepo.openclinica.mauro;

import java.util.HashSet;
import java.util.IdentityHashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import uk.ac.ox.formrepo.mauro.Namespaces;
import uk.ac.ox.formrepo.mauro.spec.AnnotationSpec;
import uk.ac.ox.formrepo.mauro.spec.DataClassSpec;
import uk.ac.ox.formrepo.mauro.spec.DataElementSpec;
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec;
import uk.ac.ox.formrepo.mauro.spec.DataTypeSpec;
import uk.ac.ox.formrepo.mauro.spec.Facets;
import uk.ac.ox.formrepo.openclinica.reconstruct.CrfReconstruction;
import uk.ac.ox.formrepo.openclinica.reconstruct.RowMapping;
import uk.ac.ox.formrepo.openclinica.source.Column;
import uk.ac.ox.formrepo.openclinica.source.CrfWorkbook;
import uk.ac.ox.formrepo.openclinica.source.Sheet;
import uk.ac.ox.formrepo.openclinica.source.SheetRow;
import uk.ac.ox.formrepo.reconstruct.Issue;
import uk.ac.ox.formrepo.reconstruct.PropertyMapping;
import uk.ac.ox.formrepo.reconstruct.Severity;

/**
 * Builds the OpenClinica 3 platform-profile model of one CRF: the template exactly as written, so
 * nothing is lost and the independent model can be regenerated (the counterpart of the REDCap
 * platform profile, mapping rows P1–P3).
 * <ul>
 *   <li>the CRF sheet's columns as {@code openclinica} metadata on the model;</li>
 *   <li>one DataClass per Sections row, in sheet order, flat as in the template (PARENT_SECTION is
 *       kept as a value), holding one DataElement per item of that section, in Items-sheet order,
 *       including items that are not questions;</li>
 *   <li>one DataClass {@value #GROUPS} holding one DataElement per Groups row;</li>
 *   <li>every non-empty column of every row verbatim (key = template column header), unrecognised
 *       columns, the sheet row number and position, and the source-to-target trace of each property;</li>
 *   <li>one primitive type per OpenClinica response type used.</li>
 * </ul>
 */
public final class OcPlatformProfileBuilder {

    /** The class holding the Groups sheet. Brackets keep it apart from any section label. */
    public static final String GROUPS = "[Groups]";
    /** The class holding items whose section is not on the Sections sheet. */
    public static final String NO_SECTION = "[Items with no known section]";

    private OcPlatformProfileBuilder() {
    }

    /** The label of a CRF's platform-profile model. */
    public static String label(String crfName) {
        return crfName + " [OpenClinica 3]";
    }

    public static DataModelSpec build(CrfWorkbook wb, CrfReconstruction c, String designId, Map<String, String> provenance,
            String author, String organisation) {
        DataModelSpec dm = DataModelSpec.of(label(c.crfName()),
                "OpenClinica 3 platform profile of CRF '" + c.crfName() + "' version '" + c.crfVersion()
                        + "': every row and column of the CRF design template as written.",
                "Data Asset", author, organisation);
        dm.facets().put(Namespaces.FORMLANG, "kind", "PlatformProfile")
                .put(Namespaces.FORMLANG, "independentModel", c.crfName())
                .put(Namespaces.REPOSITORY, "designId", designId);
        provenance.forEach((k, v) -> dm.facets().put(Namespaces.PROVENANCE, k, v));
        Map<String, RowMapping> trace = new LinkedHashMap<>();
        c.rows().forEach(m -> trace.put(m.sheet() + ":" + m.row(), m));

        for (SheetRow r : wb.crf()) {
            columns(r, dm.facets(), r.row() == wb.crf().get(0).row() ? "" : "row " + r.row() + ": ");
        }

        // Sections: one class per row, labelled by SECTION_LABEL (unique labels; otherwise by row).
        Map<String, DataClassSpec> sectionClasses = new LinkedHashMap<>();
        Set<String> used = new HashSet<>(Set.of(GROUPS, NO_SECTION));
        int position = 0;
        for (SheetRow r : wb.sections()) {
            String label = r.value(Column.SECTION_LABEL);
            String classLabel = !label.isEmpty() && used.add(label) ? label : "Sections row " + r.row();
            DataClassSpec cls = DataClassSpec.of(classLabel, r.value(Column.SECTION_TITLE).isEmpty() ? null : r.get(Column.SECTION_TITLE));
            cls.facets().put(Namespaces.FORMLANG, "kind", "PlatformSection")
                    .put(Namespaces.FORMLANG, "position", String.valueOf(position++));
            rowFacets(r, cls.facets(), trace, c);
            dm.dataClasses().add(cls);
            if (classLabel.equals(label)) {
                sectionClasses.put(label, cls);
            }
        }

        // Items: in their section's class, in Items-sheet order.
        // Keyed by identity: a DataClassSpec is a record whose hash changes as elements are added.
        Map<DataClassSpec, Set<String>> elementLabels = new IdentityHashMap<>();
        Map<DataClassSpec, Integer> positions = new IdentityHashMap<>();
        for (SheetRow r : wb.items()) {
            DataClassSpec cls = sectionClasses.get(r.value(Column.ITEM_SECTION_LABEL));
            if (cls == null) {
                cls = dm.dataClass(NO_SECTION).orElseGet(() -> {
                    DataClassSpec x = DataClassSpec.of(NO_SECTION, "Items whose SECTION_LABEL is not on the Sections sheet.");
                    x.facets().put(Namespaces.FORMLANG, "kind", "PlatformSection");
                    dm.dataClasses().add(x);
                    return x;
                });
            }
            String type = "OpenClinica " + (r.value(Column.RESPONSE_TYPE).isEmpty() ? "(no response type)" : r.value(Column.RESPONSE_TYPE));
            if (dm.dataType(type).isEmpty()) {
                dm.dataTypes().add(new DataTypeSpec(type, "OpenClinica response type", DataTypeSpec.Kind.PRIMITIVE_TYPE, List.of(),
                        new Facets().put(Namespaces.OPENCLINICA, "RESPONSE_TYPE", r.value(Column.RESPONSE_TYPE))));
            }
            Facets f = new Facets();
            int pos = positions.merge(cls, 1, Integer::sum) - 1;
            f.put(Namespaces.FORMLANG, "position", String.valueOf(pos));
            rowFacets(r, f, trace, c);
            String name = r.value(Column.ITEM_NAME);
            String elementLabel = !name.isEmpty() && elementLabels.computeIfAbsent(cls, k -> new HashSet<>()).add(name)
                    ? name : "Items row " + r.row();
            String text = !r.value(Column.LEFT_ITEM_TEXT).isEmpty() ? r.get(Column.LEFT_ITEM_TEXT)
                    : r.value(Column.RIGHT_ITEM_TEXT).isEmpty() ? null : r.get(Column.RIGHT_ITEM_TEXT);
            cls.dataElements().add(new DataElementSpec(elementLabel, text, type, 0, 1, f));
        }

        // Groups.
        DataClassSpec groups = DataClassSpec.of(GROUPS, "The Groups sheet of the CRF template: item groups and repeating tables.");
        groups.facets().put(Namespaces.FORMLANG, "kind", "PlatformGroups");
        String groupType = "OpenClinica item group";
        Set<String> groupLabels = new HashSet<>();
        int gpos = 0;
        for (SheetRow r : wb.groups()) {
            if (dm.dataType(groupType).isEmpty()) {
                dm.dataTypes().add(new DataTypeSpec(groupType, "OpenClinica item group (Groups sheet row)", DataTypeSpec.Kind.PRIMITIVE_TYPE,
                        List.of(), new Facets()));
            }
            Facets f = new Facets().put(Namespaces.FORMLANG, "position", String.valueOf(gpos++));
            rowFacets(r, f, trace, c);
            String label = r.value(Column.GROUP_LABEL);
            groups.dataElements().add(new DataElementSpec(!label.isEmpty() && groupLabels.add(label) ? label : "Groups row " + r.row(),
                    r.value(Column.GROUP_HEADER).isEmpty() ? null : r.get(Column.GROUP_HEADER), groupType, 0, 1, f));
        }
        if (!groups.dataElements().isEmpty()) {
            dm.dataClasses().add(groups);
        }
        // Workbook- and form-level issues are recorded on the model.
        for (Issue i : c.issues()) {
            if (i.fieldName() == null && i.severity().compareTo(Severity.INFO) > 0) {
                dm.facets().annotations().add(new AnnotationSpec(i.severity() + ": " + i.code(), i.message()));
            }
        }
        return dm;
    }

    private static void columns(SheetRow r, Facets f, String prefix) {
        for (Column col : Column.of(r.sheet())) {
            f.put(Namespaces.OPENCLINICA, prefix + col.header(), r.get(col));
        }
        r.extra().forEach((k, v) -> f.put(Namespaces.OPENCLINICA, prefix + "extra:" + k, v));
    }

    private static void rowFacets(SheetRow r, Facets f, Map<String, RowMapping> trace, CrfReconstruction c) {
        columns(r, f, "");
        f.put(Namespaces.OPENCLINICA, "sheet", r.sheet().sheetName()).put(Namespaces.OPENCLINICA, "row", String.valueOf(r.row()));
        RowMapping m = trace.get(r.sheet() + ":" + r.row());
        if (m != null) {
            f.put(Namespaces.TRACE, "disposition", m.disposition().name()).put(Namespaces.TRACE, "target", m.target());
            for (PropertyMapping p : m.properties()) {
                f.put(Namespaces.TRACE, p.property(), p.mapping()
                        + (p.target() == null ? "" : " → " + p.target())
                        + (p.note() == null ? "" : " (" + p.note() + ")"));
            }
        }
        // Issues about rows that did not become questions are kept with the row (question issues go on the question).
        boolean question = m != null && m.sheet() == Sheet.ITEMS && m.target() != null;
        for (Issue i : c.issues()) {
            if (!question && i.row() == r.row() && i.row() > 0 && matches(r, i)) {
                f.annotations().add(new AnnotationSpec(i.severity() + ": " + i.code(), i.message()));
            }
        }
    }

    /** An issue's row number is per sheet: match on the row's own key as well. */
    private static boolean matches(SheetRow r, Issue i) {
        String key = switch (r.sheet()) {
            case CRF -> r.value(Column.CRF_NAME);
            case SECTIONS -> r.value(Column.SECTION_LABEL);
            case GROUPS -> r.value(Column.GROUP_LABEL);
            case ITEMS -> r.value(Column.ITEM_NAME);
        };
        return i.severity().compareTo(Severity.INFO) > 0 && (i.fieldName() == null ? key.isEmpty() : i.fieldName().equals(key));
    }
}
