package uk.ac.ox.formrepo.plugin

import groovy.transform.CompileStatic
import org.maurodata.domain.datamodel.DataClass
import org.maurodata.domain.datamodel.DataElement
import org.maurodata.domain.datamodel.DataModel
import org.maurodata.domain.datamodel.DataType
import org.maurodata.domain.datamodel.EnumerationValue
import org.maurodata.domain.facet.Annotation
import org.maurodata.domain.facet.Metadata
import org.maurodata.domain.facet.Rule
import org.maurodata.domain.facet.RuleRepresentation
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
 * Copies a {@link DataModelSpec} one-to-one into Mauro domain objects. No decisions are made here:
 * every value comes from the spec, which is built and tested without Mauro.
 */
@CompileStatic
class MauroModelFactory {

    static DataModel create(DataModelSpec spec) {
        DataModel dm = new DataModel(label: spec.label(), description: spec.description(), author: spec.author(),
            organisation: spec.organisation(), dataModelType: spec.dataModelType(), finalised: false)
        facets(dm, spec.facets())

        Map<String, DataType> types = [:]
        for (DataTypeSpec t : spec.dataTypes()) {
            DataType dt = new DataType(label: t.label(), description: t.description(), dataModel: dm)
            dt.domainType(t.kind() == DataTypeSpec.Kind.ENUMERATION_TYPE ? DataType.DataTypeKind.ENUMERATION_TYPE
                                                                       : DataType.DataTypeKind.PRIMITIVE_TYPE)
            int i = 0
            for (EnumerationValueSpec v : t.values()) {
                dt.enumerationValues << new EnumerationValue(key: v.key(), value: v.value(), order: i++)
            }
            facets(dt, t.facets())
            dm.dataTypes << dt
            types[t.label()] = dt
        }
        int i = 0
        for (DataClassSpec c : spec.dataClasses()) {
            dm.dataClasses << dataClass(dm, null, c, i++, types)
        }
        dm
    }

    private static DataClass dataClass(DataModel dm, DataClass parent, DataClassSpec spec, int order, Map<String, DataType> types) {
        DataClass dc = new DataClass(dataModel: dm, parentDataClass: parent, label: spec.label(), description: spec.description(), order: order)
        facets(dc, spec.facets())
        int i = 0
        for (DataClassSpec child : spec.dataClasses()) {
            dc.dataClasses << dataClass(dm, dc, child, i++, types)
        }
        i = 0
        for (DataElementSpec e : spec.dataElements()) {
            DataType type = types[e.dataType()]
            if (type == null) {
                throw new IllegalStateException("element ${e.label()} refers to unknown data type ${e.dataType()}")
            }
            DataElement de = new DataElement(dataModel: dm, dataClass: dc, label: e.label(), description: e.description(),
                dataType: type, order: i++, minMultiplicity: e.minMultiplicity(), maxMultiplicity: e.maxMultiplicity())
            facets(de, e.facets())
            dc.dataElements << de
        }
        dc
    }

    private static void facets(AdministeredItem item, Facets f) {
        for (MetadataSpec m : f.metadata()) {
            item.metadata << new Metadata(namespace: m.namespace(), key: m.key(), value: m.value())
        }
        for (RuleSpec r : f.rules()) {
            Rule rule = new Rule(name: r.name(), description: r.description())
            rule.ruleRepresentations << new RuleRepresentation(language: r.language(), representation: r.representation())
            item.rules << rule
        }
        for (AnnotationSpec a : f.annotations()) {
            item.annotations << new Annotation(label: a.label(), description: a.description())
        }
    }
}
