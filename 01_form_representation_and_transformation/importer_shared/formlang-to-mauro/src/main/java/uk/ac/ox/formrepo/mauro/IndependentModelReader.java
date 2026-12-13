package uk.ac.ox.formrepo.mauro;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import uk.ac.ox.formrepo.formlang.constraint.Constraint;
import uk.ac.ox.formrepo.formlang.constraint.ConstraintParser;
import uk.ac.ox.formrepo.formlang.constraint.ConstraintSyntaxException;
import uk.ac.ox.formrepo.formlang.model.DataType;
import uk.ac.ox.formrepo.formlang.model.EnumItem;
import uk.ac.ox.formrepo.formlang.model.Enumeration;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.model.Multiplicity;
import uk.ac.ox.formrepo.formlang.model.Name;
import uk.ac.ox.formrepo.formlang.model.Question;
import uk.ac.ox.formrepo.formlang.model.Section;
import uk.ac.ox.formrepo.formlang.model.Terminology;
import uk.ac.ox.formrepo.formlang.model.Text;
import uk.ac.ox.formrepo.formlang.model.Units;
import uk.ac.ox.formrepo.formlang.model.ValueSpace;
import uk.ac.ox.formrepo.mauro.spec.DataClassSpec;
import uk.ac.ox.formrepo.mauro.spec.DataElementSpec;
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec;
import uk.ac.ox.formrepo.mauro.spec.DataTypeSpec;
import uk.ac.ox.formrepo.mauro.spec.EnumerationValueSpec;
import uk.ac.ox.formrepo.mauro.spec.Facets;
import uk.ac.ox.formrepo.mauro.spec.RuleSpec;

/**
 * Reads the independent form-language Form back out of its Mauro representation: the inverse of
 * {@link IndependentModelBuilder}. Used to compare a registered design with a new import of it.
 * Order comes from the recorded positions, because Mauro does not return its stored order.
 */
public final class IndependentModelReader {

    private IndependentModelReader() {
    }

    /** @throws IllegalArgumentException if the model no longer represents a form (edited in Mauro) */
    public static Form read(DataModelSpec dm) {
        Map<String, ValueSpace> valueSpaces = new LinkedHashMap<>();
        List<Enumeration> enumerations = new ArrayList<>();
        for (DataTypeSpec t : dm.dataTypes()) {
            ValueSpace vs = valueSpace(t);
            valueSpaces.put(t.label(), vs);
            if (vs instanceof Enumeration e) {
                enumerations.add(e);
            }
        }
        return new Form(Name.of(dm.label()), text(dm.description()), constraint(dm.facets()),
                sections(dm.dataClasses(), valueSpaces), enumerations);
    }

    private static List<Section> sections(List<DataClassSpec> classes, Map<String, ValueSpace> vs) {
        return classes.stream().sorted(Comparator.comparingInt((DataClassSpec c) -> position(c.facets())))
                .map(c -> new Section(Name.of(c.label()), text(c.description()), constraint(c.facets()),
                        sections(c.dataClasses(), vs),
                        c.dataElements().stream().sorted(Comparator.comparingInt((DataElementSpec e) -> position(e.facets())))
                                .map(e -> question(e, vs)).toList()))
                .toList();
    }

    private static Question question(DataElementSpec e, Map<String, ValueSpace> valueSpaces) {
        ValueSpace vs = valueSpaces.get(e.dataType());
        if (vs == null) {
            throw new IllegalArgumentException("question " + e.label() + " has no known value space");
        }
        String units = e.facets().get(Namespaces.FORMLANG, "units").orElse(null);
        return new Question(Name.of(e.label()), text(e.description()), constraint(e.facets()),
                new Multiplicity(e.minMultiplicity(), e.maxMultiplicity() < 0 ? null : Integer.valueOf(e.maxMultiplicity())),
                units == null ? null : Units.of(units), vs);
    }

    private static ValueSpace valueSpace(DataTypeSpec t) {
        return switch (t.facets().get(Namespaces.FORMLANG, "kind").orElse("")) {
            case "Enumeration" -> enumeration(t);
            case "DataType" -> DataType.of(t.label());
            case "Terminology" -> Terminology.of(t.label());
            default -> throw new IllegalArgumentException("data type " + t.label() + " is not a form-language value space");
        };
    }

    private static Enumeration enumeration(DataTypeSpec t) {
        Map<String, String> byCode = new LinkedHashMap<>();
        for (EnumerationValueSpec v : t.values()) {
            byCode.put(v.key(), v.value());
        }
        // Recorded order first; a value added in Mauro since then follows.
        List<String> codes = new ArrayList<>();
        for (String c : t.facets().get(Namespaces.FORMLANG, "itemOrder").orElse("").split(" \\| ", -1)) {
            if (byCode.containsKey(c) && !codes.contains(c)) {
                codes.add(c);
            }
        }
        byCode.keySet().stream().filter(c -> !codes.contains(c)).sorted().toList().forEach(codes::add);
        return new Enumeration(Name.of(t.label()), text(t.description()),
                codes.stream().map(c -> new EnumItem(c, text(byCode.get(c)))).toList());
    }

    private static Constraint constraint(Facets f) {
        for (RuleSpec r : f.rules()) {
            if (IndependentModelBuilder.CONSTRAINT_LANGUAGE.equals(r.language())) {
                try {
                    return ConstraintParser.parse(r.representation());
                } catch (ConstraintSyntaxException e) {
                    throw new IllegalArgumentException("constraint cannot be read: " + r.representation(), e);
                }
            }
        }
        return null;
    }

    private static int position(Facets f) {
        String p = f.get(Namespaces.FORMLANG, "position").orElse("");
        return p.matches("[0-9]{1,9}") ? Integer.parseInt(p) : Integer.MAX_VALUE;
    }

    private static Text text(String s) {
        return s == null || s.isEmpty() ? null : Text.of(s);
    }
}
