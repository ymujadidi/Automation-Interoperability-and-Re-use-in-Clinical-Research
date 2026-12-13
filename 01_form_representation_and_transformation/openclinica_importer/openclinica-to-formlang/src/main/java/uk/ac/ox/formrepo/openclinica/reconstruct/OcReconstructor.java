package uk.ac.ox.formrepo.openclinica.reconstruct;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.TreeMap;
import uk.ac.ox.formrepo.formlang.canonical.CanonicalForm;
import uk.ac.ox.formrepo.formlang.constraint.Constraint;
import uk.ac.ox.formrepo.formlang.constraint.Expression;
import uk.ac.ox.formrepo.formlang.constraint.RelOp;
import uk.ac.ox.formrepo.formlang.model.DataType;
import uk.ac.ox.formrepo.formlang.model.EnumItem;
import uk.ac.ox.formrepo.formlang.model.Enumeration;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.model.Multiplicity;
import uk.ac.ox.formrepo.formlang.model.Name;
import uk.ac.ox.formrepo.formlang.model.Question;
import uk.ac.ox.formrepo.formlang.model.Section;
import uk.ac.ox.formrepo.formlang.model.Text;
import uk.ac.ox.formrepo.formlang.model.Units;
import uk.ac.ox.formrepo.formlang.model.ValueSpace;
import uk.ac.ox.formrepo.formlang.validation.FormValidator;
import uk.ac.ox.formrepo.openclinica.source.Column;
import uk.ac.ox.formrepo.openclinica.source.CrfWorkbook;
import uk.ac.ox.formrepo.openclinica.source.Sheet;
import uk.ac.ox.formrepo.openclinica.source.SheetRow;
import uk.ac.ox.formrepo.openclinica.source.SourceIssue;
import uk.ac.ox.formrepo.reconstruct.Disposition;
import uk.ac.ox.formrepo.reconstruct.HtmlText;
import uk.ac.ox.formrepo.reconstruct.Issue;
import uk.ac.ox.formrepo.reconstruct.MappingClass;
import uk.ac.ox.formrepo.reconstruct.PropertyMapping;
import uk.ac.ox.formrepo.reconstruct.Severity;

/**
 * Reconstructs an OpenClinica 3 CRF template in the independent form language, following thesis
 * Chapter 3 ({@code OpenClinicaToForms}) and rules O1–O10 (openclinica_importer/README.md):
 *
 * <ul>
 *   <li><b>Form</b>: CRF_NAME ({@code modelName = modelToForm ; ocFormName}).</li>
 *   <li><b>Sections</b>: one per Sections row, in sheet order; name = SECTION_LABEL, text =
 *       SECTION_TITLE (O1); PARENT_SECTION makes a subsection ({@code subsectionOf}).</li>
 *   <li><b>Questions</b>: items whose RESPONSE_TYPE collects an answer (O4), in Items-sheet order within
 *       their section; name = ITEM_NAME, text = LEFT_ITEM_TEXT (else RIGHT_ITEM_TEXT; O2), units =
 *       UNITS ({@code questionUnits}).</li>
 *   <li><b>Value spaces</b>: an Enumeration per RESPONSE_LABEL, shared by the items using it (O8);
 *       otherwise a data type from DATA_TYPE (O5).</li>
 *   <li><b>Groups</b>: non-repeating groups are not represented (Chapter 3: "a platform-specific
 *       feature that makes no significant contribution to the semantics"); items of a repeating
 *       (GRID) group become questions admitting several answers (O3).</li>
 *   <li><b>Constraints</b>: REQUIRED, SIMPLE_CONDITIONAL_DISPLAY ({@code show f if c} gives
 *       {@code not c implies f = null}, Chapter 3) and numeric VALIDATION functions (O6, O7).</li>
 * </ul>
 * Every row of every sheet is accounted for in the trace; nothing is dropped. Deterministic.
 */
public final class OcReconstructor {

    private OcReconstructor() {
    }

    public static WorkbookReconstruction reconstruct(CrfWorkbook wb) {
        List<Issue> wbIssues = new ArrayList<>();
        for (SourceIssue s : wb.issues()) {
            wbIssues.add(new Issue(s.fatal() ? Severity.ERROR : Severity.WARNING, "OC-SOURCE", null, s.row(),
                    (s.sheet() == null ? "" : "Sheet '" + s.sheet().sheetName() + "'" + (s.row() > 0 ? ", row " + s.row() : "") + ": ")
                            + s.message()));
        }
        if (!wb.isUsable()) {
            return new WorkbookReconstruction(wb, OcRules.TRANSFORMATION_VERSION, null, wbIssues);
        }
        if (wb.crf().isEmpty() || wb.crf().get(0).value(Column.CRF_NAME).isEmpty()) {
            wbIssues.add(new Issue(Severity.ERROR, "OC-CRF-NAME", null, wb.crf().isEmpty() ? 0 : wb.crf().get(0).row(),
                    "The CRF sheet gives no CRF_NAME, so the form cannot be identified. OpenClinica rejects such a template."));
            return new WorkbookReconstruction(wb, OcRules.TRANSFORMATION_VERSION, null, wbIssues);
        }
        return new WorkbookReconstruction(wb, OcRules.TRANSFORMATION_VERSION, new Builder(wb).build(), wbIssues);
    }

    // =============================================================================================

    private static final class Builder {
        private final CrfWorkbook wb;
        private final SheetRow crfRow;
        private final List<Issue> issues = new ArrayList<>();
        private final List<RowMapping> rows = new ArrayList<>();

        /** Sections by label, in sheet order. */
        private final Map<String, SectionDraft> sections = new LinkedHashMap<>();
        /** Groups by label, in sheet order. */
        private final Map<String, SheetRow> groups = new LinkedHashMap<>();
        /** Enumerations by RESPONSE_LABEL, in order of first use. */
        private final Map<String, Enumeration> enumerations = new LinkedHashMap<>();
        /** Item name → its question, for items that are questions. */
        private final Map<String, Question> questionsByName = new LinkedHashMap<>();
        /** Item name → its section label (questions only). */
        private final Map<String, String> questionSection = new LinkedHashMap<>();
        /** Items accepted (first occurrence of each name), in sheet order. */
        private final List<SheetRow> acceptedItems = new ArrayList<>();
        private final Set<Integer> rejectedItemRows = new HashSet<>();

