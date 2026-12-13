package uk.ac.ox.formrepo.redcap.reconstruct;

import uk.ac.ox.formrepo.reconstruct.Disposition;
import uk.ac.ox.formrepo.reconstruct.HtmlText;
import uk.ac.ox.formrepo.reconstruct.Issue;
import uk.ac.ox.formrepo.reconstruct.MappingClass;
import uk.ac.ox.formrepo.reconstruct.PropertyMapping;
import uk.ac.ox.formrepo.reconstruct.Severity;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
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
import uk.ac.ox.formrepo.formlang.model.DataType;
import uk.ac.ox.formrepo.formlang.model.EnumItem;
import uk.ac.ox.formrepo.formlang.model.Enumeration;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.model.Name;
import uk.ac.ox.formrepo.formlang.model.Question;
import uk.ac.ox.formrepo.formlang.model.Section;
import uk.ac.ox.formrepo.formlang.model.Text;
import uk.ac.ox.formrepo.formlang.model.ValueSpace;
import uk.ac.ox.formrepo.formlang.validation.FormValidator;
import uk.ac.ox.formrepo.redcap.source.ActionTags;
import uk.ac.ox.formrepo.redcap.source.ChoiceParser;
import uk.ac.ox.formrepo.redcap.source.Column;
import uk.ac.ox.formrepo.redcap.source.DataDictionary;
import uk.ac.ox.formrepo.redcap.source.Field;
import uk.ac.ox.formrepo.redcap.source.FieldType;
import uk.ac.ox.formrepo.redcap.source.ParseIssue;
import uk.ac.ox.formrepo.redcap.source.ProjectContext;

/**
 * Reconstructs the instruments of a REDCap data dictionary in the independent form language,
 * following the Chapter 3 REDCap translation and rules U1–U8, U13 and U20–U22 (redcap_importer/README.md).
 *
 * <ul>
 *   <li><b>Forms</b>: one per instrument, in order of first appearance; name = instrument name; text
 *       = instrument label when known (API), else absent.</li>
 *   <li><b>Sections</b> (U3): a field with a section header starts a Section named by that field's
 *       name, with the header as its text; fields before the first header form the introduced
 *       section {@code <form>_section0}. A section runs to the next header or the end of the form.
 *       Sections are never inferred from descriptive fields (U2).</li>
 *   <li><b>Questions</b>: fields whose type is in Chapter 3 {@code questionFieldTypes}, named by
 *       field name, text = label as plain text (U6). Other fields are not represented but are kept
 *       in the trace and the source model (U1).</li>
 *   <li><b>Value spaces</b>: see {@link Rules}. Identical choice lists within a form share one
 *       Enumeration, named after its first question (U13).</li>
 *   <li><b>Constraints</b>: built from branching logic, requiredness and numeric bounds with the
 *       Chapter 3 patterns. If the branching logic cannot be translated, neither it nor the
 *       requiredness (which holds only when the field is shown) is represented; both are reported.</li>
 * </ul>
 *
 * <p>The reconstruction is deterministic: the same dictionary and context always give the same
 * result, with the same fingerprints.
 */
public final class Reconstructor {

    private Reconstructor() {
    }

