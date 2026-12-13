package uk.ac.ox.formrepo.plugin

import com.fasterxml.jackson.annotation.JsonIgnore
import groovy.transform.CompileStatic
import groovy.util.logging.Slf4j
import io.micronaut.context.ApplicationContext
import jakarta.inject.Inject
import jakarta.inject.Singleton
import org.maurodata.domain.datamodel.DataModel
import org.maurodata.plugin.importer.DataModelImporterPlugin
import uk.ac.ox.formrepo.redcap.mauro.ImportPlanner
import uk.ac.ox.formrepo.redcap.mauro.ImportRequest
import uk.ac.ox.formrepo.redcap.reconstruct.DictionaryReconstruction
import uk.ac.ox.formrepo.redcap.reconstruct.Reconstructor
import uk.ac.ox.formrepo.redcap.source.DataDictionary
import uk.ac.ox.formrepo.redcap.source.DataDictionaryParser
import uk.ac.ox.formrepo.redcap.source.ProjectContext
import uk.ac.ox.formrepo.redcap.source.SourceDescriptor
import uk.ac.ox.formrepo.repository.ImportPlan
import uk.ac.ox.formrepo.repository.RegisteredDesign

import java.time.Instant
import java.time.temporal.ChronoUnit
import java.util.regex.Pattern

import static uk.ac.ox.formrepo.plugin.ImporterSupport.refuse

/**
 * Native Mauro DataModel importer for REDCap form designs.
 *
 * <p>REDCap data dictionary → REDCap source model → independent form language (validated) →
 * Mauro. For each new instrument it returns two draft DataModels: the independent form-language
 * model and the REDCap platform-profile model. It refuses, writing nothing, when the target is not
 * a draft study collection, when a design is not valid, or when an instrument already registered in
 * the collection has changed, unless the collection is a new draft version and the user has approved
 * registering the change (see {@link CollectionVersions}). Unchanged instruments are skipped.
 */
@Slf4j
@Singleton
@CompileStatic
class RedcapDataModelImporter implements DataModelImporterPlugin<RedcapImportParameters> {

    static final String IMPORTER_NAME = 'REDCap form-design importer'

    String version = '0.1.0'
    String displayName = 'REDCap form designs (independent form language)'
    String description = 'Imports REDCap instruments as governed form designs: each instrument is reconstructed in the independent form language (Form → Section → Question), validated, and registered as a draft in a study collection, with its REDCap source kept in full.'

    private static final Pattern PROJECT_ID = Pattern.compile('[0-9]{1,12}')

    // Every injected field must be hidden from JSON: Mauro serialises plugin objects.
    @JsonIgnore
    @Inject
    protected ApplicationContext applicationContext

    @Override
    Boolean handlesContentType(String contentType) { false }

    @Override
    Class<RedcapImportParameters> importParametersClass() { RedcapImportParameters }

    @Override
    List<DataModel> importDomain(RedcapImportParameters params) {
        String server = ImporterSupport.checkHost(params.redcapServer, 'REDCap', 'redcap.example.ac.uk')
        String projectId = checkProjectId(params.projectId)
        if (!params.importFile?.fileContents) {
            throw refuse('Please choose the REDCap data dictionary CSV file to import.')
        }
        ImporterSupport.Collection collection = ImporterSupport.checkCollection(applicationContext, params.folderId)

        Instant now = Instant.now().truncatedTo(ChronoUnit.SECONDS)
        String fileName = ImporterSupport.baseName(params.importFile.fileName, 'data-dictionary.csv')
        DataDictionary dd = DataDictionaryParser.parse(params.importFile.fileContents,
            SourceDescriptor.csv(fileName, projectId, now))
        DictionaryReconstruction reconstruction = Reconstructor.reconstruct(dd, ProjectContext.NONE)

        ImportRequest request = new ImportRequest(reconstruction, server, projectId, instrumentList(params.instruments),
            collection.authority, collection.label, IMPORTER_NAME, version, now)
        Map<String, RegisteredDesign> registered = ImporterSupport.registeredDesigns(applicationContext, params.folderId)
        CollectionVersions versions = new CollectionVersions(applicationContext, params.folderId)
        ImportPlan plan = ImportPlanner.plan(request, { String id -> Optional.ofNullable(registered[id]) },
            ImporterSupport.versions(versions, params.registerChangedForms, ImporterSupport.registeredSources(applicationContext,
                params.folderId, [sourcePlatform: 'REDCap', sourceServer: server, sourceProjectId: projectId])))

        log.info('REDCap import: {}', ImporterSupport.counts(plan))
        ImporterSupport.models(plan, versions)
    }

    private static String checkProjectId(String s) {
        String v = s?.strip()
        if (!v || !PROJECT_ID.matcher(v).matches()) {
            throw refuse('REDCap project id must be the numeric project id (PID) shown in REDCap.')
        }
        v
    }

    private static List<String> instrumentList(String s) {
        if (!s) {
            return []
        }
        s.split(',').collect { String x -> x.strip() }.findAll { String x -> !x.isEmpty() }.unique()
    }
}
