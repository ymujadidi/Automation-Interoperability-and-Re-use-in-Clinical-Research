package uk.ac.ox.formrepo.plugin

import groovy.transform.CompileStatic
import io.micronaut.context.ApplicationContext
import io.micronaut.http.HttpStatus
import io.micronaut.http.exceptions.HttpStatusException
import org.maurodata.domain.datamodel.DataModel
import org.maurodata.domain.facet.Metadata
import org.maurodata.domain.folder.Folder
import org.maurodata.domain.security.Role
import org.maurodata.persistence.datamodel.DataModelRepository
import org.maurodata.persistence.facet.MetadataRepository
import org.maurodata.persistence.folder.FolderRepository
import org.maurodata.security.AccessControlService
import uk.ac.ox.formrepo.mauro.Namespaces
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec
import uk.ac.ox.formrepo.repository.FormPlan
import uk.ac.ox.formrepo.repository.ImportPlan
import uk.ac.ox.formrepo.repository.RegisteredDesign
import uk.ac.ox.formrepo.repository.VersionContext

import java.util.regex.Pattern

/**
 * What every form-design importer does the same way, whatever the source platform: check the target
 * study collection (Chapter 4; U10, U11), find the designs already registered in it (U15), check
 * parameters, refuse with a readable message, and turn an accepted plan into
 * draft Mauro models.
 */
@CompileStatic
final class ImporterSupport {

    private static final Pattern HOST = Pattern.compile('[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?(:[0-9]{1,5})?')

    private ImporterSupport() {
    }

    /** The target collection: its label and authority. */
    @CompileStatic
    static class Collection {
        String label
        String authority
    }

    /**
     * A refusal: the request cannot be carried out as given. Reported to the person importing as a
     * client error (422), with a message written for a data manager; nothing is written.
     */
    static HttpStatusException refuse(String message) {
        new HttpStatusException(HttpStatus.UNPROCESSABLE_ENTITY, message)
    }

    static Collection checkCollection(ApplicationContext ctx, UUID folderId) {
        if (!folderId) {
            throw refuse('Please choose the study collection (a versioned folder) to import into.')
        }
        Folder folder = (Folder) ctx.getBean(FolderRepository).findById(folderId)
        if (folder == null) {
            throw refuse('The chosen destination folder was not found.')
        }
        if (folder.getDomainType() != 'VersionedFolder') {
            throw refuse("'${folder.label}' is an ordinary folder. Form designs are registered in a study collection, which in Mauro is a versioned folder. Choose or create a versioned folder for the study.".toString())
        }
        if (folder.finalised) {
            // Readable by whoever may read it; Mauro itself refuses any change to it.
            ctx.getBean(AccessControlService).checkRole(Role.READER, folder)
            throw refuse("The collection '${folder.label}' is finalised and cannot be changed. Create a new version of it in Mauro and import into that draft.".toString())
        }
        // Mauro checks this too, but only after the importer has run: refusals describe registered content.
        ctx.getBean(AccessControlService).checkRole(Role.EDITOR, folder)
        Map<String, String> repo = metadata(ctx, folderId, Namespaces.REPOSITORY)
        if (repo['collectionType'] != 'study') {
            throw refuse("The collection '${folder.label}' is not marked as a study. Add the profile 'Form repository collection' to it and set Collection type to 'study' (imported forms are occurrences in a study, not reference standards).".toString())
        }
        if (!repo['authority']) {
            throw refuse("The collection '${folder.label}' has no authority. Set Authority in its 'Form repository collection' profile: the organisation responsible for the forms registered in it.".toString())
        }
        new Collection(label: folder.label, authority: repo['authority'])
    }

    /** The form designs already registered in the collection, by design id, whatever their source platform. */
    static Map<String, RegisteredDesign> registeredDesigns(ApplicationContext ctx, UUID folderId) {
        Map<String, RegisteredDesign> out = [:]
        List<DataModel> models = ctx.getBean(DataModelRepository).findAllByFolderId(folderId) ?: []
        for (DataModel dm : models) {
            if (metadata(ctx, dm.id, Namespaces.FORMLANG)['kind'] != 'Form') {
                continue
            }
            String designId = metadata(ctx, dm.id, Namespaces.REPOSITORY)['designId']
            if (!designId) {
                continue
            }
            Map<String, String> prov = metadata(ctx, dm.id, Namespaces.PROVENANCE)
            out[designId] = new RegisteredDesign(designId, dm.label, prov['sourceFingerprint'] ?: '', prov['formFingerprint'] ?: '')
        }
        out
    }

    /** Names of the designs registered in the collection from one source, e.g. one REDCap project. */
    static List<String> registeredSources(ApplicationContext ctx, UUID folderId, Map<String, String> source) {
        List<String> out = []
        for (DataModel dm : (ctx.getBean(DataModelRepository).findAllByFolderId(folderId) ?: [])) {
            if (metadata(ctx, dm.id, Namespaces.FORMLANG)['kind'] == 'Form') {
                Map<String, String> prov = metadata(ctx, dm.id, Namespaces.PROVENANCE)
                if (prov['sourceInstrument'] && source.every { String k, String v -> prov[k] == v }) {
                    out << prov['sourceInstrument']
                }
            }
        }
        out
    }

    static VersionContext versions(CollectionVersions v, Boolean registerChanged, List<String> registeredSources) {
        new VersionContext(registerChanged == Boolean.TRUE, { String id -> v.history(id) }, registeredSources)
    }

    static Map<String, String> metadata(ApplicationContext ctx, UUID itemId, String namespace) {
        List<Metadata> list = ctx.getBean(MetadataRepository).findByMultiFacetAwareItemIdAndNamespace(itemId, namespace) ?: []
        Map<String, String> out = [:]
        list.each { Metadata m -> out[m.key] = m.value }
        out
    }

    /**
     * The draft models of an accepted plan, or a refusal explaining why nothing can be imported. The
     * draft copies that new versions replace are removed here, in the transaction that saves the models.
     */
    static List<DataModel> models(ImportPlan plan, CollectionVersions versions) {
        if (!plan.canProceed()) {
            throw refuse(plan.summary())
        }
        List<DataModel> models = []
        for (DataModelSpec spec : plan.modelsToCreate()) {
            models << MauroModelFactory.create(spec)
        }
        versions.removeCopies(plan.designsToReplace())
        models
    }

    /** Counts only, for the log: the summary describes form content, which does not belong there. */
    static String counts(ImportPlan plan) {
        String byOutcome = FormPlan.Outcome.values().collect { FormPlan.Outcome o -> "${plan.count(o)} ${o}".toString() }.join(', ')
        "${plan.canProceed() ? 'accepted' : 'refused'}: ${byOutcome}".toString()
    }

    /** A server host name only: no scheme, path, query or credentials. Lower-cased. */
    static String checkHost(String s, String platform, String example) {
        String v = s?.strip()
        if (!v || !HOST.matcher(v).matches()) {
            throw refuse("${platform} server must be a host name only, e.g. ${example}, without https://, a path or a token.".toString())
        }
        v.toLowerCase(Locale.ROOT)
    }

    /** The file's base name, never its client-side path. */
    static String baseName(String name, String fallback) {
        if (!name) {
            return fallback
        }
        String n = name.replace('\\', '/')
        n.substring(n.lastIndexOf('/') + 1)
    }
}