    public static DictionaryReconstruction reconstruct(DataDictionary dd, ProjectContext context) {
        List<Issue> dictIssues = new ArrayList<>();
        for (ParseIssue p : dd.issues()) {
            dictIssues.add(new Issue(p.fatal() ? Severity.ERROR : Severity.WARNING, "RC-SOURCE", null, 0,
                    (p.line() > 0 ? "Line " + p.line() + ": " : "") + p.message()));
        }
        if (!dd.isUsable()) {
            return new DictionaryReconstruction(dd, Rules.TRANSFORMATION_VERSION, List.of(), dictIssues);
        }

        // Instruments in order of first appearance; Chapter 3 assumes each one's rows are contiguous.
        Map<String, List<Field>> byForm = new LinkedHashMap<>();
        String previous = null;
        Set<String> closed = new LinkedHashSet<>();
        Set<String> reportedSplit = new LinkedHashSet<>();
        for (Field f : dd.fields()) {
            String form = f.formName().strip();
            if (previous != null && !previous.equals(form)) {
                closed.add(previous);
            }
            if (closed.contains(form) && reportedSplit.add(form)) {
                dictIssues.add(new Issue(Severity.ERROR, "RC-FORM-NOT-CONTIGUOUS", f.fieldName(), f.row(),
                        "The fields of instrument '" + form + "' are not all together in the data dictionary."
                                + " They have been collected in their source order, but REDCap normally keeps an instrument's fields together;"
                                + " check the export."));
            }
            byForm.computeIfAbsent(form, k -> new ArrayList<>()).add(f);
            previous = form;
        }

        if (context.isEmpty()) {
            dictIssues.add(new Issue(Severity.INFO, "RC-NO-PROJECT-CONTEXT", null, 0,
                    "A data dictionary file does not say which events use each instrument, which instruments repeat,"
                            + " or the instruments' display names. These are therefore not recorded."));
        }

        Field recordId = dd.fields().isEmpty() ? null : dd.fields().get(0);
        List<FormReconstruction> forms = new ArrayList<>();
        for (Map.Entry<String, List<Field>> e : byForm.entrySet()) {
            forms.add(new FormBuilder(e.getKey(), e.getValue(), recordId, context).build());
        }
        return new DictionaryReconstruction(dd, Rules.TRANSFORMATION_VERSION, forms, dictIssues);
    }

    // =========================================================================================

    /** Builds one instrument. */
    private static final class FormBuilder {
        private final String formName;
        private final List<Field> rows;
        private final Field recordId;
        private final ProjectContext context;
        private final Set<String> questionNames = new LinkedHashSet<>();
        private final Map<List<EnumItem>, Enumeration> enumerations = new LinkedHashMap<>();
        private final List<Issue> issues = new ArrayList<>();
        private final List<FieldMapping> mappings = new ArrayList<>();

        /** Sections under construction, in order. */
        private final List<SectionDraft> sections = new ArrayList<>();

        private static final class SectionDraft {
            final String name;
            final Text text;
            final List<Question> questions = new ArrayList<>();

            SectionDraft(String name, Text text) {
                this.name = name;
                this.text = text;
            }
        }

        FormBuilder(String formName, List<Field> rows, Field recordId, ProjectContext context) {
            this.formName = formName;
            this.rows = rows;
            this.recordId = recordId;
            this.context = context;
            for (Field f : rows) {
                if (isQuestion(f) && !f.fieldName().isBlank()) {
                    questionNames.add(f.fieldName());
                }
            }
        }

        private static boolean isQuestion(Field f) {
            return f.fieldType().map(t -> Rules.fieldType(t).question()).orElse(false);
        }