        private static final class SectionDraft {
            final SheetRow row;
            final String label;
            final Text title;
            String parent;
            final List<Question> questions = new ArrayList<>();

            SectionDraft(SheetRow row, String label, Text title) {
                this.row = row;
                this.label = label;
                this.title = title;
            }
        }

        Builder(CrfWorkbook wb) {
            this.wb = wb;
            this.crfRow = wb.crf().get(0);
        }

        CrfReconstruction build() {
            String crfName = crfRow.value(Column.CRF_NAME);
            crfSheet();
            sectionsSheet();
            groupsSheet();
            itemsSheet();

            List<Section> top = new ArrayList<>();
            for (SectionDraft d : sections.values()) {
                if (d.parent == null) {
                    top.add(section(d));
                }
            }
            Form form = new Form(Name.of(crfName), null, null, top, new ArrayList<>(enumerations.values()));
            return new CrfReconstruction(crfName, crfRow.value(Column.VERSION), form, FormValidator.validate(form), rows, issues,
                    CanonicalForm.fingerprint(form), sourceFingerprint(wb));
        }

        private Section section(SectionDraft d) {
            List<Section> subs = new ArrayList<>();
            for (SectionDraft s : sections.values()) {
                if (d.label.equals(s.parent)) {
                    subs.add(section(s));
                }
            }
            return new Section(Name.of(d.label), d.title, null, subs, d.questions);
        }

        // ---- CRF sheet ---------------------------------------------------------------------------

        private void crfSheet() {
            for (int i = 1; i < wb.crf().size(); i++) {
                issues.add(new Issue(Severity.ERROR, "OC-CRF-ROWS", null, wb.crf().get(i).row(),
                        "The CRF sheet has more than one row. A template defines one version of one CRF; only the first row is used."));
            }
            for (Column c : List.of(Column.VERSION, Column.VERSION_DESCRIPTION, Column.REVISION_NOTES)) {
                if (crfRow.isBlank(c)) {
                    issues.add(new Issue(Severity.WARNING, "OC-REQUIRED-VALUE", null, crfRow.row(),
                            "The CRF sheet has no " + c.header() + ", which OpenClinica requires."));
                }
            }
            for (int i = 0; i < wb.crf().size(); i++) {
                SheetRow r = wb.crf().get(i);
                List<PropertyMapping> props = new ArrayList<>();
                for (Column c : Column.of(Sheet.CRF)) {
                    if (r.isBlank(c)) {
                        continue;
                    }
                    props.add(switch (c) {
                        case CRF_NAME -> i == 0 ? new PropertyMapping(c.header(), MappingClass.EXACT, "Form.name", null)
                                : new PropertyMapping(c.header(), MappingClass.PRESERVED, null, "extra CRF row; not used");
                        case VERSION -> new PropertyMapping(c.header(), MappingClass.PRESERVED, null,
                                "the CRF version; recorded as the design's source version (provenance, O9)");
                        case VERSION_DESCRIPTION, REVISION_NOTES -> new PropertyMapping(c.header(), MappingClass.PRESERVED, null,
                                "version documentation; not part of the form language");
                        default -> throw new IllegalStateException(c.name());
                    });
                }
                extras(r, props);
                rows.add(new RowMapping(Sheet.CRF, r.row(), r.value(Column.CRF_NAME), Disposition.NOT_REPRESENTED,
                        i == 0 ? "Form " + r.value(Column.CRF_NAME) : null, null, props));
            }
        }

        // ---- Sections sheet ----------------------------------------------------------------------

        private void sectionsSheet() {
            List<SheetRow> accepted = new ArrayList<>();
            for (SheetRow r : wb.sections()) {
                String label = r.value(Column.SECTION_LABEL);
                String target = null;
                if (label.isEmpty()) {
                    issues.add(new Issue(Severity.ERROR, "OC-SECTION-LABEL", null, r.row(),
                            "A row of the Sections sheet has no SECTION_LABEL, so no item can refer to it. OpenClinica rejects such a template."));
                } else if (sections.containsKey(label)) {
                    issues.add(new Issue(Severity.ERROR, "OC-SECTION-DUPLICATE", label, r.row(),
                            "Section label '" + label + "' is used twice on the Sections sheet; labels must be unique. The second row is not used."));
                } else {
                    if (r.value(Column.SECTION_TITLE).isEmpty()) {
                        issues.add(new Issue(Severity.WARNING, "OC-REQUIRED-VALUE", label, r.row(),
                                "Section '" + label + "' has no SECTION_TITLE, which OpenClinica requires."));
                    }
                    sections.put(label, new SectionDraft(r, label, plain(r.get(Column.SECTION_TITLE))));
                    accepted.add(r);
                    target = "Section " + label;
                }
                rows.add(new RowMapping(Sheet.SECTIONS, r.row(), label, Disposition.NOT_REPRESENTED, target, null, sectionProps(r, target != null)));
            }
            resolveParents(accepted);
        }

        /** Chapter 3 {@code subsectionOf}: PARENT_SECTION names the parent's SECTION_TITLE. */
        private void resolveParents(List<SheetRow> accepted) {
            Map<String, List<String>> byTitle = new LinkedHashMap<>();
            for (SectionDraft d : sections.values()) {
                byTitle.computeIfAbsent(d.row.value(Column.SECTION_TITLE), k -> new ArrayList<>()).add(d.label);
            }
            for (SheetRow r : accepted) {
                String parentTitle = r.value(Column.PARENT_SECTION);
                if (parentTitle.isEmpty()) {
                    continue;
                }
                SectionDraft d = sections.get(r.value(Column.SECTION_LABEL));
                List<String> candidates = byTitle.getOrDefault(parentTitle, List.of()).stream().filter(l -> !l.equals(d.label)).toList();
                if (candidates.size() == 1) {
                    d.parent = candidates.get(0);
                } else if (candidates.isEmpty()) {
                    issues.add(new Issue(Severity.WARNING, "OC-PARENT-SECTION-UNKNOWN", d.label, r.row(),
                            "PARENT_SECTION '" + parentTitle + "' is not the title of another section, so section '" + d.label
                                    + "' is kept at the top level. The value is kept unchanged."));
                } else {
                    issues.add(new Issue(Severity.UNSUPPORTED, "OC-PARENT-SECTION-AMBIGUOUS", d.label, r.row(),
                            "PARENT_SECTION '" + parentTitle + "' matches the title of more than one section (" + String.join(", ", candidates)
                                    + "), so section '" + d.label + "' is kept at the top level. The value is kept unchanged."));
                }
            }
            // A cycle of parents cannot be a hierarchy: every section on the cycle stays at the top level.
            // All cycles are found before any is broken, so the result does not depend on sheet order.
            Map<String, List<String>> onCycle = new LinkedHashMap<>();
            for (SectionDraft d : sections.values()) {
                List<String> path = new ArrayList<>();
                String p = d.label;
                while (p != null && !path.contains(p)) {
                    path.add(p);
                    p = sections.get(p).parent;
                }
                if (p != null) {
                    List<String> cycle = path.subList(path.indexOf(p), path.size());
                    cycle.forEach(member -> onCycle.putIfAbsent(member, List.copyOf(cycle)));
                }
            }
            for (SectionDraft d : sections.values()) {
                List<String> cycle = onCycle.get(d.label);
                if (cycle != null) {
                    issues.add(new Issue(Severity.UNSUPPORTED, "OC-PARENT-SECTION-CYCLE", d.label, d.row.row(),
                            "The PARENT_SECTION values of sections " + String.join(", ", cycle)
                                    + " form a cycle, so section '" + d.label + "' is kept at the top level. The value is kept unchanged."));
                    d.parent = null;
                }
            }
        }

