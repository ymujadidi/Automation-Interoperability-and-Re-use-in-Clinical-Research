package uk.ac.ox.formrepo.redcap.reconstruct;

import uk.ac.ox.formrepo.reconstruct.Disposition;
import uk.ac.ox.formrepo.reconstruct.Issue;
import uk.ac.ox.formrepo.reconstruct.MappingClass;
import uk.ac.ox.formrepo.reconstruct.PropertyMapping;
import uk.ac.ox.formrepo.reconstruct.Severity;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.EnumMap;
import java.util.Map;
import uk.ac.ox.formrepo.formlang.canonical.CanonicalForm;
import uk.ac.ox.formrepo.formlang.constraint.ConstraintPrinter;
import uk.ac.ox.formrepo.formlang.model.EnumItem;
import uk.ac.ox.formrepo.formlang.model.Enumeration;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.model.Question;
import uk.ac.ox.formrepo.formlang.model.Section;
import uk.ac.ox.formrepo.formlang.validation.Finding;

/**
 * Writes human-readable reports of a reconstruction: per instrument, the form-language
 * representation, its validation report, the source-to-target mapping and the issues; plus a
 * summary of the whole dictionary. Output is deterministic Markdown, with each form's canonical
 * JSON alongside.
 */
public final class ReconstructionReport {

    private ReconstructionReport() {
    }

    /** Writes {@code summary.md} and, per instrument, {@code <instrument>.md} and {@code <instrument>.json}. */
    public static void write(DictionaryReconstruction r, Path dir) throws IOException {
        Files.createDirectories(dir);
        Files.writeString(dir.resolve("summary.md"), summary(r), StandardCharsets.UTF_8);
        for (FormReconstruction f : r.forms()) {
            String file = safe(f.instrument());
            Files.writeString(dir.resolve(file + ".md"), instrument(f), StandardCharsets.UTF_8);
            Files.writeString(dir.resolve(file + ".json"), CanonicalForm.toJson(f.form()) + "\n", StandardCharsets.UTF_8);
        }
    }

    public static String summary(DictionaryReconstruction r) {
        StringBuilder sb = new StringBuilder();
        sb.append("# Reconstruction summary\n\n");
        sb.append("- Source: ").append(r.source().source().method());
        if (r.source().source().fileName() != null) {
            sb.append(" `").append(r.source().source().fileName()).append('`');
        }
        sb.append("\n- Source SHA-256: `").append(r.source().sha256()).append("`\n");
        sb.append("- Transformation version: `").append(r.transformationVersion()).append("`\n");
        sb.append("- Source rows: ").append(r.source().fields().size())
          .append("; rows not accounted for: ").append(r.unaccountedRows().size()).append("\n");
        sb.append("- Instruments: ").append(r.forms().size()).append("\n\n");

        sb.append("| Instrument | Rows | Sections | Questions | Not represented | Enumerations | Valid | Errors | Unsupported | Warnings | Form fingerprint |\n");
        sb.append("|---|---|---|---|---|---|---|---|---|---|---|\n");
        for (FormReconstruction f : r.forms()) {
            long questions = f.form().allQuestions().size();
            sb.append("| ").append(f.instrument())
              .append(" | ").append(f.fields().size())
              .append(" | ").append(countSections(f.form()))
              .append(" | ").append(questions)
              .append(" | ").append(f.fields().size() - questions)
              .append(" | ").append(f.form().enumerations().size())
              .append(" | ").append(f.isValid() ? "yes" : "**no**")
              .append(" | ").append(f.count(Severity.ERROR) + f.validation().errors().size())
              .append(" | ").append(f.count(Severity.UNSUPPORTED))
              .append(" | ").append(f.count(Severity.WARNING) + f.validation().warnings().size())
              .append(" | `").append(f.formFingerprint(), 0, 12).append("…` |\n");
        }
        if (!r.issues().isEmpty()) {
            sb.append("\n## Dictionary-level issues\n\n");
            r.issues().forEach(i -> sb.append("- ").append(i).append('\n'));
        }
        sb.append("\n## Property mappings across all instruments\n\n| Class | Count |\n|---|---|\n");
        Map<MappingClass, Integer> counts = new EnumMap<>(MappingClass.class);
        r.forms().forEach(f -> f.fields().forEach(m -> m.properties().forEach(p -> counts.merge(p.mapping(), 1, Integer::sum))));
        counts.forEach((k, v) -> sb.append("| ").append(k).append(" | ").append(v).append(" |\n"));
        return sb.toString();
    }