        FormReconstruction build() {
            Map<String, Integer> notRepresented = new TreeMap<>();
            for (Field f : rows) {
                String started = null;
                if (f.hasSectionHeader()) {
                    started = f.fieldName();
                    sections.add(new SectionDraft(f.fieldName(), Text.of(HtmlText.toPlainText(f.sectionHeader()))));
                } else if (sections.isEmpty()) {
                    sections.add(new SectionDraft(Rules.introducedSectionName(formName), null));
                }
                SectionDraft current = sections.get(sections.size() - 1);

                if (isQuestion(f)) {
                    Question q = question(f);
                    current.questions.add(q);
                    mappings.add(new FieldMapping(f.row(), f.line(), f.fieldName(), f.fieldTypeCode(),
                            Disposition.QUESTION, started, current.name, f.fieldName(), properties(f, q, started)));
                } else {
                    notRepresented.merge(f.fieldType().map(FieldType::code).orElse("unknown type '" + f.fieldTypeCode() + "'"),
                            1, Integer::sum);
                    if (f.fieldType().isEmpty()) {
                        issues.add(new Issue(Severity.UNSUPPORTED, "RC-UNKNOWN-FIELD-TYPE", f.fieldName(), f.row(),
                                "The field type '" + f.fieldTypeCode() + "' is not a known REDCap type, so the field cannot be"
                                        + " represented as a question. All of its properties are kept unchanged."));
                    }
                    mappings.add(new FieldMapping(f.row(), f.line(), f.fieldName(), f.fieldTypeCode(),
                            Disposition.NOT_REPRESENTED, started, current.name, null, properties(f, null, started)));
                }
                if (recordId != null && f.row() == recordId.row()) {
                    issues.add(new Issue(Severity.INFO, "RC-RECORD-ID", f.fieldName(), f.row(),
                            "This is the project's record identifier (the first field of the data dictionary)."
                                    + (isQuestion(f) ? " It is represented as a question, as in thesis Chapter 3 Figure 11." : "")));
                }
                actionTagIssues(f);
            }
            if (!notRepresented.isEmpty()) {
                StringBuilder sb = new StringBuilder();
                notRepresented.forEach((t, n) -> sb.append(sb.length() == 0 ? "" : ", ").append(n).append(' ').append(t));
                issues.add(new Issue(Severity.INFO, "RC-NOT-QUESTIONS", null, 0,
                        "Fields that are not questions in the independent form language (" + sb
                                + ") are kept unchanged as REDCap source information."));
            }

            List<Section> built = new ArrayList<>();
            for (SectionDraft d : sections) {
                built.add(new Section(Name.of(d.name), d.text, null, List.of(), d.questions));
            }
            Text formText = Text.of(Optional.ofNullable(context.instrumentLabels().get(formName))
                    .map(HtmlText::toPlainText).orElse(null));
            Form form = new Form(Name.of(formName), formText, null, built, new ArrayList<>(enumerations.values()));

            List<String> events = context.formEvents().getOrDefault(formName, List.of());
            Boolean repeating = context.isEmpty() ? null : context.repeatingInstruments().contains(formName);
            if (Boolean.TRUE.equals(repeating)) {
                issues.add(new Issue(Severity.INFO, "RC-REPEATING", null, 0,
                        "This instrument repeats. Repetition is a property of the study schedule, not of the form design;"
                                + " it is recorded but not part of the form-language representation (U20)."));
            }
            if (events.size() > 1) {
                issues.add(new Issue(Severity.INFO, "RC-MULTIPLE-EVENTS", null, 0,
                        "This instrument is used in " + events.size() + " events. It is one form design; the events are recorded"
                                + " but not part of the form-language representation (U20)."));
            }

            return new FormReconstruction(formName, form, FormValidator.validate(form), mappings, issues,
                    CanonicalForm.fingerprint(form), sourceFingerprint(rows), events, repeating);
        }

        // ---- Questions ---------------------------------------------------------------------

        private Question question(Field f) {
            FieldType type = f.fieldType().orElseThrow();
            Rules.FieldTypeRule rule = Rules.fieldType(type);
            ValueSpace vs = valueSpace(f, rule);
            Constraint c = constraint(f, vs);
            return new Question(Name.of(f.fieldName()), Text.of(HtmlText.toPlainText(f.label())), c,
                    rule.multiplicity(), null, vs);
        }

