# Data model

## From IFC to nodes and edges

The parser walks the spatial structure (`IfcProject` → `IfcSite` → `IfcBuilding` →
`IfcBuildingStorey` → `IfcSpace` and elements → openings → fillings) through `IfcRelAggregates`,
`IfcRelContainedInSpatialStructure`, `IfcRelVoidsElement` and `IfcRelFillsElement`. An element reachable
on several paths becomes one node.

**Classification and values** come from the guidelines (`src/guideline_catalog.py`), consumed from
`ekkodale.gaeco.core-guideline.public.guidelines`:

- The classification is the guideline class whose `Code` is the element's IFC class, e.g. `IfcWall` →
  `https://identifier.buildingsmart.org/uri/buildingsmart/ifc/4.3/class/IfcWall`. An element no
  guideline classifies is left out, with its edges. Of two guidelines defining a code, the one upserted
  last wins.
- A value is keyed by the property identifier the class lists under the value's pset and IFC name, e.g.
  `Pset_WallCommon` / `IsExternal` → `…/ifc/4.3/prop/IsExternal`. Entity attributes (`GlobalId`, `Name`,
  `Description`, `ObjectType`, `Tag`) are filed under the pset `Attributes`; when two values resolve to
  one identifier the attribute wins. A value the class does not list is left out.

**Edges** are named after an object property of the ontologies
(`ekkodale.gaeco.core-ontology.public.ontologies`, `src/ontology_relations.py`). The subject is the
relating end of the IFC relationship, the object the related one; the property's domain must hold the
subject's class and its range the object's, superclasses included. The generic properties of the IFC
relations ontology are each derived from certain IFC relationships (`IFC_RELATIONSHIPS` repeats that,
the topic carries no comments) and only name edges read from those; any other property names every edge
its classes fit. Of the candidates the one naming both classes most closely wins (fewest `SubClassOf`
steps), then the one allowed between the fewest classes, then the IRI. With the IFC 4.3 model of the
platform:

| Edge | Property |
| --- | --- |
| project → site → building → storey → space | `https://gaeco.ekkodale.com/ontology/aggregates` |
| storey, space, building, site → element | `https://gaeco.ekkodale.com/ontology/containsElement` |
| element → opening, opening → filling | `https://gaeco.ekkodale.com/ontology/hasFillingElement` |
| element → its parts, space → space | none: left out and reported |

**Identity**: within the service an element is named by its IFC GlobalId; on the wire by a GUID that
`delivered_nodes` assigns per *(use case, building, discipline, classification, GlobalId)*. Not per
file, so two models of one building and discipline give an element one node, and a re-export of the
same model updates the same nodes. Losing this table means the next upload creates a second copy.

## Database

PostgreSQL, tables created at startup (SQLAlchemy async).

| Table | Content |
| --- | --- |
| `import_sources` | one upload: use case, building, discipline, file name; unique on (use case, building, discipline, file name) |
| `delivered_nodes` | GlobalId → node GUID per (use case, building, discipline, classification) |
| `delivered_node_sources` | which uploads deliver a node; an identity no upload links to is forgotten |
| `delivered_relations` | the edges each upload asserted, as GUID triples |
| `state_nodes`, `state_relations`, `state_checkpoints` | buildings, portfolios and relations of the state topics, with read positions |
| `projects` | the building list, one row per use case and building |
