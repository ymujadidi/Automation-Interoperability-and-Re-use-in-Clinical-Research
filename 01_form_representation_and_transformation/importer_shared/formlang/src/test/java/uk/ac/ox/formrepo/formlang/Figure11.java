package uk.ac.ox.formrepo.formlang;

import static uk.ac.ox.formrepo.formlang.constraint.Constraint.and;
import static uk.ac.ox.formrepo.formlang.constraint.Constraint.eq;
import static uk.ac.ox.formrepo.formlang.constraint.Constraint.le;
import static uk.ac.ox.formrepo.formlang.constraint.Constraint.required;
import static uk.ac.ox.formrepo.formlang.constraint.Constraint.requiredWhenShown;

import java.util.List;
import uk.ac.ox.formrepo.formlang.constraint.Expression.NumberLiteral;
import uk.ac.ox.formrepo.formlang.constraint.Expression.Path;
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

/**
 * The enrolment form of thesis Chapter 3 Figure 11 ("The enrolment form in the
 * platform-independent language"), built exactly as drawn. It is the reference test case for the
 * form language.
 *
 * <p>Synthetic test data. Two details are not given in the figure and are filled in here:
 * <ul>
 *   <li>the figure shows only the first of the five ethnic-origin options; options 2 to 5 below are
 *       placeholders;</li>
 *   <li>the figure shows no multiplicities; {@code [0..1]} is used for every question (design
 *       rule U4: single-response questions are {@code [0..1]}, requiredness is a constraint).</li>
 * </ul>
 */
public final class Figure11 {

    public static final Enumeration E_SEX = Enumeration.of("E.SEX",
            EnumItem.of("1", "Male"), EnumItem.of("2", "Female"));
    public static final Enumeration E_YESNO = Enumeration.of("E.YESNO",
            EnumItem.of("1", "Yes"), EnumItem.of("0", "No"));
    public static final Enumeration E_ETHNIC = Enumeration.of("E.ETHNIC",
            EnumItem.of("1", "Asian or Asian British"),
            EnumItem.of("2", "Placeholder option 2"),
            EnumItem.of("3", "Placeholder option 3"),
            EnumItem.of("4", "Placeholder option 4"),
            EnumItem.of("5", "Placeholder option 5"));

    public static final DataType TEXT = DataType.of("text");
    public static final DataType INTEGER = DataType.of("integer");
    public static final DataType FLOAT = DataType.of("float");

    /** The constraint texts exactly as printed in Figure 11 (line breaks removed). */
    public static final String AGE_CONSTRAINT = "not (age = null) and 18 <= age and age <= 55";
    public static final String TEMPERATURE_CONSTRAINT =
            "not (oral_temperature = null) and 32.5 <= oral_temperature and oral_temperature <= 40.0";
    public static final String PULSE_CONSTRAINT = "not (pulse = null) and 60 <= pulse and pulse <= 100";
    public static final String PREGNANCY_CONSTRAINT =
            "(not (sex = 2) implies pregnancy = null) and (sex = 2 implies not (pregnancy = null))";

    private Figure11() {
    }

    public static Form form() {
        Path age = Path.of("age");
        Path temp = Path.of("oral_temperature");
        Path pulse = Path.of("pulse");

        Section section0 = section("section0", List.of(),
                question("record_id", "Participant ID", TEXT, null, null));

        Section demographics = section("Demographics", List.of(),
                question("sex", "Biological sex", E_SEX, required(Path.of("sex")), null),
                question("age", "Current age", INTEGER,
                        and(required(age), le(n("18"), age), le(age, n("55"))), null),
                question("ethnic_origin", "Ethnic origin:", E_ETHNIC, required(Path.of("ethnic_origin")), null));

        Section inclusion = section("Inclusion Criteria", List.of(),
                question("inc1", "1) Has the participant received two doses of …", E_YESNO,
                        required(Path.of("inc1")), null),
                question("inc2", "2) Parent/legal guardian/Participant is willing …", E_YESNO,
                        required(Path.of("inc2")), null));

        Section exclusion = section("Exclusion Criteria", List.of(),
                question("exc1", "1) First-degree relative of a study team member", E_YESNO, null, null),
                question("exc2", "2) Participants who received a second dose of …", E_YESNO, null, null));

        Section eligibility = section("Eligibility Criteria", List.of(inclusion, exclusion),
                question("oral_temperature", "Oral temperature (°C):", FLOAT,
                        and(required(temp), le(n("32.5"), temp), le(temp, n("40.0"))), "°C"),
                question("pulse", "Pulse:", INTEGER,
                        and(required(pulse), le(n("60"), pulse), le(pulse, n("100"))), null),
                question("pregnancy", "Are you currently pregnant, or do you intend to …", E_YESNO,
                        requiredWhenShown(Path.of("pregnancy"), eq(Path.of("sex"), n("2"))), null));

        return new Form(Name.of("Enrolment"), null, null,
                List.of(section0, demographics, eligibility),
                List.of(E_SEX, E_YESNO, E_ETHNIC));
    }

    static NumberLiteral n(String s) {
        return NumberLiteral.of(s);
    }

    static Section section(String name, List<Section> subsections, Question... questions) {
        return new Section(Name.of(name), null, null, subsections, List.of(questions));
    }

    static Question question(String name, String text, ValueSpace vs,
            uk.ac.ox.formrepo.formlang.constraint.Constraint c, String units) {
        return new Question(Name.of(name), Text.of(text), c, Multiplicity.ZERO_OR_ONE, Units.of(units), vs);
    }
}
