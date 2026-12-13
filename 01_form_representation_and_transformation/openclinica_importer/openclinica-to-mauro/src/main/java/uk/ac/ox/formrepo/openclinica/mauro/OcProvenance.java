package uk.ac.ox.formrepo.openclinica.mauro;

import java.util.LinkedHashMap;
import java.util.Map;
import uk.ac.ox.formrepo.openclinica.reconstruct.CrfReconstruction;
import uk.ac.ox.formrepo.openclinica.source.CrfWorkbook;

/**
 * The provenance record of one imported OpenClinica CRF design, as ordered key/value pairs in the {@code provenance} namespace.
 * Never contains credentials or participant data: a CRF template holds neither.
 */
public final class OcProvenance {

    private OcProvenance() {
    }

    public static Map<String, String> of(OcImportRequest req, CrfReconstruction c) {
        CrfWorkbook wb = req.workbook().source();
        Map<String, String> p = new LinkedHashMap<>();
        p.put("sourcePlatform", OcDesignIdentity.PLATFORM);
        p.put("sourceMethod", wb.source().method());
        p.put("sourceServer", req.server());
        p.put("sourceInstrument", c.crfName());
        p.put("sourceVersion", c.crfVersion());
        p.put("sourceFile", wb.source().fileName());
        p.put("sourceTemplate", wb.templateVersion());
        p.put("retrievedAt", wb.source().retrievedAt() == null ? null : wb.source().retrievedAt().toString());
        p.put("dictionaryFingerprint", wb.sha256());
        p.put("sourceFingerprint", c.sourceFingerprint());
        p.put("formFingerprint", c.formFingerprint());
        p.put("importer", req.importer());
        p.put("importerVersion", req.importerVersion());
        p.put("transformationVersion", req.workbook().transformationVersion());
        p.put("importedAt", req.importedAt().toString());
        p.put("metadataClass", "primary");
        return p;
    }
}
