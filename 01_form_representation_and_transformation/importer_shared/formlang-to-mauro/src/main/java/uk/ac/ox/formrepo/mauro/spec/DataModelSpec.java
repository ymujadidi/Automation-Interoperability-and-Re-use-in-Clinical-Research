package uk.ac.ox.formrepo.mauro.spec;

import java.util.ArrayList;
import java.util.List;
import java.util.Optional;
import java.util.stream.Stream;

/**
 * A Mauro DataModel to be created (always as a draft).
 *
 * @param dataModelType Mauro's model type, e.g. {@code Data Asset}
 */
public record DataModelSpec(String label, String description, String dataModelType, String author,
        String organisation, List<DataTypeSpec> dataTypes, List<DataClassSpec> dataClasses, Facets facets) {

    public static DataModelSpec of(String label, String description, String dataModelType, String author, String organisation) {
        return new DataModelSpec(label, description, dataModelType, author, organisation, new ArrayList<>(), new ArrayList<>(), new Facets());
    }

    /** All classes, depth first in order. */
    public Stream<DataClassSpec> allClasses() {
        return dataClasses.stream().flatMap(DataModelSpec::flatten);
    }

    private static Stream<DataClassSpec> flatten(DataClassSpec c) {
        return Stream.concat(Stream.of(c), c.dataClasses().stream().flatMap(DataModelSpec::flatten));
    }

    public Stream<DataElementSpec> allElements() {
        return allClasses().flatMap(c -> c.dataElements().stream());
    }

    public Optional<DataTypeSpec> dataType(String label) {
        return dataTypes.stream().filter(t -> t.label().equals(label)).findFirst();
    }

    public Optional<DataClassSpec> dataClass(String label) {
        return allClasses().filter(c -> c.label().equals(label)).findFirst();
    }

    public Optional<DataElementSpec> dataElement(String label) {
        return allElements().filter(e -> e.label().equals(label)).findFirst();
    }
}
