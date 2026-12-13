package uk.ac.ox.formrepo.plugin

import com.fasterxml.jackson.annotation.JsonIgnore
import groovy.transform.CompileStatic
import groovy.util.logging.Slf4j
import io.micronaut.context.ApplicationContext
import jakarta.inject.Inject
import jakarta.inject.Singleton
import org.maurodata.domain.datamodel.DataModel
import org.maurodata.plugin.importer.DataModelImporterPlugin
import uk.ac.ox.formrepo.openclinica.mauro.OcImportPlanner
import uk.ac.ox.formrepo.openclinica.mauro.OcImportRequest
import uk.ac.ox.formrepo.openclinica.reconstruct.OcReconstructor
import uk.ac.ox.formrepo.openclinica.reconstruct.WorkbookReconstruction
import uk.ac.ox.formrepo.openclinica.source.CrfSource
import uk.ac.ox.formrepo.openclinica.source.CrfWorkbook
import uk.ac.ox.formrepo.openclinica.source.CrfWorkbookReader
import uk.ac.ox.formrepo.repository.ImportPlan
import uk.ac.ox.formrepo.repository.RegisteredDesign

import java.time.Instant
import java.time.temporal.ChronoUnit

import static uk.ac.ox.formrepo.plugin.ImporterSupport.refuse

/**
 * Native Mauro DataModel importer for OpenClinica 3 CRF designs.
 *
 * <p>CRF design template (.xls) → OpenClinica source model → independent form language (validated)
 * → Mauro, following thesis Chapter 3 ({@code OpenClinicaToForms}). For a new CRF it returns two
 * draft DataModels: the independent form-language model and the OpenClinica platform-profile model.
 * It refuses, writing nothing, exactly as the REDCap importer does: when the target is not a draft
 * study collection, when the design is not valid, or when the CRF is already registered in the
 * collection and has changed (including a new CRF version), unless the collection is a new draft
 * version and the user has approved registering the change (see {@link CollectionVersions}). An
 * unchanged CRF is not imported again.
 */
@Slf4j
@Singleton
@CompileStatic
class OpenClinicaDataModelImporter implements DataModelImporterPlugin<OpenClinicaImportParameters> {

    static final String IMPORTER_NAME = 'OpenClinica 3 form-design importer'

    String version = '0.1.0'
    String displayName = 'OpenClinica 3 CRF designs (independent form language)'
    String description = 'Imports an OpenClinica 3 CRF design template as a governed form design: the CRF is reconstructed in the independent form language (Form → Section → Question), validated, and registered as a draft in a study collection, with the whole template kept in full.'

    // Every injected field must be hidden from JSON: Mauro serialises plugin objects.
    @JsonIgnore
    @Inject
    protected ApplicationContext applicationContext

    @Override
    Boolean handlesContentType(String contentType) { false }

    @Override
    Class<OpenClinicaImportParameters> importParametersClass() { OpenClinicaImportParameters }

    @Override
    List<DataModel> importDomain(OpenClinicaImportParameters params) {
        String server = ImporterSupport.checkHost(params.openclinicaServer, 'OpenClinica', 'openclinica.example.ac.uk')
        if (!params.importFile?.fileContents) {
            throw refuse('Please choose the OpenClinica CRF design template (.xls) to import.')
        }
        ImporterSupport.Collection collection = ImporterSupport.checkCollection(applicationContext, params.folderId)

        Instant now = Instant.now().truncatedTo(ChronoUnit.SECONDS)
        String fileName = ImporterSupport.baseName(params.importFile.fileName, 'crf-template.xls')
        CrfWorkbook workbook = CrfWorkbookReader.read(params.importFile.fileContents, new CrfSource(fileName, now))
        WorkbookReconstruction reconstruction = OcReconstructor.reconstruct(workbook)

        OcImportRequest request = new OcImportRequest(reconstruction, server, collection.authority, collection.label,
            IMPORTER_NAME, version, now)
        Map<String, RegisteredDesign> registered = ImporterSupport.registeredDesigns(applicationContext, params.folderId)
        CollectionVersions versions = new CollectionVersions(applicationContext, params.folderId)
        ImportPlan plan = OcImportPlanner.plan(request, { String id -> Optional.ofNullable(registered[id]) },
            ImporterSupport.versions(versions, params.registerChangedForms, []))

        log.info('OpenClinica import: {}', ImporterSupport.counts(plan))
        ImporterSupport.models(plan, versions)
    }
}
