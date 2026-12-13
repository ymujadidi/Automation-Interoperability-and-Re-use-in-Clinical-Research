package uk.ac.ox.formrepo.plugin

import groovy.transform.CompileStatic
import io.micronaut.context.ApplicationContext
import org.maurodata.domain.datamodel.DataModel
import org.maurodata.domain.facet.SemanticLink
import org.maurodata.domain.folder.Folder
import org.maurodata.domain.model.AdministeredItem
import org.maurodata.domain.security.Role
import org.maurodata.persistence.ContentsService
import org.maurodata.persistence.classifier.ClassifierRepository
import org.maurodata.persistence.classifier.dto.ClassifierJoinDTO
import org.maurodata.persistence.datamodel.DataModelRepository
import org.maurodata.persistence.facet.SemanticLinkRepository
import org.maurodata.persistence.facet.VersionLinkRepository
import org.maurodata.persistence.folder.FolderRepository
import org.maurodata.security.AccessControlService
import uk.ac.ox.formrepo.mauro.Namespaces
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec
import uk.ac.ox.formrepo.repository.DesignHistory
import uk.ac.ox.formrepo.repository.RegisteredContent

import static uk.ac.ox.formrepo.plugin.ImporterSupport.refuse

/**
 * Reads a registered design from a collection and from the finalised version that collection was
 * created from, and removes a copied draft that is being replaced by a new version of the design
 * (Chapter 4: collections are versioned, and history stays in the finalised version; rule U15).
 *
 * <p>Version links are made by Mauro when the user creates the new collection version. They are
 * read here, never written.
 */
@CompileStatic
final class CollectionVersions {

    private final ApplicationContext ctx
    private final UUID folderId

    CollectionVersions(ApplicationContext ctx, UUID folderId) {
        this.ctx = ctx
        this.folderId = folderId
    }

    /** The design's content here and in the previous finalised version, if it is registered here in full. */
    Optional<DesignHistory> history(String designId) {
        RegisteredContent current = content(modelsOf(folderId, designId))
        if (current == null) {
            return Optional.empty()
        }
        Folder previous = previousFinalised()
        Map<String, DataModel> old = previous == null ? [:] as Map<String, DataModel> : modelsOf(previous.id, designId)
        RegisteredContent before = content(old)
        before == null ? Optional.of(new DesignHistory(current, null, null, null))
                       : Optional.of(new DesignHistory(current, before, previous.modelVersion.toString(), old['Form'].id.toString()))
    }

    /**
     * Deletes the draft copies of designs that are being replaced, the way Mauro deletes a model and
     * with the permission Mauro asks for. It runs inside Mauro's import transaction, so if saving the
     * new models fails, the copies are restored.
     */
    void removeCopies(List<String> designIds) {
        ContentsService contents = ctx.getBean(ContentsService)
        AccessControlService access = ctx.getBean(AccessControlService)
        for (String id : designIds) {
            Map<String, DataModel> models = modelsOf(folderId, id)
            for (DataModel dm : models.values()) {
                if (dm.finalised) {
                    throw refuse("'${dm.label}' is finalised and cannot be replaced.".toString())
                }
                access.checkRole(Role.CONTAINER_ADMIN, dm)
            }
            for (DataModel dm : models.values()) {
                contents.deleteWithContent(contents.loadWithContent(dm))
            }
        }
    }

    /** The finalised collection this one was created from as a new version, if the user may read it. */
    private Folder previousFinalised() {
        UUID id = ctx.getBean(VersionLinkRepository).findTargetModel(folderId)
        Folder f = id == null ? null : (Folder) ctx.getBean(FolderRepository).readById(id)
        if (f == null || !f.finalised || f.modelVersion == null) {
            return null
        }
        ctx.getBean(AccessControlService).checkRole(Role.READER, f)
        f
    }

    /** The design's models in a collection by kind: {@code Form} and {@code PlatformProfile}. */
    private Map<String, DataModel> modelsOf(UUID folder, String designId) {
        Map<String, DataModel> out = [:]
        for (DataModel dm : (ctx.getBean(DataModelRepository).findAllByFolderId(folder) ?: [])) {
            if (ImporterSupport.metadata(ctx, dm.id, Namespaces.REPOSITORY)['designId'] != designId) {
                continue
            }
            String kind = ImporterSupport.metadata(ctx, dm.id, Namespaces.FORMLANG)['kind']
            if (kind == null) {
                continue
            }
            if (out.put(kind, dm) != null) {
                throw refuse("This collection holds more than one copy of '${dm.label}'. Remove the extra copy before importing.".toString())
            }
        }
        out
    }

    private RegisteredContent content(Map<String, DataModel> models) {
        if (models['Form'] == null || models['PlatformProfile'] == null) {
            return null
        }
        ContentsService contents = ctx.getBean(ContentsService)
        DataModel form = (DataModel) contents.loadWithContent(models['Form'])
        DataModel profile = (DataModel) contents.loadWithContent(models['PlatformProfile'])
        MauroModelReader reader = new MauroModelReader()
        DataModelSpec formSpec = reader.read(form)
        DataModelSpec profileSpec = reader.read(profile)
        new RegisteredContent(formSpec, profileSpec, reader.other + attached([form, profile]))
    }

    /** What Mauro holds about these items outside their models: classifiers, and links from other items. */
    private List<String> attached(List<DataModel> models) {
        Map<UUID, String> labels = [:]
        for (DataModel dm : models) {
            labels[dm.id] = dm.label
            for (AdministeredItem i : ((dm.allDataClasses as List<AdministeredItem>) + (dm.dataElements as List<AdministeredItem>)
                + (dm.dataTypes as List<AdministeredItem>))) {
                labels[i.id] = i.label
            }
        }
        List<String> out = []
        for (ClassifierJoinDTO c : (ctx.getBean(ClassifierRepository).readClassifiersByItemIds(labels.keySet()) ?: [])) {
            String name = ctx.getBean(ClassifierRepository).findById(c.classifierId)?.label
            out << "'${labels[c.catalogueItemId]}': classifier '${name}'".toString()
        }
        for (SemanticLink l : ctx.getBean(SemanticLinkRepository).readAllByTargetMultiFacetAwareItemIdIn(labels.keySet())) {
            if (!labels.containsKey(l.multiFacetAwareItemId)) {
                out << "'${labels[l.targetMultiFacetAwareItemId]}': link ${l.linkType} from ${l.multiFacetAwareItemDomainType} ${l.multiFacetAwareItemId}".toString()
            }
        }
        out
    }
}
