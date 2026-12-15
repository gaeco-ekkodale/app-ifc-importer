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
# Building Attachment
###############################################################################
"""Ties an uploaded IFC model to the building the platform already knows.

Replaces the old merger, which added the building to the parsed model as a node
of its own. That was needed while a message carried a whole subgraph and the
receiver resolved a relation only against the nodes in the same message: both
ends had to travel together, so the building had to be sent along with the
model.

Under the event contract neither is true any more. A relation names its ends by
their platform GUIDs, and the receiver parks an edge whose other end has not
arrived yet until it does - so the edge alone is enough, and the building GUID
already exists because this service learned it from the state topic.

That matters beyond tidiness: the old code also sent the building's name back on
every upload, because the graph used to rename a node after whatever it hung off
and the building would otherwise have been renamed after the uploaded model. The
naming rule now only borrows a name for a node that has none, and a building has
one - so sending it back would be this service asserting a value it has no
authority over.
"""
from dataclasses import dataclass
import logging
import os
from typing import Optional, Tuple

from src.features.identity.crud import SourceNodeKey
from src.models.graph_data_model import GraphDataModel


IFC_CLASS = "https://identifier.buildingsmart.org/uri/buildingsmart/ifc/4.3/class/"


@dataclass(frozen=True)
class Attachment:
    """The edges that tie an upload to its building.

    Attributes:
        building_node_id: The platform GUID of the building. Known already - this
            service does not create it and has no source identifier for it.
        project_key: What identifies the IfcProject inside the parsed model,
            before it has been given a GUID; the file reference is about it.
        ifc_building_keys: What identifies each IfcBuilding inside the parsed
            model; the platform building is linked to every one of them.
        predicate: The ontology object property from the platform building to an
            IfcBuilding.
        building_is_subject: Whether the building is the subject of the edges. It
            decides which node an event is keyed by, and with that which
            partition it lands in.
    """

    building_node_id: str
    project_key: SourceNodeKey
    ifc_building_keys: Tuple[SourceNodeKey, ...]
    predicate: str
    building_is_subject: bool


class BuildingAttachment:
    """Works out the edges between an upload's IfcBuildings and its building.

    Args:
        ifc_project_class_type: ClassificationIdentifier of the IfcProject node
            in the parsed model.
        ifc_building_class_type: ClassificationIdentifier of the IfcBuilding
            nodes in the parsed model.
        predicate: Full URI of the ontology property expressing the connection,
            declared by the gaeco links ontology (``links:BuildingHasIfcBuilding``,
            ``ibpdi:Building`` to ``IfcBuilding``).
        direction: ``"subject_to_object"`` makes the building the subject,
            ``"object_to_subject"`` the IfcBuilding.
    """

    DEFAULT_IFC_PROJECT_CLASS_TYPE = os.getenv("IFC_PROJECT_CLASS_TYPE", f"{IFC_CLASS}IfcProject")

    DEFAULT_IFC_BUILDING_CLASS_TYPE = os.getenv("IFC_BUILDING_CLASS_TYPE", f"{IFC_CLASS}IfcBuilding")

    DEFAULT_PREDICATE = os.getenv(
        "BUILDING_TO_IFC_BUILDING_PREDICATE",
        "http://gaeco.example.org/links#BuildingHasIfcBuilding",
    )

    def __init__(
        self,
        ifc_project_class_type: str = DEFAULT_IFC_PROJECT_CLASS_TYPE,
        ifc_building_class_type: str = DEFAULT_IFC_BUILDING_CLASS_TYPE,
        predicate: str = DEFAULT_PREDICATE,
        direction: str = "subject_to_object",
        logger: Optional[logging.Logger] = None,
    ):
        if direction not in ("subject_to_object", "object_to_subject"):
            raise ValueError(
                f"Invalid direction '{direction}'. "
                "Use 'subject_to_object' or 'object_to_subject'."
            )

        if not predicate or not predicate.strip():
            raise ValueError("predicate must not be empty")

        self.ifc_project_class_type = ifc_project_class_type
        self.ifc_building_class_type = ifc_building_class_type
        self.predicate = predicate.strip()
        self.direction = direction
        self.logger = logger or logging.getLogger(__name__)

    def attachment_for(
        self, graph_data_model: GraphDataModel, building_node_id: str
    ) -> Attachment:
        """The edges to draw between *building_node_id* and the model's IfcBuildings.

        A model without an IfcBuilding is still an upload: its file is about the
        IfcProject, only no edge ties it to the building.

        Args:
            graph_data_model: The parsed IFC model, which contains the IfcProject.
            building_node_id: The platform GUID of the building the upload
                belongs to.

        Raises:
            ValueError: If the building is not named, or the model has no
                IfcProject node.
        """
        if not building_node_id:
            raise ValueError("A building node id is required to attach the IFC model to a building.")

        project_node = self._find_project_node(graph_data_model)
        ifc_buildings = tuple(dict.fromkeys(
            SourceNodeKey(node.classificationIdentifier, node.id)
            for node in graph_data_model.nodes
            if node.classificationIdentifier == self.ifc_building_class_type
        ))

        attachment = Attachment(
            building_node_id=building_node_id,
            project_key=SourceNodeKey(
                project_node.classificationIdentifier, project_node.id
            ),
            ifc_building_keys=ifc_buildings,
            predicate=self.predicate,
            building_is_subject=self.direction == "subject_to_object",
        )

        if ifc_buildings:
            self.logger.info(
                "Attaching building %s to %d IfcBuilding(s) via '%s' (direction=%s).",
                building_node_id, len(ifc_buildings), self.predicate, self.direction,
            )
        else:
            self.logger.warning(
                "The model has no IfcBuilding; building %s is not linked to it.",
                building_node_id,
            )

        return attachment

    def _find_project_node(self, graph_data_model: GraphDataModel):
        """Find the IfcProject node in the parsed model.

        Raises:
            ValueError: If no matching node is found.
        """
        project_node = next(
            (
                node
                for node in graph_data_model.nodes
                if node.classificationIdentifier == self.ifc_project_class_type
            ),
            None,
        )

        if project_node is None:
            raise ValueError(
                f"No IfcProject node found with classification "
                f"'{self.ifc_project_class_type}' in the parsed GraphDataModel."
            )

        return project_node