        private ValueSpace valueSpace(Field f, Rules.FieldTypeRule rule) {
            switch (rule.source()) {
                case CHOICES: {
                    ChoiceParser.Result r = ChoiceParser.parse(f.choices());
                    for (String p : r.problems()) {
                        issues.add(new Issue(Severity.WARNING, "RC-CHOICES-PROBLEM", f.fieldName(), f.row(),
                                "A response option could not be read: " + p + " It is kept in the source but is missing from the response list."));
                    }
                    if (r.choices().isEmpty()) {
                        issues.add(new Issue(Severity.ERROR, "RC-CHOICES-MISSING", f.fieldName(), f.row(),
                                "This " + f.fieldTypeCode() + " field has no readable response options."));
                    }
                    List<EnumItem> items = new ArrayList<>();
                    // An option with an empty label (e.g. a single tick box "1,") has no text: Chapter 3 EnumItem.text[0..1].
                    r.choices().forEach(ch -> {
                        String label = HtmlText.toPlainText(ch.label());
                        items.add(EnumItem.of(ch.code(), label.isEmpty() ? null : label));
                    });
                    return enumeration(f, items);
                }
                case IMPLICIT_ENUMERATION:
                    return enumeration(f, rule.implicitItems());
                case FIXED_DATATYPE:
                    return DataType.of(rule.fixedDataType());
                case VALIDATION: {
                    Rules.DataTypeRule dt = Rules.validation(f.validation());
                    if (dt.mapping() == MappingClass.UNSUPPORTED) {
                        issues.add(new Issue(Severity.UNSUPPORTED, "RC-VALIDATION-UNKNOWN", f.fieldName(), f.row(),
                                "The validation type '" + f.validation().strip() + "' is not a standard REDCap type, so the check it"
                                        + " applies is unknown. The answer is treated as text; the validation type is kept unchanged."));
                    } else if (dt.mapping() == MappingClass.APPROXIMATE) {
                        issues.add(new Issue(Severity.WARNING, "RC-VALIDATION-APPROXIMATE", f.fieldName(), f.row(),
                                "Validation type '" + f.validation().strip() + "' is represented as '" + dt.dataType() + "': " + dt.note() + "."));
                    }
                    return DataType.of(dt.dataType());
                }
                default:
                    throw new IllegalStateException("no value space rule");
            }
        }

        /** Identical item lists within the form share one Enumeration (U13). */
        private Enumeration enumeration(Field f, List<EnumItem> items) {
            List<EnumItem> key = List.copyOf(items);
            return enumerations.computeIfAbsent(key,
                    k -> new Enumeration(Name.of(Rules.enumerationName(f.fieldName())), null, k));
        }

        // ---- Constraints -------------------------------------------------------------------

        private Constraint constraint(Field f, ValueSpace vs) {
            Expression.Path self = Expression.Path.of(f.fieldName());
            List<Constraint> parts = new ArrayList<>();

            String logic = f.branchingLogic();
            RedcapLogic.Result branching = logic.isBlank() ? null : RedcapLogic.translate(logic, questionNames);
            if (branching != null && !branching.translated()) {
                issues.add(new Issue(Severity.UNSUPPORTED, "RC-LOGIC-UNSUPPORTED", f.fieldName(), f.row(),
                        "The branching logic (when this question is shown) could not be translated because "
                                + String.join("; ", branching.reasons()) + ". It is kept unchanged."));
                if (f.isRequired()) {
                    issues.add(new Issue(Severity.UNSUPPORTED, "RC-REQUIRED-CONDITIONAL", f.fieldName(), f.row(),
                            "The question is required only when it is shown, and the showing condition could not be translated,"
                                    + " so the requirement is not represented. It is kept unchanged."));
                }
            } else if (branching != null) {
                parts.add(f.isRequired() ? Constraint.requiredWhenShown(self, branching.constraint())
                        : Constraint.showIf(self, branching.constraint()));
            } else if (f.isRequired()) {
                parts.add(Constraint.required(self));
            }

            boolean numeric = f.fieldType().orElse(null) == FieldType.TEXT && Rules.validation(f.validation()).numeric();
            boolean hasMin = !f.validationMin().isBlank();
            boolean hasMax = !f.validationMax().isBlank();
            if (hasMin || hasMax) {
                Optional<String> lo = hasMin && numeric ? Rules.numericBound(f.validationMin()) : Optional.empty();
                Optional<String> hi = hasMax && numeric ? Rules.numericBound(f.validationMax()) : Optional.empty();
                lo.ifPresent(v -> parts.add(Constraint.le(Expression.NumberLiteral.of(v), self)));
                hi.ifPresent(v -> parts.add(Constraint.le(self, Expression.NumberLiteral.of(v))));
                if ((hasMin && lo.isEmpty()) || (hasMax && hi.isEmpty())) {
                    issues.add(new Issue(Severity.UNSUPPORTED, "RC-BOUND-NOT-REPRESENTED", f.fieldName(), f.row(),
                            "The minimum/maximum (" + describeBounds(f) + ") could not be expressed: "
                                    + (numeric ? "only plain numbers can be used as bounds"
                                               : "bounds are only represented for numeric answers")
                                    + ". The values are kept unchanged."));
                }
            }
            return parts.isEmpty() ? null : Constraint.and(parts);
        }

