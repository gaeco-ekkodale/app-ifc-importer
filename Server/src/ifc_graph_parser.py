# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

###############################################################################
# IFC Graph Parser - Generic IFC to GraphDataModel Parser using IfcOpenShell
###############################################################################
import ifcopenshell
import ifcopenshell.util.element as element_util
import uuid
import logging
from typing import Dict, List, Optional, Set, Any, Tuple
from dataclasses import dataclass, field

from src.models.graph_data_model import GraphDataModel, Node, NodeRef, NodeRelation
from src.guideline_catalog import ATTRIBUTES, GuidelineClass, Guidelines
from src.ontology_relations import OntologyRelations

DEPRECATED_IFC_TYPE_MAP: Dict[str, str] = {
    'IfcWallStandardCase': 'IfcWall',
}


@dataclass
class IfcEdge:
    """Represents a directed edge (relationship) in the IFC graph.

    Runs from the relating end of the IFC relationship to the related one: the
    whole to its part, the spatial structure to what it contains, the element to
    its opening, the opening to its filling.

    Attributes:
        child_id: The target node ID of this edge.
        predicate: The IFC relationship the edge was read from (e.g.
            'IfcRelAggregates'). Not what it is published as - that is the
            ontology's to say, see :meth:`IfcGraphParser._build_relations`.
    """
    child_id: str
    predicate: str


@dataclass(frozen=True)
class UnresolvedRelation:
    """An edge no consumed ontology has a property for.

    Attributes:
        ifc_relation: The IFC relationship it was read from.
        subject_class: The classification of the parent end.
        object_class: The classification of the child end.
    """
    ifc_relation: str
    subject_class: str
    object_class: str


@dataclass
class IfcNode:
    """Represents a node in the IFC graph structure."""
    id: str
    global_id: str
    ifc_type: str
    name: Optional[str]
    #: ``(property set, IFC name) -> value``. Entity attributes sit under
    #: :data:`~src.guideline_catalog.ATTRIBUTES`, as they do in the guideline.
    properties: Dict[Tuple[str, str], str] = field(default_factory=dict)
    edges: List[IfcEdge] = field(default_factory=list)
    parent_id: Optional[str] = None


