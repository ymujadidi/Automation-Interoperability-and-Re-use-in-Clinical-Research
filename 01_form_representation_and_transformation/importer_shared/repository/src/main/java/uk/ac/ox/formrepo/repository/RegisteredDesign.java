package uk.ac.ox.formrepo.repository;

/**
 * A form design already registered in the target collection, as found by the plugin.
 *
 * @param designId          persistent design identity
 * @param modelLabel        label of the Mauro DataModel holding it
 * @param sourceFingerprint fingerprint of the source rows it was built from
 * @param formFingerprint   canonical fingerprint of its form-language representation
 */
public record RegisteredDesign(String designId, String modelLabel, String sourceFingerprint, String formFingerprint) {
}