        private static String describeBounds(Field f) {
            return (f.validationMin().isBlank() ? "" : "min '" + f.validationMin().strip() + "'")
                    + (f.validationMin().isBlank() || f.validationMax().isBlank() ? "" : ", ")
                    + (f.validationMax().isBlank() ? "" : "max '" + f.validationMax().strip() + "'");
        }

        /**
         * Reports action tags on a question that may alter the admissible answers or set values (U22).
         * Presentation-only tags, and an {@code @IF} that contains only presentation tags, are not
         * reported (they are preserved and listed in the mapping trace).
         */
        private void actionTagIssues(Field f) {
            if (!isQuestion(f)) {
                return;
            }
            Set<String> answers = new LinkedHashSet<>();
            Set<String> derived = new LinkedHashSet<>();
            Set<String> unknown = new LinkedHashSet<>();
            boolean conditional = false;
            for (String t : ActionTags.names(f.annotation())) {
                switch (Rules.tagEffect(t)) {
                    case ANSWERS -> answers.add(t);
                    case DERIVED_VALUE -> derived.add(t);
                    case UNKNOWN -> unknown.add(t);
                    case CONDITIONAL -> conditional = true;
                    case PRESENTATION -> { }
                }
            }
            String cond = conditional ? " (possibly only under an @IF condition)" : "";
            if (!answers.isEmpty()) {
                issues.add(new Issue(Severity.WARNING, "RC-ACTION-TAG-ANSWERS", f.fieldName(), f.row(),
                        "The annotation uses " + String.join(", ", answers) + cond + ", which restricts the answers REDCap accepts."
                                + " This is kept unchanged but is not part of the question's response list or constraint."));
            }
            if (!derived.isEmpty()) {
                issues.add(new Issue(Severity.WARNING, "RC-ACTION-TAG-DERIVED", f.fieldName(), f.row(),
                        "The annotation uses " + String.join(", ", derived) + cond + ", which fills in a value automatically."
                                + " This is kept unchanged but not represented."));
            }
            if (!unknown.isEmpty()) {
                issues.add(new Issue(Severity.INFO, "RC-ACTION-TAG-OTHER", f.fieldName(), f.row(),
                        "The annotation uses " + String.join(", ", unknown) + ", which this importer does not recognise"
                                + " (often a tag from a REDCap external module). It is kept unchanged."));
            }
            if (f.get(Column.MATRIX_RANKING).strip().equalsIgnoreCase("y")) {
                issues.add(new Issue(Severity.UNSUPPORTED, "RC-MATRIX-RANKING", f.fieldName(), f.row(),
                        "This question belongs to a ranking matrix (each option may be chosen in only one row)."
                                + " That cross-question rule is not represented; it is kept unchanged."));
            }
        }

        // ---- Property trace ----------------------------------------------------------------

