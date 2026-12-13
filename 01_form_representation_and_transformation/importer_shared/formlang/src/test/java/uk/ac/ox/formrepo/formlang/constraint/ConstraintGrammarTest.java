package uk.ac.ox.formrepo.formlang.constraint;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.junit.jupiter.api.Test;
import uk.ac.ox.formrepo.formlang.constraint.Expression.Arithmetic;
import uk.ac.ox.formrepo.formlang.constraint.Expression.NumberLiteral;
import uk.ac.ox.formrepo.formlang.constraint.Expression.Path;
import uk.ac.ox.formrepo.formlang.constraint.Expression.StringLiteral;

class ConstraintGrammarTest {

    private static Constraint parse(String s) {
        return ConstraintParser.parse(s);
    }

    /** Canonical texts: printing the parsed constraint gives the same text back. */
    @ParameterizedTest
    @ValueSource(strings = {
        "not (age = null) and 18 <= age and age <= 55",
        "(not (sex = 2) implies pregnancy = null) and (sex = 2 implies not (pregnancy = null))",
        "a = 1 or b = 2 and c = 3",
        "(a = 1 or b = 2) and c = 3",
        "a = 1 implies b = 2 implies c = 3",
        "(a = 1 implies b = 2) implies c = 3",
        "a = 1 and (b = 2 and c = 3)",
        "a + b * c = 10",
        "(a + b) * c = 10",
        "a - (b - c) = 0",
        "a - b - c = 0",
        "weight / (height * height) <= 30",
        "x <> \"\"",
        "x >= -1.5 and x < 0",
        "`Eligibility Criteria`.`Inclusion Criteria`.inc1 = 1",
        "`not` = 1",
        "label = \"say \\\"hi\\\"\"",
        "not (not (a = null))",
    })
    void canonicalTextRoundTrips(String text) {
        Constraint c = parse(text);
        assertEquals(text, ConstraintPrinter.print(c));
        assertEquals(c, parse(ConstraintPrinter.print(c)));
    }

    @Test
    void precedenceIsImpliesOrAndNot() {
        Constraint c = parse("a = 1 or b = 2 and not c = 3 implies d = 4");
        assertTrue(c instanceof Constraint.Implies);
        Constraint.Implies i = (Constraint.Implies) c;
        assertTrue(i.left() instanceof Constraint.Or);
        Constraint.Or o = (Constraint.Or) i.left();
        assertTrue(o.right() instanceof Constraint.And);
        assertTrue(((Constraint.And) o.right()).right() instanceof Constraint.Not);
    }

    @Test
    void impliesIsRightAssociative() {
        Constraint c = parse("a = 1 implies b = 2 implies c = 3");
        assertTrue(((Constraint.Implies) c).right() instanceof Constraint.Implies);
    }

    @Test
    void parenthesisedArithmeticBeforeARelation() {
        Constraint c = parse("(a + b) = c");
        Constraint.Relation r = (Constraint.Relation) c;
        assertEquals(new Arithmetic(ArithOp.ADD, Path.of("a"), Path.of("b")), r.left());
        assertEquals(Path.of("c"), r.right());
    }

    @Test
    void valuesAndPaths() {
        Constraint.Relation r = (Constraint.Relation) parse("s.q = \"x\"");
        assertEquals(Path.of("s", "q"), r.left());
        assertEquals(new StringLiteral("x"), r.right());
        Constraint.Relation n = (Constraint.Relation) parse("q = -2");
        assertEquals(NumberLiteral.of("-2"), n.right());
        Constraint.Relation z = (Constraint.Relation) parse("q = null");
        assertEquals(Expression.NullLiteral.INSTANCE, z.right());
    }

    @Test
    void subtractionIsNotANegativeNumber() {
        Constraint.Relation r = (Constraint.Relation) parse("a -1 = 0");
        assertEquals(new Arithmetic(ArithOp.SUB, Path.of("a"), NumberLiteral.of("1")), r.left());
    }

    @Test
    void numberSpellingIsKept() {
        Constraint c = parse("t <= 40.0");
        assertEquals("t <= 40.0", ConstraintPrinter.print(c));
        assertEquals(0, new java.math.BigDecimal("40").compareTo(
                ((NumberLiteral) ((Constraint.Relation) c).right()).numericValue()));
    }

    @Test
    void helpersMatchTheChapter3Patterns() {
        Path f = Path.of("f");
        Constraint c = Constraint.eq(Path.of("x"), NumberLiteral.of("1"));
        assertEquals("not (x = 1) implies f = null", ConstraintPrinter.print(Constraint.showIf(f, c)));
        assertEquals("x = 1 implies f = null", ConstraintPrinter.print(Constraint.hideIf(f, c)));
        assertEquals("not (f = null)", ConstraintPrinter.print(Constraint.required(f)));
        assertEquals("1 <= f and f <= 5",
                ConstraintPrinter.print(Constraint.range(NumberLiteral.of("1"), f, NumberLiteral.of("5"))));
    }

    @ParameterizedTest
    @ValueSource(strings = {"", "a", "a =", "= 1", "a = 1 and", "(a = 1", "a = 1)", "a == 1",
            "a = \"open", "a = 1 # 2", "not", "a = `x"})
    void rejectsTextThatIsNotAConstraint(String text) {
        ConstraintSyntaxException e = assertThrows(ConstraintSyntaxException.class, () -> parse(text));
        assertTrue(e.getMessage().contains("at character"), e.getMessage());
    }

    @Test
    void errorMessageSaysWhatWasExpected() {
        ConstraintSyntaxException e = assertThrows(ConstraintSyntaxException.class, () -> parse("age = 1 and"));
        assertEquals("expected a value or a path but found end of constraint (at character 12)", e.getMessage());
    }
}