        private List<PropertyMapping> sectionProps(SheetRow r, boolean accepted) {
            List<PropertyMapping> props = new ArrayList<>();
            SectionDraft d = accepted ? sections.get(r.value(Column.SECTION_LABEL)) : null;
            for (Column c : Column.of(Sheet.SECTIONS)) {
                String v = r.get(c);
                if (v.isBlank()) {
                    continue;
                }
                props.add(switch (c) {
                    case SECTION_LABEL -> accepted ? new PropertyMapping(c.header(), MappingClass.EXACT, "Section.name (O1)", null)
                            : new PropertyMapping(c.header(), MappingClass.PRESERVED, null, "row not used");
                    case SECTION_TITLE -> accepted
                            ? new PropertyMapping(c.header(), HtmlText.hasMarkup(v) ? MappingClass.APPROXIMATE : MappingClass.EXACT,
                                    "Section.text (O1)", HtmlText.hasMarkup(v) ? "formatting removed; original kept" : null)
                            : new PropertyMapping(c.header(), MappingClass.PRESERVED, null, "row not used");
                    case SUBTITLE, INSTRUCTIONS -> new PropertyMapping(c.header(), MappingClass.PRESERVED, null,
                            "text displayed with the section; not part of the section text (O1)");
                    case PARENT_SECTION -> d != null && d.parent != null
                            ? new PropertyMapping(c.header(), MappingClass.EXACT, "subsection of Section " + d.parent, null)
                            : new PropertyMapping(c.header(), MappingClass.UNSUPPORTED, null, "parent not resolved; kept at the top level");
                    case SECTION_PAGE_NUMBER, BORDERS -> new PropertyMapping(c.header(), MappingClass.PRESERVED, null, "presentation only");
                    default -> throw new IllegalStateException(c.name());
                });
            }
            extras(r, props);
            return props;
        }

        // ---- Groups sheet ------------------------------------------------------------------------

        private void groupsSheet() {
            for (SheetRow r : wb.groups()) {
                String label = r.value(Column.GROUP_LABEL);
                boolean used = false;
                if (label.isEmpty()) {
                    issues.add(new Issue(Severity.WARNING, "OC-GROUP-LABEL", null, r.row(),
                            "A row of the Groups sheet has no GROUP_LABEL, so no item can belong to it. It is kept unchanged."));
                } else if (groups.containsKey(label)) {
                    issues.add(new Issue(Severity.ERROR, "OC-GROUP-DUPLICATE", label, r.row(),
                            "Group label '" + label + "' is used twice on the Groups sheet; labels must be unique. The second row is not used."));
                } else {
                    groups.put(label, r);
                    used = true;
                    if (OcRules.grid(r.get(Column.GROUP_LAYOUT)).isEmpty()) {
                        issues.add(new Issue(Severity.WARNING, "OC-GROUP-LAYOUT", label, r.row(),
                                "GROUP_LAYOUT '" + r.value(Column.GROUP_LAYOUT) + "' is neither GRID nor NON-REPEATING; the group is treated as non-repeating."));
                    }
                    if (OcRules.hidden(r.get(Column.GROUP_DISPLAY_STATUS)).isEmpty()) {
                        issues.add(new Issue(Severity.WARNING, "OC-DISPLAY-STATUS", label, r.row(),
                                "GROUP_DISPLAY_STATUS '" + r.value(Column.GROUP_DISPLAY_STATUS) + "' is neither SHOW nor HIDE; it is treated as SHOW."));
                    }
                }
                boolean grid = used && isGrid(r);
                List<PropertyMapping> props = new ArrayList<>();
                for (Column c : Column.of(Sheet.GROUPS)) {
                    String v = r.get(c);
                    if (v.isBlank()) {
                        continue;
                    }
                    props.add(switch (c) {
                        case GROUP_LABEL, GROUP_LAYOUT -> grid
                                ? new PropertyMapping(c.header(), MappingClass.APPROXIMATE, "Question.multiplicity 0..* of its items (O3)",
                                        "repeating table: its items may have several answers; which answers form one row is not represented")
                                : new PropertyMapping(c.header(), MappingClass.PRESERVED, null,
                                        "non-repeating (logical) group: no contribution to the semantics of the data (Chapter 3)");
                        case GROUP_HEADER, GROUP_REPEAT_NUMBER -> new PropertyMapping(c.header(), MappingClass.PRESERVED, null, "presentation only");
                        case GROUP_REPEAT_MAX -> new PropertyMapping(c.header(), MappingClass.PRESERVED, null,
                                "maximum number of rows, enforced by OpenClinica's data-entry screens only; not represented (O3)");
                        case GROUP_DISPLAY_STATUS -> OcRules.hidden(v).orElse(false)
                                ? new PropertyMapping(c.header(), MappingClass.UNSUPPORTED, null,
                                        "hidden until an OpenClinica Rule shows it; the Rule is not part of the template (O7)")
                                : new PropertyMapping(c.header(), MappingClass.PRESERVED, null, "shown");
                        default -> throw new IllegalStateException(c.name());
                    });
                }
                extras(r, props);
                rows.add(new RowMapping(Sheet.GROUPS, r.row(), label, Disposition.NOT_REPRESENTED,
                        grid ? "repeating group (O3)" : null, null, props));
            }
        }