        private List<PropertyMapping> properties(Field f, Question q, String startedSection) {
            List<PropertyMapping> out = new ArrayList<>();
            boolean question = q != null;
            Rules.FieldTypeRule rule = f.fieldType().map(Rules::fieldType).orElse(null);
            for (Column c : Column.values()) {
                String v = f.get(c);
                if (v.isBlank()) {
                    continue;
                }
                out.add(property(f, c, v, q, question, rule, startedSection));
            }
            f.extraColumns().forEach((k, v) -> {
                if (!v.isBlank()) {
                    out.add(new PropertyMapping(k, MappingClass.PRESERVED, null, "non-standard column; kept unchanged"));
                }
            });
            return out;
        }

        private PropertyMapping property(Field f, Column c, String v, Question q, boolean question,
                Rules.FieldTypeRule rule, String startedSection) {
            String h = c.csvHeader();
            switch (c) {
                case FIELD_NAME:
                    if (startedSection != null) {
                        return new PropertyMapping(h, MappingClass.EXACT,
                                question ? "Question.name; Section.name (U3)" : "Section.name (U3)", null);
                    }
                    return question ? new PropertyMapping(h, MappingClass.EXACT, "Question.name", null)
                            : new PropertyMapping(h, MappingClass.PRESERVED, null, "field not represented");
                case FORM_NAME:
                    return new PropertyMapping(h, MappingClass.EXACT, "Form.name", null);
                case SECTION_HEADER:
                    return new PropertyMapping(h, HtmlText.hasMarkup(v) ? MappingClass.APPROXIMATE : MappingClass.EXACT,
                            "Section " + startedSection + ".text",
                            HtmlText.hasMarkup(v) ? "formatting removed; original kept" : null);
                case FIELD_TYPE:
                    if (question) {
                        return new PropertyMapping(h, MappingClass.EXACT, "Question.valueSpace, Question.multiplicity",
                                rule.note());
                    }
                    return new PropertyMapping(h, rule == null ? MappingClass.UNSUPPORTED : MappingClass.PRESERVED, null,
                            rule == null ? "unknown field type" : rule.note());
                case FIELD_LABEL:
                    if (question) {
                        return new PropertyMapping(h, HtmlText.hasMarkup(v) ? MappingClass.APPROXIMATE : MappingClass.EXACT,
                                "Question.text", HtmlText.hasMarkup(v) ? "formatting removed; original kept" : null);
                    }
                    return new PropertyMapping(h, MappingClass.PRESERVED, null, "text of a field that is not a question");
                case CHOICES:
                    if (question && rule.source() == Rules.ValueSpaceSource.CHOICES) {
                        ChoiceParser.Result r = ChoiceParser.parse(v);
                        boolean markup = r.choices().stream().anyMatch(ch -> HtmlText.hasMarkup(ch.label()));
                        MappingClass m = !r.problems().isEmpty() ? MappingClass.APPROXIMATE
                                : markup ? MappingClass.APPROXIMATE : MappingClass.EXACT;
                        return new PropertyMapping(h, m, "Enumeration " + q.valueSpace().name() + " (" + r.choices().size() + " items)",
                                !r.problems().isEmpty() ? "some options could not be read; original kept"
                                        : markup ? "formatting removed from option labels; original kept" : null);
                    }
                    if (f.fieldType().orElse(null) == FieldType.CALC) {
                        return new PropertyMapping(h, MappingClass.PRESERVED, null, "calculation; derived value not represented (U1)");
                    }
                    return new PropertyMapping(h, MappingClass.PRESERVED, null,
                            f.fieldType().orElse(null) == FieldType.SLIDER ? "slider labels" : "not used by this field type");
                case FIELD_NOTE:
                    return new PropertyMapping(h, MappingClass.PRESERVED, null, "note shown with the field; not part of the question text");
                case VALIDATION:
                    if (question && rule.source() == Rules.ValueSpaceSource.VALIDATION) {
                        Rules.DataTypeRule dt = Rules.validation(v);
                        return new PropertyMapping(h, dt.mapping(), "DataType " + dt.dataType(), dt.note());
                    }
                    if (question && f.fieldType().orElse(null) == FieldType.FILE) {
                        return new PropertyMapping(h, MappingClass.APPROXIMATE, "DataType file",
                                "file variant '" + v.strip() + "' not represented; kept unchanged");
                    }
                    return new PropertyMapping(h, MappingClass.PRESERVED, null, "not used by this field type");
                case VALIDATION_MIN:
                case VALIDATION_MAX: {
                    boolean numeric = question && f.fieldType().orElse(null) == FieldType.TEXT
                            && Rules.validation(f.validation()).numeric();
                    if (numeric && Rules.numericBound(v).isPresent()) {
                        return new PropertyMapping(h, MappingClass.EXACT, "Question.constraint (range)", null);
                    }
                    return new PropertyMapping(h, question ? MappingClass.UNSUPPORTED : MappingClass.PRESERVED, null,
                            question ? "bound not expressible in the constraint language; kept unchanged" : "field not represented");
                }
                case IDENTIFIER:
                    return new PropertyMapping(h, MappingClass.PRESERVED, null, "flags identifying data; not part of the form language");
                case BRANCHING_LOGIC:
                    if (!question) {
                        return new PropertyMapping(h, MappingClass.PRESERVED, null, "display condition of a field that is not a question");
                    }
                    RedcapLogic.Result r = RedcapLogic.translate(v, questionNames);
                    return r.translated()
                            ? new PropertyMapping(h, MappingClass.EXACT, "Question.constraint (show-if)", null)
                            : new PropertyMapping(h, MappingClass.UNSUPPORTED, null, "not translated: " + String.join("; ", r.reasons()));
                case REQUIRED:
                    if (!question) {
                        return new PropertyMapping(h, MappingClass.PRESERVED, null, "field not represented");
                    }
                    if (f.isRequired() && !f.branchingLogic().isBlank()
                            && !RedcapLogic.translate(f.branchingLogic(), questionNames).translated()) {
                        return new PropertyMapping(h, MappingClass.UNSUPPORTED, null,
                                "required only when shown, and the showing condition was not translated");
                    }
                    return new PropertyMapping(h, MappingClass.EXACT, "Question.constraint (required)", null);
                case CUSTOM_ALIGNMENT:
                case QUESTION_NUMBER:
                    return new PropertyMapping(h, MappingClass.PRESERVED, null, "presentation only");
                case MATRIX_GROUP:
                    return new PropertyMapping(h, MappingClass.PRESERVED, null,
                            "matrix grouping is presentation; each row is a separate question (U21)");
                case MATRIX_RANKING:
                    return new PropertyMapping(h, v.strip().equalsIgnoreCase("y") && question ? MappingClass.UNSUPPORTED
                            : MappingClass.PRESERVED, null, "matrix ranking rule");
                case FIELD_ANNOTATION: {
                    List<String> tags = ActionTags.names(v);
                    return new PropertyMapping(h, MappingClass.PRESERVED, null,
                            tags.isEmpty() ? "annotation" : "action tags " + String.join(" ", tags));
                }
                default:
                    throw new IllegalStateException("unhandled column " + c);
            }
        }
    }

    // ---- Source fingerprint ---------------------------------------------------------------------

    /**
     * SHA-256 over every column of every row of an instrument, in source order, each value
     * length-prefixed so that no two different row sets can produce the same input.
     */
    static String sourceFingerprint(List<Field> rows) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            for (Field f : rows) {
                md.update(("row;").getBytes(StandardCharsets.UTF_8));
                for (Column c : Column.values()) {
                    update(md, c.apiKey());
                    update(md, f.get(c));
                }
                for (Map.Entry<String, String> e : f.extraColumns().entrySet()) {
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