class IfcGraphParser:
    """A generic parser for converting IFC files to GraphDataModel using IfcOpenShell.
    
    This parser dynamically traverses the IFC structure without hardcoded ontology,
    extracting all spatial elements, building elements, and their relationships.
    
    Attributes:
        ifc_file: The loaded IfcOpenShell file object.
        nodes: Dictionary mapping node IDs to IfcNode objects.
        global_id_to_node_id: Mapping from IFC GlobalId to internal node ID.
        unclassified: The IFC types the last conversion found no guideline
            classification for; their elements were left out, with their edges.
        unresolved_properties: The values the last conversion found no
            guideline property for, as ``(IFC type, property set, name)``.
        unresolved_relations: The edges the last conversion found no ontology
            property for, and therefore left out.
    """
    
    def __init__(self, ifc_file_path: str):
        """Initialize the parser with an IFC file path.
        
        Args:
            ifc_file_path: Path to the IFC file to parse.
        """
        self.ifc_file = ifcopenshell.open(ifc_file_path)
        self.nodes: Dict[str, IfcNode] = {}
        self.global_id_to_node_id: Dict[str, str] = {}
        self.schema_name = self.ifc_file.schema
        
        self.unclassified: List[str] = []
        self.unresolved_properties: List[Tuple[str, str, str]] = []
        self.unresolved_relations: List[UnresolvedRelation] = []

    def _log_class_types(self) -> None:
        """Log all unique class types found by the parser."""
        logger = logging.getLogger(__name__)
        class_types = sorted({node.ifc_type for node in self.nodes.values()})

        if not class_types:
            logger.info("Parsed class types: none")
            return

        logger.info("Parsed class types (%d): %s", len(class_types), ", ".join(class_types))
        
    @staticmethod
    def _node_id_for(element) -> str:
        """The identifier the platform will know this element by.

        The IFC GlobalId, because it is the one value that survives a re-export
        of the same model from the authoring tool. That is what makes an upload
        upsertable: the second upload of a model resolves to the instances the
        first one created and updates them, instead of adding a parallel copy of
        the whole building.

        Elements without a GlobalId - which the IFC schema allows for a few
        types - fall back to a generated ID and are therefore re-created on
        every upload. There is nothing stable to match them on.
        """
        global_id = getattr(element, "GlobalId", None)
        return str(global_id) if global_id else str(uuid.uuid4())

    @staticmethod
    def _normalize_ifc_type(ifc_type: str) -> str:
        """Normalize deprecated IFC class names to their replacement types."""
        return DEPRECATED_IFC_TYPE_MAP.get(ifc_type, ifc_type)
    
    def _get_element_properties(self, element) -> Dict[Tuple[str, str], str]:
        """Extract all properties from an IFC element.

        Keyed by property set as well as name, because that is how the guideline
        tells them apart: the same name occurs in several psets of one class.

        Args:
            element: An IfcOpenShell element.

        Returns:
            ``(property set, name) -> value``, the entity attributes under
            :data:`~src.guideline_catalog.ATTRIBUTES`.
        """
        properties: Dict[Tuple[str, str], str] = {}

        # Basic attributes. Attributes first: when a pset value lands on the same
        # guideline property, the attribute is the one kept.
        for attribute in ('GlobalId', 'Name', 'Description', 'ObjectType', 'Tag'):
            value = getattr(element, attribute, None)
            if value:
                properties[(ATTRIBUTES, attribute)] = str(value)

        # Property sets and quantity sets, both of which the guideline lists
        try:
            psets = element_util.get_psets(element)
            for pset_name, pset_props in psets.items():
                for prop_name, prop_value in pset_props.items():
                    if prop_value is not None and prop_name != 'id':
                        properties[(pset_name, prop_name)] = str(prop_value)
        except Exception:
            pass  # Some elements may not have property sets

        return properties

    def _create_node(self, element, parent_id: Optional[str] = None) -> IfcNode:
        """Create a node from an IFC element.
        
        Args:
            element: An IfcOpenShell element.
            parent_id: Optional parent node ID.
            
        Returns:
            Created IfcNode.
        """
        node_id = self._node_id_for(element)
        global_id = element.GlobalId if hasattr(element, 'GlobalId') else node_id
        
        node = IfcNode(
            id=node_id,
            global_id=global_id,
            ifc_type=self._normalize_ifc_type(element.is_a()),
            name=element.Name if hasattr(element, 'Name') else None,
            properties=self._get_element_properties(element),
            parent_id=parent_id
        )
        
        self.nodes[node_id] = node
        self.global_id_to_node_id[global_id] = node_id
        
        return node
    
    def _get_spatial_children(self, spatial_element) -> List:
        """Get child spatial elements using IfcRelAggregates.
        
        Args:
            spatial_element: A spatial structure element.
            
        Returns:
            List of child elements.
        """
        children = []
        
        # Check for IfcRelAggregates relationships
        if hasattr(spatial_element, 'IsDecomposedBy'):
            for rel in spatial_element.IsDecomposedBy:
                if rel.is_a('IfcRelAggregates'):
                    children.extend(rel.RelatedObjects)
                    
        return children
    
    def _get_contained_elements(self, spatial_element) -> List:
        """Get building elements contained in a spatial structure.
        
        Args:
            spatial_element: A spatial structure element.
            
        Returns:
            List of contained building elements.
        """
        elements = []
        
        # Check for IfcRelContainedInSpatialStructure relationships
        if hasattr(spatial_element, 'ContainsElements'):
            for rel in spatial_element.ContainsElements:
                if rel.is_a('IfcRelContainedInSpatialStructure'):
                    elements.extend(rel.RelatedElements)
                    
        return elements
    
    def _get_element_components(self, element) -> List:
        """Get component elements (decomposition) of a building element.
        
        Args:
            element: A building element.
            
        Returns:
            List of component elements.
        """
        components = []
        
        if hasattr(element, 'IsDecomposedBy'):
            for rel in element.IsDecomposedBy:
                if rel.is_a('IfcRelAggregates'):
                    components.extend(rel.RelatedObjects)
                    
        return components
    
    def _get_void_elements(self, element) -> List:
        """Get opening elements that void a building element (IfcRelVoidsElement).
        
        Args:
            element: A building element (e.g. IfcWall).
            
        Returns:
            List of opening elements (e.g. IfcOpeningElement).
        """
        openings = []
        
        if hasattr(element, 'HasOpenings'):
            for rel in element.HasOpenings:
                if rel.is_a('IfcRelVoidsElement'):
                    openings.append(rel.RelatedOpeningElement)
        
        return openings
    
    def _get_fill_elements(self, opening_element) -> List:
        """Get elements that fill an opening (IfcRelFillsElement).
        
        Args:
            opening_element: An IfcOpeningElement.
            
        Returns:
            List of filling elements (e.g. IfcWindow, IfcDoor).
        """
        fillings = []
        
        if hasattr(opening_element, 'HasFillings'):
            for rel in opening_element.HasFillings:
                if rel.is_a('IfcRelFillsElement'):
                    fillings.append(rel.RelatedBuildingElement)
        
        return fillings
    
    def _get_or_create_node(self, element, parent_id: Optional[str] = None) -> Tuple[IfcNode, bool]:
        """Get an existing node for the element or create a new one.
        
        Prevents duplicate nodes when an element is reachable via multiple
        relationship paths (e.g. IfcWindow via both
        IfcRelContainedInSpatialStructure and IfcRelFillsElement).
        
        Args:
            element: An IfcOpenShell element.
            parent_id: Optional parent node ID (used only when creating).
            
        Returns:
            Tuple of (node, was_created). was_created is False when an
            existing node was returned.
        """
        global_id = element.GlobalId if hasattr(element, 'GlobalId') else None
        if global_id and global_id in self.global_id_to_node_id:
            existing = self.nodes[self.global_id_to_node_id[global_id]]
            return existing, False
        return self._create_node(element, parent_id), True

    @staticmethod
    def _add_edge_if_missing(node: IfcNode, child_id: str, predicate: str) -> None:
        """Add an edge only if it does not already exist."""
        if not any(edge.child_id == child_id and edge.predicate == predicate for edge in node.edges):
            node.edges.append(IfcEdge(child_id=child_id, predicate=predicate))
    
    def _traverse_spatial_structure(self, element, parent_id: Optional[str] = None) -> IfcNode:
        """Recursively traverse the spatial structure.
        
        Args:
            element: Current IFC element to process.
            parent_id: ID of the parent node.
            
        Returns:
            The created node for this element.
        """
        # Create node for current element or reuse existing node
        node, was_created = self._get_or_create_node(element, parent_id)
        
        # Add edge from parent to child. Only spatial children recurse into here.
        if parent_id and parent_id in self.nodes:
            self._add_edge_if_missing(self.nodes[parent_id], node.id, 'IfcRelAggregates')

        # If node was already traversed before, avoid re-traversal
        if not was_created:
            return node
        
        # Process spatial children (IfcRelAggregates)
        for child in self._get_spatial_children(element):
            self._traverse_spatial_structure(child, node.id)
        
        # Process contained elements (IfcRelContainedInSpatialStructure)
        for contained in self._get_contained_elements(element):
            child_node, was_created = self._get_or_create_node(contained, node.id)
            self._add_edge_if_missing(node, child_node.id, 'IfcRelContainedInSpatialStructure')
            
            if was_created:
                # Process element components recursively
                self._traverse_element_components(contained, child_node.id)
                
                # Process openings (IfcRelVoidsElement)
                self._traverse_void_elements(contained, child_node.id)
        
        return node
    
    def _traverse_element_components(self, element, parent_id: str):
        """Recursively traverse element decomposition.
        
        Args:
            element: Current element to process.
            parent_id: ID of the parent node.
        """
        for component in self._get_element_components(element):
            child_node, was_created = self._get_or_create_node(component, parent_id)
            parent_node = self.nodes.get(parent_id)
            if parent_node:
                self._add_edge_if_missing(parent_node, child_node.id, 'IfcRelAggregates')
            if was_created:
                self._traverse_element_components(component, child_node.id)
    
    def _traverse_void_elements(self, element, parent_id: str):
        """Traverse opening elements that void a building element.
        
        Args:
            element: A building element (e.g. IfcWall).
            parent_id: ID of the parent node (the voided element).
        """
        parent_node = self.nodes.get(parent_id)
        if not parent_node:
            return
            
        for opening in self._get_void_elements(element):
            opening_node, was_created = self._get_or_create_node(opening, parent_id)
            self._add_edge_if_missing(parent_node, opening_node.id, 'IfcRelVoidsElement')

            if was_created:
                # Process fills (IfcRelFillsElement) — e.g. IfcWindow filling the opening
                self._traverse_fill_elements(opening, opening_node.id)
                
                # Process components of the opening recursively
                self._traverse_element_components(opening, opening_node.id)
    
    def _traverse_fill_elements(self, opening_element, opening_node_id: str):
        """Traverse elements that fill an opening (IfcRelFillsElement).
        
        Uses _get_or_create_node to avoid duplicate nodes when the filling
        element (e.g. IfcWindow) is already present via another relationship
        such as IfcRelContainedInSpatialStructure.
        
        Args:
            opening_element: An IfcOpeningElement.
            opening_node_id: ID of the opening node.
        """
        opening_node = self.nodes.get(opening_node_id)
        if not opening_node:
            return
            
        for filling in self._get_fill_elements(opening_element):
            fill_node, was_created = self._get_or_create_node(filling, opening_node_id)
            self._add_edge_if_missing(opening_node, fill_node.id, 'IfcRelFillsElement')
            
            # Only traverse deeper if we just created the node (avoid re-traversal)
            if was_created:
                self._traverse_element_components(filling, fill_node.id)
    
    def parse(self) -> Dict[str, IfcNode]:
        """Parse the IFC file and build the node structure.
        
        Returns:
            Dictionary of all parsed nodes.
        """
        # Find the project (root of IFC structure)
        projects = self.ifc_file.by_type('IfcProject')
        
        if not projects:
            raise ValueError("No IfcProject found in file")
        
        # Start traversal from project
        for project in projects:
            self._traverse_spatial_structure(project)

        self._log_class_types()
        
        return self.nodes
    
    def _build_relations(
        self, ontology: OntologyRelations, classes: Dict[str, GuidelineClass]
    ) -> List[NodeRelation]:
        """Build the relations between the classified nodes.

        Each edge is published as the most specific ontology property that
        allows its two classes and fits the IFC relationship it was read from,
        relating end as subject (see :mod:`src.ontology_relations`). An edge no
        ontology allows is left out rather than sent under a made-up name, and
        recorded in :attr:`unresolved_relations`. An edge to or from an element
        that was left out goes with it.

        Returns:
            One ``NodeRelation`` per edge the ontologies have a property for,
            both ends named the way the nodes are.
        """
        relations: List[NodeRelation] = []
        self.unresolved_relations = []

        for node in self.nodes.values():
            if node.id not in classes:
                continue

            subject = NodeRef(Id=node.id, ClassificationIdentifier=classes[node.id].identifier)

            for edge in node.edges:
                if edge.child_id not in classes:
                    continue

                child_class = classes[edge.child_id].identifier
                property_uri = ontology.property_for(
                    subject.classificationIdentifier, child_class, edge.predicate
                )

                if property_uri is None:
                    self.unresolved_relations.append(UnresolvedRelation(
                        edge.predicate, subject.classificationIdentifier, child_class
                    ))
                    continue

                relations.append(NodeRelation(
                    # A NodeRef per end rather than one shared per node: a shared object
                    # would serialize as a back-reference the second time it appears.
                    Subject=subject.model_copy(),
                    PropertyUri=property_uri,
                    Object=NodeRef(Id=edge.child_id, ClassificationIdentifier=child_class),
                ))

        return relations

    def _properties_of(self, node: IfcNode, guideline_class: GuidelineClass) -> Dict[str, str]:
        """A node's values, keyed by the guideline's property identifiers.

        A value the classification has no property for is left out and recorded
        in :attr:`unresolved_properties`. Two values can land on one identifier -
        the guideline files ``Description`` both as an attribute and in a pset -
        and the first one read wins, which puts the attributes first.
        """
        properties: Dict[str, str] = {}

        for (property_set, name), value in node.properties.items():
            identifier = guideline_class.property_for(property_set, name)

            if identifier is None:
                self.unresolved_properties.append((node.ifc_type, property_set, name))
                continue

            properties.setdefault(identifier, value)

        return properties

    def to_graph_data_model(
        self, usecase_id: str, ontology: OntologyRelations, guidelines: Guidelines
    ) -> GraphDataModel:
        """Convert the parsed IFC data into a GraphDataModel.

        Args:
            usecase_id: The use case the nodes belong to. Part of their identity,
                so the same IFC GlobalId can be imported into two use cases
                independently.
            ontology: Where the relations get their property from. Edges it has
                no property for are left out; see :attr:`unresolved_relations`.
            guidelines: Where the nodes get their classification and their
                values their property identifier from. What they have none for
                is left out; see :attr:`unclassified` and
                :attr:`unresolved_properties`.

        Returns:
            A ``GraphDataModel`` ready to be produced to the import topic.
        """
        if not usecase_id:
            raise ValueError("A use case id is required: it is part of every node's identity.")

        # Ensure parsing is done
        if not self.nodes:
            self.parse()

        self.unclassified = []
        self.unresolved_properties = []

        classes: Dict[str, GuidelineClass] = {}
        nodes: List[Node] = []

        for node in self.nodes.values():
            guideline_class = guidelines.class_for(node.ifc_type)

            if guideline_class is None:
                self.unclassified.append(node.ifc_type)
                continue

            classes[node.id] = guideline_class
            nodes.append(Node(
                Id=node.id,
                ClassificationIdentifier=guideline_class.identifier,
                Properties=self._properties_of(node, guideline_class),
            ))

        return GraphDataModel(
            UseCaseId=usecase_id,
            Nodes=nodes,
            Relations=self._build_relations(ontology, classes),
        )

    def get_all_element_types(self) -> Set[str]:
        """Get all unique IFC element types in the file.
        
        Returns:
            Set of IFC type names.
        """
        types = set()
        for node in self.nodes.values():
            types.add(node.ifc_type)
        return types
    
    def get_elements_by_type(self, ifc_type: str) -> List[IfcNode]:
        """Get all nodes of a specific IFC type.
        
        Args:
            ifc_type: The IFC type to filter by.
            
        Returns:
            List of matching nodes.
        """
        return [node for node in self.nodes.values() if node.ifc_type == ifc_type]
    
    def get_element_by_global_id(self, global_id: str) -> Optional[IfcNode]:
        """Get a node by its IFC GlobalId.
        
        Args:
            global_id: The IFC GlobalId.
            
        Returns:
            The matching node or None.
        """
        node_id = self.global_id_to_node_id.get(global_id)
        return self.nodes.get(node_id) if node_id else None
    
    def get_hierarchy_depth(self) -> int:
        """Calculate the maximum depth of the hierarchy.
        
        Returns:
            Maximum hierarchy depth.
        """
        def get_depth(node_id: str, current_depth: int = 0) -> int:
            node = self.nodes.get(node_id)
            if not node or not node.edges:
                return current_depth
            return max(get_depth(edge.child_id, current_depth + 1) for edge in node.edges)
        
        # Find root nodes (no parent)
        root_nodes = [n for n in self.nodes.values() if n.parent_id is None]
        if not root_nodes:
            return 0
        return max(get_depth(n.id, 1) for n in root_nodes)
    
    def get_statistics(self) -> Dict[str, Any]:
        """Get parsing statistics.
        
        Returns:
            Dictionary with statistics.
        """
        type_counts = {}
        for node in self.nodes.values():
            type_counts[node.ifc_type] = type_counts.get(node.ifc_type, 0) + 1
        
        return {
            "total_elements": len(self.nodes),
            "unique_types": len(type_counts),
            "type_counts": type_counts,
            "hierarchy_depth": self.get_hierarchy_depth(),
            "schema": self.schema_name
        }
    