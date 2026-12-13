package uk.ac.ox.formrepo.plugin

import groovy.transform.CompileStatic
import org.maurodata.domain.datamodel.DataClass
import org.maurodata.domain.datamodel.DataElement
import org.maurodata.domain.datamodel.DataModel
import org.maurodata.domain.datamodel.DataType
import org.maurodata.domain.datamodel.EnumerationValue
import org.maurodata.domain.facet.Annotation
import org.maurodata.domain.facet.Metadata
import org.maurodata.domain.facet.ReferenceFile
import org.maurodata.domain.facet.Rule
import org.maurodata.domain.facet.RuleRepresentation
import org.maurodata.domain.facet.SemanticLink
import org.maurodata.domain.facet.SummaryMetadata
import org.maurodata.domain.facet.SummaryMetadataReport
import org.maurodata.domain.model.AdministeredItem
import uk.ac.ox.formrepo.mauro.spec.AnnotationSpec
import uk.ac.ox.formrepo.mauro.spec.DataClassSpec
import uk.ac.ox.formrepo.mauro.spec.DataElementSpec
import uk.ac.ox.formrepo.mauro.spec.DataModelSpec
import uk.ac.ox.formrepo.mauro.spec.DataTypeSpec
import uk.ac.ox.formrepo.mauro.spec.EnumerationValueSpec
import uk.ac.ox.formrepo.mauro.spec.Facets
import uk.ac.ox.formrepo.mauro.spec.MetadataSpec
import uk.ac.ox.formrepo.mauro.spec.RuleSpec

/**
 * The inverse of {@link MauroModelFactory}: copies a Mauro DataModel, loaded with its content, into
 * a {@link DataModelSpec}. Whatever the importers never create, and a spec cannot hold (links, files,
 * comments, ...), is described in {@link #other} so that it is never overlooked.
 */
@CompileStatic
class MauroModelReader {

    /** Content that a spec cannot hold, one description per entry. */
    final List<String> other = []

    DataModelSpec read(DataModel dm) {
        DataModelSpec spec = new DataModelSpec(dm.label, dm.description, dm.dataModelType, dm.author, dm.organisation, [], [],
            facets(dm, "Model '${dm.label}'"))
        for (DataType t : dm.dataTypes) {
            spec.dataTypes() << dataType(t)
        }
        // allDataClasses also holds subclasses; the tree is rebuilt from the top-level ones only.
        for (DataClass c : dm.dataClasses) {
            if (c.parentDataClass == null) {
                spec.dataClasses() << dataClass(c)
            }
        }
        spec
    }

    private DataTypeSpec dataType(DataType t) {
        String where = "Data type '${t.label}'"
        DataTypeSpec.Kind kind = DataTypeSpec.Kind.PRIMITIVE_TYPE
        if (t.dataTypeKind == DataType.DataTypeKind.ENUMERATION_TYPE) {
            kind = DataTypeSpec.Kind.ENUMERATION_TYPE
        } else if (t.dataTypeKind != DataType.DataTypeKind.PRIMITIVE_TYPE) {
            other << "${where}: is a ${t.dataTypeKind} (${t.modelResourceId ?: t.referenceClass?.label})".toString()
        }
        List<EnumerationValueSpec> values = []
        for (EnumerationValue v : t.enumerationValues) {
            values << new EnumerationValueSpec(v.key, v.value)
        }
        new DataTypeSpec(t.label, t.description, kind, values, facets(t, where))
    }

    private DataClassSpec dataClass(DataClass c) {
        String where = "Section '${c.label}'"
        if (c.minMultiplicity != null || c.maxMultiplicity != null) {
            other << "${where}: multiplicity ${c.minMultiplicity}..${c.maxMultiplicity}".toString()
        }
        c.extendsDataClasses.each { DataClass e -> other << "${where}: extends '${e.label}'".toString() }
        DataClassSpec spec = new DataClassSpec(c.label, c.description, [], [], facets(c, where))
        for (DataClass child : c.dataClasses) {
            spec.dataClasses() << dataClass(child)
        }
        for (DataElement e : c.dataElements) {
            spec.dataElements() << new DataElementSpec(e.label, e.description, e.dataType?.label, e.minMultiplicity ?: 0,
                e.maxMultiplicity == null ? 1 : e.maxMultiplicity, facets(e, "Question or field '${e.label}'"))
        }
        spec
    }

    private Facets facets(AdministeredItem item, CharSequence at) {
        String where = at.toString()
        Facets f = new Facets()
        for (Metadata m : item.metadata) {
            f.metadata() << new MetadataSpec(m.namespace, m.key, m.value)
        }
        for (Rule r : item.rules) {
            if (r.ruleRepresentations.size() != 1) {
                other << "${where}: rule '${r.name}' in ${r.ruleRepresentations.size()} languages".toString()
            }
            for (RuleRepresentation p : r.ruleRepresentations) {
                f.rules() << new RuleSpec(r.name, r.description, p.language, p.representation)
            }
        }
        for (Annotation a : item.annotations) {
            f.annotations() << new AnnotationSpec(a.label, a.description)
            a.childAnnotations.each { Annotation c -> other << "${where}: comment on '${a.label}': ${c.description}".toString() }
        }
        for (SemanticLink l : item.semanticLinks) {
            other << "${where}: link ${l.linkType} to ${l.targetMultiFacetAwareItemDomainType} ${l.targetMultiFacetAwareItemId}".toString()
        }
        for (ReferenceFile r : item.referenceFiles) {
            other << "${where}: file '${r.fileName}' (${r.fileSize} bytes)".toString()
        }
        for (SummaryMetadata s : item.summaryMetadata) {
            String reports = s.summaryMetadataReports.collect { SummaryMetadataReport r -> "${r.reportDate} ${r.reportValue}".toString() }.sort().join('; ')
            other << "${where}: summary '${s.label}' ${s.description ?: ''} ${reports}".toString()
        }
        if (item.aliasesString) {
            other << "${where}: aliases ${item.aliasesString}".toString()
        }
        f
    }
}
