package uk.ac.ox.formrepo.openclinica.reconstruct;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import uk.ac.ox.formrepo.formlang.canonical.CanonicalForm;
import uk.ac.ox.formrepo.formlang.constraint.ConstraintPrinter;
import uk.ac.ox.formrepo.formlang.model.EnumItem;
import uk.ac.ox.formrepo.formlang.model.Enumeration;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.model.Question;
import uk.ac.ox.formrepo.formlang.model.Section;
import uk.ac.ox.formrepo.formlang.validation.Finding;
import uk.ac.ox.formrepo.reconstruct.Issue;
import uk.ac.ox.formrepo.reconstruct.PropertyMapping;
import uk.ac.ox.formrepo.reconstruct.Severity;

/**
 * Human-readable reconstruction report for one CRF template: the reconstructed form, its validation
 * report, the source-to-target mapping of every row and property, and the warnings and unsupported
 * constructs. Also writes the canonical form-language JSON, which the independent Mauro check reads.
 */
public final class OcReconstructionReport {

    private OcReconstructionReport() {
    }

    /** Writes {@code <crf>.md} and {@code <crf>.json} (and {@code workbook.md} if the workbook was not usable). */
    public static void write(WorkbookReconstruction r, Path dir) throws IOException {
        Files.createDirectories(dir);
        if (r.crf() == null) {
            Files.writeString(dir.resolve("workbook.md"), workbookProblems(r), StandardCharsets.UTF_8);
            return;
        }
        String file = r.crf().crfName().replaceAll("[^A-Za-z0-9_.-]", "_");
        Files.writeString(dir.resolve(file + ".md"), crf(r), StandardCharsets.UTF_8);
        Files.writeString(dir.resolve(file + ".json"), CanonicalForm.toJson(r.crf().form()) + "\n", StandardCharsets.UTF_8);
    }

    static String workbookProblems(WorkbookReconstruction r) {
        StringBuilder sb = new StringBuilder("# CRF template could not be reconstructed\n\n");
        sb.append("- Source file: `").append(r.source().source().fileName()).append("`\n");
        sb.append("- Source SHA-256: `").append(r.source().sha256()).append("`\n\n");
        r.issues().forEach(i -> sb.append("- **").append(i.severity()).append("** ").append(i.message()).append('\n'));
        return sb.toString();
    }

    public static String crf(WorkbookReconstruction r) {
        CrfReconstruction f = r.crf();
        StringBuilder sb = new StringBuilder();
        sb.append("# OpenClinica 3 CRF `").append(f.crfName()).append("` version `").append(f.crfVersion()).append("`\n\n");
        sb.append("- Source file: `").append(r.source().source().fileName()).append("`");
        if (r.source().templateVersion() != null) {
            sb.append(" (").append(r.source().templateVersion()).append(')');
        }
        sb.append("\n- Source SHA-256: `").append(r.source().sha256()).append("`\n");
        sb.append("- Transformation version: `").append(r.transformationVersion()).append("`\n");
        sb.append("- Form fingerprint: `").append(f.formFingerprint()).append("`\n");
        sb.append("- Source fingerprint: `").append(f.sourceFingerprint()).append("`\n");
        sb.append("- Rows: ").append(r.source().crf().size()).append(" CRF, ").append(r.source().sections().size()).append(" sections, ")
          .append(r.source().groups().size()).append(" groups, ").append(r.source().items().size()).append(" items; ")
          .append(f.form().allQuestions().size()).append(" questions; valid: ").append(f.isValid())
          .append("; ").append(f.count(Severity.ERROR)).append(" errors, ").append(f.count(Severity.UNSUPPORTED))
          .append(" unsupported, ").append(f.count(Severity.WARNING)).append(" warnings\n\n");

        sb.append("## 1. Independent form-language representation\n\n```\n");
        Form form = f.form();
        sb.append(form.name()).append(" : Form\n");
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
        sb.append("| Sheet | Row | Key | Became | Properties |\n|---|---|---|---|---|\n");
        for (RowMapping m : f.rows()) {
            sb.append("| ").append(m.sheet().sheetName()).append(" | ").append(m.row()).append(" | `").append(m.key()).append("` | ")
              .append(m.target() == null ? "kept as source information" : m.target())
              .append(m.section() == null ? "" : " (in " + m.section() + ")").append(" | ");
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
        if (f.issues().isEmpty() && r.issues().isEmpty()) {
            sb.append("None.\n");
        }
        for (Issue i : r.issues()) {
            sb.append("- **").append(i.severity()).append("** `").append(i.code()).append("`: ").append(i.message()).append('\n');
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

    private static String oneLine(String s) {
        String t = s.replaceAll("\\s+", " ");
        return t.length() > 160 ? t.substring(0, 157) + "..." : t;
    }

    private static String cell(String s) {
        return s.replace("|", "\\|").replaceAll("\\s+", " ");
    }
}
