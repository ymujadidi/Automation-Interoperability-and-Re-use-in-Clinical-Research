package uk.ac.ox.formrepo.mauro.spec;

import java.util.ArrayList;
import java.util.List;

/** A Mauro DataClass; children and elements are in order. */
public record DataClassSpec(String label, String description, List<DataClassSpec> dataClasses,
        List<DataElementSpec> dataElements, Facets facets) {

    public static DataClassSpec of(String label, String description) {
        return new DataClassSpec(label, description, new ArrayList<>(), new ArrayList<>(), new Facets());
    }
}
