package uk.ac.ox.formrepo.redcap.mauro;

import java.util.LinkedHashMap;
import java.util.Map;
import uk.ac.ox.formrepo.redcap.reconstruct.FormReconstruction;
import uk.ac.ox.formrepo.redcap.source.SourceDescriptor;

/**
 * The provenance record of one imported form design, as ordered
 * key/value pairs in the {@code provenance} namespace. Never contains credentials or participant data.
 */
public final class Provenance {

    private Provenance() {
    }

    public static Map<String, String> of(ImportRequest req, FormReconstruction f) {
        SourceDescriptor src = req.dictionary().source().source();
        Map<String, String> p = new LinkedHashMap<>();
        p.put("sourcePlatform", "REDCap");
        p.put("sourceMethod", src.method());
        p.put("sourceServer", req.server());
        p.put("sourceProjectId", req.projectId());
        p.put("sourceInstrument", f.instrument());
        p.put("sourceFile", src.fileName());
        p.put("retrievedAt", src.retrievedAt() == null ? null : src.retrievedAt().toString());
        p.put("dictionaryFingerprint", req.dictionary().source().sha256());
        p.put("sourceFingerprint", f.sourceFingerprint());
        p.put("formFingerprint", f.formFingerprint());
        p.put("importer", req.importer());
        p.put("importerVersion", req.importerVersion());
        p.put("transformationVersion", req.dictionary().transformationVersion());
        p.put("importedAt", req.importedAt().toString());
        p.put("metadataClass", "primary");
        if (f.repeating() != null) {
            p.put("repeating", f.repeating().toString());
        }
        if (!f.events().isEmpty()) {
            p.put("events", String.join(", ", f.events()));
        }
        return p;
    }
}
