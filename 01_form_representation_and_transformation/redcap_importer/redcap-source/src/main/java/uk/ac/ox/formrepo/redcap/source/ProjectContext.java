package uk.ac.ox.formrepo.redcap.source;

import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Project metadata that a data-dictionary CSV does not contain but the REDCap API provides:
 * instrument labels, the instruments used by each event, and repeating instruments. All parts are
 * optional; {@link #NONE} means none of it is known (the normal case for a CSV upload).
 *
 * @param redcapVersion      the REDCap version, or {@code null}
 * @param instrumentLabels   instrument name to display label
 * @param formEvents         instrument name to the unique names of the events that use it
 * @param repeatingInstruments instrument names that repeat (in any event)
 * @param longitudinal       {@code null} if unknown
 */
public record ProjectContext(String redcapVersion, Map<String, String> instrumentLabels,
        Map<String, List<String>> formEvents, Set<String> repeatingInstruments, Boolean longitudinal) {

    public static final ProjectContext NONE = new ProjectContext(null, Map.of(), Map.of(), Set.of(), null);

    public ProjectContext {
        instrumentLabels = Map.copyOf(instrumentLabels);
        formEvents = Map.copyOf(formEvents);
        repeatingInstruments = Set.copyOf(repeatingInstruments);
    }

    /** True if nothing beyond the data dictionary is known. */
    public boolean isEmpty() {
        return redcapVersion == null && instrumentLabels.isEmpty() && formEvents.isEmpty()
                && repeatingInstruments.isEmpty() && longitudinal == null;
    }
}