        private static boolean isGrid(SheetRow group) {
            return OcRules.grid(group.get(Column.GROUP_LAYOUT)).orElse(false);
        }

        // ---- Items sheet -------------------------------------------------------------------------

        private void itemsSheet() {
            // Pass 1: accept items, build the value spaces (so that conditions can refer to any item).
            Set<String> names = new HashSet<>();
            Map<String, ValueSpace> valueSpaces = new LinkedHashMap<>();
            for (SheetRow r : wb.items()) {
                String name = r.value(Column.ITEM_NAME);
                if (name.isEmpty()) {
                    issues.add(new Issue(Severity.ERROR, "OC-ITEM-NAME", null, r.row(),
                            "A row of the Items sheet has no ITEM_NAME. OpenClinica rejects such a template."));
                    rejectedItemRows.add(r.row());
                    continue;
                }
                if (!names.add(name)) {
                    issues.add(new Issue(Severity.ERROR, "OC-ITEM-DUPLICATE", name, r.row(),
                            "Item name '" + name + "' is used twice; item names must be unique in a CRF. The second row is not used."));
                    rejectedItemRows.add(r.row());
                    continue;
                }
                acceptedItems.add(r);
                Optional<OcRules.ResponseTypeRule> rule = OcRules.responseType(r.get(Column.RESPONSE_TYPE));
                if (rule.isPresent() && rule.get().question() && sections.containsKey(r.value(Column.ITEM_SECTION_LABEL))) {
                    valueSpaces.put(name, valueSpace(r, rule.get()));
                }
            }
            Map<String, Integer> notQuestions = new TreeMap<>();
            Map<String, List<String>> gridItems = new LinkedHashMap<>();
            Map<String, Set<String>> gridSections = new LinkedHashMap<>();
            // Pass 2: questions and constraints, in sheet order.
            for (SheetRow r : wb.items()) {
                String name = r.value(Column.ITEM_NAME);
                if (rejectedItemRows.contains(r.row())) {
                    rows.add(new RowMapping(Sheet.ITEMS, r.row(), name, Disposition.NOT_REPRESENTED, null, null, itemProps(r, null, null)));
                    continue;
                }
                String sectionLabel = r.value(Column.ITEM_SECTION_LABEL);
                SectionDraft section = sections.get(sectionLabel);
                String groupLabel = r.value(Column.ITEM_GROUP_LABEL);
                SheetRow group = groupLabel.isEmpty() ? null : groups.get(groupLabel);
                if (!groupLabel.isEmpty() && group == null) {
                    issues.add(new Issue(Severity.ERROR, "OC-GROUP-UNKNOWN", name, r.row(),
                            "Item '" + name + "' belongs to group '" + groupLabel + "', which is not on the Groups sheet. OpenClinica rejects such a template."));
                }
                Optional<OcRules.ResponseTypeRule> rule = OcRules.responseType(r.get(Column.RESPONSE_TYPE));
                if (section == null) {
                    issues.add(new Issue(Severity.ERROR, "OC-SECTION-UNKNOWN", name, r.row(),
                            "Item '" + name + "' is in section '" + sectionLabel + "', which is not on the Sections sheet."
                                    + " OpenClinica rejects such a template; the item is not represented, but it is kept unchanged."));
                    rows.add(new RowMapping(Sheet.ITEMS, r.row(), name, Disposition.NOT_REPRESENTED, null, sectionLabel, itemProps(r, null, null)));
                    continue;
                }
                if (rule.isEmpty()) {
                    issues.add(new Issue(Severity.UNSUPPORTED, "OC-RESPONSE-TYPE-UNKNOWN", name, r.row(),
                            "The response type '" + r.value(Column.RESPONSE_TYPE) + "' is not an OpenClinica 3 response type, so the item"
                                    + " cannot be represented as a question. All of its properties are kept unchanged."));
                    notQuestions.merge("unknown type '" + r.value(Column.RESPONSE_TYPE) + "'", 1, Integer::sum);
                    rows.add(new RowMapping(Sheet.ITEMS, r.row(), name, Disposition.NOT_REPRESENTED, null, sectionLabel, itemProps(r, null, null)));
                    continue;
                }
                if (!rule.get().question()) {
                    notQuestions.merge(OcRules.normaliseResponseType(r.get(Column.RESPONSE_TYPE)), 1, Integer::sum);
                    rows.add(new RowMapping(Sheet.ITEMS, r.row(), name, Disposition.NOT_REPRESENTED, null, sectionLabel, itemProps(r, null, rule.get())));
                    continue;
                }
                boolean grid = group != null && isGrid(group);
                if (grid) {
                    gridItems.computeIfAbsent(groupLabel, k -> new ArrayList<>()).add(name);
                    gridSections.computeIfAbsent(groupLabel, k -> new LinkedHashSet<>()).add(sectionLabel);
                }
                ValueSpace vs = valueSpaces.get(name);
                Multiplicity mult = grid ? Multiplicity.ZERO_OR_MORE : rule.get().multiplicity();
                Question q = new Question(Name.of(name), questionText(r), constraint(r, vs, sectionLabel, group, valueSpaces),
                        mult, Units.of(r.value(Column.UNITS).isEmpty() ? null : r.value(Column.UNITS)), vs);
                section.questions.add(q);
                questionsByName.put(name, q);
                questionSection.put(name, sectionLabel);
                otherItemIssues(r, q);
                rows.add(new RowMapping(Sheet.ITEMS, r.row(), name, Disposition.QUESTION, "Question " + name, sectionLabel,
                        itemProps(r, q, rule.get())));
            }
            for (Map.Entry<String, List<String>> g : gridItems.entrySet()) {
                SheetRow gr = groups.get(g.getKey());
                issues.add(new Issue(Severity.UNSUPPORTED, "OC-GRID-ROWS", null, gr.row(),
                        "Group '" + g.getKey() + "' is a repeating table (GRID): each row records one entry across the items "
                                + String.join(", ", g.getValue()) + ". The form language has no structured value space, so each of"
                                + " these items is a question that may have several answers (0..*), and which answers belong to the"
                                + " same row is not represented (O3). The group is kept unchanged."));
                if (gridSections.get(g.getKey()).size() > 1) {
                    issues.add(new Issue(Severity.WARNING, "OC-GRID-SECTIONS", null, gr.row(),
                            "The items of repeating group '" + g.getKey() + "' are in more than one section ("
                                    + String.join(", ", gridSections.get(g.getKey())) + "); OpenClinica requires a GRID group to be in one section."));
                }
            }
            if (!notQuestions.isEmpty()) {
                StringBuilder sb = new StringBuilder();
                notQuestions.forEach((t, n) -> sb.append(sb.length() == 0 ? "" : ", ").append(n).append(' ').append(t));
                issues.add(new Issue(Severity.INFO, "OC-NOT-QUESTIONS", null, 0,
                        "Items that are not questions in the independent form language (" + sb
                                + ") are kept unchanged as OpenClinica source information."));
            }
        }

