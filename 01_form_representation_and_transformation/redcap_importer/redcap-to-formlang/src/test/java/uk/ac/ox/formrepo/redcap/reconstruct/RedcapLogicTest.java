package uk.ac.ox.formrepo.redcap.reconstruct;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.Set;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import uk.ac.ox.formrepo.formlang.constraint.ConstraintPrinter;

class RedcapLogicTest {

    private static final Set<String> QS = Set.of("sex", "age", "ae_any", "ae_serious", "symptoms", "weight");

    private static String tr(String logic) {
        RedcapLogic.Result r = RedcapLogic.translate(logic, QS);
        assertTrue(r.translated(), () -> logic + " -> " + r.reasons());
        return ConstraintPrinter.print(r.constraint());
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
        "[sex] = '2'                         | sex = 2",
        "[sex]='2'                           | sex = 2",
        "[age] >= 18 AND [age] < 65          | age >= 18 and age < 65",
        "[sex] = '1' or [sex] = '2'          | sex = 1 or sex = 2",
        "[ae_any] = '1' and [ae_serious] <> '' | ae_any = 1 and not (ae_serious = null)",
        "[ae_serious] = ''                   | ae_serious = null",
        "[sex] != '1'                        | sex <> 1",
        "([sex] = '1' or [sex] = '2') and [age] > 5 | (sex = 1 or sex = 2) and age > 5",
        "[weight] * 2 > [age] + 1            | weight * 2 > age + 1",
        "[age] > -1                          | age > -1",
        "[sex] = 'abc'                       | sex = \"abc\"",
    })
    void translatesSupportedSubset(String logic, String expected) {
        assertEquals(expected, tr(logic));
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
        "[symptoms(3)] = '1'                  | checkbox option",
        "[event_1_arm_1][sex] = '1'           | event- or instance-qualified",
        "[event-name] = 'baseline_arm_1'      | smart variable",
        "[sex:label] = 'Male'                 | piping modifier",
        "datediff([age],'today','d') > 7      | function 'datediff",
        "[bmi] > 30                           | not a question of this form",
        "[sex] = '1' and                      | ends where",
        "[sex] == '1'                         | '=='",
        "[age] > =1                           | '> ='",
    })
    void refusesEverythingElseWithAReason(String logic, String reasonFragment) {
        RedcapLogic.Result r = RedcapLogic.translate(logic, QS);
        assertFalse(r.translated());
        assertTrue(r.reasons().stream().anyMatch(s -> s.contains(reasonFragment)), r.reasons().toString());
    }

    @Test
    void reportsReferencedFields() {
        assertEquals(java.util.List.of("symptoms", "sex"),
                RedcapLogic.translate("[symptoms(1)] = '1' or [sex] = '1'", QS).fields());
    }
}
