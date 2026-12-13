package uk.ac.ox.formrepo.redcap.source;

/**
 * One response option of a radio, dropdown or checkbox field: the recorded code and the label.
 *
 * @param code  the coded value, surrounding spaces removed
 * @param label the label exactly as written, surrounding spaces removed
 */
public record Choice(String code, String label) {
}
