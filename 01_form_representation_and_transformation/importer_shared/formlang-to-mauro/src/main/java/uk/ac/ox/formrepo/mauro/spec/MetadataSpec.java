package uk.ac.ox.formrepo.mauro.spec;

import java.util.Objects;

/** A Mauro metadata entry (namespace, key, value). */
public record MetadataSpec(String namespace, String key, String value) {
    public MetadataSpec {
        Objects.requireNonNull(namespace);
        Objects.requireNonNull(key);
        Objects.requireNonNull(value);
    }
}