    public static String instrument(FormReconstruction f) {
        StringBuilder sb = new StringBuilder();
        sb.append("# Instrument `").append(f.instrument()).append("`\n\n");
        sb.append("- Form fingerprint: `").append(f.formFingerprint()).append("`\n");
        sb.append("- Source fingerprint: `").append(f.sourceFingerprint()).append("`\n");
        sb.append("- Events: ").append(f.events().isEmpty() ? "not known" : String.join(", ", f.events())).append('\n');
        sb.append("- Repeating: ").append(f.repeating() == null ? "not known" : f.repeating()).append("\n\n");

        sb.append("## 1. Independent form-language representation\n\n```\n");
        Form form = f.form();
        sb.append(form.name()).append(" : Form");
        if (form.text() != null) {
            sb.append("  text = \"").append(form.text()).append('"');
        }
        sb.append('\n');
        for (Section s : form.sections()) {
            section(s, "  ", sb);
        }
        for (Enumeration e : form.enumerations()) {
            sb.append("  ").append(e.name()).append(" : Enumeration  ");
            for (int i = 0; i < e.items().size(); i++) {
                EnumItem it = e.items().get(i);
                sb.append(i == 0 ? "" : "; ").append(it.code()).append(" = ").append(it.text() == null ? "" : it.text());
            }
            sb.append('\n');
        }
        sb.append("```\n\n");

        sb.append("## 2. Validation report\n\n");
        if (f.validation().findings().isEmpty()) {
            sb.append("Valid Chapter 3 form design; no findings.\n\n");
        } else {
            sb.append(f.validation().isValid() ? "Valid, with warnings.\n\n" : "**Not valid.**\n\n");
            for (Finding x : f.validation().findings()) {
                sb.append("- ").append(x.severity()).append(' ').append(x.rule().code()).append(" at ")
                  .append(x.location()).append(": ").append(x.message()).append('\n');
            }
            sb.append('\n');
        }

        sb.append("## 3. Source-to-target mapping\n\n");
        sb.append("| Row | Field | Type | Became | Section | Properties |\n|---|---|---|---|---|---|\n");
        for (FieldMapping m : f.fields()) {
            sb.append("| ").append(m.row()).append(" | `").append(m.fieldName()).append("` | ").append(m.fieldType())
              .append(" | ").append(m.disposition() == Disposition.QUESTION ? "Question" : "not represented")
              .append(m.sectionStarted() != null ? "; starts Section" : "")
              .append(" | ").append(m.section()).append(" | ");
            for (int i = 0; i < m.properties().size(); i++) {
                PropertyMapping p = m.properties().get(i);
                sb.append(i == 0 ? "" : "<br>").append(p.property()).append(": **").append(p.mapping()).append("**");
                if (p.target() != null) {
                    sb.append(" → ").append(p.target());
                }
                if (p.note() != null) {
                    sb.append(" (").append(cell(p.note())).append(')');
                }
            }
            sb.append(" |\n");
        }

        sb.append("\n## 4. Warnings and unsupported constructs\n\n");
        if (f.issues().isEmpty()) {
            sb.append("None.\n");
        }
        for (Issue i : f.issues()) {
            sb.append("- **").append(i.severity()).append("** `").append(i.code()).append('`');
            if (i.fieldName() != null) {
                sb.append(" `").append(i.fieldName()).append("` (row ").append(i.row()).append(')');
            }
            sb.append(": ").append(i.message()).append('\n');
        }
        return sb.toString();
    }

    private static void section(Section s, String indent, StringBuilder sb) {
        sb.append(indent).append(s.name()).append(" : Section");
        if (s.text() != null) {
            sb.append("  text = \"").append(oneLine(s.text().value())).append('"');
        }
        sb.append('\n');
        for (Section sub : s.subsections()) {
            section(sub, indent + "  ", sb);
        }
        for (Question q : s.questions()) {
            sb.append(indent).append("  ").append(q.name()).append(" : Question [").append(q.multiplicity()).append("]  ")
              .append(q.valueSpace() == null ? "(no value space)" : q.valueSpace().kind() + " " + q.valueSpace().name());
            if (q.units() != null) {
                sb.append("  units = ").append(q.units());
            }
            sb.append('\n');
            if (q.text() != null) {
                sb.append(indent).append("      text = \"").append(oneLine(q.text().value())).append("\"\n");
            }
            if (q.constraint() != null) {
                sb.append(indent).append("      constraint = ").append(ConstraintPrinter.print(q.constraint())).append('\n');
            }
        }
    }

    private static long countSections(Form f) {
        long[] n = {0};
        f.sections().forEach(s -> n[0] += count(s));
        return n[0];
    }

    private static long count(Section s) {
        long n = 1;
        for (Section sub : s.subsections()) {
            n += count(sub);
        }
        return n;
    }

    private static String oneLine(String s) {
        String t = s.replaceAll("\\s+", " ");
        return t.length() > 160 ? t.substring(0, 157) + "..." : t;
    }

    private static String cell(String s) {
        return s.replace("|", "\\|").replaceAll("\\s+", " ");
    }

    private static String safe(String name) {
        String s = name.replaceAll("[^A-Za-z0-9_.-]", "_");
        return s.isEmpty() ? "_unnamed_" : s;
    }
}