        /** O2: the text shown to the left of the input; failing that, the text to its right. */
        private Text questionText(SheetRow r) {
            if (!r.value(Column.LEFT_ITEM_TEXT).isEmpty()) {
                return plain(r.get(Column.LEFT_ITEM_TEXT));
            }
            if (!r.value(Column.RIGHT_ITEM_TEXT).isEmpty()) {
                return plain(r.get(Column.RIGHT_ITEM_TEXT));
            }
            issues.add(new Issue(Severity.INFO, "OC-NO-QUESTION-TEXT", r.value(Column.ITEM_NAME), r.row(),
                    "The item has no LEFT_ITEM_TEXT or RIGHT_ITEM_TEXT, so the question has no text. Its DESCRIPTION_LABEL and"
                            + " any HEADER are kept unchanged."));
            return null;
        }

        // ---- Value spaces ------------------------------------------------------------------------

        private ValueSpace valueSpace(SheetRow r, OcRules.ResponseTypeRule rule) {
            String name = r.value(Column.ITEM_NAME);
            switch (rule.source()) {
                case FIXED_DATATYPE:
                    return DataType.of(rule.fixed());
                case DATA_TYPE: {
                    OcRules.DataTypeRule dt = OcRules.dataType(r.get(Column.DATA_TYPE), rule.longText());
                    if (dt.mapping() == MappingClass.UNSUPPORTED) {
                        issues.add(new Issue(Severity.UNSUPPORTED, "OC-DATA-TYPE-UNKNOWN", name, r.row(),
                                "The data type '" + r.value(Column.DATA_TYPE) + "' is not an OpenClinica 3 data type, so the kind of answer"
                                        + " is unknown. The answer is treated as text; the data type is kept unchanged."));
                    } else if (dt.mapping() == MappingClass.APPROXIMATE) {
                        issues.add(new Issue(Severity.WARNING, "OC-DATA-TYPE-APPROXIMATE", name, r.row(),
                                "Data type '" + r.value(Column.DATA_TYPE) + "' is represented as '" + dt.dataType() + "': " + dt.note() + "."));
                    }
                    return DataType.of(dt.dataType());
                }
                case OPTIONS:
                    return enumeration(r);
                default:
                    throw new IllegalStateException("no value space rule");
            }
        }

        /** O8: one Enumeration per RESPONSE_LABEL, defined by its first item with options. */
        private Enumeration enumeration(SheetRow r) {
            String name = r.value(Column.ITEM_NAME);
            String label = r.value(Column.RESPONSE_LABEL);
            List<String> options = OcRules.splitList(r.get(Column.RESPONSE_OPTIONS_TEXT));
            List<String> values = OcRules.splitList(r.get(Column.RESPONSE_VALUES_OR_CALCULATIONS));
            if (label.isEmpty()) {
                issues.add(new Issue(Severity.ERROR, "OC-RESPONSE-LABEL-MISSING", name, r.row(),
                        "This " + r.value(Column.RESPONSE_TYPE) + " item has no RESPONSE_LABEL, which OpenClinica requires to identify its"
                                + " response options."));
                label = name;
            }
            Enumeration known = enumerations.get(label);
            if (options.isEmpty() && values.isEmpty()) {
                if (known != null) {
                    return known;
                }
                issues.add(new Issue(Severity.ERROR, "OC-OPTIONS-MISSING", name, r.row(),
                        "This " + r.value(Column.RESPONSE_TYPE) + " item has no response options, and RESPONSE_LABEL '" + label
                                + "' is not defined by an earlier item."));
                Enumeration empty = new Enumeration(Name.of(OcRules.enumerationName(label)), null, List.of());
                enumerations.put(label, empty);
                return empty;
            }
            if (options.size() != values.size()) {
                issues.add(new Issue(Severity.ERROR, "OC-OPTIONS-COUNT", name, r.row(),
                        "There are " + options.size() + " response options but " + values.size() + " response values; they must match"
                                + " one to one. OpenClinica rejects such a template. A comma inside an option must be written \\, ."));
            }
            List<EnumItem> items = new ArrayList<>();
            List<String> badCodes = new ArrayList<>();
            for (int i = 0; i < Math.min(options.size(), values.size()); i++) {
                String text = HtmlText.toPlainText(options.get(i));
                items.add(EnumItem.of(values.get(i), text.isEmpty() ? null : text));
                if (!OcRules.codeConforms(values.get(i), r.get(Column.DATA_TYPE))) {
                    badCodes.add(values.get(i));
                }
            }
            if (!badCodes.isEmpty()) {
                issues.add(new Issue(Severity.WARNING, "OC-CODE-DATA-TYPE", name, r.row(),
                        "Response value(s) " + String.join(", ", badCodes) + " do not match the item's DATA_TYPE "
                                + r.value(Column.DATA_TYPE) + "; OpenClinica may reject the template."));
            }
            if (known != null) {
                if (!known.items().equals(items)) {
                    issues.add(new Issue(Severity.ERROR, "OC-RESPONSE-LABEL-CONFLICT", name, r.row(),
                            "RESPONSE_LABEL '" + label + "' was defined earlier with different options or values. A reused label must have"
                                    + " exactly the same options and values (or none); OpenClinica rejects the template otherwise."
                                    + " The earlier definition is used."));
                }
                return known;
            }
            Enumeration e = new Enumeration(Name.of(OcRules.enumerationName(label)), null, items);
            enumerations.put(label, e);
            return e;
        }

        // ---- Constraints (O6, O7) ----------------------------------------------------------------

