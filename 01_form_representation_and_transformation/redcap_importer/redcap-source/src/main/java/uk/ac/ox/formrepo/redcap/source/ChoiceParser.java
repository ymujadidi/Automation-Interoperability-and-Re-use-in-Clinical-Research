package uk.ac.ox.formrepo.redcap.source;

import java.util.ArrayList;
import java.util.List;

/**
 * Parses the REDCap choices column for radio, dropdown and checkbox fields:
 * {@code code, label | code, label | ...}. Options are separated by {@code |}; the code is the text
 * before the first comma and the label everything after it. A label may therefore contain commas.
 */
public final class ChoiceParser {

    /**
     * @param choices the parsed options in source order
     * @param problems options that could not be read, described in plain language
     */
    public record Result(List<Choice> choices, List<String> problems) {
        public Result {
            choices = List.copyOf(choices);
            problems = List.copyOf(problems);
        }
    }

    private ChoiceParser() {
    }

    public static Result parse(String raw) {
        List<Choice> out = new ArrayList<>();
        List<String> problems = new ArrayList<>();
        if (raw == null || raw.isBlank()) {
            return new Result(out, problems);
        }
        String[] parts = raw.split("\\|", -1);
        for (int i = 0; i < parts.length; i++) {
            String part = parts[i].strip();
            if (part.isEmpty()) {
                problems.add("Option " + (i + 1) + " is empty.");
                continue;
            }
            int comma = part.indexOf(',');
            if (comma < 0) {
                problems.add("Option " + (i + 1) + " ('" + part + "') has no comma separating its code from its label.");
                continue;
            }
            String code = part.substring(0, comma).strip();
            String label = part.substring(comma + 1).strip();
            if (code.isEmpty()) {
                problems.add("Option " + (i + 1) + " ('" + part + "') has no code.");
                continue;
            }
            out.add(new Choice(code, label));
        }
        return new Result(out, problems);
    }
}