        private Constraint constraint(SheetRow r, ValueSpace vs, String sectionLabel, SheetRow group,
                Map<String, ValueSpace> valueSpaces) {
            String name = r.value(Column.ITEM_NAME);
            Expression.Path self = Expression.Path.of(name);
            List<Constraint> parts = new ArrayList<>();

            Optional<Boolean> req = OcRules.required(r.get(Column.REQUIRED));
            if (req.isEmpty()) {
                issues.add(new Issue(Severity.WARNING, "OC-REQUIRED-VALUE-UNKNOWN", name, r.row(),
                        "REQUIRED is '" + r.value(Column.REQUIRED) + "', which is neither 1 nor 0; the item is treated as not required."));
            }
            boolean required = req.orElse(false);
            Optional<Boolean> idsHidden = OcRules.hidden(r.get(Column.ITEM_DISPLAY_STATUS));
            if (idsHidden.isEmpty()) {
                issues.add(new Issue(Severity.WARNING, "OC-DISPLAY-STATUS", name, r.row(),
                        "ITEM_DISPLAY_STATUS '" + r.value(Column.ITEM_DISPLAY_STATUS) + "' is neither SHOW nor HIDE; it is treated as SHOW."));
            }
            boolean hidden = idsHidden.orElse(false);
            boolean groupHidden = group != null && OcRules.hidden(group.get(Column.GROUP_DISPLAY_STATUS)).orElse(false);
            String scdRaw = r.get(Column.SIMPLE_CONDITIONAL_DISPLAY);

            if (groupHidden) {
                issues.add(new Issue(Severity.UNSUPPORTED, "OC-HIDDEN-BY-RULE", name, r.row(),
                        "The item's group '" + group.value(Column.GROUP_LABEL) + "' is hidden until an OpenClinica Rule shows it. Rules are"
                                + " defined in a separate rules file, not in the CRF template, so when the item is shown is not known"
                                + " and is not represented." + (required ? " Its requirement, which holds only when shown, is not represented either." : "")));
            } else if (hidden && !scdRaw.isBlank()) {
                Translation t = scd(r, sectionLabel, valueSpaces);
                if (t.constraint != null) {
                    parts.add(required ? Constraint.requiredWhenShown(self, t.constraint) : Constraint.showIf(self, t.constraint));
                } else {
                    issues.add(new Issue(Severity.UNSUPPORTED, "OC-SCD-UNSUPPORTED", name, r.row(),
                            "The simple conditional display (when this item is shown) could not be translated because " + t.reason
                                    + ". It is kept unchanged." + (required ? " The item is required only when shown, so its requirement is"
                                    + " not represented either." : "")));
                }
            } else if (hidden) {
                issues.add(new Issue(Severity.UNSUPPORTED, "OC-HIDDEN-BY-RULE", name, r.row(),
                        "The item is hidden (ITEM_DISPLAY_STATUS HIDE) until an OpenClinica Rule shows it. Rules are defined in a"
                                + " separate rules file, not in the CRF template, so when the item is shown is not known and is not represented."
                                + (required ? " Its requirement, which holds only when shown, is not represented either." : "")));
            } else {
                if (!scdRaw.isBlank()) {
                    issues.add(new Issue(Severity.WARNING, "OC-SCD-INEFFECTIVE", name, r.row(),
                            "SIMPLE_CONDITIONAL_DISPLAY has an effect only when ITEM_DISPLAY_STATUS is HIDE; here the item is always"
                                    + " shown, so the condition does nothing in OpenClinica and is not represented. It is kept unchanged."));
                }
                if (required) {
                    parts.add(Constraint.required(self));
                }
            }

            String validation = r.value(Column.VALIDATION);
            if (!validation.isEmpty()) {
                Optional<List<Constraint>> v = validationConstraints(r, self, vs);
                v.ifPresent(parts::addAll);
            }
            return parts.isEmpty() ? null : Constraint.and(parts);
        }

        private static final class Translation {
            final Constraint constraint;
            final String reason;

            Translation(Constraint constraint, String reason) {
                this.constraint = constraint;
                this.reason = reason;
            }
        }

        /** Chapter 3: "show f if c" with c = (ITEM_NAME = RESPONSE_VALUE). */
        private Translation scd(SheetRow r, String sectionLabel, Map<String, ValueSpace> valueSpaces) {
            Optional<OcRules.SimpleConditionalDisplay> scd = OcRules.simpleConditionalDisplay(r.get(Column.SIMPLE_CONDITIONAL_DISPLAY));
            if (scd.isEmpty()) {
                return new Translation(null, "it is not of the form ITEM_NAME, RESPONSE_VALUE, Message");
            }
            String trigger = scd.get().item();
            ValueSpace tvs = valueSpaces.get(trigger);
            SheetRow triggerRow = acceptedItems.stream().filter(x -> x.value(Column.ITEM_NAME).equals(trigger)).findFirst().orElse(null);
            if (triggerRow == null) {
                return new Translation(null, "the item it depends on, '" + trigger + "', is not in this CRF");
            }
            if (!(tvs instanceof Enumeration e)) {
                return new Translation(null, "the item it depends on, '" + trigger + "', has no response options"
                        + " (OpenClinica applies simple conditional display only to items with options)");
            }
            Optional<OcRules.ResponseTypeRule> trule = OcRules.responseType(triggerRow.get(Column.RESPONSE_TYPE));
            if (trule.isPresent() && trule.get().multiplicity() != null && trule.get().multiplicity().isUnbounded()) {
                return new Translation(null, "the item it depends on, '" + trigger + "', allows several options to be chosen, and the"
                        + " constraint language cannot test whether one particular option is among those chosen");
            }
            if (!triggerRow.value(Column.ITEM_SECTION_LABEL).equals(sectionLabel)) {
                return new Translation(null, "the item it depends on, '" + trigger + "', is in another section, and OpenClinica applies"
                        + " simple conditional display only within a section");
            }
            String value = scd.get().value();
            if (e.items().stream().noneMatch(i -> i.code().equals(value))) {
                return new Translation(null, "'" + value + "' is not one of the response values of '" + trigger + "'");
            }
            Expression lit = OcRules.isNumber(value) ? Expression.NumberLiteral.of(value) : new Expression.StringLiteral(value);
            return new Translation(Constraint.eq(Expression.Path.of(trigger), lit), null);
        }

        /** O6: numeric {@code func:} checks as constraints; everything else is kept and reported. */
        private Optional<List<Constraint>> validationConstraints(SheetRow r, Expression.Path self, ValueSpace vs) {
            String name = r.value(Column.ITEM_NAME);
            String raw = r.value(Column.VALIDATION);
            OcRules.Validation v = OcRules.validation(raw);
            boolean numeric = vs instanceof DataType dt && (dt.name().value().equals("integer") || dt.name().value().equals("decimal"));
            if (v.kind().equals("regexp")) {
                issues.add(new Issue(Severity.UNSUPPORTED, "OC-VALIDATION-REGEXP", name, r.row(),
                        "The validation is a regular expression (" + raw + "), which the constraint language cannot express."
                                + " It is kept unchanged with its error message."));
                return Optional.empty();
            }
            Integer arity = v.function() == null ? null : OcRules.FUNCTIONS.get(v.function());
            String why = null;
            if (!v.kind().equals("func")) {
                why = "it is neither 'func:' nor 'regexp:'";
            } else if (arity == null) {
                why = "'" + v.function() + "' is not one of OpenClinica's validation functions (range, gt, lt, gte, lte, eq, ne)";
            } else if (v.args().size() != arity || !v.args().stream().allMatch(OcRules::isNumber)) {
                why = "its arguments are not " + arity + " plain number(s)";
            } else if (!numeric) {
                why = "numeric checks are only represented for INT or REAL answers entered as text";
            }
            if (why != null) {
                issues.add(new Issue(Severity.UNSUPPORTED, "OC-VALIDATION-UNSUPPORTED", name, r.row(),
                        "The validation '" + raw + "' could not be expressed because " + why + ". It is kept unchanged."));
                return Optional.empty();
            }
            List<Expression> a = v.args().stream().map(x -> (Expression) Expression.NumberLiteral.of(x)).toList();
            List<Constraint> out = switch (v.function()) {
                case "range" -> List.of(Constraint.le(a.get(0), self), Constraint.le(self, a.get(1)));
                case "gt" -> List.of(new Constraint.Relation(RelOp.LT, a.get(0), self));
                case "lt" -> List.of(new Constraint.Relation(RelOp.LT, self, a.get(0)));
                case "gte" -> List.of(Constraint.le(a.get(0), self));
                case "lte" -> List.of(Constraint.le(self, a.get(0)));
                case "eq" -> List.of(Constraint.eq(self, a.get(0)));
                case "ne" -> List.of(new Constraint.Relation(RelOp.NE, self, a.get(0)));
                default -> throw new IllegalStateException(v.function());
            };
            return Optional.of(out);
        }

        /** DEFAULT_VALUE that is one of the options: OpenClinica saves it even if not chosen (O10). */
        private void otherItemIssues(SheetRow r, Question q) {
            String def = r.value(Column.DEFAULT_VALUE);
            if (!def.isEmpty() && q.valueSpace() instanceof Enumeration e
                    && e.items().stream().anyMatch(i -> i.code().equals(def) || (i.text() != null && i.text().value().equals(def)))) {
                issues.add(new Issue(Severity.WARNING, "OC-DEFAULT-VALUE", q.name().value(), r.row(),
                        "The default value '" + def + "' is one of the response options, so OpenClinica records it even when the person"
                                + " entering data does not choose it. This is kept unchanged but not represented."));
            }
        }

        // ---- Property trace ----------------------------------------------------------------------

        private List<PropertyMapping> itemProps(SheetRow r, Question q, OcRules.ResponseTypeRule rule) {
            List<PropertyMapping> out = new ArrayList<>();
            boolean question = q != null;
            String name = r.value(Column.ITEM_NAME);
            boolean hasConstraintIssue = issues.stream().anyMatch(i -> name.equals(i.fieldName())
                    && (i.code().equals("OC-SCD-UNSUPPORTED") || i.code().equals("OC-HIDDEN-BY-RULE")));
            for (Column c : Column.of(Sheet.ITEMS)) {
                String v = r.get(c);
                if (v.isBlank()) {
                    continue;
                }
                out.add(itemProp(c, v, r, q, question, rule, hasConstraintIssue));
            }
            extras(r, out);
            return out;
        }

        private PropertyMapping itemProp(Column c, String v, SheetRow r, Question q, boolean question,
                OcRules.ResponseTypeRule rule, boolean constraintLost) {
            String h = c.header();
            PropertyMapping preserved = new PropertyMapping(h, MappingClass.PRESERVED, null, question ? null : "item not represented");
            switch (c) {
                case ITEM_NAME:
                    return question ? new PropertyMapping(h, MappingClass.EXACT, "Question.name", null) : preserved;
                case ITEM_SECTION_LABEL:
                    return question ? new PropertyMapping(h, MappingClass.EXACT, "the Section the question belongs to", null) : preserved;
                case LEFT_ITEM_TEXT:
                    return question ? textMapping(h, v, "Question.text (O2)") : preserved;
                case RIGHT_ITEM_TEXT:
                    if (question && r.value(Column.LEFT_ITEM_TEXT).isEmpty()) {
                        return textMapping(h, v, "Question.text (O2)");
                    }
                    return new PropertyMapping(h, question ? MappingClass.APPROXIMATE : MappingClass.PRESERVED, null,
                            question ? "shown to the right of the input; not part of the question text (O2); kept unchanged" : "item not represented");
                case UNITS:
                    return question ? new PropertyMapping(h, MappingClass.EXACT, "Question.units", null) : preserved;
                case DESCRIPTION_LABEL:
                    return new PropertyMapping(h, MappingClass.PRESERVED, null, "data-dictionary description, not shown on the form");
                case RESPONSE_TYPE:
                    if (rule == null) {
                        return new PropertyMapping(h, question ? MappingClass.EXACT : MappingClass.UNSUPPORTED, null, "unknown response type");
                    }
                    return question ? new PropertyMapping(h, MappingClass.EXACT, "Question.valueSpace, Question.multiplicity", rule.note())
                            : new PropertyMapping(h, MappingClass.PRESERVED, null, rule.note());
                case RESPONSE_LABEL:
                    return question && q.valueSpace() instanceof Enumeration e
                            ? new PropertyMapping(h, MappingClass.EXACT, "Enumeration " + e.name() + " (O8)", null)
                            : new PropertyMapping(h, MappingClass.PRESERVED, null, "no response options");
                case RESPONSE_OPTIONS_TEXT:
                case RESPONSE_VALUES_OR_CALCULATIONS:
                    if (question && q.valueSpace() instanceof Enumeration e) {
                        boolean markup = c == Column.RESPONSE_OPTIONS_TEXT && HtmlText.hasMarkup(v);
                        return new PropertyMapping(h, markup ? MappingClass.APPROXIMATE : MappingClass.EXACT,
                                "Enumeration " + e.name() + (c == Column.RESPONSE_OPTIONS_TEXT ? " item texts" : " item codes"),
                                markup ? "formatting removed; original kept" : null);
                    }
                    return new PropertyMapping(h, MappingClass.PRESERVED, null,
                            rule != null && !rule.question() ? "calculation; derived value not represented (O4)" : "not used by this response type");
                case DATA_TYPE:
                    if (question && q.valueSpace() instanceof DataType dt) {
                        OcRules.DataTypeRule d = OcRules.dataType(v, rule != null && rule.longText());
                        return new PropertyMapping(h, d.mapping(), "DataType " + dt.name(), d.note());
                    }
                    return new PropertyMapping(h, MappingClass.PRESERVED, null,
                            question ? "data type of the response values (codes)" : "item not represented");
                case VALIDATION: {
                    if (!question) {
                        return preserved;
                    }
                    boolean lost = issues.stream().anyMatch(i -> r.value(Column.ITEM_NAME).equals(i.fieldName())
                            && i.code().startsWith("OC-VALIDATION"));
                    return lost ? new PropertyMapping(h, MappingClass.UNSUPPORTED, null, "not expressible in the constraint language; kept unchanged")
                            : new PropertyMapping(h, MappingClass.EXACT, "Question.constraint (O6)", null);
                }
                case VALIDATION_ERROR_MESSAGE:
                    return new PropertyMapping(h, MappingClass.PRESERVED, null, "message shown when the validation fails");
                case REQUIRED:
                    if (!question) {
                        return preserved;
                    }
                    if (OcRules.required(v).orElse(false) && constraintLost) {
                        return new PropertyMapping(h, MappingClass.UNSUPPORTED, null, "required only when shown, and when it is shown is not known");
                    }
                    return new PropertyMapping(h, MappingClass.EXACT, "Question.constraint (required)", null);
                case ITEM_DISPLAY_STATUS:
                case SIMPLE_CONDITIONAL_DISPLAY: {
                    if (!question) {
                        return preserved;
                    }
                    boolean hide = OcRules.hidden(r.get(Column.ITEM_DISPLAY_STATUS)).orElse(false);
                    if (c == Column.ITEM_DISPLAY_STATUS && !hide) {
                        return new PropertyMapping(h, MappingClass.PRESERVED, null, "shown");
                    }
                    if (c == Column.SIMPLE_CONDITIONAL_DISPLAY && !hide) {
                        return new PropertyMapping(h, MappingClass.PRESERVED, null, "no effect: the item is not hidden");
                    }
                    return constraintLost
                            ? new PropertyMapping(h, MappingClass.UNSUPPORTED, null, "when the item is shown could not be represented")
                            : new PropertyMapping(h, MappingClass.EXACT, "Question.constraint (show-if, O7)", null);
                }
                case ITEM_GROUP_LABEL: {
                    SheetRow g = groups.get(v.strip());
                    if (question && g != null && isGrid(g)) {
                        return new PropertyMapping(h, MappingClass.APPROXIMATE, "Question.multiplicity 0..* (O3)",
                                "member of a repeating table; the row structure is not represented");
                    }
                    return new PropertyMapping(h, MappingClass.PRESERVED, null, "non-repeating (logical) group: not represented (Chapter 3)");
                }
                case DEFAULT_VALUE:
                    return new PropertyMapping(h, MappingClass.PRESERVED, null, "initial value or prompt shown in the input; not represented (O10)");
                case PHI:
                    return new PropertyMapping(h, MappingClass.PRESERVED, null, "protected-health-information flag; a label, not a classification");
                case WIDTH_DECIMAL:
                    return new PropertyMapping(h, MappingClass.PRESERVED, null, "input width and decimal places; not represented");
                case HEADER:
                case SUBHEADER:
                    return new PropertyMapping(h, MappingClass.PRESERVED, null, "heading displayed above the item; not a section (O1)");
                case QUESTION_NUMBER:
                case COLUMN_NUMBER:
                case ITEM_PAGE_NUMBER:
                case RESPONSE_LAYOUT:
                case PARENT_ITEM:
                    return new PropertyMapping(h, MappingClass.PRESERVED, null, "presentation only");
                default:
                    throw new IllegalStateException("unhandled column " + c);
            }
        }

        private static PropertyMapping textMapping(String h, String v, String target) {
            return HtmlText.hasMarkup(v)
                    ? new PropertyMapping(h, MappingClass.APPROXIMATE, target, "formatting removed; original kept")
                    : new PropertyMapping(h, MappingClass.EXACT, target, null);
        }

        private static void extras(SheetRow r, List<PropertyMapping> props) {
            r.extra().forEach((k, v) -> props.add(new PropertyMapping(k, MappingClass.PRESERVED, null, "not a template column; kept unchanged")));
        }

        private static Text plain(String raw) {
            String t = HtmlText.toPlainText(raw == null ? "" : raw);
            return t.isEmpty() ? null : Text.of(t);
        }
    }

    // ---- Source fingerprint ---------------------------------------------------------------------

    /**
     * SHA-256 over every column of every design row of the template, sheet by sheet in order, each
     * value length-prefixed. The Instructions sheet and cell formatting are not part of the design.
     */
    static String sourceFingerprint(CrfWorkbook wb) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            for (SheetRow r : wb.allRows()) {
                update(md, "row");
                update(md, r.sheet().sheetName());
                for (Column c : Column.of(r.sheet())) {
                    update(md, c.header());
                    update(md, r.get(c));
                }
                for (Map.Entry<String, String> e : r.extra().entrySet()) {
                    update(md, e.getKey());
                    update(md, e.getValue());
                }
            }
            return HexFormat.of().formatHex(md.digest());
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    private static void update(MessageDigest md, String s) {
        byte[] b = s.getBytes(StandardCharsets.UTF_8);
        md.update((b.length + ":").getBytes(StandardCharsets.UTF_8));
        md.update(b);
    }
}
